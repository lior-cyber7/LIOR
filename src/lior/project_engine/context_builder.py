"""Builds bounded, evidence-cited project context packets for AI Q&A."""

from __future__ import annotations

import re
from pathlib import Path

from lior.contracts.project import ProjectContextPacket
from lior.project_engine.index import ProjectIndex

TOKEN_RE = re.compile(r"[A-Za-z0-9_./\\-]{3,}")
STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "this",
        "that",
        "with",
        "what",
        "does",
        "how",
        "are",
        "where",
        "which",
        "when",
        "why",
        "from",
        "into",
        "about",
        "explain",
        "project",
        "codebase",
        "file",
        "module",
        "function",
        "class",
    }
)

SECTION_OVERVIEW = "=== [VERIFIED STATIC OVERVIEW] ==="
SECTION_MATCHES = "=== [VERIFIED SEARCH MATCHES] ==="
SECTION_EDGES = "=== [VERIFIED STATIC DEPENDENCIES] ==="
SECTION_EXCERPTS = "=== [VERIFIED SOURCE EXCERPTS] ==="
SECTION_GROUNDING = "=== [GROUNDING RULES FOR ASSISTANT] ==="

TRUNCATION_MARKER = "... [truncated for context budget]"
LINE_CLIP_MARKER = " ...[line clipped]"
MAX_EXCERPT_LINES = 70
MAX_LINE_CHARS = 180
MAX_EXCERPT_FILES = 6
MAX_HIT_LINES = 24
MAX_EDGE_LINES = 25

GROUNDING_FULL = [
    "1. Only state file paths, symbol names, line numbers, and edges present above as verified.",
    "2. Clearly label static facts vs inferred/AI explanations (e.g., 'Verified from index:' vs 'Explanation / Note:').",
    "3. Static analysis cannot prove dynamic runtime behavior; state uncertainty honestly if evidence is missing.",
]
GROUNDING_COMPACT = [
    "Cite only verified paths/symbols/lines above; label AI explanations as inferred."
]


def _clip_line(text: object, limit: int = MAX_LINE_CHARS) -> str:
    """Keep a single line bounded without relying on external tokenizers."""
    clean = str(text).replace("\r", "").replace("\t", "    ")
    if len(clean) <= limit:
        return clean
    if limit <= 0:
        return ""
    if limit <= len(LINE_CLIP_MARKER):
        return clean[:limit]
    return clean[: limit - len(LINE_CLIP_MARKER)] + LINE_CLIP_MARKER


def _fit_lines(lines: list[str], limit: int) -> list[str]:
    """Fit whole lines into a budget, adding an explicit marker when content is omitted."""
    if limit <= 0:
        return []
    fitted: list[str] = []
    used = 0
    for raw in lines:
        line = _clip_line(raw)
        cost = len(line) + (1 if fitted else 0)
        if used + cost <= limit:
            fitted.append(line)
            used += cost
            continue
        remaining = limit - used - (1 if fitted else 0)
        if remaining > 0:
            marker = (
                TRUNCATION_MARKER
                if remaining >= len(TRUNCATION_MARKER)
                else TRUNCATION_MARKER[:remaining]
            )
            fitted.append(marker)
        break
    return fitted


class _BudgetAssembler:
    """Accumulates complete sections without ever exceeding a character budget."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.parts: list[str] = []
        self.used = 0

    def available(self, reserve: int = 0) -> int:
        separator = 2 if self.parts else 0
        return self.limit - self.used - separator - reserve

    def add(self, title: str, lines: list[str], *, reserve: int = 0) -> list[str]:
        available = self.available(reserve)
        if available <= 0:
            return []
        fitted = _fit_lines([title, *lines], available)
        if not fitted:
            return []
        text = "\n".join(fitted)
        if self.parts:
            text = "\n\n" + text
        if self.used + len(text) > self.limit:
            return []
        self.parts.append(text)
        self.used += len(text)
        return fitted

    def render(self) -> str:
        return "".join(self.parts)


class ProjectContextBuilder:
    """Retrieves relevant indexed metadata, edges, and excerpts within a strict char budget."""

    def build_context(
        self,
        query: str,
        index: ProjectIndex,
        root_path: Path,
        *,
        max_chars: int = 12000,
    ) -> ProjectContextPacket:
        overview = index.get_overview()
        if overview is None:
            raise ValueError("No project overview is indexed.")

        limit = max(0, int(max_chars))
        terms = [
            token
            for token in TOKEN_RE.findall(query)
            if token.lower() not in STOPWORDS
        ][:6]
        deduped_terms: list[str] = []
        seen_terms: set[str] = set()
        for term in terms:
            key = term.lower()
            if key not in seen_terms:
                seen_terms.add(key)
                deduped_terms.append(term)
        terms = deduped_terms

        overview_lines = self._overview_lines(overview)

        hit_lines: list[str] = []
        candidate_files: list[str] = []
        seen_files: set[str] = set()
        matched_terms_by_file: dict[str, list[str]] = {}
        seen_hits: set[str] = set()
        for term in terms:
            hits = index.search(term, mode="all", root_path=root_path, limit=12)
            for hit in hits:
                line = (
                    f"- [{hit.kind} | {hit.confidence.value}] "
                    f"{hit.file_path}:{hit.line_number} — {hit.snippet}"
                )
                if line not in seen_hits:
                    seen_hits.add(line)
                    hit_lines.append(line)
                if hit.file_path not in seen_files:
                    seen_files.add(hit.file_path)
                    candidate_files.append(hit.file_path)
                file_terms = matched_terms_by_file.setdefault(hit.file_path, [])
                if term not in file_terms:
                    file_terms.append(term)

        if not candidate_files:
            indexed = index.list_files()
            indexed_paths = {f.rel_path for f in indexed}
            for ep in overview.entry_points[:4]:
                clean_ep = ep.split(" ")[0]
                if clean_ep in indexed_paths and clean_ep not in seen_files:
                    seen_files.add(clean_ep)
                    candidate_files.append(clean_ep)
            for entry in indexed[:6]:
                if not entry.is_test and entry.rel_path not in seen_files:
                    seen_files.add(entry.rel_path)
                    candidate_files.append(entry.rel_path)

        match_lines = list(hit_lines[:MAX_HIT_LINES])
        if match_lines:
            match_lines.append(
                "Paths above are search evidence; cited_files includes only files with included source excerpts."
            )

        all_edges = index.list_edges()
        relevant_edges = [
            edge for edge in all_edges if edge.source in seen_files or edge.target in seen_files
        ][:MAX_EDGE_LINES]
        edge_lines = [
            f"- {edge.source} --({edge.edge_kind}, {edge.confidence.value})--> {edge.target} "
            f"[lines: {', '.join(map(str, edge.line_numbers[:5]))}]"
            for edge in relevant_edges
        ]

        grounding_lines = GROUNDING_COMPACT if limit < 400 else GROUNDING_FULL
        grounding_cost = len("\n".join([SECTION_GROUNDING, *grounding_lines])) + 2
        grounding_reserve = min(grounding_cost, limit // 3)

        assembler = _BudgetAssembler(limit)
        assembler.add(SECTION_OVERVIEW, overview_lines, reserve=grounding_reserve)
        if match_lines:
            assembler.add(SECTION_MATCHES, match_lines, reserve=grounding_reserve)
        if edge_lines:
            assembler.add(SECTION_EDGES, edge_lines, reserve=grounding_reserve)

        cited_files: list[str] = []
        excerpt_lines: list[str] = []
        omitted_excerpts = False
        section_header_cost = len(SECTION_EXCERPTS) + 1
        excerpt_budget = assembler.available(grounding_reserve + section_header_cost)
        for rel in candidate_files[:MAX_EXCERPT_FILES]:
            excerpt = index.read_indexed_excerpt(root_path, rel, 1, MAX_EXCERPT_LINES)
            if not excerpt:
                omitted_excerpts = True
                continue
            syms = index.get_file_symbols(rel)
            sym_summary = ", ".join(
                f"{sym.qualname}@L{sym.start_line}" for sym in syms[:12]
            ) or "no symbols extracted"
            header = _clip_line(f"--- File: {rel} (Symbols: {sym_summary}) ---")
            separator_cost = 2 if excerpt_lines else 0
            body_budget = excerpt_budget - separator_cost - len(header) - 1
            if body_budget <= 0:
                omitted_excerpts = True
                continue
            body = _fit_lines(excerpt.splitlines(), body_budget)
            if not body or (len(body) == 1 and body[0].startswith(TRUNCATION_MARKER)):
                omitted_excerpts = True
                continue
            cost = separator_cost + len(header) + 1 + len("\n".join(body))
            if cost > excerpt_budget:
                omitted_excerpts = True
                continue
            excerpt_budget -= cost
            if excerpt_lines:
                excerpt_lines.append("")
            excerpt_lines.append(header)
            excerpt_lines.extend(body)
            cited_files.append(rel)

        if excerpt_lines:
            if omitted_excerpts:
                marker_cost = 3 + len(TRUNCATION_MARKER)
                if marker_cost <= excerpt_budget:
                    excerpt_lines.append("")
                    excerpt_lines.append(TRUNCATION_MARKER)
            assembler.add(SECTION_EXCERPTS, excerpt_lines, reserve=grounding_reserve)
        elif omitted_excerpts:
            assembler.add(
                "=== [CONTEXT TRUNCATED] ===",
                [TRUNCATION_MARKER],
                reserve=grounding_reserve,
            )

        assembler.add(SECTION_GROUNDING, grounding_lines)
        text = assembler.render()

        return ProjectContextPacket(
            project_name=overview.name,
            root_path=str(root_path),
            context_text=text,
            cited_files=cited_files,
            char_count=len(text),
        )

    @staticmethod
    def _overview_lines(overview) -> list[str]:
        langs = ", ".join(f"{k} ({v})" for k, v in overview.languages.items()) or "None"
        frameworks = ", ".join(overview.frameworks) or "None detected"
        entries = ", ".join(overview.entry_points[:10]) or "None detected"
        manifests = ", ".join(overview.dependency_manifests[:10]) or "None detected"
        return [
            f"Project: {overview.name}",
            f"Indexed Files: {overview.indexed_files} (Skipped: {overview.skipped_files}, "
            f"Excluded secret files: {overview.excluded_secret_files})",
            f"Languages: {langs}",
            f"Frameworks / Libraries (from manifests): {frameworks}",
            f"Entry Points: {entries}",
            f"Manifests: {manifests}",
            f"Dependency Edges: {overview.edge_count} | Import Cycles: {overview.cycle_count}",
        ]
