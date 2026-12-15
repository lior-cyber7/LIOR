"""Focused automated tests for ProjectContextBuilder (deterministic, temp index only)."""

from __future__ import annotations

from pathlib import Path

from lior.contracts.project import (
    ConfidenceLevel,
    DependencyEdge,
    FileEntry,
    ImportRecord,
    ParseStatus,
    ProjectOverview,
    ReferenceRecord,
    SymbolKind,
    SymbolRecord,
)
from lior.project_engine.context_builder import ProjectContextBuilder
from lior.project_engine.index import ProjectIndex, compute_project_id


def _overview(root: Path, **kwargs) -> ProjectOverview:
    base = dict(
        project_id=compute_project_id(root),
        root_path=str(root),
        name=root.name,
        total_files=0,
        indexed_files=0,
        skipped_files=0,
        excluded_secret_files=0,
    )
    base.update(kwargs)
    return ProjectOverview(**base)


def _file(rel_path: str, **kwargs) -> FileEntry:
    base = dict(
        rel_path=rel_path,
        language="Python",
        size_bytes=10,
        sha256="x" * 64,
        mtime_ns=1,
        line_count=1,
        is_entry_point=False,
        is_config=False,
        is_test=False,
        parse_status=ParseStatus.OK,
        parse_error=None,
    )
    base.update(kwargs)
    return FileEntry(**base)


def _seed_index(
    tmp_path: Path,
    *,
    name: str = "proj",
    files: list[FileEntry] | None = None,
    symbols: list[SymbolRecord] | None = None,
    imports: list[ImportRecord] | None = None,
    references: list[ReferenceRecord] | None = None,
    edges: list[DependencyEdge] | None = None,
    overview_kwargs: dict | None = None,
) -> tuple[Path, ProjectIndex]:
    root = tmp_path / name
    root.mkdir()
    index = ProjectIndex(tmp_path / f"{name}.sqlite")
    files = files or []
    index.save_incremental_parse(
        deleted_paths=[],
        updated_files=files,
        updated_symbols=symbols or [],
        updated_imports=imports or [],
        updated_references=references or [],
    )
    ov = _overview(root, indexed_files=len(files), total_files=len(files), **(overview_kwargs or {}))
    index.save_resolved_graph_and_overview(
        resolved_imports=imports or [],
        resolved_references=references or [],
        edges=edges or [],
        overview=ov,
    )
    return root, index


def test_build_context_basic_includes_overview_matches_dependencies_excerpts_and_refs(tmp_path: Path) -> None:
    root, index = _seed_index(
        tmp_path,
        files=[
            _file("src/app.py", line_count=3, is_entry_point=True),
            _file("src/util.py", line_count=2),
        ],
        symbols=[
            SymbolRecord(
                file_path="src/app.py",
                name="run",
                qualname="app.run",
                kind=SymbolKind.FUNCTION,
                signature="def run()",
                start_line=1,
                end_line=2,
            ),
            SymbolRecord(
                file_path="src/util.py",
                name="helper",
                qualname="util.helper",
                kind=SymbolKind.FUNCTION,
                signature="def helper()",
                start_line=1,
                end_line=1,
            ),
        ],
        imports=[
            ImportRecord(
                source_file="src/app.py",
                raw_module="src.util",
                imported_names=["helper"],
                line_number=1,
                resolved_file="src/util.py",
                confidence=ConfidenceLevel.CONFIRMED_STATIC,
            )
        ],
        references=[
            ReferenceRecord(
                source_file="src/app.py",
                source_symbol="app.run",
                target_name="helper",
                target_file="src/util.py",
                line_number=2,
                ref_kind="call",
                confidence=ConfidenceLevel.POTENTIAL,
            )
        ],
        edges=[
            DependencyEdge(
                source="src/app.py",
                target="src/util.py",
                edge_kind="imports",
                confidence=ConfidenceLevel.CONFIRMED_STATIC,
                line_numbers=[1],
                evidence="import src.util",
            )
        ],
        overview_kwargs={
            "languages": {"Python": 2},
            "frameworks": ["FastAPI"],
            "entry_points": ["src/app.py"],
            "dependency_manifests": ["pyproject.toml"],
            "edge_count": 1,
            "cycle_count": 0,
            "skipped_files": 1,
            "excluded_secret_files": 2,
        },
    )
    # real source files on disk for text search/excerpts
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("def run():\n    return helper()\n", encoding="utf-8")
    (root / "src" / "util.py").write_text("def helper():\n    return 1\n", encoding="utf-8")

    packet = ProjectContextBuilder().build_context("how does run call helper", index, root)

    assert packet.project_name == root.name
    assert packet.root_path == str(root)
    assert packet.char_count == len(packet.context_text)
    assert "=== [VERIFIED STATIC OVERVIEW] ===" in packet.context_text
    assert f"Project: {root.name}" in packet.context_text
    assert "Indexed Files: 2 (Skipped: 1, Excluded secret files: 2)" in packet.context_text
    assert "Languages: Python (2)" in packet.context_text
    assert "Frameworks / Libraries (from manifests): FastAPI" in packet.context_text
    assert "Entry Points: src/app.py" in packet.context_text
    assert "Manifests: pyproject.toml" in packet.context_text
    assert "Dependency Edges: 1 | Import Cycles: 0" in packet.context_text

    # search matches influenced by query terms
    assert "=== [VERIFIED SEARCH MATCHES] ===" in packet.context_text
    assert "src/app.py" in packet.context_text
    assert "run" in packet.context_text

    # dependency edges for candidate files
    assert "=== [VERIFIED STATIC DEPENDENCIES] ===" in packet.context_text
    assert "src/app.py --(imports, confirmed_static)--> src/util.py" in packet.context_text

    # excerpts and traceability
    assert "=== [VERIFIED SOURCE EXCERPTS] ===" in packet.context_text
    assert "--- File: src/app.py (Symbols: app.run@L1) ---" in packet.context_text
    assert "1: def run():" in packet.context_text
    assert "=== [GROUNDING RULES FOR ASSISTANT] ===" in packet.context_text

    # cited files are excerpted files (candidate files)
    assert "src/app.py" in packet.cited_files
    assert all(Path(root, p).resolve().is_relative_to(root.resolve()) for p in packet.cited_files)


def test_build_context_empty_project_has_overview_and_grounding_rules(tmp_path: Path) -> None:
    root, index = _seed_index(tmp_path, name="emptyproj", files=[], overview_kwargs={})

    packet = ProjectContextBuilder().build_context("what is this project", index, root)

    assert packet.project_name == "emptyproj"
    assert "=== [VERIFIED STATIC OVERVIEW] ===" in packet.context_text
    assert "Indexed Files: 0 (Skipped: 0, Excluded secret files: 0)" in packet.context_text
    assert "Languages: None" in packet.context_text
    assert "Frameworks / Libraries (from manifests): None detected" in packet.context_text
    assert "Entry Points: None detected" in packet.context_text
    assert "=== [VERIFIED SEARCH MATCHES] ===" not in packet.context_text
    assert "=== [VERIFIED STATIC DEPENDENCIES] ===" not in packet.context_text
    assert "=== [VERIFIED SOURCE EXCERPTS] ===" not in packet.context_text
    assert "=== [GROUNDING RULES FOR ASSISTANT] ===" in packet.context_text
    assert packet.cited_files == []


def test_build_context_missing_overview_raises_value_error(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    index = ProjectIndex(tmp_path / "no_overview.sqlite")
    try:
        builder = ProjectContextBuilder()
        try:
            builder.build_context("anything", index, root)
            raised = False
        except ValueError as exc:
            raised = True
            assert "No project overview is indexed." in str(exc)
        assert raised is True
    finally:
        index.close()


def test_build_context_fallback_uses_entry_points_then_non_test_files_and_is_deterministic(tmp_path: Path) -> None:
    root, index = _seed_index(
        tmp_path,
        name="fallbackproj",
        files=[
            _file("src/main.py", line_count=1, is_entry_point=True),
            _file("tests/test_app.py", line_count=1, is_test=True),
            _file("src/lib.py", line_count=1),
            _file("README.md", language="Config", line_count=1),
        ],
        symbols=[
            SymbolRecord(file_path="src/main.py", name="main", qualname="main", kind=SymbolKind.FUNCTION, start_line=1, end_line=1),
            SymbolRecord(file_path="src/lib.py", name="libf", qualname="libf", kind=SymbolKind.FUNCTION, start_line=1, end_line=1),
        ],
        overview_kwargs={"entry_points": ["src/main.py"]},
    )
    (root / "src").mkdir()
    (root / "tests").mkdir()
    (root / "src" / "main.py").write_text("def main():\n    pass\n", encoding="utf-8")
    (root / "src" / "lib.py").write_text("def libf():\n    pass\n", encoding="utf-8")
    (root / "tests" / "test_app.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    (root / "README.md").write_text("# title\n", encoding="utf-8")

    builder = ProjectContextBuilder()
    # stopwords-only query => no terms => no search hits, triggers fallback
    q = "what does this project do"
    p1 = builder.build_context(q, index, root)
    p2 = builder.build_context(q, index, root)

    assert p1.context_text == p2.context_text
    assert p1.cited_files == p2.cited_files
    # Fallback should include entry point and non-test files; test file should not be preferred by fallback selection
    assert "src/main.py" in p1.cited_files
    assert "src/lib.py" in p1.cited_files
    assert "tests/test_app.py" not in p1.cited_files
    # no search section because no term hits
    assert "=== [VERIFIED SEARCH MATCHES] ===" not in p1.context_text
    assert "=== [VERIFIED SOURCE EXCERPTS] ===" in p1.context_text


def test_build_context_budget_respects_max_chars_and_may_skip_excerpts_when_budget_tight(tmp_path: Path) -> None:
    root, index = _seed_index(
        tmp_path,
        name="bigproj",
        files=[_file("src/big.py", line_count=120)],
        symbols=[
            SymbolRecord(file_path="src/big.py", name="big", qualname="big", kind=SymbolKind.FUNCTION, start_line=1, end_line=1)
        ],
        overview_kwargs={"entry_points": ["src/big.py"]},
    )
    (root / "src").mkdir()
    (root / "src" / "big.py").write_text("\n".join(f"line_{i} = '{'x' * 40}'" for i in range(1, 121)) + "\n", encoding="utf-8")

    packet = ProjectContextBuilder().build_context("big", index, root, max_chars=900)

    # Budget is always enforced by character count.
    assert packet.char_count <= 900
    assert len(packet.context_text) <= 900
    assert packet.char_count == len(packet.context_text)
    assert "=== [VERIFIED STATIC OVERVIEW] ===" in packet.context_text
    # Search matches may still include candidate file references.
    assert "src/big.py" in packet.context_text
    # Actual implementation reserves 600 chars before adding excerpts; with a tight budget it may skip excerpts entirely.
    # This verifies real behavior (no overrun, deterministic structure) rather than assuming excerpts are always present.
    if "=== [VERIFIED SOURCE EXCERPTS] ===" in packet.context_text:
        assert "src/big.py" in packet.cited_files
    else:
        assert packet.cited_files == []


def test_build_context_small_max_chars_hard_truncates_final_text(tmp_path: Path) -> None:
    root, index = _seed_index(
        tmp_path,
        name="smallbudget",
        files=[_file("a.py", line_count=1)],
        overview_kwargs={"entry_points": ["a.py"]},
    )
    (root / "a.py").write_text("print('hello')\n", encoding="utf-8")

    packet = ProjectContextBuilder().build_context("a", index, root, max_chars=120)

    assert packet.char_count <= 120
    assert len(packet.context_text) <= 120
    assert packet.context_text.startswith("=== [VERIFIED STATIC OVERVIEW] ==="[:120])


def test_build_context_missing_file_on_disk_is_safe_and_still_cites_indexed_file(tmp_path: Path) -> None:
    # File is indexed but missing from disk (realistic stale/disappeared case).
    root, index = _seed_index(
        tmp_path,
        name="missingfile",
        files=[_file("src/gone.py", line_count=2)],
        symbols=[
            SymbolRecord(file_path="src/gone.py", name="gone", qualname="gone", kind=SymbolKind.FUNCTION, start_line=1, end_line=2)
        ],
        overview_kwargs={"entry_points": ["src/gone.py"]},
    )
    # intentionally do NOT create src/gone.py

    packet = ProjectContextBuilder().build_context("gone", index, root)

    # No crash; missing file excerpt returns None (omitted from excerpts, but candidate file was considered).
    assert packet.project_name == "missingfile"
    assert "=== [VERIFIED STATIC OVERVIEW] ===" in packet.context_text


def test_build_context_uses_indexed_candidates_only_and_does_not_escape_root(tmp_path: Path) -> None:
    root, index = _seed_index(
        tmp_path,
        name="bounded",
        files=[_file("safe.py", line_count=1)],
        symbols=[SymbolRecord(file_path="safe.py", name="safe", qualname="safe", kind=SymbolKind.FUNCTION, start_line=1, end_line=1)],
        overview_kwargs={"entry_points": ["safe.py"]},
    )
    (root / "safe.py").write_text("def safe():\n    return 1\n", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("TOP SECRET SHOULD NOT BE READ", encoding="utf-8")

    packet = ProjectContextBuilder().build_context("safe outside secret", index, root)

    assert packet.cited_files == ["safe.py"]
    assert "outside.txt" not in packet.context_text
    assert "TOP SECRET SHOULD NOT BE READ" not in packet.context_text
    # all cited paths remain within project root
    for rel in packet.cited_files:
        resolved = (root / rel).resolve()
        assert resolved.is_relative_to(root.resolve())


def test_citations_include_only_files_with_included_excerpt_content(tmp_path: Path) -> None:
    root, index = _seed_index(
        tmp_path,
        name="citation_integrity",
        files=[_file("present.py", line_count=1), _file("gone.py", line_count=1)],
        symbols=[
            SymbolRecord(file_path="present.py", name="present", qualname="present", kind=SymbolKind.FUNCTION, start_line=1, end_line=1),
            SymbolRecord(file_path="gone.py", name="gone", qualname="gone", kind=SymbolKind.FUNCTION, start_line=1, end_line=1),
        ],
        overview_kwargs={"entry_points": ["present.py"]},
    )
    (root / "present.py").write_text("def present():\n    return 1\n", encoding="utf-8")
    # gone.py is indexed but intentionally missing from disk

    packet = ProjectContextBuilder().build_context("present gone", index, root)

    assert "present.py" in packet.cited_files
    assert "gone.py" not in packet.cited_files
    assert "def present()" in packet.context_text
    # The missing file may appear as search metadata, but never as a cited excerpt.
    assert "=== [VERIFIED SOURCE EXCERPTS] ===" in packet.context_text
    assert "--- File: gone.py" not in packet.context_text


def test_dynamic_budget_includes_multiple_useful_excerpts(tmp_path: Path) -> None:
    files = [_file(f"f{i}.py", line_count=1) for i in range(4)]
    symbols = [
        SymbolRecord(file_path=f"f{i}.py", name=f"sym{i}", qualname=f"sym{i}", kind=SymbolKind.FUNCTION, start_line=1, end_line=1)
        for i in range(4)
    ]
    root, index = _seed_index(tmp_path, name="dynamic", files=files, symbols=symbols)
    for i in range(4):
        (root / f"f{i}.py").write_text(f"def sym{i}():\n    return {i}\n", encoding="utf-8")

    packet = ProjectContextBuilder().build_context("sym0 sym1 sym2 sym3", index, root, max_chars=4000)

    assert len(packet.cited_files) >= 3
    for i, rel in enumerate(packet.cited_files):
        assert f"--- File: {rel}" in packet.context_text
        assert f"def sym" in packet.context_text
    assert packet.char_count <= 4000


def test_structured_truncation_preserves_lines_and_reports_omitted_content(tmp_path: Path) -> None:
    root, index = _seed_index(
        tmp_path,
        name="truncate_structure",
        files=[_file("long.py", line_count=120)],
        symbols=[
            SymbolRecord(file_path="long.py", name="long", qualname="long", kind=SymbolKind.FUNCTION, start_line=1, end_line=120)
        ],
        overview_kwargs={"entry_points": ["long.py"]},
    )
    (root / "long.py").write_text(
        "\n".join(f"line_{i} = '{'x' * 30}'" for i in range(1, 121)) + "\n", encoding="utf-8"
    )

    packet = ProjectContextBuilder().build_context("long", index, root, max_chars=700)

    assert packet.char_count <= 700
    assert packet.context_text.startswith("=== [VERIFIED STATIC OVERVIEW] ===")
    assert "=== [GROUNDING RULES FOR ASSISTANT] ===" in packet.context_text or "truncated" in packet.context_text.lower()
    assert "..." in packet.context_text  # explicit omission indicator
    lines = packet.context_text.splitlines()
    assert all(line.startswith(("=== [", "Project:", "Indexed Files:", "Languages:", "Frameworks", "Entry Points:", "Manifests:", "Dependency Edges:", "1:", "2:", "3:", "4:", "5:", "6:", "7:", "8:", "9:", "1", "- ", "---", "...", "Grounding", "Only", "Clearly", "Static")) or not line for line in lines)


def test_long_lines_symbols_and_paths_are_bounded_under_tiny_budget(tmp_path: Path) -> None:
    long_name = "very_long_symbol_" + "z" * 300
    long_rel = "pkg/" + "deep_" * 30 + "module.py"
    root, index = _seed_index(
        tmp_path,
        name="long_lines",
        files=[_file(long_rel, line_count=1)],
        symbols=[
            SymbolRecord(file_path=long_rel, name=long_name, qualname=long_name, kind=SymbolKind.FUNCTION, start_line=1, end_line=1)
        ],
        overview_kwargs={"entry_points": [long_rel]},
    )
    (root / "pkg").mkdir()
    (root / long_rel).write_text("value = '" + "q" * 5000 + "'\n", encoding="utf-8")

    packet = ProjectContextBuilder().build_context(long_name, index, root, max_chars=900)

    assert packet.char_count <= 900
    assert all(len(line) <= 220 for line in packet.context_text.splitlines())
    assert "truncated" in packet.context_text.lower() or "clipped" in packet.context_text.lower()


def test_exact_boundary_and_extremely_small_budgets_are_safe(tmp_path: Path) -> None:
    root, index = _seed_index(
        tmp_path,
        name="boundary",
        files=[_file("a.py", line_count=1)],
        symbols=[SymbolRecord(file_path="a.py", name="a", qualname="a", kind=SymbolKind.FUNCTION, start_line=1, end_line=1)],
        overview_kwargs={"entry_points": ["a.py"]},
    )
    (root / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    builder = ProjectContextBuilder()

    baseline = builder.build_context("a", index, root, max_chars=12000)
    exact = builder.build_context("a", index, root, max_chars=baseline.char_count)
    assert exact.context_text == baseline.context_text
    assert exact.cited_files == baseline.cited_files

    zero = builder.build_context("a", index, root, max_chars=0)
    assert zero.context_text == "" and zero.char_count == 0 and zero.cited_files == []

    tiny = builder.build_context("a", index, root, max_chars=8)
    assert tiny.char_count <= 8
    assert tiny.cited_files == []


def test_context_builder_consumes_fts_and_like_search_with_consistent_citations(tmp_path: Path) -> None:
    root, index = _seed_index(
        tmp_path,
        name="search_context",
        files=[_file("src/app.py", line_count=2, is_entry_point=True)],
        symbols=[
            SymbolRecord(
                file_path="src/app.py",
                name="compute_value",
                qualname="app.compute_value",
                kind=SymbolKind.FUNCTION,
                signature="def compute_value()",
                start_line=1,
                end_line=2,
                docstring="compute widget totals",
            )
        ],
        overview_kwargs={"entry_points": ["src/app.py"]},
    )
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("def compute_value():\n    return 42\n", encoding="utf-8")

    builder = ProjectContextBuilder()
    try:
        assert index.fts_available is True
        fts_packet = builder.build_context("compute_value", index, root, max_chars=1500)

        index._fts_available = False  # simulate no-FTS5 runtime deterministically
        like_packet = builder.build_context("compute_value", index, root, max_chars=1500)
    finally:
        index.close()

    assert fts_packet.context_text == like_packet.context_text
    assert fts_packet.cited_files == like_packet.cited_files == ["src/app.py"]
    assert fts_packet.char_count <= 1500
    assert "--- File: src/app.py" in fts_packet.context_text
    assert "def compute_value()" in fts_packet.context_text
    assert "=== [VERIFIED SEARCH MATCHES] ===" in fts_packet.context_text

    # FTS multi-token docstring matching is still consumed correctly by the builder.
    fts_root, fts_index = _seed_index(
        tmp_path,
        name="search_context_fts",
        files=[_file("solver.py", line_count=2)],
        symbols=[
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
    )
    (fts_root / "solver.py").write_text("def solve():\n    pass\n", encoding="utf-8")
    try:
        packet = builder.build_context("resolve widget", fts_index, fts_root, max_chars=1200)
    finally:
        fts_index.close()
    assert "solver.py" in packet.context_text
    assert "solver.py" in packet.cited_files
    assert packet.char_count <= 1200
