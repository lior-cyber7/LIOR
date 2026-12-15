"""Integration tests for ProjectIntelligenceService (real components, temp data only)."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from pathlib import Path

import pytest

import lior.project_engine.service as project_service_module
from lior.app.bootstrap import build_application_context
from lior.contracts.events import (
    ProjectIndexedEvent,
    ProjectScanFailedEvent,
    ProjectScanProgressEvent,
    ProjectScanStartedEvent,
    TaskCancelledEvent,
    TaskCompletedEvent,
    TaskFailedEvent,
)
from lior.contracts.project import ConfidenceLevel
from lior.project_engine.index import ProjectIndex, compute_project_id
from lior.project_engine.scanner import ProjectScanner, ScanResult


def _write_python_project(root: Path) -> None:
    (root / "src" / "mypkg").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "pyproject.toml").write_text(
        """
[project]
name = "demo"
dependencies = ["pydantic>=2"]

[project.scripts]
demo = "mypkg.main:main"
""".strip(),
        encoding="utf-8",
    )
    (root / "src" / "mypkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "src" / "mypkg" / "util.py").write_text(
        "def helper(name: str) -> str:\n    return f'hi {name}'\n",
        encoding="utf-8",
    )
    (root / "src" / "mypkg" / "main.py").write_text(
        """
from mypkg.util import helper

def main() -> str:
    return helper('world')

if __name__ == "__main__":
    main()
""".lstrip(),
        encoding="utf-8",
    )
    (root / "tests" / "test_main.py").write_text(
        "def test_dummy():\n    assert True\n",
        encoding="utf-8",
    )


async def _wait_for_task(ctx, task_id: str, timeout_s: float = 5.0):
    deadline = asyncio.get_running_loop().time() + timeout_s
    while asyncio.get_running_loop().time() < deadline:
        rec = next((r for r in ctx.task_manager.list_tasks() if r.task_id == task_id), None)
        if rec and rec.status in {"completed", "failed", "cancelled"}:
            return rec
        await asyncio.sleep(0.01)
    raise AssertionError(f"task {task_id} did not finish in time")


def test_service_scan_sync_end_to_end_persists_index_and_context(tmp_path: Path) -> None:
    root = tmp_path / "demo_proj"
    root.mkdir()
    _write_python_project(root)

    ctx = build_application_context(data_dir=tmp_path / "lior_data")
    try:
        overview = ctx.project_service.scan_project_sync(root)

        # Service state/result
        assert ctx.project_service.active_root == root.resolve()
        assert ctx.project_service.active_index is not None
        assert ctx.project_service.get_overview() is not None
        assert overview.project_id == compute_project_id(root.resolve())
        assert overview.root_path == str(root.resolve())
        assert overview.name == "demo_proj"
        assert overview.indexed_files >= 4
        assert "Python" in overview.languages
        assert "pyproject.toml" in overview.dependency_manifests
        assert "tests/test_main.py" in overview.test_files
        assert "src/mypkg/main.py" in overview.entry_points
        assert overview.symbol_counts.get("function", 0) >= 2
        assert overview.edge_count >= 1

        # Index DB created under temp app data (not real AppData)
        db_path = tmp_path / "lior_data" / "indexes" / f"{overview.project_id}.sqlite"
        assert db_path.exists()

        index = ctx.project_service.active_index
        assert index is not None
        files = {f.rel_path for f in index.list_files()}
        assert "src/mypkg/main.py" in files
        assert "src/mypkg/util.py" in files
        assert "pyproject.toml" in files
        assert "tests/test_main.py" in files

        symbols = index.list_all_symbols()
        qualnames = {s.qualname for s in symbols}
        assert "main" in qualnames
        assert "helper" in qualnames

        imports = index.list_all_imports()
        main_imports = [i for i in imports if i.source_file == "src/mypkg/main.py"]
        assert any(i.raw_module == "mypkg.util" for i in main_imports)
        assert any(i.resolved_file == "src/mypkg/util.py" for i in main_imports)

        edges = index.list_edges()
        assert any(
            e.source == "src/mypkg/main.py" and e.target == "src/mypkg/util.py" and e.edge_kind == "imports"
            for e in edges
        )
        resolved_import = next(i for i in main_imports if i.raw_module == "mypkg.util")
        assert resolved_import.confidence == ConfidenceLevel.CONFIRMED_STATIC

        # Service-integrated context building (not direct builder only)
        packet = ctx.project_service.build_ai_context("how does main use helper")
        assert packet is not None
        assert packet.project_name == "demo_proj"
        assert packet.char_count == len(packet.context_text)
        assert "=== [VERIFIED STATIC OVERVIEW] ===" in packet.context_text
        assert "src/mypkg/main.py" in packet.context_text
        assert "helper" in packet.context_text
        assert packet.cited_files

        # Config updated to last project path
        saved_cfg = json.loads((tmp_path / "lior_data" / "config.json").read_text(encoding="utf-8"))
        assert saved_cfg["projects"]["last_project_path"] == str(root.resolve())
    finally:
        asyncio.run(ctx.shutdown())


def test_service_search_build_context_before_scan_and_invalid_root(tmp_path: Path) -> None:
    ctx = build_application_context(data_dir=tmp_path / "lior_data")
    try:
        assert ctx.project_service.search("anything") == []
        assert ctx.project_service.build_ai_context("anything") is None

        missing = tmp_path / "missing_proj"
        with pytest.raises(FileNotFoundError):
            ctx.project_service.scan_project_sync(missing)
    finally:
        asyncio.run(ctx.shutdown())


def test_service_incremental_rescan_updates_new_modified_deleted_files(tmp_path: Path) -> None:
    root = tmp_path / "inc_proj"
    root.mkdir()
    (root / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    (root / "b.py").write_text("def b():\n    return 2\n", encoding="utf-8")

    ctx = build_application_context(data_dir=tmp_path / "lior_data")
    try:
        ov1 = ctx.project_service.scan_project_sync(root)
        index = ctx.project_service.active_index
        assert index is not None
        files1 = {f.rel_path: f for f in index.list_files()}
        assert set(files1) == {"a.py", "b.py"}
        assert {s.qualname for s in index.get_file_symbols("a.py")} == {"a"}
        hash_a_1 = files1["a.py"].sha256

        # modify a.py, add c.py, delete b.py
        (root / "a.py").write_text("def a():\n    return 999\n", encoding="utf-8")
        (root / "c.py").write_text("def c():\n    return 3\n", encoding="utf-8")
        (root / "b.py").unlink()

        ov2 = ctx.project_service.scan_project_sync(root)
        files2 = {f.rel_path: f for f in index.list_files()}
        assert set(files2) == {"a.py", "c.py"}
        assert {s.qualname for s in index.get_file_symbols("a.py")} == {"a"}
        assert {s.qualname for s in index.get_file_symbols("c.py")} == {"c"}
        assert index.get_file_symbols("b.py") == []
        assert files2["a.py"].sha256 != hash_a_1
        assert ov2.indexed_files == 2
        assert ov1.project_id == ov2.project_id

        # repeated scan should not duplicate records
        ov3 = ctx.project_service.scan_project_sync(root)
        files3 = index.list_files()
        syms3 = index.list_all_symbols()
        assert len(files3) == 2
        assert sorted(f.rel_path for f in files3) == ["a.py", "c.py"]
        assert len([s for s in syms3 if s.file_path == "c.py" and s.qualname == "c"]) == 1
        assert ov3.indexed_files == 2
    finally:
        asyncio.run(ctx.shutdown())


def test_service_reopen_persists_data_in_temp_appdata(tmp_path: Path) -> None:
    root = tmp_path / "reopen_proj"
    root.mkdir()
    (root / "main.py").write_text("def main():\n    return 1\n", encoding="utf-8")

    data_dir = tmp_path / "lior_data"
    ctx1 = build_application_context(data_dir=data_dir, use_keyring=False)
    try:
        ov = ctx1.project_service.scan_project_sync(root)
        project_id = ov.project_id
    finally:
        asyncio.run(ctx1.shutdown())

    # Reopen service/index against same temp data dir (no real AppData)
    ctx2 = build_application_context(data_dir=data_dir, use_keyring=False)
    try:
        db_path = data_dir / "indexes" / f"{project_id}.sqlite"
        assert db_path.exists()
        # Startup auto-attaches the saved index; direct reopen must also remain compatible.
        assert ctx2.project_service.get_overview() is not None
        assert ctx2.project_service.active_index is not None
        assert ctx2.project_service.active_index.db_path == db_path
        reopened = ProjectIndex(db_path)
        try:
            files = reopened.list_files()
            assert [f.rel_path for f in files] == ["main.py"]
            overview = reopened.get_overview()
            assert overview is not None
            assert overview.root_path == str(root.resolve())
        finally:
            reopened.close()

        # After a new scan, service should work normally with persisted DB path.
        ov2 = ctx2.project_service.scan_project_sync(root)
        assert ov2.project_id == project_id
        assert ctx2.project_service.get_overview() is not None
    finally:
        asyncio.run(ctx2.shutdown())


def test_service_async_scan_completes_and_publishes_events(tmp_path: Path) -> None:
    async def scenario() -> None:
        root = tmp_path / "async_proj"
        root.mkdir()
        _write_python_project(root)

        ctx = build_application_context(data_dir=tmp_path / "lior_data")
        events: list[object] = []
        ctx.event_bus.subscribe(ProjectScanStartedEvent, lambda e: events.append(e))
        ctx.event_bus.subscribe(ProjectScanProgressEvent, lambda e: events.append(e))
        ctx.event_bus.subscribe(ProjectIndexedEvent, lambda e: events.append(e))
        ctx.event_bus.subscribe(ProjectScanFailedEvent, lambda e: events.append(e))
        try:
            task_id = ctx.project_service.scan_project_async(root)
            rec = await _wait_for_task(ctx, task_id)
            assert rec.status == "completed"
            assert rec.error is None

            overview = ctx.project_service.get_overview()
            assert overview is not None
            assert overview.name == "async_proj"
            assert overview.indexed_files >= 1
            assert ctx.project_service.is_scanning is False

            assert any(isinstance(e, ProjectScanStartedEvent) and e.task_id == task_id for e in events)
            indexed_events = [e for e in events if isinstance(e, ProjectIndexedEvent)]
            assert indexed_events
            assert indexed_events[-1].overview.indexed_files >= 1
            assert not any(isinstance(e, ProjectScanFailedEvent) for e in events)

            # Progress is throttled by the service; traversal and completion are also reported.
            for pe in [e for e in events if isinstance(e, ProjectScanProgressEvent)]:
                assert pe.total >= pe.scanned >= 0
                assert pe.root_path == str(root.resolve())
        finally:
            await ctx.shutdown()

    asyncio.run(scenario())


def test_service_sync_cancellation_raises_and_does_not_mark_success(tmp_path: Path) -> None:
    root = tmp_path / "cancel_proj"
    root.mkdir()
    for i in range(5):
        (root / f"mod_{i}.py").write_text(f"def f_{i}():\n    return {i}\n", encoding="utf-8")

    ctx = build_application_context(data_dir=tmp_path / "lior_data")
    try:
        calls = {"n": 0}

        def cancel_after_first() -> bool:
            calls["n"] += 1
            return calls["n"] > 1

        with pytest.raises(InterruptedError):
            ctx.project_service.scan_project_sync(root, is_cancelled=cancel_after_first)

        # Cancellation should not report a successful active overview/indexed result.
        assert ctx.project_service.get_overview() is None
        assert ctx.project_service.active_root is None
    finally:
        asyncio.run(ctx.shutdown())


def test_service_cancel_scan_without_active_task_returns_false(tmp_path: Path) -> None:
    ctx = build_application_context(data_dir=tmp_path / "lior_data")
    try:
        assert ctx.project_service.cancel_scan() is False
        assert ctx.project_service.is_scanning is False
    finally:
        asyncio.run(ctx.shutdown())


def test_service_cleanup_close_and_repeated_usage(tmp_path: Path) -> None:
    root1 = tmp_path / "proj1"
    root2 = tmp_path / "proj2"
    root1.mkdir()
    root2.mkdir()
    (root1 / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    (root2 / "b.py").write_text("def b():\n    return 2\n", encoding="utf-8")

    ctx = build_application_context(data_dir=tmp_path / "lior_data")
    try:
        ov1 = ctx.project_service.scan_project_sync(root1)
        assert ov1.name == "proj1"
        ctx.project_service.close()
        assert ctx.project_service.active_index is None

        # repeated usage after close should work (new index opened)
        ov2 = ctx.project_service.scan_project_sync(root2)
        assert ov2.name == "proj2"
        assert ctx.project_service.active_root == root2.resolve()
        assert ctx.project_service.get_overview() is not None
        assert ctx.project_service.search("b")

        # build_ai_context works for active project
        pkt = ctx.project_service.build_ai_context("b")
        assert pkt is not None
        assert pkt.project_name == "proj2"
    finally:
        asyncio.run(ctx.shutdown())


def _setup_indexed_context(data_dir: Path, root: Path):
    root.mkdir(parents=True, exist_ok=True)
    (root / "main.py").write_text("def main():\n    return 1\n", encoding="utf-8")
    ctx = build_application_context(data_dir=data_dir, use_keyring=False)
    overview = ctx.project_service.scan_project_sync(root)
    asyncio.run(ctx.shutdown())
    return overview


def test_service_restores_last_project_without_scanning_and_enables_features(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "restore_proj"
    root.mkdir()
    _write_python_project(root)
    data_dir = tmp_path / "lior_data"

    setup_ctx = build_application_context(data_dir=data_dir, use_keyring=False)
    try:
        scanned = setup_ctx.project_service.scan_project_sync(root)
    finally:
        asyncio.run(setup_ctx.shutdown())

    def no_scan(*_args, **_kwargs):
        raise AssertionError("restoration must not trigger a full project scan")

    monkeypatch.setattr(ProjectScanner, "scan", no_scan)

    ctx = build_application_context(data_dir=data_dir, use_keyring=False)
    try:
        result = ctx.project_service.last_restore_result
        assert result.status == "restored"
        assert result.root_path == str(root.resolve())

        assert ctx.project_service.active_root == root.resolve()
        index = ctx.project_service.active_index
        assert index is not None
        assert index.db_path == data_dir / "indexes" / f"{scanned.project_id}.sqlite"

        overview = ctx.project_service.get_overview()
        assert overview is not None
        assert overview.root_path == str(root.resolve())
        assert overview.name == "restore_proj"

        assert any(h.file_path == "src/mypkg/main.py" for h in ctx.project_service.search("helper"))
        packet = ctx.project_service.build_ai_context("how does main use helper")
        assert packet is not None
        assert packet.project_name == "restore_proj"
        assert "helper" in packet.context_text
    finally:
        asyncio.run(ctx.shutdown())


def test_service_no_previous_project_does_not_initialize_index(tmp_path: Path) -> None:
    data_dir = tmp_path / "lior_data"
    ctx = build_application_context(data_dir=data_dir, use_keyring=False)
    try:
        result = ctx.project_service.restore_last_project()
        assert result.status == "none"
        assert ctx.project_service.active_root is None
        assert ctx.project_service.active_index is None
        assert not (data_dir / "indexes").exists()
    finally:
        asyncio.run(ctx.shutdown())


def test_service_missing_project_directory_keeps_saved_path(tmp_path: Path) -> None:
    data_dir = tmp_path / "lior_data"
    missing = tmp_path / "deleted_project"

    setup_ctx = build_application_context(data_dir=data_dir, use_keyring=False)
    try:
        setup_ctx.config_manager.config.projects.last_project_path = str(missing)
        setup_ctx.config_manager.save()
    finally:
        asyncio.run(setup_ctx.shutdown())

    ctx = build_application_context(data_dir=data_dir, use_keyring=False)
    try:
        result = ctx.project_service.last_restore_result
        assert result.status == "missing_directory"
        assert ctx.project_service.active_root is None
        assert ctx.project_service.active_index is None
        assert ctx.project_service.search("anything") == []
        assert ctx.project_service.build_ai_context("anything") is None
        assert ctx.config_manager.config.projects.last_project_path == str(missing)
        assert not (data_dir / "indexes").exists()
    finally:
        asyncio.run(ctx.shutdown())


def test_service_missing_index_reports_scan_required(tmp_path: Path) -> None:
    data_dir = tmp_path / "lior_data"
    root = tmp_path / "project_without_index"
    root.mkdir()

    setup_ctx = build_application_context(data_dir=data_dir, use_keyring=False)
    try:
        setup_ctx.config_manager.config.projects.last_project_path = str(root.resolve())
        setup_ctx.config_manager.save()
    finally:
        asyncio.run(setup_ctx.shutdown())

    ctx = build_application_context(data_dir=data_dir, use_keyring=False)
    try:
        result = ctx.project_service.last_restore_result
        assert result.status == "missing_index"
        assert ctx.project_service.active_root is None
        assert ctx.project_service.active_index is None
        assert not (data_dir / "indexes" / f"{compute_project_id(root.resolve())}.sqlite").exists()
    finally:
        asyncio.run(ctx.shutdown())


def test_service_corrupted_index_is_reported_without_replacement(tmp_path: Path) -> None:
    data_dir = tmp_path / "lior_data"
    root = tmp_path / "corrupt_proj"
    root.mkdir()
    _write_python_project(root)

    overview = _setup_indexed_context(data_dir, root)
    db_path = data_dir / "indexes" / f"{overview.project_id}.sqlite"
    corrupted = b"this is not a sqlite database\n"
    db_path.write_bytes(corrupted)

    ctx = build_application_context(data_dir=data_dir, use_keyring=False)
    try:
        result = ctx.project_service.last_restore_result
        assert result.status in {"invalid_index", "error"}
        assert result.root_path == str(root.resolve())
        assert ctx.project_service.active_root is None
        assert ctx.project_service.active_index is None
        assert ctx.project_service.search("main") == []
        assert db_path.read_bytes() == corrupted
    finally:
        asyncio.run(ctx.shutdown())


def test_service_rejects_invalid_index_metadata_without_changing_database(tmp_path: Path) -> None:
    data_dir = tmp_path / "lior_data"
    root = tmp_path / "metadata_proj"
    overview = _setup_indexed_context(data_dir, root)
    db_path = data_dir / "indexes" / f"{overview.project_id}.sqlite"

    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute("SELECT overview_json FROM project_meta LIMIT 1").fetchone()
        assert row is not None
        meta = json.loads(row[0])
        meta["root_path"] = str(tmp_path / "moved_elsewhere")
        conn.execute("UPDATE project_meta SET overview_json = ?", (json.dumps(meta),))
        conn.commit()
    finally:
        conn.close()
    altered_bytes = db_path.read_bytes()

    ctx = build_application_context(data_dir=data_dir, use_keyring=False)
    try:
        result = ctx.project_service.last_restore_result
        assert result.status == "invalid_index"
        assert ctx.project_service.active_root is None
        assert ctx.project_service.active_index is None
        assert db_path.read_bytes() == altered_bytes
    finally:
        asyncio.run(ctx.shutdown())


def test_service_repeated_restore_reuses_connection_and_switch_project_closes_it(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "lior_data"
    root1 = tmp_path / "first_proj"
    _setup_indexed_context(data_dir, root1)

    ctx = build_application_context(data_dir=data_dir, use_keyring=False)
    try:
        assert ctx.project_service.last_restore_result.status == "restored"
        first_index = ctx.project_service.active_index
        assert first_index is not None

        repeated = ctx.project_service.restore_last_project()
        assert repeated.status == "restored"
        assert ctx.project_service.active_index is first_index

        root2 = tmp_path / "second_proj"
        root2.mkdir()
        (root2 / "b.py").write_text("def b():\n    return 2\n", encoding="utf-8")
        ctx.project_service.scan_project_sync(root2)
        new_index = ctx.project_service.active_index
        assert new_index is not None and new_index is not first_index
        with pytest.raises(sqlite3.ProgrammingError):
            first_index._conn.execute("SELECT 1")

        ctx.project_service.close()
        assert ctx.project_service.active_index is None
        with pytest.raises(sqlite3.ProgrammingError):
            new_index._conn.execute("SELECT 1")
    finally:
        asyncio.run(ctx.shutdown())


def test_service_restore_initialization_failure_leaves_service_operational(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "lior_data"
    root = tmp_path / "init_fail_proj"
    overview = _setup_indexed_context(data_dir, root)

    def fail_open(cls, db_path):
        raise RuntimeError("simulated index initialization failure")

    monkeypatch.setattr(
        project_service_module.ProjectIndex,
        "open_existing",
        classmethod(fail_open),
    )

    ctx = build_application_context(data_dir=data_dir, use_keyring=False)
    try:
        result = ctx.project_service.last_restore_result
        assert result.status in {"error", "invalid_index"}
        assert result.root_path == str(root.resolve())
        assert ctx.project_service.active_root is None
        assert ctx.project_service.active_index is None
        assert ctx.project_service.search("anything") == []
        assert ctx.project_service.build_ai_context("anything") is None
        assert (data_dir / "indexes" / f"{overview.project_id}.sqlite").is_file()
    finally:
        asyncio.run(ctx.shutdown())


def test_service_close_clears_active_root_and_index_and_is_idempotent(tmp_path: Path) -> None:
    root = tmp_path / "close_root_proj"
    root.mkdir()
    (root / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    ctx = build_application_context(data_dir=tmp_path / "lior_data", use_keyring=False)
    try:
        ctx.project_service.scan_project_sync(root)
        index = ctx.project_service.active_index
        assert index is not None
        assert ctx.project_service.active_root == root.resolve()

        ctx.project_service.close()
        assert ctx.project_service.active_root is None
        assert ctx.project_service.active_index is None
        with pytest.raises(sqlite3.ProgrammingError):
            index._conn.execute("SELECT 1")

        ctx.project_service.close()
        assert ctx.project_service.active_root is None
        assert ctx.project_service.active_index is None
    finally:
        asyncio.run(ctx.shutdown())


def test_service_failed_project_switch_keeps_previous_active_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root1 = tmp_path / "keep_active"
    _setup_indexed_context(tmp_path / "lior_data", root1)

    ctx = build_application_context(data_dir=tmp_path / "lior_data", use_keyring=False)
    try:
        assert ctx.project_service.last_restore_result.status == "restored"
        previous_root = ctx.project_service.active_root
        previous_index = ctx.project_service.active_index
        assert previous_root == root1.resolve() and previous_index is not None

        def fail_save(*_args, **_kwargs):
            raise RuntimeError("simulated persistence failure")

        monkeypatch.setattr(project_service_module.ProjectIndex, "save_incremental_parse", fail_save)

        root2 = tmp_path / "failed_switch"
        root2.mkdir()
        (root2 / "b.py").write_text("def b():\n    return 2\n", encoding="utf-8")
        with pytest.raises(RuntimeError, match="simulated persistence failure"):
            ctx.project_service.scan_project_sync(root2)

        assert ctx.project_service.active_root == previous_root
        assert ctx.project_service.active_index is previous_index
        assert tuple(previous_index._conn.execute("SELECT 1").fetchone()) == (1,)
        assert ctx.project_service.get_overview() is not None
    finally:
        asyncio.run(ctx.shutdown())


def test_service_cancelled_prescan_keeps_previous_active_state(tmp_path: Path) -> None:
    root1 = tmp_path / "active_before_cancel"
    _setup_indexed_context(tmp_path / "lior_data", root1)

    ctx = build_application_context(data_dir=tmp_path / "lior_data", use_keyring=False)
    try:
        previous_root = ctx.project_service.active_root
        previous_index = ctx.project_service.active_index
        assert previous_root == root1.resolve() and previous_index is not None

        root2 = tmp_path / "cancelled_target"
        root2.mkdir()
        (root2 / "c.py").write_text("def c():\n    return 3\n", encoding="utf-8")
        with pytest.raises(InterruptedError):
            ctx.project_service.scan_project_sync(root2, is_cancelled=lambda: True)

        assert ctx.project_service.active_root == previous_root
        assert ctx.project_service.active_index is previous_index
        assert ctx.project_service.get_overview() is not None
    finally:
        asyncio.run(ctx.shutdown())


def test_service_progress_events_are_meaningful_for_small_project(tmp_path: Path) -> None:
    root = tmp_path / "small_progress"
    root.mkdir()
    for i in range(3):
        (root / f"m{i}.py").write_text(f"def f{i}():\n    return {i}\n", encoding="utf-8")

    async def scenario() -> None:
        ctx = build_application_context(data_dir=tmp_path / "lior_data", use_keyring=False)
        progress: list[ProjectScanProgressEvent] = []
        indexed: list[ProjectIndexedEvent] = []
        ctx.event_bus.subscribe(ProjectScanProgressEvent, progress.append)
        ctx.event_bus.subscribe(ProjectIndexedEvent, indexed.append)
        try:
            task_id = ctx.project_service.scan_project_async(root)
            rec = await _wait_for_task(ctx, task_id)
            assert rec.status == "completed"
            assert len(indexed) == 1

            processing = [e for e in progress if e.total == 3]
            assert [e.scanned for e in processing] == [0, 1, 2, 3]
            assert all(e.total >= e.scanned >= 0 for e in progress)
            assert processing[-1].scanned == 3  # final 100% only after persistence
            assert any(e.current_file.endswith(".py") for e in processing)
            assert any(e.total == 0 for e in progress)  # traversal phase has unknown total
        finally:
            await ctx.shutdown()

    asyncio.run(scenario())


def test_service_progress_events_for_empty_project_use_zero_counts(tmp_path: Path) -> None:
    root = tmp_path / "empty_progress"
    root.mkdir()

    async def scenario() -> None:
        ctx = build_application_context(data_dir=tmp_path / "lior_data", use_keyring=False)
        progress: list[ProjectScanProgressEvent] = []
        ctx.event_bus.subscribe(ProjectScanProgressEvent, progress.append)
        try:
            task_id = ctx.project_service.scan_project_async(root)
            rec = await _wait_for_task(ctx, task_id)
            assert rec.status == "completed"
            assert progress
            assert all(e.scanned == 0 and e.total == 0 for e in progress)
        finally:
            await ctx.shutdown()

    asyncio.run(scenario())


def test_service_progress_is_throttled_for_large_project(tmp_path: Path) -> None:
    root = tmp_path / "large_progress"
    root.mkdir()
    for i in range(120):
        (root / f"m{i:03d}.py").write_text(f"def f{i}():\n    return {i}\n", encoding="utf-8")

    async def scenario() -> None:
        ctx = build_application_context(data_dir=tmp_path / "lior_data", use_keyring=False)
        progress: list[ProjectScanProgressEvent] = []
        ctx.event_bus.subscribe(ProjectScanProgressEvent, progress.append)
        try:
            task_id = ctx.project_service.scan_project_async(root)
            rec = await _wait_for_task(ctx, task_id)
            assert rec.status == "completed"
            known = [e for e in progress if e.total == 120]
            assert known
            assert len(known) <= 25
            assert known[-1].scanned == 120  # final progress only after indexing completed
            assert all(e.scanned <= e.total for e in known)
        finally:
            await ctx.shutdown()

    asyncio.run(scenario())


def test_service_async_in_flight_cancellation_is_deterministic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = threading.Event()
    release = threading.Event()

    def gated_scan(self, root, *, is_cancelled=None, on_progress=None):
        started.set()
        assert release.wait(timeout=10), "scan worker was not released"
        if is_cancelled and is_cancelled():
            raise InterruptedError("Project scan cancelled.")
        return ScanResult(root_path=root.resolve())

    monkeypatch.setattr(ProjectScanner, "scan", gated_scan)

    async def scenario() -> None:
        ctx = build_application_context(data_dir=tmp_path / "lior_data", use_keyring=False)
        root = tmp_path / "gated_cancel"
        root.mkdir()
        events: list[object] = []
        for event_type in (
            ProjectIndexedEvent,
            ProjectScanFailedEvent,
            TaskCancelledEvent,
            TaskCompletedEvent,
            TaskFailedEvent,
        ):
            ctx.event_bus.subscribe(event_type, events.append)
        try:
            task_id = ctx.project_service.scan_project_async(root)
            await asyncio.to_thread(started.wait, 10)
            first = ctx.project_service.cancel_scan()
            second = ctx.project_service.cancel_scan()
            release.set()
            rec = await _wait_for_task(ctx, task_id)

            assert first is True
            assert second is True or second is False
            assert rec.status == "cancelled"
            assert ctx.project_service.is_scanning is False
            assert ctx.project_service.active_root is None
            assert ctx.project_service.active_index is None
            assert not any(isinstance(e, ProjectIndexedEvent) for e in events)
            assert not any(isinstance(e, TaskCompletedEvent) for e in events)
            assert any(isinstance(e, TaskCancelledEvent) for e in events)
            assert not (tmp_path / "lior_data" / "indexes").exists()
        finally:
            await ctx.shutdown()

    asyncio.run(scenario())


def test_service_cancellation_during_processing_does_not_write_partial_index(
    tmp_path: Path,
) -> None:
    root1 = tmp_path / "stable_project"
    root1.mkdir()
    (root1 / "stable.py").write_text("def stable():\n    return 1\n", encoding="utf-8")
    ctx = build_application_context(data_dir=tmp_path / "lior_data", use_keyring=False)
    try:
        ctx.project_service.scan_project_sync(root1)
        stable_index = ctx.project_service.active_index
        assert stable_index is not None
        stable_hashes = stable_index.load_existing_file_hashes()

        root2 = tmp_path / "cancel_during_processing"
        root2.mkdir()
        for i in range(5):
            (root2 / f"p{i}.py").write_text(f"def p{i}():\n    return {i}\n", encoding="utf-8")

        calls = {"n": 0}

        def cancel_after_two_checks() -> bool:
            calls["n"] += 1
            return calls["n"] > 2

        with pytest.raises(InterruptedError):
            ctx.project_service.scan_project_sync(root2, is_cancelled=cancel_after_two_checks)

        assert ctx.project_service.active_root == root1.resolve()
        assert ctx.project_service.active_index is stable_index
        assert stable_index.load_existing_file_hashes() == stable_hashes
        assert not (tmp_path / "lior_data" / "indexes" / f"{compute_project_id(root2)}.sqlite").exists()
    finally:
        asyncio.run(ctx.shutdown())
