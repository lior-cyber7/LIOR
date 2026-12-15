"""Shared contracts, models, and protocols for Phase 2 Project Intelligence."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field


class ConfidenceLevel(StrEnum):
    """Distinguishes proven static relationships from heuristics."""

    CONFIRMED_STATIC = "confirmed_static"
    POTENTIAL = "potential"
    INFERRED = "inferred"


class SymbolKind(StrEnum):
    MODULE = "module"
    CLASS = "class"
    FUNCTION = "function"
    METHOD = "method"
    VARIABLE = "variable"
    IMPORT = "import"
    EXPORT = "export"


class ParseStatus(StrEnum):
    OK = "ok"
    SYNTAX_ERROR = "syntax_error"
    UNSUPPORTED = "unsupported"
    SKIPPED = "skipped"


class FileEntry(BaseModel):
    """Metadata for a single scanned workspace file."""

    rel_path: str
    language: str
    size_bytes: int
    sha256: str
    mtime_ns: int
    line_count: int = 0
    is_entry_point: bool = False
    is_config: bool = False
    is_test: bool = False
    parse_status: ParseStatus = ParseStatus.OK
    parse_error: str | None = None


class SymbolRecord(BaseModel):
    """Statically extracted code symbol with exact source location."""

    file_path: str
    name: str
    qualname: str
    kind: SymbolKind
    signature: str = ""
    start_line: int
    end_line: int
    parent_name: str | None = None
    decorators: list[str] = Field(default_factory=list)
    bases: list[str] = Field(default_factory=list)
    docstring: str | None = None


class ImportRecord(BaseModel):
    """Statically extracted import or require statement."""

    source_file: str
    raw_module: str
    imported_names: list[str] = Field(default_factory=list)
    alias: str | None = None
    line_number: int
    is_relative: bool = False
    relative_level: int = 0
    resolved_file: str | None = None
    confidence: ConfidenceLevel = ConfidenceLevel.POTENTIAL


class ReferenceRecord(BaseModel):
    """Statically detected call, inheritance, or symbol reference."""

    source_file: str
    source_symbol: str
    target_name: str
    target_file: str | None = None
    line_number: int
    ref_kind: str = "call"  # "call" | "inherit" | "reference"
    confidence: ConfidenceLevel = ConfidenceLevel.INFERRED


class DependencyEdge(BaseModel):
    """Directed dependency edge between two indexed project files or symbols."""

    source: str
    target: str
    edge_kind: str  # "imports" | "calls" | "inherits"
    confidence: ConfidenceLevel
    line_numbers: list[int] = Field(default_factory=list)
    evidence: str = ""


class ProjectOverview(BaseModel):
    """Structured summary of an indexed local repository."""

    project_id: str
    root_path: str
    name: str
    scanned_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    total_files: int = 0
    indexed_files: int = 0
    skipped_files: int = 0
    excluded_secret_files: int = 0
    languages: dict[str, int] = Field(default_factory=dict)
    frameworks: list[str] = Field(default_factory=list)
    entry_points: list[str] = Field(default_factory=list)
    config_files: list[str] = Field(default_factory=list)
    dependency_manifests: list[str] = Field(default_factory=list)
    test_files: list[str] = Field(default_factory=list)
    symbol_counts: dict[str, int] = Field(default_factory=dict)
    edge_count: int = 0
    cycle_count: int = 0
    cycles: list[list[str]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class SearchResult(BaseModel):
    """Search hit returned by ProjectIndex."""

    kind: str  # "file" | "symbol" | "text" | "import" | "reference"
    file_path: str
    line_number: int = 1
    symbol_name: str = ""
    qualname: str = ""
    signature: str = ""
    snippet: str = ""
    confidence: ConfidenceLevel = ConfidenceLevel.CONFIRMED_STATIC


@dataclass(slots=True)
class ParsedFileResult:
    """Output produced by a LanguageParser for one source file."""

    symbols: list[SymbolRecord] = field(default_factory=list)
    imports: list[ImportRecord] = field(default_factory=list)
    references: list[ReferenceRecord] = field(default_factory=list)
    exports: list[str] = field(default_factory=list)
    is_entry_point_hint: bool = False
    parse_status: ParseStatus = ParseStatus.OK
    parse_error: str | None = None


@runtime_checkable
class LanguageParser(Protocol):
    """Protocol for modular static language parsers."""

    @property
    def supported_languages(self) -> tuple[str, ...]: ...

    def parse(self, rel_path: str, source: bytes, language: str) -> ParsedFileResult: ...


@dataclass(frozen=True, slots=True)
class ProjectContextPacket:
    """Bounded, cited repository context assembled for AI Q&A."""

    project_name: str
    root_path: str
    context_text: str
    cited_files: list[str]
    char_count: int
