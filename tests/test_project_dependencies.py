"""Focused automated tests for DependencyAnalyzer (static import/call/inheritance graph)."""

from __future__ import annotations

from lior.contracts.project import (
    ConfidenceLevel,
    DependencyEdge,
    ImportRecord,
    ReferenceRecord,
    SymbolKind,
    SymbolRecord,
)
from lior.project_engine.dependencies import (
    DependencyAnalyzer,
    resolve_js_ts_import,
    resolve_python_import,
)


def _imp(
    source_file: str,
    raw_module: str,
    *,
    imported_names: list[str] | None = None,
    alias: str | None = None,
    line_number: int = 1,
    is_relative: bool = False,
    relative_level: int = 0,
) -> ImportRecord:
    return ImportRecord(
        source_file=source_file,
        raw_module=raw_module,
        imported_names=imported_names or [],
        alias=alias,
        line_number=line_number,
        is_relative=is_relative,
        relative_level=relative_level,
    )


def _sym(
    file_path: str,
    name: str,
    kind: SymbolKind,
    *,
    qualname: str | None = None,
) -> SymbolRecord:
    return SymbolRecord(
        file_path=file_path,
        name=name,
        qualname=qualname or name,
        kind=kind,
        start_line=1,
        end_line=1,
    )


def _ref(
    source_file: str,
    source_symbol: str,
    target_name: str,
    *,
    line_number: int = 1,
    ref_kind: str = "call",
    confidence: ConfidenceLevel = ConfidenceLevel.INFERRED,
) -> ReferenceRecord:
    return ReferenceRecord(
        source_file=source_file,
        source_symbol=source_symbol,
        target_name=target_name,
        line_number=line_number,
        ref_kind=ref_kind,
        confidence=confidence,
    )


# -----------------------------
# Python import resolution
# -----------------------------


def test_resolve_python_absolute_and_src_layout_module_map() -> None:
    file_paths = {
        "src/pkg/mod.py",
        "src/pkg/sub/__init__.py",
        "pkg2/util.py",
    }
    module_map = {"pkg.mod": "src/pkg/mod.py", "pkg.sub": "src/pkg/sub/__init__.py", "pkg2.util": "pkg2/util.py"}

    target, conf = resolve_python_import(_imp("src/app.py", "pkg.mod"), module_map, file_paths)
    assert target == "src/pkg/mod.py"
    assert conf == ConfidenceLevel.CONFIRMED_STATIC

    target2, conf2 = resolve_python_import(_imp("src/app.py", "pkg2.util"), module_map, file_paths)
    assert target2 == "pkg2/util.py"
    assert conf2 == ConfidenceLevel.CONFIRMED_STATIC


def test_resolve_python_relative_imports_and_from_dot_import_submodule() -> None:
    file_paths = {
        "pkg/__init__.py",
        "pkg/a.py",
        "pkg/sub/b.py",
        "pkg/sub/c.py",
    }
    module_map: dict[str, str] = {}

    # from .a import x (inside pkg/__init__.py)
    t1, c1 = resolve_python_import(
        _imp("pkg/__init__.py", "a", imported_names=["x"], is_relative=True, relative_level=1),
        module_map,
        file_paths,
    )
    assert t1 == "pkg/a.py"
    assert c1 == ConfidenceLevel.CONFIRMED_STATIC

    # from ..a import x (inside pkg/sub/c.py)
    t2, c2 = resolve_python_import(
        _imp("pkg/sub/c.py", "a", imported_names=["x"], is_relative=True, relative_level=2),
        module_map,
        file_paths,
    )
    assert t2 == "pkg/a.py"
    assert c2 == ConfidenceLevel.CONFIRMED_STATIC

    # from . import b (inside pkg/sub/c.py)
    t3, c3 = resolve_python_import(
        _imp("pkg/sub/c.py", "", imported_names=["b"], is_relative=True, relative_level=1),
        module_map,
        file_paths,
    )
    assert t3 == "pkg/sub/b.py"
    assert c3 == ConfidenceLevel.CONFIRMED_STATIC

    # unresolved relative (too far up / missing)
    t4, c4 = resolve_python_import(
        _imp("pkg/a.py", "missing", is_relative=True, relative_level=1),
        module_map,
        file_paths,
    )
    assert t4 is None
    assert c4 == ConfidenceLevel.POTENTIAL


def test_resolve_python_from_pkg_import_submodule_file() -> None:
    """Case A (F-013): prefer actual submodule file over package __init__."""
    file_paths = {"pkg/__init__.py", "pkg/sub.py"}
    module_map = {"pkg": "pkg/__init__.py", "pkg.sub": "pkg/sub.py"}

    target, conf = resolve_python_import(
        _imp("main.py", "pkg", imported_names=["sub"]),
        module_map,
        file_paths,
    )
    assert target == "pkg/sub.py"
    assert conf == ConfidenceLevel.CONFIRMED_STATIC

    # Direct submodule import resolves to the submodule file.
    target2, conf2 = resolve_python_import(_imp("main.py", "pkg.sub"), module_map, file_paths)
    assert target2 == "pkg/sub.py"
    assert conf2 == ConfidenceLevel.CONFIRMED_STATIC


def test_resolve_python_package_and_symbol_import_cases() -> None:
    """Cases B/C/E: preserve package import and symbol-import fallback behavior."""
    file_paths = {"pkg/__init__.py", "pkg/sub.py"}
    module_map = {"pkg": "pkg/__init__.py", "pkg.sub": "pkg/sub.py"}

    # Case B: import pkg -> package
    t_pkg, c_pkg = resolve_python_import(_imp("main.py", "pkg"), module_map, file_paths)
    assert t_pkg == "pkg/__init__.py"
    assert c_pkg == ConfidenceLevel.CONFIRMED_STATIC

    # Case C: from pkg import MyClass (symbol, not submodule) -> keep package-level resolution
    t_sym, c_sym = resolve_python_import(
        _imp("main.py", "pkg", imported_names=["MyClass"]),
        module_map,
        file_paths,
    )
    assert t_sym == "pkg/__init__.py"
    assert c_sym == ConfidenceLevel.CONFIRMED_STATIC

    # Case E: missing imported name and no package mapping fallback to unresolved
    t_missing, c_missing = resolve_python_import(
        _imp("main.py", "pkg.unknown", imported_names=["Nope"]),
        {"pkg": "pkg/__init__.py"},
        {"pkg/__init__.py"},
    )
    assert t_missing is None
    assert c_missing == ConfidenceLevel.POTENTIAL


def test_resolve_python_aliased_submodule_import() -> None:
    """Case D: aliased submodule import should still resolve to submodule file."""
    file_paths = {"pkg/__init__.py", "pkg/sub.py"}
    module_map = {"pkg": "pkg/__init__.py", "pkg.sub": "pkg/sub.py"}

    target, conf = resolve_python_import(
        _imp("main.py", "pkg", imported_names=["sub"], alias="custom_sub"),
        module_map,
        file_paths,
    )
    assert target == "pkg/sub.py"
    assert conf == ConfidenceLevel.CONFIRMED_STATIC


# -----------------------------
# JS/TS import resolution
# -----------------------------


def test_resolve_js_ts_relative_imports_extensions_and_index() -> None:
    file_paths = {
        "src/a.ts",
        "src/util.ts",
        "src/components/Button/index.tsx",
        "src/lib/mod.js",
    }

    t1, c1 = resolve_js_ts_import(_imp("src/a.ts", "./util"), file_paths)
    assert t1 == "src/util.ts"
    assert c1 == ConfidenceLevel.CONFIRMED_STATIC

    t2, c2 = resolve_js_ts_import(_imp("src/a.ts", "./components/Button"), file_paths)
    assert t2 == "src/components/Button/index.tsx"
    assert c2 == ConfidenceLevel.CONFIRMED_STATIC

    t3, c3 = resolve_js_ts_import(_imp("src/a.ts", "./lib/mod.js"), file_paths)
    assert t3 == "src/lib/mod.js"
    assert c3 == ConfidenceLevel.CONFIRMED_STATIC


def test_resolve_js_ts_non_relative_and_unresolved() -> None:
    file_paths = {"src/a.ts", "src/util.ts"}

    t1, c1 = resolve_js_ts_import(_imp("src/a.ts", "react"), file_paths)
    assert t1 is None
    assert c1 == ConfidenceLevel.POTENTIAL

    t2, c2 = resolve_js_ts_import(_imp("src/a.ts", "./missing"), file_paths)
    assert t2 is None
    assert c2 == ConfidenceLevel.POTENTIAL

    # escapes above root
    t3, c3 = resolve_js_ts_import(_imp("src/a.ts", "../../oops"), file_paths)
    assert t3 is None
    assert c3 == ConfidenceLevel.POTENTIAL


# -----------------------------
# DependencyAnalyzer integration behavior
# -----------------------------


def test_analyze_resolves_imports_builds_edges_and_dedupes_line_numbers() -> None:
    analyzer = DependencyAnalyzer()
    file_paths = {"pkg/a.py", "pkg/b.py", "pkg/c.py"}
    imports = [
        _imp("pkg/a.py", "pkg.b", imported_names=["B"], line_number=1),
        _imp("pkg/a.py", "pkg.b", imported_names=["B2"], line_number=2),  # same edge, another line
        _imp("pkg/a.py", "pkg.c", imported_names=["C"], line_number=5),
        _imp("pkg/a.py", "external.lib", imported_names=["X"], line_number=9),
    ]

    resolved_imports, resolved_refs, edges, cycles = analyzer.analyze(file_paths, [], imports, [])

    assert resolved_refs == []
    assert cycles == []
    by_mod = {i.raw_module: i for i in resolved_imports}
    assert by_mod["pkg.b"].resolved_file == "pkg/b.py"
    assert by_mod["pkg.b"].confidence == ConfidenceLevel.CONFIRMED_STATIC
    assert by_mod["external.lib"].resolved_file is None
    assert by_mod["external.lib"].confidence == ConfidenceLevel.POTENTIAL

    # dedup/merge by (src,dst,kind,confidence) with line numbers
    import_edges = [e for e in edges if e.edge_kind == "imports"]
    assert len(import_edges) == 2
    ab = next(e for e in import_edges if e.target == "pkg/b.py")
    assert ab.source == "pkg/a.py"
    assert ab.line_numbers == [1, 2]
    assert ab.confidence == ConfidenceLevel.CONFIRMED_STATIC
    assert "import pkg.b" in ab.evidence


def test_analyze_resolves_inheritance_and_call_references_via_import_aliases() -> None:
    analyzer = DependencyAnalyzer()
    file_paths = {"a.py", "b.py"}
    symbols = [
        _sym("b.py", "Base", SymbolKind.CLASS),
        _sym("b.py", "helper", SymbolKind.FUNCTION),
    ]
    imports = [
        _imp("a.py", "b", imported_names=["Base", "helper"], line_number=1),
    ]
    refs = [
        _ref("a.py", "Child", "Base", ref_kind="inherit", confidence=ConfidenceLevel.POTENTIAL),
        _ref("a.py", "Child.m", "helper", ref_kind="call", confidence=ConfidenceLevel.INFERRED),
        _ref("a.py", "Child.m", "helper()", ref_kind="call", confidence=ConfidenceLevel.INFERRED),  # no match key
    ]

    resolved_imports, resolved_refs, edges, _ = analyzer.analyze(file_paths, symbols, imports, refs)

    assert resolved_imports[0].resolved_file == "b.py"
    inh = next(r for r in resolved_refs if r.ref_kind == "inherit")
    assert inh.target_file == "b.py"
    assert inh.confidence == ConfidenceLevel.CONFIRMED_STATIC

    call = next(r for r in resolved_refs if r.ref_kind == "call" and r.target_name == "helper")
    assert call.target_file == "b.py"
    assert call.confidence == ConfidenceLevel.POTENTIAL

    # edge kinds
    kinds = {(e.source, e.target, e.edge_kind) for e in edges}
    assert ("a.py", "b.py", "imports") in kinds
    assert ("a.py", "b.py", "inherits") in kinds
    assert ("a.py", "b.py", "calls") in kinds


def test_analyze_from_pkg_import_submodule_prefers_submodule_file_edge() -> None:
    """Integration for F-013: dependency edge should point to submodule file, not package __init__."""
    analyzer = DependencyAnalyzer()
    file_paths = {"main.py", "pkg/__init__.py", "pkg/sub.py"}
    imports = [_imp("main.py", "pkg", imported_names=["sub"], line_number=7)]

    resolved_imports, _, edges, _ = analyzer.analyze(file_paths, [], imports, [])

    assert len(resolved_imports) == 1
    assert resolved_imports[0].resolved_file == "pkg/sub.py"
    assert resolved_imports[0].confidence == ConfidenceLevel.CONFIRMED_STATIC
    assert len(edges) == 1
    edge = edges[0]
    assert edge.source == "main.py"
    assert edge.target == "pkg/sub.py"
    assert edge.edge_kind == "imports"
    assert edge.confidence == ConfidenceLevel.CONFIRMED_STATIC
    assert edge.line_numbers == [7]


def test_analyze_conservative_symbol_matching_unique_only() -> None:
    analyzer = DependencyAnalyzer()
    file_paths = {"a.py", "b.py", "c.py"}
    symbols = [
        _sym("b.py", "dup", SymbolKind.FUNCTION),
        _sym("c.py", "dup", SymbolKind.FUNCTION),  # ambiguous
        _sym("b.py", "OnlyOne", SymbolKind.CLASS),
    ]
    refs = [
        _ref("a.py", "f", "dup", ref_kind="call"),
        _ref("a.py", "X", "OnlyOne", ref_kind="inherit"),
    ]

    _, resolved_refs, edges, _ = analyzer.analyze(file_paths, symbols, [], refs)

    dup_ref = next(r for r in resolved_refs if r.target_name == "dup")
    assert dup_ref.target_file is None  # ambiguous => unresolved

    only_one = next(r for r in resolved_refs if r.target_name == "OnlyOne")
    assert only_one.target_file == "b.py"
    assert only_one.confidence == ConfidenceLevel.POTENTIAL

    assert not any(e.edge_kind == "calls" and e.target in {"b.py", "c.py"} and e.evidence.endswith("dup") for e in edges)


def test_analyze_self_references_do_not_create_edges() -> None:
    analyzer = DependencyAnalyzer()
    file_paths = {"a.py"}
    imports = [_imp("a.py", "a", line_number=1)]  # resolves to itself via module map? unlikely, but force via alias case
    # direct case: reference to same file
    refs = [_ref("a.py", "A", "A", ref_kind="inherit")]
    symbols = [_sym("a.py", "A", SymbolKind.CLASS)]

    _, _, edges, _ = analyzer.analyze(file_paths, symbols, imports, refs)
    assert all(e.source != e.target for e in edges)


# -----------------------------
# Graph / cycle detection
# -----------------------------


def test_build_graph_contains_nodes_and_edge_metadata() -> None:
    edges = [
        DependencyEdge(
            source="a.py",
            target="b.py",
            edge_kind="imports",
            confidence=ConfidenceLevel.CONFIRMED_STATIC,
            line_numbers=[1, 3],
            evidence="import b",
        )
    ]
    graph = DependencyAnalyzer.build_graph({"a.py", "b.py", "c.py"}, edges)

    assert set(graph.nodes) == {"a.py", "b.py", "c.py"}
    assert graph.has_edge("a.py", "b.py")
    data = graph.get_edge_data("a.py", "b.py")
    assert data["edge_kind"] == "imports"
    assert data["confidence"] == "confirmed_static"
    assert data["line_numbers"] == [1, 3]
    assert data["evidence"] == "import b"


def test_detect_import_cycles_only_import_edges_and_respects_max() -> None:
    nodes = {"a.py", "b.py", "c.py", "d.py"}
    edges = [
        DependencyEdge(source="a.py", target="b.py", edge_kind="imports", confidence=ConfidenceLevel.CONFIRMED_STATIC),
        DependencyEdge(source="b.py", target="a.py", edge_kind="imports", confidence=ConfidenceLevel.CONFIRMED_STATIC),
        DependencyEdge(source="b.py", target="c.py", edge_kind="imports", confidence=ConfidenceLevel.CONFIRMED_STATIC),
        DependencyEdge(source="c.py", target="b.py", edge_kind="imports", confidence=ConfidenceLevel.CONFIRMED_STATIC),
        # call edge should not create import cycle
        DependencyEdge(source="c.py", target="a.py", edge_kind="calls", confidence=ConfidenceLevel.INFERRED),
    ]

    cycles = DependencyAnalyzer.detect_import_cycles(nodes, edges, max_cycles=1)
    assert len(cycles) == 1
    # cycle is one of the SCC cycles
    assert set(cycles[0]) in ({"a.py", "b.py"}, {"b.py", "c.py"})

    cycles_all = DependencyAnalyzer.detect_import_cycles(nodes, edges, max_cycles=10)
    assert 1 <= len(cycles_all) <= 2
    normalized = {tuple(sorted(c)) for c in cycles_all}
    assert ("a.py", "b.py") in normalized


def test_detect_import_cycles_empty_and_acyclic() -> None:
    nodes = {"a.py", "b.py", "c.py"}
    edges = [
        DependencyEdge(source="a.py", target="b.py", edge_kind="imports", confidence=ConfidenceLevel.CONFIRMED_STATIC),
        DependencyEdge(source="b.py", target="c.py", edge_kind="imports", confidence=ConfidenceLevel.CONFIRMED_STATIC),
    ]
    assert DependencyAnalyzer.detect_import_cycles(nodes, edges) == []
    assert DependencyAnalyzer.detect_import_cycles(set(), []) == []
