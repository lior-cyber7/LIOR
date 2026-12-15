"""External SQLite + FTS5 repository index stored under LIOR's AppData directory."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from pathlib import Path

from lior.contracts.project import (
    ConfidenceLevel,
    DependencyEdge,
    FileEntry,
    ImportRecord,
    ParseStatus,
    ProjectOverview,
    ReferenceRecord,
    SearchResult,
    SymbolKind,
    SymbolRecord,
)

logger = logging.getLogger("lior.project_engine.index")


def compute_project_id(root_path: Path) -> str:
    normalized = str(root_path.resolve()).lower().encode("utf-8")
    return hashlib.sha256(normalized).hexdigest()[:16]


def _is_fts5_unavailable_error(exc: BaseException) -> bool:
    """Return True only for SQLite errors indicating FTS5 module is unavailable."""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    msg = str(exc).lower()
    return "no such module: fts5" in msg or ("fts5" in msg and "no such module" in msg)


_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")


def _build_fts_match_query(query: str, *, max_terms: int = 8) -> str | None:
    """Build a safe FTS5 MATCH expression from untrusted user text.

    Only alphanumeric tokens are kept; each becomes a quoted prefix term, and
    terms are combined with AND. This means FTS operators and punctuation in
    user input can never be interpreted as syntax.
    """
    terms: list[str] = []
    seen: set[str] = set()
    for token in _FTS_TOKEN_RE.findall(query):
        lowered = token.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        terms.append(f'"{lowered}"*')
        if len(terms) >= max_terms:
            break
    if not terms:
        return None
    return " AND ".join(terms)


class ProjectIndex:
    """Manages incremental SQLite persistence and optional FTS5 search for one repository."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._fts_available = False
        try:
            self._init_schema()
        except BaseException:
            self._conn.close()
            raise

    @classmethod
    def open_existing(cls, db_path: Path) -> tuple[ProjectIndex, ProjectOverview]:
        """Validate an existing index read-only, then open it for normal reuse."""
        if not db_path.is_file():
            raise FileNotFoundError(f"Project index does not exist: {db_path}")

        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        try:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT overview_json FROM project_meta LIMIT 1").fetchone()
            if row is None:
                raise ValueError("Index has no saved project overview")
            overview = ProjectOverview.model_validate_json(row["overview_json"])
        finally:
            conn.close()

        index = cls(db_path)
        return index, overview

    @property
    def db_path(self) -> Path:
        return self._db_path

    @property
    def fts_available(self) -> bool:
        return self._fts_available

    def close(self) -> None:
        self._conn.close()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS project_meta (
                    id TEXT PRIMARY KEY,
                    root_path TEXT NOT NULL,
                    overview_json TEXT NOT NULL
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS files (
                    rel_path TEXT PRIMARY KEY,
                    language TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    mtime_ns INTEGER NOT NULL,
                    line_count INTEGER NOT NULL,
                    is_entry_point INTEGER NOT NULL,
                    is_config INTEGER NOT NULL,
                    is_test INTEGER NOT NULL,
                    parse_status TEXT NOT NULL,
                    parse_error TEXT
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS symbols (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_path TEXT NOT NULL,
                    name TEXT NOT NULL,
                    qualname TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    signature TEXT NOT NULL,
                    start_line INTEGER NOT NULL,
                    end_line INTEGER NOT NULL,
                    parent_name TEXT,
                    decorators_json TEXT NOT NULL,
                    bases_json TEXT NOT NULL,
                    docstring TEXT
                );
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_symbols_file ON symbols(file_path);"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_symbols_name ON symbols(name);"
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS imports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_file TEXT NOT NULL,
                    raw_module TEXT NOT NULL,
                    imported_names_json TEXT NOT NULL,
                    alias TEXT,
                    line_number INTEGER NOT NULL,
                    is_relative INTEGER NOT NULL,
                    relative_level INTEGER NOT NULL,
                    resolved_file TEXT,
                    confidence TEXT NOT NULL
                );
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_imports_src ON imports(source_file);"
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS code_references (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_file TEXT NOT NULL,
                    source_symbol TEXT NOT NULL,
                    target_name TEXT NOT NULL,
                    target_file TEXT,
                    line_number INTEGER NOT NULL,
                    ref_kind TEXT NOT NULL,
                    confidence TEXT NOT NULL
                );
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_refs_src ON code_references(source_file);"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_refs_target ON code_references(target_name);"
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS dependency_edges (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL,
                    target TEXT NOT NULL,
                    edge_kind TEXT NOT NULL,
                    confidence TEXT NOT NULL,
                    line_numbers_json TEXT NOT NULL,
                    evidence TEXT NOT NULL
                );
                """
            )

        self._init_fts_schema()

    def _init_fts_schema(self) -> None:
        """Create FTS5 virtual table when supported; degrade gracefully when unavailable."""
        # If an FTS table already exists, only enable when the runtime can actually use it.
        row = self._conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='fts_symbols'"
        ).fetchone()
        sql = row["sql"] if row is not None else None
        if sql:
            try:
                self._conn.execute("SELECT rowid FROM fts_symbols LIMIT 0")
            except sqlite3.OperationalError as exc:
                if _is_fts5_unavailable_error(exc):
                    self._fts_available = False
                    logger.warning(
                        "SQLite FTS5 unavailable for existing index; continuing without FTS5 features (%s)",
                        exc,
                    )
                    return
                raise
            self._fts_available = True
            return

        try:
            with self._conn:
                self._conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS fts_symbols USING fts5(
                        file_path,
                        name,
                        qualname,
                        signature,
                        docstring
                    );
                    """
                )
        except sqlite3.OperationalError as exc:
            if _is_fts5_unavailable_error(exc):
                self._fts_available = False
                logger.warning(
                    "SQLite FTS5 unavailable; ProjectIndex will continue without FTS5 index (%s)",
                    exc,
                )
                return
            raise
        self._fts_available = True

    def load_existing_file_hashes(self) -> dict[str, tuple[str, int, int]]:
        """Return rel_path -> (sha256, mtime_ns, size_bytes) for incremental rescanning."""
        rows = self._conn.execute(
            "SELECT rel_path, sha256, mtime_ns, size_bytes FROM files"
        ).fetchall()
        return {
            r["rel_path"]: (r["sha256"], int(r["mtime_ns"]), int(r["size_bytes"])) for r in rows
        }

    def save_incremental_parse(
        self,
        *,
        deleted_paths: list[str],
        updated_files: list[FileEntry],
        updated_symbols: list[SymbolRecord],
        updated_imports: list[ImportRecord],
        updated_references: list[ReferenceRecord],
    ) -> None:
        """Persist file/symbol updates for modified and deleted files in one transaction."""
        touched = [f.rel_path for f in updated_files] + deleted_paths
        with self._conn:
            for rel in touched:
                self._conn.execute("DELETE FROM files WHERE rel_path = ?", (rel,))
                self._conn.execute("DELETE FROM symbols WHERE file_path = ?", (rel,))
                self._conn.execute("DELETE FROM imports WHERE source_file = ?", (rel,))
                self._conn.execute("DELETE FROM code_references WHERE source_file = ?", (rel,))

            self._conn.executemany(
                """
                INSERT INTO files (
                    rel_path, language, size_bytes, sha256, mtime_ns, line_count,
                    is_entry_point, is_config, is_test, parse_status, parse_error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        f.rel_path,
                        f.language,
                        f.size_bytes,
                        f.sha256,
                        f.mtime_ns,
                        f.line_count,
                        int(f.is_entry_point),
                        int(f.is_config),
                        int(f.is_test),
                        f.parse_status.value,
                        f.parse_error,
                    )
                    for f in updated_files
                ],
            )
            self._conn.executemany(
                """
                INSERT INTO symbols (
                    file_path, name, qualname, kind, signature, start_line, end_line,
                    parent_name, decorators_json, bases_json, docstring
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        s.file_path,
                        s.name,
                        s.qualname,
                        s.kind.value,
                        s.signature,
                        s.start_line,
                        s.end_line,
                        s.parent_name,
                        json.dumps(s.decorators),
                        json.dumps(s.bases),
                        s.docstring,
                    )
                    for s in updated_symbols
                ],
            )
            self._conn.executemany(
                """
                INSERT INTO imports (
                    source_file, raw_module, imported_names_json, alias, line_number,
                    is_relative, relative_level, resolved_file, confidence
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        i.source_file,
                        i.raw_module,
                        json.dumps(i.imported_names),
                        i.alias,
                        i.line_number,
                        int(i.is_relative),
                        i.relative_level,
                        i.resolved_file,
                        i.confidence.value,
                    )
                    for i in updated_imports
                ],
            )
            self._conn.executemany(
                """
                INSERT INTO code_references (
                    source_file, source_symbol, target_name, target_file,
                    line_number, ref_kind, confidence
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r.source_file,
                        r.source_symbol,
                        r.target_name,
                        r.target_file,
                        r.line_number,
                        r.ref_kind,
                        r.confidence.value,
                    )
                    for r in updated_references
                ],
            )

    def save_resolved_graph_and_overview(
        self,
        *,
        resolved_imports: list[ImportRecord],
        resolved_references: list[ReferenceRecord],
        edges: list[DependencyEdge],
        overview: ProjectOverview,
    ) -> None:
        """Store resolved cross-file edges, refresh FTS5 index, and persist ProjectOverview."""
        with self._conn:
            self._conn.execute("DELETE FROM imports")
            self._conn.executemany(
                """
                INSERT INTO imports (
                    source_file, raw_module, imported_names_json, alias, line_number,
                    is_relative, relative_level, resolved_file, confidence
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        i.source_file,
                        i.raw_module,
                        json.dumps(i.imported_names),
                        i.alias,
                        i.line_number,
                        int(i.is_relative),
                        i.relative_level,
                        i.resolved_file,
                        i.confidence.value,
                    )
                    for i in resolved_imports
                ],
            )

            self._conn.execute("DELETE FROM code_references")
            self._conn.executemany(
                """
                INSERT INTO code_references (
                    source_file, source_symbol, target_name, target_file,
                    line_number, ref_kind, confidence
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r.source_file,
                        r.source_symbol,
                        r.target_name,
                        r.target_file,
                        r.line_number,
                        r.ref_kind,
                        r.confidence.value,
                    )
                    for r in resolved_references
                ],
            )

            self._conn.execute("DELETE FROM dependency_edges")
            self._conn.executemany(
                """
                INSERT INTO dependency_edges (
                    source, target, edge_kind, confidence, line_numbers_json, evidence
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        e.source,
                        e.target,
                        e.edge_kind,
                        e.confidence.value,
                        json.dumps(e.line_numbers),
                        e.evidence,
                    )
                    for e in edges
                ],
            )

            if self._fts_available:
                self._conn.execute("DELETE FROM fts_symbols")
                self._conn.execute(
                    """
                    INSERT INTO fts_symbols (file_path, name, qualname, signature, docstring)
                    SELECT file_path, name, qualname, signature, COALESCE(docstring, '') FROM symbols
                    """
                )

            self._conn.execute(
                """
                INSERT INTO project_meta (id, root_path, overview_json)
                VALUES (?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    root_path = excluded.root_path,
                    overview_json = excluded.overview_json
                """,
                (overview.project_id, overview.root_path, overview.model_dump_json()),
            )

    def get_overview(self) -> ProjectOverview | None:
        row = self._conn.execute("SELECT overview_json FROM project_meta LIMIT 1").fetchone()
        if row is None:
            return None
        return ProjectOverview.model_validate_json(row["overview_json"])

    def list_files(self) -> list[FileEntry]:
        rows = self._conn.execute("SELECT * FROM files ORDER BY rel_path").fetchall()
        return [
            FileEntry(
                rel_path=r["rel_path"],
                language=r["language"],
                size_bytes=r["size_bytes"],
                sha256=r["sha256"],
                mtime_ns=r["mtime_ns"],
                line_count=r["line_count"],
                is_entry_point=bool(r["is_entry_point"]),
                is_config=bool(r["is_config"]),
                is_test=bool(r["is_test"]),
                parse_status=ParseStatus(r["parse_status"]),
                parse_error=r["parse_error"],
            )
            for r in rows
        ]

    def list_all_symbols(self) -> list[SymbolRecord]:
        rows = self._conn.execute(
            "SELECT * FROM symbols ORDER BY file_path, start_line"
        ).fetchall()
        return [self._row_to_symbol(r) for r in rows]

    def get_file_symbols(self, rel_path: str) -> list[SymbolRecord]:
        rows = self._conn.execute(
            "SELECT * FROM symbols WHERE file_path = ? ORDER BY start_line",
            (rel_path,),
        ).fetchall()
        return [self._row_to_symbol(r) for r in rows]

    def list_all_imports(self) -> list[ImportRecord]:
        rows = self._conn.execute("SELECT * FROM imports ORDER BY source_file, line_number").fetchall()
        return [self._row_to_import(r) for r in rows]

    def get_file_imports(self, rel_path: str) -> list[ImportRecord]:
        rows = self._conn.execute(
            "SELECT * FROM imports WHERE source_file = ? ORDER BY line_number",
            (rel_path,),
        ).fetchall()
        return [self._row_to_import(r) for r in rows]

    def list_all_references(self) -> list[ReferenceRecord]:
        rows = self._conn.execute(
            "SELECT * FROM code_references ORDER BY source_file, line_number"
        ).fetchall()
        return [self._row_to_ref(r) for r in rows]

    def get_file_references(self, rel_path: str) -> list[ReferenceRecord]:
        rows = self._conn.execute(
            "SELECT * FROM code_references WHERE source_file = ? ORDER BY line_number",
            (rel_path,),
        ).fetchall()
        return [self._row_to_ref(r) for r in rows]

    def get_incoming_references(self, rel_path: str) -> list[ReferenceRecord]:
        rows = self._conn.execute(
            "SELECT * FROM code_references WHERE target_file = ? ORDER BY source_file, line_number",
            (rel_path,),
        ).fetchall()
        return [self._row_to_ref(r) for r in rows]

    def list_edges(self) -> list[DependencyEdge]:
        rows = self._conn.execute(
            "SELECT * FROM dependency_edges ORDER BY source, target, edge_kind"
        ).fetchall()
        return [
            DependencyEdge(
                source=r["source"],
                target=r["target"],
                edge_kind=r["edge_kind"],
                confidence=ConfidenceLevel(r["confidence"]),
                line_numbers=json.loads(r["line_numbers_json"]),
                evidence=r["evidence"],
            )
            for r in rows
        ]

    def search(
        self,
        query: str,
        *,
        mode: str = "all",
        root_path: Path | None = None,
        limit: int = 80,
    ) -> list[SearchResult]:
        q = query.strip()
        if not q:
            return []

        results: list[SearchResult] = []
        like_q = f"%{q}%"

        if mode in {"all", "file"}:
            rows = self._conn.execute(
                "SELECT rel_path, language, line_count FROM files WHERE rel_path LIKE ? ORDER BY rel_path LIMIT ?",
                (like_q, limit),
            ).fetchall()
            for r in rows:
                results.append(
                    SearchResult(
                        kind="file",
                        file_path=r["rel_path"],
                        line_number=1,
                        symbol_name=Path(r["rel_path"]).name,
                        snippet=f"{r['language']} — {r['line_count']} lines",
                    )
                )

        if mode in {"all", "symbol"}:
            results.extend(self._search_symbols(q, limit))

        if mode in {"all", "import"}:
            rows = self._conn.execute(
                """
                SELECT source_file, raw_module, imported_names_json, line_number, resolved_file, confidence
                FROM imports
                WHERE raw_module LIKE ? OR imported_names_json LIKE ?
                ORDER BY source_file, line_number
                LIMIT ?
                """,
                (like_q, like_q, limit),
            ).fetchall()
            for r in rows:
                names = ", ".join(json.loads(r["imported_names_json"]))
                target_note = f" -> {r['resolved_file']}" if r["resolved_file"] else ""
                results.append(
                    SearchResult(
                        kind="import",
                        file_path=r["source_file"],
                        line_number=r["line_number"],
                        symbol_name=r["raw_module"] or names,
                        snippet=f"import {r['raw_module']} ({names}){target_note}".strip(),
                        confidence=ConfidenceLevel(r["confidence"]),
                    )
                )

        if mode in {"all", "reference"}:
            rows = self._conn.execute(
                """
                SELECT source_file, source_symbol, target_name, target_file, line_number, ref_kind, confidence
                FROM code_references
                WHERE target_name LIKE ? OR source_symbol LIKE ?
                ORDER BY source_file, line_number
                LIMIT ?
                """,
                (like_q, like_q, limit),
            ).fetchall()
            for r in rows:
                results.append(
                    SearchResult(
                        kind="reference",
                        file_path=r["source_file"],
                        line_number=r["line_number"],
                        symbol_name=r["target_name"],
                        qualname=r["source_symbol"],
                        snippet=f"{r['ref_kind']} {r['target_name']} in {r['source_symbol']}",
                        confidence=ConfidenceLevel(r["confidence"]),
                    )
                )

        if mode in {"all", "text"} and root_path is not None:
            results.extend(self._search_text(root_path, q, limit=max(10, limit // 2)))

        return results[:limit]

    def _search_symbols(self, q: str, limit: int) -> list[SearchResult]:
        """Search symbols via FTS5 when available, falling back to SQL LIKE."""
        if limit <= 0:
            return []
        if self._fts_available:
            match = _build_fts_match_query(q)
            if match is not None:
                try:
                    fts_results = self._search_symbols_fts(match, q, limit)
                except sqlite3.Error as exc:
                    logger.warning(
                        "FTS5 symbol search failed; falling back to LIKE search (%s)",
                        exc,
                    )
                    fts_results = []
                if fts_results:
                    return fts_results
        return self._search_symbols_like(q, limit)

    def _search_symbols_fts(self, match: str, q: str, limit: int) -> list[SearchResult]:
        candidate_limit = min(max(limit * 4, 200), 1000)
        rows = self._conn.execute(
            """
            SELECT file_path, name, qualname, signature
            FROM fts_symbols
            WHERE fts_symbols MATCH ?
            ORDER BY rowid
            LIMIT ?
            """,
            (match, candidate_limit),
        ).fetchall()
        keys: list[tuple[str, str, str, str]] = []
        seen_keys: set[tuple[str, str, str, str]] = set()
        for r in rows:
            key = (r["file_path"], r["name"], r["qualname"], r["signature"])
            if key not in seen_keys:
                seen_keys.add(key)
                keys.append(key)
        if not keys:
            return []

        placeholders = ", ".join("(?, ?, ?, ?)" for _ in keys)
        params: list[object] = []
        for key in keys:
            params.extend(key)
        params.extend([q, limit])
        symbol_rows = self._conn.execute(
            f"""
            WITH matches(file_path, name, qualname, signature) AS (VALUES {placeholders})
            SELECT s.file_path, s.name, s.qualname, s.kind, s.signature, s.start_line
            FROM symbols s
            JOIN matches m
              ON s.file_path = m.file_path
             AND s.name = m.name
             AND s.qualname = m.qualname
             AND s.signature = m.signature
            ORDER BY CASE WHEN lower(s.name) = lower(?) THEN 0 ELSE 1 END,
                     s.file_path, s.start_line
            LIMIT ?
            """,
            params,
        ).fetchall()
        return [self._symbol_result_from_row(r) for r in symbol_rows]

    def _search_symbols_like(self, q: str, limit: int) -> list[SearchResult]:
        """Portable SQL LIKE symbol search used when FTS5 is unavailable or misses."""
        like_q = f"%{q}%"
        rows = self._conn.execute(
            """
            SELECT file_path, name, qualname, kind, signature, start_line
            FROM symbols
            WHERE name LIKE ? OR qualname LIKE ? OR signature LIKE ?
            ORDER BY CASE WHEN lower(name) = lower(?) THEN 0 ELSE 1 END, file_path, start_line
            LIMIT ?
            """,
            (like_q, like_q, like_q, q, limit),
        ).fetchall()
        return [self._symbol_result_from_row(r) for r in rows]

    @staticmethod
    def _symbol_result_from_row(r: sqlite3.Row) -> SearchResult:
        return SearchResult(
            kind="symbol",
            file_path=r["file_path"],
            line_number=r["start_line"],
            symbol_name=r["name"],
            qualname=r["qualname"],
            signature=r["signature"],
            snippet=f"[{r['kind']}] {r['signature'] or r['qualname']}",
        )

    def _search_text(self, root_path: Path, query: str, *, limit: int) -> list[SearchResult]:
        q_lower = query.lower()
        hits: list[SearchResult] = []
        for f in self.list_files():
            abs_p = (root_path / f.rel_path).resolve()
            if not abs_p.exists():
                continue
            try:
                lines = abs_p.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for idx, line in enumerate(lines, start=1):
                if q_lower in line.lower():
                    hits.append(
                        SearchResult(
                            kind="text",
                            file_path=f.rel_path,
                            line_number=idx,
                            snippet=line.strip()[:180],
                        )
                    )
                    if len(hits) >= limit:
                        return hits
        return hits

    def read_indexed_excerpt(
        self,
        root_path: Path,
        rel_path: str,
        start_line: int = 1,
        end_line: int = 120,
    ) -> str | None:
        """Read lines from an explicitly indexed file (refuses unindexed/secret paths)."""
        row = self._conn.execute(
            "SELECT rel_path FROM files WHERE rel_path = ?", (rel_path,)
        ).fetchone()
        if row is None:
            return None
        target = (root_path / rel_path).resolve()
        if not target.is_relative_to(root_path.resolve()) or not target.exists():
            return None
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        s = max(1, start_line)
        e = min(len(lines), end_line)
        return "\n".join(f"{i}: {lines[i - 1]}" for i in range(s, e + 1))

    @staticmethod
    def _row_to_symbol(r: sqlite3.Row) -> SymbolRecord:
        return SymbolRecord(
            file_path=r["file_path"],
            name=r["name"],
            qualname=r["qualname"],
            kind=SymbolKind(r["kind"]),
            signature=r["signature"],
            start_line=r["start_line"],
            end_line=r["end_line"],
            parent_name=r["parent_name"],
            decorators=json.loads(r["decorators_json"]),
            bases=json.loads(r["bases_json"]),
            docstring=r["docstring"],
        )

    @staticmethod
    def _row_to_import(r: sqlite3.Row) -> ImportRecord:
        return ImportRecord(
            source_file=r["source_file"],
            raw_module=r["raw_module"],
            imported_names=json.loads(r["imported_names_json"]),
            alias=r["alias"],
            line_number=r["line_number"],
            is_relative=bool(r["is_relative"]),
            relative_level=r["relative_level"],
            resolved_file=r["resolved_file"],
            confidence=ConfidenceLevel(r["confidence"]),
        )

    @staticmethod
    def _row_to_ref(r: sqlite3.Row) -> ReferenceRecord:
        return ReferenceRecord(
            source_file=r["source_file"],
            source_symbol=r["source_symbol"],
            target_name=r["target_name"],
            target_file=r["target_file"],
            line_number=r["line_number"],
            ref_kind=r["ref_kind"],
            confidence=ConfidenceLevel(r["confidence"]),
        )

