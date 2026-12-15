"""High-level coordinator for Phase 2 Project Intelligence operations."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sqlite3
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from lior.app.configuration import ConfigManager
from lior.app.paths import AppPaths
from lior.contracts.events import (
    ProjectIndexedEvent,
    ProjectScanFailedEvent,
    ProjectScanProgressEvent,
    ProjectScanStartedEvent,
)
from lior.contracts.project import (
    FileEntry,
    ImportRecord,
    ParseStatus,
    ProjectContextPacket,
    ProjectOverview,
    ReferenceRecord,
    SearchResult,
    SymbolRecord,
)
from lior.core.event_bus import EventBus
from lior.core.task_manager import TaskContext, TaskManager
from lior.project_engine.context_builder import ProjectContextBuilder
from lior.project_engine.dependencies import DependencyAnalyzer
from lior.project_engine.index import ProjectIndex, compute_project_id
from lior.project_engine.parsers.base import ParserRegistry
from lior.project_engine.parsers.python_ast import PythonAstParser
from lior.project_engine.parsers.treesitter_parser import TreeSitterParser
from lior.project_engine.scanner import ProjectScanner
from lior.security.audit import AuditLog

logger = logging.getLogger("lior.project_engine.service")


ProjectRestoreStatus = Literal[
    "none",
    "restored",
    "missing_directory",
    "missing_index",
    "invalid_index",
    "error",
]


@dataclass(slots=True)
class ProjectRestoreResult:
    status: ProjectRestoreStatus
    root_path: str | None = None
    message: str = ""
    overview: ProjectOverview | None = None


@dataclass(slots=True)
class _ScanCommit:
    """Prepared index state that is activated only after a scan fully succeeds."""

    root: Path
    index: ProjectIndex
    overview: ProjectOverview
    previous_index: ProjectIndex | None
    index_is_new: bool


def _index_matches_project(overview: ProjectOverview, root: Path) -> bool:
    """Verify saved metadata belongs to the resolved project root."""
    try:
        expected_id = compute_project_id(root)
        saved_root = Path(overview.root_path).expanduser().resolve()
        return overview.project_id == expected_id and compute_project_id(saved_root) == expected_id
    except (OSError, RuntimeError, ValueError, TypeError):
        return False


class ProjectIntelligenceService:
    """Coordinates scanning, parsing, SQLite indexing, dependency analysis, and AI context."""

    def __init__(
        self,
        paths: AppPaths,
        config_manager: ConfigManager,
        event_bus: EventBus,
        task_manager: TaskManager,
        audit_log: AuditLog,
    ) -> None:
        self._paths = paths
        self._config_manager = config_manager
        self._bus = event_bus
        self._tasks = task_manager
        self._audit = audit_log

        self._ts_parser = TreeSitterParser()
        self._parser_registry = ParserRegistry()
        self._parser_registry.register(PythonAstParser(fallback_parser=self._ts_parser))
        self._parser_registry.register(self._ts_parser)

        self._analyzer = DependencyAnalyzer()
        self._context_builder = ProjectContextBuilder()

        self._active_root: Path | None = None
        self._active_index: ProjectIndex | None = None
        self._active_task_id: str | None = None
        self._cancel_event: threading.Event | None = None
        self._closed = False
        self._last_restore_result = ProjectRestoreResult(status="none")

    @property
    def active_root(self) -> Path | None:
        return self._active_root

    @property
    def active_index(self) -> ProjectIndex | None:
        return self._active_index

    @property
    def is_scanning(self) -> bool:
        return self._active_task_id is not None

    @property
    def last_restore_result(self) -> ProjectRestoreResult:
        return self._last_restore_result

    def get_overview(self) -> ProjectOverview | None:
        if self._active_index is None:
            return None
        return self._active_index.get_overview()

    def restore_last_project(self) -> ProjectRestoreResult:
        """Attach the last saved project index without scanning; safe to call repeatedly."""
        if self._active_task_id is not None:
            result = ProjectRestoreResult(
                status="error",
                message="Cannot restore a project while a scan is running.",
            )
            self._last_restore_result = result
            return result

        self._closed = False
        saved = self._config_manager.config.projects.last_project_path
        if not saved or not saved.strip():
            result = ProjectRestoreResult(status="none", message="No previous project selected.")
            self._last_restore_result = result
            return result

        try:
            root = Path(saved).expanduser().resolve()
        except (OSError, RuntimeError, ValueError) as exc:
            result = ProjectRestoreResult(
                status="error",
                root_path=saved,
                message=f"Saved project path is invalid: {exc}",
            )
            self._last_restore_result = result
            logger.warning("Cannot restore project; saved path is invalid (%s): %s", saved, exc)
            return result

        result: ProjectRestoreResult
        if not root.is_dir():
            result = ProjectRestoreResult(
                status="missing_directory",
                root_path=str(root),
                message=f"Previous project folder is unavailable: {root}",
            )
            self._last_restore_result = result
            logger.warning("Cannot restore project; directory missing: %s", root)
            return result

        db_path = self._paths.indexes_dir / f"{compute_project_id(root)}.sqlite"
        if not db_path.is_file():
            result = ProjectRestoreResult(
                status="missing_index",
                root_path=str(root),
                message=f"No saved index found for previous project: {root}. Run Scan / Rescan.",
            )
            self._last_restore_result = result
            logger.warning("Cannot restore project; index missing: %s", db_path)
            return result

        active = self._active_index
        if active is not None and self._active_root == root and active.db_path == db_path:
            with contextlib.suppress(sqlite3.Error, OSError, ValueError):
                overview = active.get_overview()
                if overview is not None and _index_matches_project(overview, root):
                    result = ProjectRestoreResult(
                        status="restored",
                        root_path=str(root),
                        message=f"Restored saved index for {root.name}.",
                        overview=overview,
                    )
                    self._last_restore_result = result
                    return result

        index: ProjectIndex | None = None
        try:
            index, overview = ProjectIndex.open_existing(db_path)
            if not _index_matches_project(overview, root):
                raise ValueError(
                    f"Index metadata does not match project root {root} "
                    f"(saved root: {overview.root_path}, saved id: {overview.project_id})."
                )

            old_index = self._active_index
            self._active_root = None
            self._active_index = None
            if old_index is not None:
                old_index.close()

            self._active_root = root
            self._active_index = index
            index = None
            result = ProjectRestoreResult(
                status="restored",
                root_path=str(root),
                message=f"Restored saved index for {root.name}.",
                overview=overview,
            )
            self._audit.record(
                "project_engine",
                "restore_project",
                "ok",
                f"Restored existing index for {root.name}.",
                target=str(root),
            )
        except FileNotFoundError:
            result = ProjectRestoreResult(
                status="missing_index",
                root_path=str(root),
                message=f"No saved index found for previous project: {root}. Run Scan / Rescan.",
            )
            logger.warning("Cannot restore project; index disappeared during restore: %s", db_path)
        except (sqlite3.Error, ValueError, OSError, RuntimeError) as exc:
            result = ProjectRestoreResult(
                status="invalid_index",
                root_path=str(root),
                message=f"Saved project index could not be opened: {exc}",
            )
            self._audit.record(
                "project_engine",
                "restore_project",
                "error",
                str(exc),
                target=str(root),
            )
            logger.warning("Failed to restore project index %s: %s", db_path, exc, exc_info=True)
        except Exception as exc:
            result = ProjectRestoreResult(
                status="error",
                root_path=str(root),
                message=f"Project restoration failed: {exc}",
            )
            self._audit.record(
                "project_engine",
                "restore_project",
                "error",
                str(exc),
                target=str(root),
            )
            logger.exception("Unexpected error restoring project index %s", db_path)
        finally:
            if index is not None:
                with contextlib.suppress(sqlite3.Error, OSError):
                    index.close()

        self._last_restore_result = result
        return result

    def scan_project_async(self, folder_path: Path) -> str:
        """Start an asynchronous, cancellable scan & index job for a local project folder."""
        if self._active_task_id is not None:
            self.cancel_scan()

        root = folder_path.resolve()
        cancel_ev = threading.Event()
        self._cancel_event = cancel_ev
        self._closed = False

        async def _run(ctx: TaskContext) -> ProjectOverview:
            root_str = str(root)
            self._bus.publish(ProjectScanStartedEvent(root_path=root_str, task_id=ctx.task_id))
            worker: asyncio.Task[_ScanCommit] | None = None
            try:
                worker = asyncio.create_task(
                    asyncio.to_thread(
                        self._prepare_scan,
                        root,
                        lambda: ctx.is_cancelled or cancel_ev.is_set(),
                        lambda scanned, total, cur: self._on_worker_progress(
                            ctx, root_str, scanned, total, cur
                        ),
                    ),
                    name=f"lior:scan-worker:{ctx.task_id}",
                )
                try:
                    commit = await asyncio.shield(worker)
                except asyncio.CancelledError:
                    cancel_ev.set()
                    await self._wait_for_worker(worker)
                    raise
                except InterruptedError:
                    await self._wait_for_worker(worker)
                    self._audit.record(
                        "project_engine",
                        "scan_project",
                        "cancelled",
                        "Project scan cancelled by user.",
                        target=root_str,
                    )
                    raise asyncio.CancelledError from None
                except Exception as exc:
                    await self._wait_for_worker(worker)
                    self._audit.record(
                        "project_engine",
                        "scan_project",
                        "error",
                        str(exc),
                        target=root_str,
                    )
                    self._bus.publish(ProjectScanFailedEvent(root_path=root_str, error=str(exc)))
                    raise

                if ctx.is_cancelled or cancel_ev.is_set():
                    # The work finished, but cancellation arrived first: never publish success.
                    self._discard_commit(commit)
                    self._audit.record(
                        "project_engine",
                        "scan_project",
                        "cancelled",
                        "Project scan cancelled by user.",
                        target=root_str,
                    )
                    raise asyncio.CancelledError from None

                self._activate_scan(commit)
                self._audit.record(
                    "project_engine",
                    "scan_project",
                    "ok",
                    (
                        f"Indexed {commit.overview.indexed_files} files, "
                        f"{sum(commit.overview.symbol_counts.values())} symbols, "
                        f"{commit.overview.edge_count} edges "
                        f"(excluded {commit.overview.excluded_secret_files} secret files)."
                    ),
                    target=root_str,
                )
                self._bus.publish(
                    ProjectIndexedEvent(root_path=root_str, overview=commit.overview)
                )
                return commit.overview
            finally:
                if self._active_task_id == ctx.task_id:
                    self._active_task_id = None
                    self._cancel_event = None

        task_id, _ = self._tasks.submit(f"Scan Project ({root.name})", _run, cancellable=True)
        self._active_task_id = task_id
        return task_id

    def cancel_scan(self) -> bool:
        if self._cancel_event is not None:
            self._cancel_event.set()
        if self._active_task_id is None:
            return False
        return self._tasks.cancel(self._active_task_id)

    @staticmethod
    async def _wait_for_worker(worker: asyncio.Task[_ScanCommit]) -> None:
        """Join the blocking worker without letting repeated cancellation orphan it."""
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not worker.cancelled():
            with contextlib.suppress(Exception):
                await worker

    @staticmethod
    def _check_cancelled(is_cancelled: Callable[[], bool] | None) -> None:
        if is_cancelled and is_cancelled():
            raise InterruptedError("Project scan cancelled.")

    def _on_worker_progress(
        self,
        ctx: TaskContext,
        root_str: str,
        scanned: int,
        total: int,
        current_file: str,
    ) -> None:
        pct = (scanned / total) if total > 0 else None
        ctx.report_progress(f"Indexing {current_file} ({scanned}/{total})", pct)
        self._bus.publish(
            ProjectScanProgressEvent(
                root_path=root_str,
                scanned=scanned,
                total=total,
                current_file=current_file,
            )
        )

    def scan_project_sync(
        self,
        root: Path,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> ProjectOverview:
        """Synchronous scan helper useful for direct tests."""
        commit = self._prepare_scan(root.resolve(), is_cancelled, None)
        self._activate_scan(commit)
        return commit.overview

    def _prepare_scan(
        self,
        root: Path,
        is_cancelled: Callable[[], bool] | None,
        progress_cb: Callable[[int, int, str], None] | None,
    ) -> _ScanCommit:
        """Scan, parse, and persist an index without changing active service state."""
        self._check_cancelled(is_cancelled)
        self._closed = False
        if progress_cb:
            progress_cb(0, 0, "")  # traversal begins; total is not known yet

        proj_cfg = self._config_manager.config.projects
        scanner = ProjectScanner(
            extra_excluded_dirs=set(proj_cfg.custom_excluded_dirs),
            max_file_bytes=proj_cfg.max_file_size_kb * 1024,
        )
        scan_result = scanner.scan(
            root,
            is_cancelled=is_cancelled,
            on_progress=(lambda _scanned, rel: progress_cb(0, 0, rel)) if progress_cb else None,
        )
        self._check_cancelled(is_cancelled)
        if progress_cb:
            progress_cb(0, 0, "")  # traversal complete; total is now known to the consumer

        project_id = compute_project_id(root)
        db_path = self._paths.indexes_dir / f"{project_id}.sqlite"
        old_index = self._active_index
        same_project = old_index is not None and old_index.db_path == db_path
        index: ProjectIndex | None = old_index if same_project else None

        try:
            if index is not None:
                existing_hashes = index.load_existing_file_hashes()
            elif db_path.is_file():
                index = ProjectIndex(db_path)
                existing_hashes = index.load_existing_file_hashes()
            else:
                # Do not create an empty DB until persistence is actually reached.
                existing_hashes = {}

            scanned_map = {f.rel_path: f for f in scan_result.files}
            deleted_paths = [p for p in existing_hashes if p not in scanned_map]

            updated_files: list[FileEntry] = []
            updated_symbols: list[SymbolRecord] = []
            updated_imports: list[ImportRecord] = []
            updated_refs: list[ReferenceRecord] = []
            entry_points = list(scan_result.manifest_entry_points)
            warnings = list(scan_result.warnings)

            total = len(scan_result.files)
            step = max(1, total // 20)  # <= 20 processing updates, denser for small projects
            for idx, sf in enumerate(scan_result.files, start=1):
                self._check_cancelled(is_cancelled)
                if progress_cb and ((idx - 1) % step == 0 or idx == total):
                    progress_cb(idx - 1, total, sf.rel_path)

                prev = existing_hashes.get(sf.rel_path)
                if prev == (sf.sha256, sf.mtime_ns, sf.size_bytes):
                    continue

                raw_bytes = sf.abs_path.read_bytes()
                line_count = raw_bytes.count(b"\n") + (1 if raw_bytes else 0)
                parsed = self._parser_registry.parse(sf.rel_path, raw_bytes, sf.language)
                self._check_cancelled(is_cancelled)
                if parsed.parse_status == ParseStatus.SYNTAX_ERROR and parsed.parse_error:
                    warnings.append(f"{sf.rel_path}: {parsed.parse_error}")

                is_entry = sf.is_entry_point_name or parsed.is_entry_point_hint
                entry = FileEntry(
                    rel_path=sf.rel_path,
                    language=sf.language,
                    size_bytes=sf.size_bytes,
                    sha256=sf.sha256,
                    mtime_ns=sf.mtime_ns,
                    line_count=line_count,
                    is_entry_point=is_entry,
                    is_config=sf.is_config,
                    is_test=sf.is_test,
                    parse_status=parsed.parse_status,
                    parse_error=parsed.parse_error,
                )
                updated_files.append(entry)
                updated_symbols.extend(parsed.symbols)
                updated_imports.extend(parsed.imports)
                updated_refs.extend(parsed.references)

            self._check_cancelled(is_cancelled)
            if index is None:
                index = ProjectIndex(db_path)
            index.save_incremental_parse(
                deleted_paths=deleted_paths,
                updated_files=updated_files,
                updated_symbols=updated_symbols,
                updated_imports=updated_imports,
                updated_references=updated_refs,
            )

            # Recompute full cross-file dependency resolution over current indexed corpus
            all_files = index.list_files()
            all_file_paths = {f.rel_path for f in all_files}
            all_symbols = index.list_all_symbols()
            all_imports = index.list_all_imports()
            all_refs = index.list_all_references()

            resolved_imports, resolved_refs, edges, cycles = self._analyzer.analyze(
                all_file_paths, all_symbols, all_imports, all_refs
            )

            lang_counts = Counter(f.language for f in all_files)
            sym_counts = Counter(s.kind.value for s in all_symbols)
            for f in all_files:
                if f.is_entry_point:
                    entry_points.append(f.rel_path)

            overview = ProjectOverview(
                project_id=project_id,
                root_path=str(root),
                name=root.name,
                total_files=len(all_files) + scan_result.skipped_files + scan_result.excluded_secret_files,
                indexed_files=len(all_files),
                skipped_files=scan_result.skipped_files,
                excluded_secret_files=scan_result.excluded_secret_files,
                languages=dict(sorted(lang_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
                frameworks=scan_result.frameworks,
                entry_points=sorted(set(entry_points)),
                config_files=[f.rel_path for f in all_files if f.is_config],
                dependency_manifests=[sf.rel_path for sf in scan_result.files if sf.is_manifest],
                test_files=[f.rel_path for f in all_files if f.is_test],
                symbol_counts=dict(sym_counts),
                edge_count=len(edges),
                cycle_count=len(cycles),
                cycles=cycles,
                warnings=warnings[:50],
            )

            index.save_resolved_graph_and_overview(
                resolved_imports=resolved_imports,
                resolved_references=resolved_refs,
                edges=edges,
                overview=overview,
            )
            self._check_cancelled(is_cancelled)
            if progress_cb:
                progress_cb(total, total, "")  # final state only after persistence succeeds

            return _ScanCommit(
                root=root,
                index=index,
                overview=overview,
                previous_index=None if same_project else old_index,
                index_is_new=not same_project,
            )
        except BaseException:
            if not same_project and index is not None:
                with contextlib.suppress(sqlite3.Error, OSError):
                    index.close()
            raise

    def _activate_scan(self, commit: _ScanCommit) -> None:
        """Atomically publish prepared scan state and release any replaced connection."""
        self._closed = False
        self._active_root = commit.root
        self._active_index = commit.index
        if commit.index_is_new and commit.previous_index is not None:
            with contextlib.suppress(sqlite3.Error, OSError):
                commit.previous_index.close()
        proj_cfg = self._config_manager.config.projects
        proj_cfg.last_project_path = str(commit.root)
        self._config_manager.save()

    def _discard_commit(self, commit: _ScanCommit) -> None:
        """Close a candidate index that was never activated."""
        if commit.index_is_new:
            with contextlib.suppress(sqlite3.Error, OSError):
                commit.index.close()

    def search(self, query: str, *, mode: str = "all", limit: int = 80) -> list[SearchResult]:
        if self._active_index is None:
            return []
        return self._active_index.search(query, mode=mode, root_path=self._active_root, limit=limit)

    def build_ai_context(self, query: str, *, max_chars: int = 12000) -> ProjectContextPacket | None:
        if self._active_index is None or self._active_root is None:
            return None
        return self._context_builder.build_context(
            query, self._active_index, self._active_root, max_chars=max_chars
        )

    def close(self) -> None:
        """Release the index owned by this service; repeated calls are safe."""
        self._closed = True
        index = self._active_index
        self._active_index = None
        self._active_root = None
        if index is not None:
            with contextlib.suppress(sqlite3.Error, OSError):
                index.close()


