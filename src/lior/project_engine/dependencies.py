"""Static import resolution, NetworkX dependency graph, and cycle detection."""

from __future__ import annotations

from collections import defaultdict
from pathlib import PurePosixPath

import networkx as nx

from lior.contracts.project import (
    ConfidenceLevel,
    DependencyEdge,
    ImportRecord,
    ReferenceRecord,
    SymbolKind,
    SymbolRecord,
)


def _build_python_module_map(file_paths: set[str]) -> dict[str, str]:
    """Map dotted Python module names (including src/ layout) to repo relative paths."""
    module_map: dict[str, str] = {}
    prefixes = ("src/", "")

    for rel in sorted(file_paths):
        if not rel.endswith((".py", ".pyi")):
            continue
        for prefix in prefixes:
            if prefix and not rel.startswith(prefix):
                continue
            trimmed = rel[len(prefix) :] if prefix else rel
            pure = PurePosixPath(trimmed)
            parts = list(pure.parts)
            if not parts:
                continue
            if parts[-1] in {"__init__.py", "__init__.pyi"}:
                parts = parts[:-1]
            else:
                parts[-1] = pure.stem
            if parts:
                dotted = ".".join(parts)
                module_map.setdefault(dotted, rel)
    return module_map


def resolve_python_import(
    imp: ImportRecord,
    module_map: dict[str, str],
    file_paths: set[str],
) -> tuple[str | None, ConfidenceLevel]:
    """Resolve a Python ImportRecord to a repository file when statically identifiable."""
    if imp.is_relative:
        src_parts = list(PurePosixPath(imp.source_file).parent.parts)
        up = max(0, imp.relative_level - 1)
        if up > len(src_parts):
            return None, ConfidenceLevel.POTENTIAL
        base_parts = src_parts[: len(src_parts) - up] if up else src_parts

        rel_mod_parts = [p for p in imp.raw_module.split(".") if p]
        cand_parts = [*base_parts, *rel_mod_parts]
        for suffix in (".py", "/__init__.py"):
            cand = "/".join(cand_parts) + suffix if cand_parts else ""
            if cand in file_paths:
                return cand, ConfidenceLevel.CONFIRMED_STATIC

        # Handle `from . import submodule`
        if not rel_mod_parts and len(imp.imported_names) == 1:
            sub = imp.imported_names[0]
            for suffix in (".py", "/__init__.py"):
                cand = "/".join([*base_parts, sub]) + suffix
                if cand in file_paths:
                    return cand, ConfidenceLevel.CONFIRMED_STATIC
        return None, ConfidenceLevel.POTENTIAL

    raw_module_target = module_map.get(imp.raw_module)

    # Handle `from pkg import submodule` where pkg.submodule is a module file.
    # Prefer the specific submodule over the package __init__ when both exist.
    for name in imp.imported_names:
        cand = f"{imp.raw_module}.{name}" if imp.raw_module else name
        if cand in module_map:
            return module_map[cand], ConfidenceLevel.CONFIRMED_STATIC

    if raw_module_target is not None:
        return raw_module_target, ConfidenceLevel.CONFIRMED_STATIC

    return None, ConfidenceLevel.POTENTIAL


def resolve_js_ts_import(
    imp: ImportRecord,
    file_paths: set[str],
) -> tuple[str | None, ConfidenceLevel]:
    """Resolve relative JS/TS imports against indexed files."""
    if not imp.raw_module.startswith("."):
        return None, ConfidenceLevel.POTENTIAL

    src_dir = PurePosixPath(imp.source_file).parent
    joined = PurePosixPath(src_dir / imp.raw_module)
    # Normalize '..' segments cleanly in POSIX path space
    norm_parts: list[str] = []
    for part in joined.parts:
        if part in {"", "."}:
            continue
        if part == "..":
            if not norm_parts:
                return None, ConfidenceLevel.POTENTIAL
            norm_parts.pop()
        else:
            norm_parts.append(part)

    base = "/".join(norm_parts)
    candidates = [
        base,
        f"{base}.ts",
        f"{base}.tsx",
        f"{base}.js",
        f"{base}.jsx",
        f"{base}.mjs",
        f"{base}/index.ts",
        f"{base}/index.tsx",
        f"{base}/index.js",
        f"{base}/index.jsx",
    ]
    for cand in candidates:
        if cand in file_paths:
            return cand, ConfidenceLevel.CONFIRMED_STATIC
    return None, ConfidenceLevel.POTENTIAL


class DependencyAnalyzer:
    """Resolves static relationships and builds a NetworkX dependency graph."""

    def analyze(
        self,
        file_paths: set[str],
        symbols: list[SymbolRecord],
        imports: list[ImportRecord],
        references: list[ReferenceRecord],
    ) -> tuple[list[ImportRecord], list[ReferenceRecord], list[DependencyEdge], list[list[str]]]:
        module_map = _build_python_module_map(file_paths)

        resolved_imports: list[ImportRecord] = []
        edge_lines: dict[tuple[str, str, str, ConfidenceLevel], set[int]] = defaultdict(set)
        edge_evidence: dict[tuple[str, str, str, ConfidenceLevel], str] = {}
        file_import_targets: dict[str, dict[str, str]] = defaultdict(dict)

        for imp in imports:
            if imp.source_file.endswith((".py", ".pyi")):
                target, conf = resolve_python_import(imp, module_map, file_paths)
            else:
                target, conf = resolve_js_ts_import(imp, file_paths)

            updated = imp.model_copy(update={"resolved_file": target, "confidence": conf})
            resolved_imports.append(updated)

            if target and target != imp.source_file:
                key = (imp.source_file, target, "imports", conf)
                edge_lines[key].add(imp.line_number)
                edge_evidence[key] = f"import {imp.raw_module or ', '.join(imp.imported_names)}"

                # Track local aliases for call/inheritance matching
                if imp.alias:
                    file_import_targets[imp.source_file][imp.alias] = target
                elif imp.imported_names:
                    for n in imp.imported_names:
                        file_import_targets[imp.source_file][n] = target
                elif imp.raw_module:
                    file_import_targets[imp.source_file][imp.raw_module.split(".")[-1]] = target

        # Index unique symbols by short name for conservative call/inheritance matching
        classes_by_name: dict[str, list[SymbolRecord]] = defaultdict(list)
        callables_by_name: dict[str, list[SymbolRecord]] = defaultdict(list)
        for sym in symbols:
            if sym.kind == SymbolKind.CLASS:
                classes_by_name[sym.name].append(sym)
            elif sym.kind in {SymbolKind.FUNCTION, SymbolKind.METHOD}:
                callables_by_name[sym.name].append(sym)

        resolved_refs: list[ReferenceRecord] = []
        for ref in references:
            target_file: str | None = None
            conf = ref.confidence

            imported_map = file_import_targets.get(ref.source_file, {})
            if ref.ref_kind == "inherit":
                if ref.target_name in imported_map:
                    target_file = imported_map[ref.target_name]
                    conf = ConfidenceLevel.CONFIRMED_STATIC
                elif len(classes_by_name.get(ref.target_name, [])) == 1:
                    cand_sym = classes_by_name[ref.target_name][0]
                    if cand_sym.file_path != ref.source_file:
                        target_file = cand_sym.file_path
                        conf = ConfidenceLevel.POTENTIAL
            elif ref.ref_kind == "call":
                prefix = ref.target_name.split(".")[0] if "." in ref.target_name else ref.target_name
                if prefix in imported_map:
                    target_file = imported_map[prefix]
                    conf = ConfidenceLevel.POTENTIAL
                elif "." not in ref.target_name and len(callables_by_name.get(ref.target_name, [])) == 1:
                    cand_sym = callables_by_name[ref.target_name][0]
                    if cand_sym.file_path != ref.source_file:
                        target_file = cand_sym.file_path
                        conf = ConfidenceLevel.INFERRED

            resolved_refs.append(ref.model_copy(update={"target_file": target_file, "confidence": conf}))

            if target_file and target_file != ref.source_file:
                edge_kind = "inherits" if ref.ref_kind == "inherit" else "calls"
                key = (ref.source_file, target_file, edge_kind, conf)
                edge_lines[key].add(ref.line_number)
                edge_evidence.setdefault(key, f"{ref.ref_kind} {ref.target_name}")

        edges: list[DependencyEdge] = []
        for (src, dst, kind, conf), lines in sorted(edge_lines.items()):
            edges.append(
                DependencyEdge(
                    source=src,
                    target=dst,
                    edge_kind=kind,
                    confidence=conf,
                    line_numbers=sorted(lines),
                    evidence=edge_evidence[(src, dst, kind, conf)],
                )
            )

        cycles = self.detect_import_cycles(file_paths, edges)
        return resolved_imports, resolved_refs, edges, cycles

    @staticmethod
    def build_graph(nodes: set[str] | list[str], edges: list[DependencyEdge]) -> nx.DiGraph:
        graph = nx.DiGraph()
        for n in nodes:
            graph.add_node(n)
        for edge in edges:
            graph.add_edge(
                edge.source,
                edge.target,
                edge_kind=edge.edge_kind,
                confidence=edge.confidence.value,
                line_numbers=edge.line_numbers,
                evidence=edge.evidence,
            )
        return graph

    @staticmethod
    def detect_import_cycles(nodes: set[str], edges: list[DependencyEdge], *, max_cycles: int = 25) -> list[list[str]]:
        import_edges = [e for e in edges if e.edge_kind == "imports"]
        graph = DependencyAnalyzer.build_graph(nodes, import_edges)
        cycles: list[list[str]] = []
        # Analyze strongly connected components first so huge acyclic repos stay instant
        for scc in nx.strongly_connected_components(graph):
            if len(scc) < 2:
                continue
            sub = graph.subgraph(scc)
            for cyc in nx.simple_cycles(sub):
                cycles.append(list(cyc))
                if len(cycles) >= max_cycles:
                    return cycles
        return cycles
