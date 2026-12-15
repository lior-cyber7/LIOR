"""Focused automated tests for ProjectIndex (SQLite + FTS5) using temp dirs only."""

from __future__ import annotations

import contextlib
import sqlite3
import time
from pathlib import Path

import pytest

from lior.contracts.project import (
    ConfidenceLevel,
    FileEntry,
    ImportRecord,
    ParseStatus,
    ProjectOverview,
    ReferenceRecord,
    SymbolKind,
    SymbolRecord,
)
from lior.project_engine.index import ProjectIndex, compute_project_id


def _file_entry(
    rel_path: str,
    *,
    language: str = "Python",
    size_bytes: int = 10,
    sha256: str = "a" * 64,
    mtime_ns: int = 1,
    line_count: int = 1,
    is_entry_point: bool = False,
    is_config: bool = False,
    is_test: bool = False,
    parse_status: ParseStatus = ParseStatus.OK,
    parse_error: str | None = None,
) -> FileEntry:
    return FileEntry(
        rel_path=rel_path,
        language=language,
        size_bytes=size_bytes,
        sha256=sha256,
        mtime_ns=mtime_ns,
        line_count=line_count,
        is_entry_point=is_entry_point,
        is_config=is_config,
        is_test=is_test,
        parse_status=parse_status,
        parse_error=parse_error,
    )


def _overview(project_id: str, root: Path, **kwargs) -> ProjectOverview:
    base = dict(
        project_id=project_id,
        root_path=str(root),
        name=root.name,
        total_files=0,
        indexed_files=0,
        skipped_files=0,
        excluded_secret_files=0,
    )
    base.update(kwargs)
    return ProjectOverview(**base)


def _make_index(tmp_path: Path, name: str = "idx.sqlite") -> ProjectIndex:
    return ProjectIndex(tmp_path / name)


def _seed_basic_project(tmp_path: Path, idx: ProjectIndex) -> Path:
    root = tmp_path / "proj"
    root.mkdir(exist_ok=True)
    (root / "alpha.py").write_text(
        "def alpha_feature():\n    return 'needle value'\n",
        encoding="utf-8",
    )
    (root / "beta.py").write_text("def beta_feature():\n    return 'other'\n", encoding="utf-8")
    idx.save_incremental_parse(
        deleted_paths=[],
        updated_files=[
            _file_entry("alpha.py", sha256="ha", mtime_ns=1, line_count=2),
            _file_entry("beta.py", sha256="hb", mtime_ns=2, line_count=2),
        ],
        updated_symbols=[
            SymbolRecord(
                file_path="alpha.py",
                name="alpha_feature",
                qualname="alpha_feature",
                kind=SymbolKind.FUNCTION,
                signature="def alpha_feature()",
                start_line=1,
                end_line=2,
            ),
            SymbolRecord(
                file_path="beta.py",
                name="beta_feature",
                qualname="beta_feature",
                kind=SymbolKind.FUNCTION,
                signature="def beta_feature()",
                start_line=1,
                end_line=2,
            ),
        ],
        updated_imports=[
            ImportRecord(
                source_file="alpha.py",
                raw_module="beta",
                imported_names=["beta_feature"],
                line_number=1,
                resolved_file="beta.py",
                confidence=ConfidenceLevel.CONFIRMED_STATIC,
            ),
        ],
        updated_references=[
            ReferenceRecord(
                source_file="alpha.py",
                source_symbol="alpha_feature",
                target_name="beta_feature",
                target_file="beta.py",
                line_number=2,
                ref_kind="call",
                confidence=ConfidenceLevel.INFERRED,
            ),
        ],
    )
    idx.save_resolved_graph_and_overview(
        resolved_imports=[
            ImportRecord(
                source_file="alpha.py",
                raw_module="beta",
                imported_names=["beta_feature"],
                line_number=1,
                resolved_file="beta.py",
                confidence=ConfidenceLevel.CONFIRMED_STATIC,
            ),
        ],
        resolved_references=[
            ReferenceRecord(
                source_file="alpha.py",
                source_symbol="alpha_feature",
                target_name="beta_feature",
                target_file="beta.py",
                line_number=2,
                ref_kind="call",
                confidence=ConfidenceLevel.INFERRED,
            ),
        ],
        edges=[],
        overview=_overview("id", root),
    )
    return root


def _make_no_fts_connect(original_connect):
    def fake_connect(*args, **kwargs):
        conn = original_connect(*args, **kwargs)

        class _NoFtsConn:
            def __init__(self, inner):
                self._inner = inner

            def execute(self, sql, *a, **k):
                lowered = str(sql).lower()
                if "using fts5" in lowered or "from fts_symbols" in lowered:
                    raise sqlite3.OperationalError("no such module: fts5")
                return self._inner.execute(sql, *a, **k)

            def executemany(self, sql, seq_of_params):
                return self._inner.executemany(sql, seq_of_params)

            def __enter__(self):
                self._inner.__enter__()
                return self

            def __exit__(self, exc_type, exc, tb):
                return self._inner.__exit__(exc_type, exc, tb)

            def __getattr__(self, name):
                return getattr(self._inner, name)

            def __setattr__(self, name, value):
                if name == "_inner":
                    object.__setattr__(self, name, value)
                else:
                    setattr(self._inner, name, value)

        return _NoFtsConn(conn)

    return fake_connect


def test_db_initialization_creates_schema_and_reopen_preserves_data(tmp_path: Path) -> None:
    db_path = tmp_path / "indexes" / "proj.sqlite"
    idx = ProjectIndex(db_path)
    assert db_path.exists()
    assert idx.db_path == db_path
    assert idx.fts_available is True

    # Schema/tables/indexes/FTS5 virtual table exist
    conn = sqlite3.connect(db_path)
    try:
        objects = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table','index')"
            ).fetchall()
        }
    finally:
        conn.close()

    for required in {
        "project_meta",
        "files",
        "symbols",
        "imports",
        "code_references",
        "dependency_edges",
        "fts_symbols",
        "idx_symbols_file",
        "idx_symbols_name",
        "idx_imports_src",
        "idx_refs_src",
        "idx_refs_target",
    }:
        assert required in objects

    # FTS5 table is usable (created as virtual table using fts5)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO fts_symbols(file_path,name,qualname,signature,docstring) VALUES ('a.py','a','a','def a()','')"
        )
        rows = conn.execute("SELECT file_path FROM fts_symbols WHERE fts_symbols MATCH 'a'").fetchall()
        assert rows == [("a.py",)]
    finally:
        conn.close()

    # Persist some data then reopen
    root = tmp_path / "proj"
    root.mkdir()
    (root / "main.py").write_text("print('hi')\n", encoding="utf-8")
    entry = _file_entry(
        "main.py", size_bytes=12, sha256="b" * 64, mtime_ns=123, line_count=1, is_entry_point=True
    )
    idx.save_incremental_parse(
        deleted_paths=[],
        updated_files=[entry],
        updated_symbols=[],
        updated_imports=[],
        updated_references=[],
    )
    ov = _overview(compute_project_id(root), root, indexed_files=1, total_files=1)
    idx.save_resolved_graph_and_overview(
        resolved_imports=[], resolved_references=[], edges=[], overview=ov
    )
    idx.close()

    reopened = ProjectIndex(db_path)
    try:
        files = reopened.list_files()
        assert [f.rel_path for f in files] == ["main.py"]
        assert reopened.get_overview() is not None
        assert reopened.get_overview().name == root.name
        assert reopened.fts_available is True
    finally:
        reopened.close()


def test_multiple_independent_temp_projects_do_not_share_content(tmp_path: Path) -> None:
    root_a = tmp_path / "proj_a"
    root_b = tmp_path / "proj_b"
    root_a.mkdir()
    root_b.mkdir()
    (root_a / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    (root_b / "b.py").write_text("def b():\n    return 2\n", encoding="utf-8")

    idx_a = _make_index(tmp_path, "a.sqlite")
    idx_b = _make_index(tmp_path, "b.sqlite")
    try:
        idx_a.save_incremental_parse(
            deleted_paths=[],
            updated_files=[_file_entry("a.py", sha256="1" * 64, mtime_ns=1, line_count=2)],
            updated_symbols=[
                SymbolRecord(
                    file_path="a.py",
                    name="a",
                    qualname="a",
                    kind=SymbolKind.FUNCTION,
                    signature="def a()",
                    start_line=1,
                    end_line=2,
                )
            ],
            updated_imports=[],
            updated_references=[],
        )
        idx_a.save_resolved_graph_and_overview(
            resolved_imports=[], resolved_references=[], edges=[], overview=_overview("ida", root_a, indexed_files=1)
        )

        idx_b.save_incremental_parse(
            deleted_paths=[],
            updated_files=[_file_entry("b.py", sha256="2" * 64, mtime_ns=2, line_count=2)],
            updated_symbols=[
                SymbolRecord(
                    file_path="b.py",
                    name="b",
                    qualname="b",
                    kind=SymbolKind.FUNCTION,
                    signature="def b()",
                    start_line=1,
                    end_line=2,
                )
            ],
            updated_imports=[],
            updated_references=[],
        )
        idx_b.save_resolved_graph_and_overview(
            resolved_imports=[], resolved_references=[], edges=[], overview=_overview("idb", root_b, indexed_files=1)
        )

        assert [f.rel_path for f in idx_a.list_files()] == ["a.py"]
        assert [f.rel_path for f in idx_b.list_files()] == ["b.py"]
        assert [s.name for s in idx_a.list_all_symbols()] == ["a"]
        assert [s.name for s in idx_b.list_all_symbols()] == ["b"]
        assert idx_a.search("b", mode="symbol") == []
        assert idx_b.search("a", mode="symbol") == []
    finally:
        idx_a.close()
        idx_b.close()


def test_file_indexing_stores_metadata_and_hashes_and_handles_empty_file(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "empty.py").write_text("", encoding="utf-8")
    (root / "pkg" / "mod.py").parent.mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "mod.py").write_text("x = 1\n", encoding="utf-8")

    idx = _make_index(tmp_path)
    try:
        entries = [
            _file_entry("empty.py", language="Python", size_bytes=0, sha256="e" * 64, mtime_ns=10, line_count=0),
            _file_entry(
                "pkg/mod.py",
                language="Python",
                size_bytes=6,
                sha256="f" * 64,
                mtime_ns=11,
                line_count=1,
                is_config=False,
                is_test=False,
                parse_status=ParseStatus.OK,
            ),
        ]
        idx.save_incremental_parse(
            deleted_paths=[], updated_files=entries, updated_symbols=[], updated_imports=[], updated_references=[]
        )
        idx.save_resolved_graph_and_overview(
            resolved_imports=[], resolved_references=[], edges=[], overview=_overview("id", root)
        )

        files = idx.list_files()
        assert [f.rel_path for f in files] == ["empty.py", "pkg/mod.py"]
        empty = files[0]
        assert empty.size_bytes == 0
        assert empty.sha256 == "e" * 64
        assert empty.mtime_ns == 10
        assert empty.line_count == 0

        hashes = idx.load_existing_file_hashes()
        assert hashes["empty.py"] == ("e" * 64, 10, 0)
        assert hashes["pkg/mod.py"] == ("f" * 64, 11, 6)
    finally:
        idx.close()


def test_incremental_update_adds_modifies_removes_and_avoids_duplicates(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    (root / "b.py").write_text("def b():\n    return 2\n", encoding="utf-8")

    idx = _make_index(tmp_path)
    try:
        # Initial index of a.py and b.py
        idx.save_incremental_parse(
            deleted_paths=[],
            updated_files=[
                _file_entry("a.py", sha256="h1", mtime_ns=1, line_count=2),
                _file_entry("b.py", sha256="h2", mtime_ns=1, line_count=2),
            ],
            updated_symbols=[
                SymbolRecord(
                    file_path="a.py",
                    name="a",
                    qualname="a",
                    kind=SymbolKind.FUNCTION,
                    signature="def a()",
                    start_line=1,
                    end_line=2,
                ),
                SymbolRecord(
                    file_path="b.py",
                    name="b",
                    qualname="b",
                    kind=SymbolKind.FUNCTION,
                    signature="def b()",
                    start_line=1,
                    end_line=2,
                ),
            ],
            updated_imports=[],
            updated_references=[],
        )
        idx.save_resolved_graph_and_overview(
            resolved_imports=[], resolved_references=[], edges=[], overview=_overview("id", root)
        )

        # Unchanged file: caller would skip based on hashes; index should report existing hash
        hashes = idx.load_existing_file_hashes()
        assert hashes["a.py"][0] == "h1"

        # Modify a.py (new hash/mtime), add c.py, delete b.py
        (root / "a.py").write_text("def a():\n    return 99\n", encoding="utf-8")
        (root / "c.py").write_text("def c():\n    return 3\n", encoding="utf-8")
        idx.save_incremental_parse(
            deleted_paths=["b.py"],
            updated_files=[
                _file_entry("a.py", sha256="h1b", mtime_ns=2, line_count=2),
                _file_entry("c.py", sha256="h3", mtime_ns=1, line_count=2),
            ],
            updated_symbols=[
                SymbolRecord(
                    file_path="a.py",
                    name="a",
                    qualname="a",
                    kind=SymbolKind.FUNCTION,
                    signature="def a()",
                    start_line=1,
                    end_line=2,
                    docstring="updated",
                ),
                SymbolRecord(
                    file_path="c.py",
                    name="c",
                    qualname="c",
                    kind=SymbolKind.FUNCTION,
                    signature="def c()",
                    start_line=1,
                    end_line=2,
                ),
            ],
            updated_imports=[],
            updated_references=[],
        )
        # Repeated call for same update should not duplicate rows
        idx.save_incremental_parse(
            deleted_paths=[],
            updated_files=[_file_entry("c.py", sha256="h3", mtime_ns=1, line_count=2)],
            updated_symbols=[
                SymbolRecord(
                    file_path="c.py",
                    name="c",
                    qualname="c",
                    kind=SymbolKind.FUNCTION,
                    signature="def c()",
                    start_line=1,
                    end_line=2,
                ),
            ],
            updated_imports=[],
            updated_references=[],
        )
        idx.save_resolved_graph_and_overview(
            resolved_imports=[], resolved_references=[], edges=[], overview=_overview("id", root)
        )

        files = idx.list_files()
        assert [f.rel_path for f in files] == ["a.py", "c.py"]
        syms = idx.list_all_symbols()
        assert [(s.file_path, s.name, s.docstring) for s in syms] == [
            ("a.py", "a", "updated"),
            ("c.py", "c", None),
        ]
        # no duplicate c.py symbols
        assert len([s for s in syms if s.file_path == "c.py"]) == 1
        assert idx.get_file_symbols("b.py") == []
    finally:
        idx.close()


def test_search_modes_and_results(tmp_path: Path) -> None:
    idx = _make_index(tmp_path)
    try:
        root = _seed_basic_project(tmp_path, idx)

        # symbol search (distinctive identifier)
        sym_hits = idx.search("alpha_feature", mode="symbol")
        assert any(h.kind == "symbol" and h.file_path == "alpha.py" and h.line_number == 1 for h in sym_hits)

        # file search
        file_hits = idx.search("beta.py", mode="file")
        assert len(file_hits) == 1
        assert file_hits[0].kind == "file"
        assert file_hits[0].file_path == "beta.py"
        assert "lines" in file_hits[0].snippet

        # import search
        imp_hits = idx.search("beta", mode="import")
        assert any(h.kind == "import" and h.file_path == "alpha.py" and h.line_number == 1 for h in imp_hits)
        assert any("beta.py" in h.snippet for h in imp_hits)

        # reference search
        ref_hits = idx.search("beta_feature", mode="reference")
        assert any(
            h.kind == "reference" and h.file_path == "alpha.py" and h.symbol_name == "beta_feature" for h in ref_hits
        )

        # text search requires root_path
        assert idx.search("needle", mode="text", root_path=None) == []
        text_hits = idx.search("needle", mode="text", root_path=root)
        assert len(text_hits) == 1
        assert text_hits[0].kind == "text"
        assert text_hits[0].file_path == "alpha.py"
        assert text_hits[0].line_number == 2
        assert "needle value" in text_hits[0].snippet

        # mode differences: symbol mode should not return file/text kinds
        assert all(h.kind == "symbol" for h in sym_hits)
        assert all(h.kind == "file" for h in file_hits)

        # no-result behavior
        assert idx.search("does_not_exist_xyz", mode="all", root_path=root) == []
        assert idx.search("   ", mode="all", root_path=root) == []
    finally:
        idx.close()


def test_read_indexed_excerpt_bounds_and_safety(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text("line1\nline2\nline3\n", encoding="utf-8")
    # file present on disk but not indexed
    (root / "unindexed.py").write_text("secretish\n", encoding="utf-8")

    idx = _make_index(tmp_path)
    try:
        idx.save_incremental_parse(
            deleted_paths=[],
            updated_files=[_file_entry("a.py", sha256="ha", mtime_ns=1, line_count=3)],
            updated_symbols=[],
            updated_imports=[],
            updated_references=[],
        )
        idx.save_resolved_graph_and_overview(
            resolved_imports=[], resolved_references=[], edges=[], overview=_overview("id", root)
        )

        excerpt = idx.read_indexed_excerpt(root, "a.py", start_line=2, end_line=3)
        assert excerpt == "2: line2\n3: line3"

        # bounds clamped
        clamped = idx.read_indexed_excerpt(root, "a.py", start_line=0, end_line=999)
        assert clamped == "1: line1\n2: line2\n3: line3"

        # invalid/unindexed path refused
        assert idx.read_indexed_excerpt(root, "unindexed.py", 1, 10) is None
        assert idx.read_indexed_excerpt(root, "../outside.py", 1, 10) is None

        # missing indexed file returns None
        (root / "a.py").unlink()
        assert idx.read_indexed_excerpt(root, "a.py", 1, 10) is None
    finally:
        idx.close()


def test_text_search_skips_missing_files_safely(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "gone.py").write_text("needle here\n", encoding="utf-8")

    idx = _make_index(tmp_path)
    try:
        idx.save_incremental_parse(
            deleted_paths=[],
            updated_files=[_file_entry("gone.py", sha256="hg", mtime_ns=1, line_count=1)],
            updated_symbols=[],
            updated_imports=[],
            updated_references=[],
        )
        idx.save_resolved_graph_and_overview(
            resolved_imports=[], resolved_references=[], edges=[], overview=_overview("id", root)
        )

        # remove file after indexing; search should not raise
        (root / "gone.py").unlink()
        assert idx.search("needle", mode="text", root_path=root) == []
    finally:
        idx.close()


def test_init_succeeds_without_fts5_and_core_features_work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", _make_no_fts_connect(real_connect))

    idx = _make_index(tmp_path, "nofts.sqlite")
    try:
        assert idx.fts_available is False
        root = _seed_basic_project(tmp_path, idx)

        # schema created (regular tables/indexes) but no fts virtual table
        conn = real_connect(idx.db_path)
        try:
            objects = {
                row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','index')").fetchall()
            }
            assert "files" in objects
            assert "symbols" in objects
            assert "imports" in objects
            assert "code_references" in objects
            assert "dependency_edges" in objects
            assert "fts_symbols" not in objects
        finally:
            conn.close()

        # persistence/search/excerpts still work via regular SQL and file reads
        assert [f.rel_path for f in idx.list_files()] == ["alpha.py", "beta.py"]
        assert any(h.kind == "symbol" and h.file_path == "alpha.py" for h in idx.search("alpha_feature", mode="symbol"))
        assert any(h.kind == "file" and h.file_path == "beta.py" for h in idx.search("beta.py", mode="file"))
        assert any(h.kind == "import" and h.file_path == "alpha.py" for h in idx.search("beta", mode="import"))
        text_hits = idx.search("needle", mode="text", root_path=root)
        assert len(text_hits) == 1 and text_hits[0].file_path == "alpha.py"
        assert idx.read_indexed_excerpt(root, "alpha.py", 1, 1) == "1: def alpha_feature():"

        idx.close()
        reopened = ProjectIndex(tmp_path / "nofts.sqlite")
        try:
            assert reopened.fts_available is False
            assert reopened.get_overview() is not None
            assert any(h.kind == "symbol" for h in reopened.search("beta_feature", mode="symbol"))
        finally:
            reopened.close()
    finally:
        conn = getattr(idx, "_conn", None)
        if conn is not None:
            with contextlib.suppress(Exception):
                idx.close()


def test_existing_fts_database_remains_compatible_when_fts_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Create a normal DB with FTS5 content first (real environment)
    db_path = tmp_path / "compat.sqlite"
    idx = ProjectIndex(db_path)
    try:
        assert idx.fts_available is True
        root = _seed_basic_project(tmp_path, idx)
    finally:
        idx.close()

    conn = sqlite3.connect(db_path)
    try:
        before = conn.execute("SELECT COUNT(*) FROM fts_symbols").fetchone()[0]
        assert before > 0
    finally:
        conn.close()

    # Reopen in a simulated no-FTS runtime: existing DB should still be usable.
    real_connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", _make_no_fts_connect(real_connect))

    reopened = ProjectIndex(db_path)
    try:
        assert reopened.fts_available is False  # existing fts table present but runtime cannot use it
        assert reopened.get_overview() is not None
        assert [f.rel_path for f in reopened.list_files()] == ["alpha.py", "beta.py"]
        assert any(h.kind == "symbol" for h in reopened.search("alpha_feature", mode="symbol"))
        assert reopened.search("needle", mode="text", root_path=root)
        # Rebuilding overview should not crash and should not touch unusable FTS table.
        ov = reopened.get_overview()
        assert ov is not None
        reopened.save_resolved_graph_and_overview(
            resolved_imports=reopened.list_all_imports(),
            resolved_references=reopened.list_all_references(),
            edges=[],
            overview=ov,
        )
    finally:
        reopened.close()

    conn = real_connect(db_path)
    try:
        after = conn.execute("SELECT COUNT(*) FROM fts_symbols").fetchone()[0]
        assert after > 0
    finally:
        conn.close()


def test_unrelated_sqlite_errors_are_not_misclassified(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_connect = sqlite3.connect

    def bad_connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)

        class _BadConn:
            def execute(self, sql, *a, **k):
                if "CREATE TABLE IF NOT EXISTS files" in str(sql):
                    raise sqlite3.OperationalError("disk I/O error")
                return conn.execute(sql, *a, **k)

            def __getattr__(self, name):
                return getattr(conn, name)

            def __enter__(self):
                conn.__enter__()
                return self

            def __exit__(self, exc_type, exc, tb):
                return conn.__exit__(exc_type, exc, tb)

        return _BadConn()

    monkeypatch.setattr(sqlite3, "connect", bad_connect)
    with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
        ProjectIndex(tmp_path / "bad.sqlite")


def test_open_existing_missing_database_does_not_create_file(tmp_path: Path) -> None:
    db_path = tmp_path / "indexes" / "missing.sqlite"
    with pytest.raises(FileNotFoundError):
        ProjectIndex.open_existing(db_path)
    assert not db_path.exists()
    assert not db_path.parent.exists()


def test_open_existing_valid_index_returns_writable_index_and_overview(tmp_path: Path) -> None:
    db_path = tmp_path / "restore.sqlite"
    original = ProjectIndex(db_path)
    try:
        root = _seed_basic_project(tmp_path, original)
    finally:
        original.close()

    opened, overview = ProjectIndex.open_existing(db_path)
    try:
        assert overview.name == root.name
        assert overview.root_path == str(root)
        assert [f.rel_path for f in opened.list_files()] == ["alpha.py", "beta.py"]
        assert opened.get_overview() is not None
    finally:
        opened.close()


def test_open_existing_rejects_corrupt_database_without_modifying_it(tmp_path: Path) -> None:
    db_path = tmp_path / "corrupt.sqlite"
    corrupted = b"not a sqlite database at all\n"
    db_path.write_bytes(corrupted)

    with pytest.raises(sqlite3.DatabaseError):
        ProjectIndex.open_existing(db_path)

    assert db_path.read_bytes() == corrupted


def test_open_existing_rejects_database_without_metadata(tmp_path: Path) -> None:
    db_path = tmp_path / "empty.sqlite"
    db_path.write_bytes(b"")

    with pytest.raises((sqlite3.Error, ValueError)):
        ProjectIndex.open_existing(db_path)

    assert db_path.read_bytes() == b""


def test_fts5_symbol_search_supports_multi_token_and_docstring_matches(tmp_path: Path) -> None:
    idx = _make_index(tmp_path, "fts_symbol.sqlite")
    try:
        root = tmp_path / "fts_proj"
        root.mkdir()
        (root / "solver.py").write_text("def solve():\n    pass\n", encoding="utf-8")
        idx.save_incremental_parse(
            deleted_paths=[],
            updated_files=[_file_entry("solver.py", mtime_ns=1, line_count=2)],
            updated_symbols=[
                SymbolRecord(
                    file_path="solver.py",
                    name="solve",
                    qualname="solve",
                    kind=SymbolKind.FUNCTION,
                    signature="def solve()",
                    start_line=1,
                    end_line=2,
                    docstring="resolve widget identifier from cached state",
                )
            ],
            updated_imports=[],
            updated_references=[],
        )
        idx.save_resolved_graph_and_overview(
            resolved_imports=[], resolved_references=[], edges=[], overview=_overview("id", root)
        )

        assert idx.fts_available is True
        # LIKE cannot match these two tokens across the docstring; FTS5 must be used.
        hits = idx.search("resolve widget", mode="symbol")
        assert [h.file_path for h in hits] == ["solver.py"]
        assert hits[0].symbol_name == "solve"
        assert "def solve()" in hits[0].snippet
    finally:
        idx.close()


def test_fts5_symbol_search_is_safe_for_malformed_and_punctuation_queries(tmp_path: Path) -> None:
    idx = _make_index(tmp_path, "fts_safe.sqlite")
    try:
        root = _seed_basic_project(tmp_path, idx)

        for query in ('" OR 1=1 --', "***", "alpha OR", "'", "  ...  "):
            hits = idx.search(query, mode="symbol")
            assert isinstance(hits, list)
            assert all(h.kind == "symbol" for h in hits)
            assert len(hits) <= 80

        assert idx.search("does_not_exist_xyz", mode="symbol") == []
        assert idx.get_overview() is not None
    finally:
        idx.close()


def test_symbol_search_respects_limit_with_stable_order(tmp_path: Path) -> None:
    idx = _make_index(tmp_path, "fts_limit.sqlite")
    try:
        root = tmp_path / "limit_proj"
        root.mkdir()
        files = []
        symbols = []
        for i in range(30):
            rel = f"mod_{i:02d}.py"
            (root / rel).write_text(f"def shared():\n    return {i}\n", encoding="utf-8")
            files.append(_file_entry(rel, mtime_ns=i, line_count=2))
            symbols.append(
                SymbolRecord(
                    file_path=rel,
                    name="shared",
                    qualname="shared",
                    kind=SymbolKind.FUNCTION,
                    signature="def shared()",
                    start_line=1,
                    end_line=2,
                )
            )
        idx.save_incremental_parse(
            deleted_paths=[], updated_files=files, updated_symbols=symbols,
            updated_imports=[], updated_references=[],
        )
        idx.save_resolved_graph_and_overview(
            resolved_imports=[], resolved_references=[], edges=[], overview=_overview("id", root)
        )

        first = idx.search("shared", mode="symbol", limit=5)
        second = idx.search("shared", mode="symbol", limit=5)
        assert first == second
        assert len(first) == 5
        assert [h.file_path for h in first] == sorted(h.file_path for h in first)
    finally:
        idx.close()


def test_fts5_and_like_paths_agree_for_identifier_search(tmp_path: Path) -> None:
    fts_idx = _make_index(tmp_path, "fts_agree.sqlite")
    fallback_idx = _make_index(tmp_path, "like_agree.sqlite")
    try:
        root = _seed_basic_project(tmp_path, fts_idx)
        root2 = tmp_path / "proj_like"
        root2.mkdir()
        (root2 / "alpha.py").write_text("def alpha_feature():\n    return 'needle value'\n", encoding="utf-8")
        (root2 / "beta.py").write_text("def beta_feature():\n    return 'other'\n", encoding="utf-8")
        fallback_idx.save_incremental_parse(
            deleted_paths=[],
            updated_files=[
                _file_entry("alpha.py", sha256="ha", mtime_ns=1, line_count=2),
                _file_entry("beta.py", sha256="hb", mtime_ns=2, line_count=2),
            ],
            updated_symbols=[
                SymbolRecord(file_path="alpha.py", name="alpha_feature", qualname="alpha_feature",
                             kind=SymbolKind.FUNCTION, signature="def alpha_feature()", start_line=1, end_line=2),
                SymbolRecord(file_path="beta.py", name="beta_feature", qualname="beta_feature",
                             kind=SymbolKind.FUNCTION, signature="def beta_feature()", start_line=1, end_line=2),
            ],
            updated_imports=[],
            updated_references=[],
        )
        fallback_idx.save_resolved_graph_and_overview(
            resolved_imports=[], resolved_references=[], edges=[], overview=_overview("id2", root2)
        )

        fallback_idx._fts_available = False  # simulate no-FTS5 runtime deterministically
        for query in ("alpha_feature", "beta_feature", "feature"):
            fts_hits = [
                (h.kind, h.file_path, h.line_number, h.symbol_name) for h in fts_idx.search(query, mode="symbol")
            ]
            like_hits = [
                (h.kind, h.file_path, h.line_number, h.symbol_name) for h in fallback_idx.search(query, mode="symbol")
            ]
            assert fts_hits == like_hits
    finally:
        fts_idx.close()
        fallback_idx.close()


def test_large_synthetic_index_search_benchmark_and_correctness(tmp_path: Path) -> None:
    idx = _make_index(tmp_path, "benchmark.sqlite")
    try:
        root = tmp_path / "benchmark_proj"
        root.mkdir()
        files: list[FileEntry] = []
        symbols: list[SymbolRecord] = []
        count = 2000
        for i in range(count):
            rel = f"pkg_{i // 100}/module_{i:04d}.py"
            (root / f"pkg_{i // 100}").mkdir(exist_ok=True)
            (root / rel).write_text(f"def benchmark_symbol_{i:04d}():\n    return {i}\n", encoding="utf-8")
            files.append(_file_entry(rel, mtime_ns=i, line_count=2))
            symbols.append(
                SymbolRecord(
                    file_path=rel,
                    name=f"benchmark_symbol_{i:04d}",
                    qualname=f"benchmark_symbol_{i:04d}",
                    kind=SymbolKind.FUNCTION,
                    signature=f"def benchmark_symbol_{i:04d}()",
                    start_line=1,
                    end_line=2,
                )
            )
        idx.save_incremental_parse(
            deleted_paths=[], updated_files=files, updated_symbols=symbols,
            updated_imports=[], updated_references=[],
        )
        idx.save_resolved_graph_and_overview(
            resolved_imports=[], resolved_references=[], edges=[], overview=_overview("bench", root, indexed_files=count)
        )

        assert idx.fts_available is True
        t0 = time.perf_counter()
        fts_hits = idx.search("benchmark_symbol_1234", mode="symbol", limit=50)
        fts_s = time.perf_counter() - t0

        idx._fts_available = False
        t0 = time.perf_counter()
        like_hits = idx.search("benchmark_symbol_1234", mode="symbol", limit=50)
        like_s = time.perf_counter() - t0

        assert [h.file_path for h in fts_hits] == [h.file_path for h in like_hits]
        assert fts_hits and fts_hits[0].file_path == "pkg_12/module_1234.py"
        print(f"\nFTS5 search: {fts_s * 1000:.3f} ms; LIKE fallback: {like_s * 1000:.3f} ms ({count} symbols)")
    finally:
        idx.close()




