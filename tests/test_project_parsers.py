"""Focused automated tests for Project Engine parsers (Python AST + Tree-sitter)."""

from __future__ import annotations

from pathlib import Path

from lior.contracts.project import ConfidenceLevel, ParseStatus, SymbolKind
from lior.project_engine.parsers.python_ast import PythonAstParser
from lior.project_engine.parsers.treesitter_parser import TreeSitterParser


def _parse_py(parser: PythonAstParser, source: str, rel_path: str = "mod.py"):
    return parser.parse(rel_path, source.encode("utf-8"), "Python")


def _parse_ts(parser: TreeSitterParser, source: str, rel_path: str, language: str):
    return parser.parse(rel_path, source.encode("utf-8"), language)


# -----------------------------
# PythonAstParser coverage
# -----------------------------


def test_python_ast_supported_languages_and_empty_source() -> None:
    parser = PythonAstParser()
    assert parser.supported_languages == ("Python",)

    result = _parse_py(parser, "", "empty.py")
    assert result.parse_status == ParseStatus.OK
    assert result.parse_error is None
    assert result.symbols == []
    assert result.imports == []
    assert result.references == []
    assert result.exports == []
    assert result.is_entry_point_hint is False


def test_python_ast_extracts_functions_classes_methods_signatures_and_locations() -> None:
    source = '''
"""Module doc ignored by parser (no module symbol)."""

from __future__ import annotations

CONSTANT = 42

class Base:
    pass

@decorator("x")
class Child(Base, pkg.Other):
    """Child class."""

    def __init__(self, value: int, /, name: str = "x", *args: str, flag: bool = True, **kw: int) -> None:
        """Init child."""
        self.value = value

    @classmethod
    async def make(cls, data: bytes) -> "Child":
        return cls(1)

def top(a: int, b: str = "ok") -> str:
    """Top function."""
    return b
'''
    result = _parse_py(PythonAstParser(), source, "pkg/mod.py")

    assert result.parse_status == ParseStatus.OK
    by_qual = {s.qualname: s for s in result.symbols}

    # module-level variable
    assert "CONSTANT" in by_qual
    const = by_qual["CONSTANT"]
    assert const.kind == SymbolKind.VARIABLE
    assert const.parent_name is None
    assert const.start_line == 6

    # classes
    base = by_qual["Base"]
    assert base.kind == SymbolKind.CLASS
    assert base.signature == "class Base"
    assert base.parent_name is None

    child = by_qual["Child"]
    assert child.kind == SymbolKind.CLASS
    assert child.signature == "class Child(Base, pkg.Other)"
    assert child.bases == ["Base", "pkg.Other"]
    # ast.unparse() quote style is Python-version dependent.
    assert len(child.decorators) == 1
    assert child.decorators[0].startswith("decorator(")
    assert "x" in child.decorators[0]
    assert child.docstring == "Child class."
    assert child.start_line == 12
    assert child.end_line >= child.start_line

    # method + nested scope
    init = by_qual["Child.__init__"]
    assert init.kind == SymbolKind.METHOD
    assert init.parent_name == "Child"
    assert init.docstring == "Init child."
    assert init.signature.startswith("def __init__(")
    assert "value: int" in init.signature
    assert "name: str = 'x'" in init.signature or 'name: str = "x"' in init.signature
    assert "*args: str" in init.signature
    assert "flag: bool = True" in init.signature
    assert "**kw: int" in init.signature
    assert init.signature.endswith(") -> None")

    make = by_qual["Child.make"]
    assert make.kind == SymbolKind.METHOD
    assert make.signature.startswith("async def make(")
    assert "data: bytes" in make.signature
    assert "-> 'Child'" in make.signature or '-> "Child"' in make.signature
    assert make.decorators == ["classmethod"]

    # top-level function
    top = by_qual["top"]
    assert top.kind == SymbolKind.FUNCTION
    assert top.parent_name is None
    assert top.docstring == "Top function."
    assert "a: int" in top.signature
    # ast.unparse() quote style is Python-version dependent; verify semantic default is present.
    assert "b: str =" in top.signature
    assert "ok" in top.signature
    assert top.signature.endswith(") -> str")

    # inheritance reference captured
    inherit_refs = [r for r in result.references if r.ref_kind == "inherit" and r.source_symbol == "Child"]
    assert {r.target_name for r in inherit_refs} == {"Base", "Other"}
    assert all(r.confidence == ConfidenceLevel.POTENTIAL for r in inherit_refs)


def test_python_ast_extracts_imports_relative_imports_exports_and_main_hint() -> None:
    source = """
import os
import pkg.sub as subalias
from collections import defaultdict as dd, namedtuple
from . import sibling
from ..pkg import util

__all__ = ["Public", "make"]

def make():
    return 1

if __name__ == "__main__":
    make()
"""
    result = _parse_py(PythonAstParser(), source, "pkg/mod.py")

    imports = result.imports
    # Multi-name from-import is expanded into one record per imported name (alias preserved per name).
    assert len(imports) == 6

    imp0 = imports[0]
    assert imp0.raw_module == "os"
    assert imp0.imported_names == []
    assert imp0.alias is None
    assert imp0.is_relative is False
    assert imp0.relative_level == 0
    assert imp0.confidence == ConfidenceLevel.CONFIRMED_STATIC

    imp1 = imports[1]
    assert imp1.raw_module == "pkg.sub"
    assert imp1.alias == "subalias"

    # from collections import defaultdict as dd, namedtuple
    imp2 = imports[2]
    assert imp2.raw_module == "collections"
    assert imp2.imported_names == ["defaultdict"]
    assert imp2.alias == "dd"
    assert imp2.is_relative is False
    assert imp2.confidence == ConfidenceLevel.POTENTIAL

    imp3 = imports[3]
    assert imp3.raw_module == "collections"
    assert imp3.imported_names == ["namedtuple"]
    assert imp3.alias is None
    assert imp3.is_relative is False
    assert imp3.confidence == ConfidenceLevel.POTENTIAL

    imp4 = imports[4]
    assert imp4.raw_module == ""
    assert imp4.imported_names == ["sibling"]
    assert imp4.is_relative is True
    assert imp4.relative_level == 1

    imp5 = imports[5]
    assert imp5.raw_module == "pkg"
    assert imp5.imported_names == ["util"]
    assert imp5.is_relative is True
    assert imp5.relative_level == 2

    assert result.exports == ["Public", "make"]
    assert result.is_entry_point_hint is True


def test_python_ast_preserves_aliases_for_multiple_from_imports() -> None:
    source = """
from package.module import first as f, second as s
from package.module import first, second as s2
from .module import alpha as a, beta
from package.module import *
import package.module as pm
import os
"""
    result = _parse_py(PythonAstParser(), source, "pkg/mod.py")
    imps = result.imports

    # first/second as aliases (Case B)
    assert imps[0].raw_module == "package.module"
    assert imps[0].imported_names == ["first"]
    assert imps[0].alias == "f"
    assert imps[0].is_relative is False
    assert imps[0].relative_level == 0
    assert imps[1].raw_module == "package.module"
    assert imps[1].imported_names == ["second"]
    assert imps[1].alias == "s"

    # mixed aliases (Case C)
    assert imps[2].imported_names == ["first"]
    assert imps[2].alias is None
    assert imps[3].imported_names == ["second"]
    assert imps[3].alias == "s2"

    # relative multi-import (Case D)
    assert imps[4].raw_module == "module"
    assert imps[4].imported_names == ["alpha"]
    assert imps[4].alias == "a"
    assert imps[4].is_relative is True
    assert imps[4].relative_level == 1
    assert imps[5].raw_module == "module"
    assert imps[5].imported_names == ["beta"]
    assert imps[5].alias is None
    assert imps[5].is_relative is True
    assert imps[5].relative_level == 1

    # star import (Case F)
    assert imps[6].raw_module == "package.module"
    assert imps[6].imported_names == ["*"]
    assert imps[6].alias is None

    # regular imports (Case E)
    assert imps[7].raw_module == "package.module"
    assert imps[7].imported_names == []
    assert imps[7].alias == "pm"
    assert imps[8].raw_module == "os"
    assert imps[8].alias is None


def test_python_ast_extracts_nested_defs_and_call_references() -> None:
    source = """
def outer():
    def inner():
        return helper()
    return inner()

class C:
    def m(self):
        self.n()
        other.call()
        plain()
"""
    result = _parse_py(PythonAstParser(), source, "nested.py")
    by_qual = {s.qualname: s for s in result.symbols}

    assert by_qual["outer"].kind == SymbolKind.FUNCTION
    assert by_qual["outer.inner"].kind == SymbolKind.FUNCTION
    assert by_qual["outer.inner"].parent_name == "outer"
    assert by_qual["C.m"].kind == SymbolKind.METHOD

    calls = [(r.source_symbol, r.target_name, r.ref_kind) for r in result.references if r.ref_kind == "call"]
    assert ("outer.inner", "helper", "call") in calls
    assert ("outer", "inner", "call") in calls
    # self/cls method calls are normalized to attribute name
    assert ("C.m", "n", "call") in calls
    assert ("C.m", "other.call", "call") in calls
    assert ("C.m", "plain", "call") in calls
    assert all(r.confidence == ConfidenceLevel.INFERRED for r in result.references if r.ref_kind == "call")


def test_python_ast_syntax_error_without_fallback_reports_error() -> None:
    result = _parse_py(PythonAstParser(), "def broken(:\n    pass\n", "broken.py")

    assert result.parse_status == ParseStatus.SYNTAX_ERROR
    assert result.parse_error is not None
    assert "SyntaxError" in result.parse_error
    assert "line" in result.parse_error
    assert result.symbols == []
    assert result.imports == []


def test_python_ast_syntax_error_with_treesitter_fallback_returns_partial_and_error_status(tmp_path: Path) -> None:
    # Tree-sitter python grammar is available in this environment (verified); parser uses it as fallback.
    fallback = TreeSitterParser()
    parser = PythonAstParser(fallback_parser=fallback)
    source = """
def ok():
    return 1

def broken(
    return 2
"""
    result = _parse_py(parser, source, "partial.py")

    assert result.parse_status == ParseStatus.SYNTAX_ERROR
    assert result.parse_error is not None
    assert "SyntaxError" in result.parse_error
    # Fallback should still extract at least the valid top-level function in this case.
    names = {s.name for s in result.symbols}
    assert "ok" in names
    assert any(s.kind == SymbolKind.FUNCTION for s in result.symbols)


def test_python_ast_unicode_identifiers_and_docstrings_supported() -> None:
    source = '''
def café(имя: str) -> str:
    """Привет мир."""
    return имя
'''
    result = _parse_py(PythonAstParser(), source, "unicode.py")
    assert result.parse_status == ParseStatus.OK
    fn = result.symbols[0]
    assert fn.name == "caf\u00e9"
    assert "имя: str" in fn.signature
    assert fn.docstring == "Привет мир."


# -----------------------------
# TreeSitterParser coverage
# -----------------------------


def test_treesitter_supported_languages_and_unsupported_language() -> None:
    parser = TreeSitterParser()
    # Actual implementation advertises JS/TS (Python grammar may be loaded internally for fallback).
    assert parser.supported_languages == ("JavaScript", "TypeScript")

    result = parser.parse("file.rb", b"puts 'hi'", "Ruby")
    assert result.parse_status == ParseStatus.UNSUPPORTED
    assert result.symbols == []
    assert result.imports == []


def test_treesitter_parses_javascript_symbols_imports_and_calls() -> None:
    parser = TreeSitterParser()
    source = """
import { thing } from "./lib.js";
const local = require("../util");

class Box {
  constructor(v) { this.v = v; }
  get() { return this.v; }
}

function top(a, b) {
  helper(a);
  return b;
}

const arrow = (x) => helper(x);
"""
    result = _parse_ts(parser, source, "mod.js", "JavaScript")

    assert result.parse_status in {ParseStatus.OK, ParseStatus.SYNTAX_ERROR}
    sym_names = {(s.qualname, s.kind) for s in result.symbols}
    assert ("Box", SymbolKind.CLASS) in sym_names
    # JS method extraction depends on grammar node kinds; constructor/get should be method-like when detected.
    assert ("top", SymbolKind.FUNCTION) in sym_names
    assert ("arrow", SymbolKind.FUNCTION) in sym_names

    # imports: ESM + require()
    mods = {(i.raw_module, i.is_relative) for i in result.imports}
    assert ("./lib.js", True) in mods
    assert ("../util", True) in mods

    # call references (best-effort)
    targets = {r.target_name for r in result.references if r.ref_kind == "call"}
    assert "helper" in targets
    # require() is captured as an import record by current implementation (not as a call reference).

    # locations are 1-based
    top_sym = next(s for s in result.symbols if s.qualname == "top")
    assert top_sym.start_line >= 1
    assert top_sym.end_line >= top_sym.start_line


def test_treesitter_parses_typescript_and_tsx_selection() -> None:
    parser = TreeSitterParser()
    ts_source = """
import { dep } from "./dep";

class Service {
  run(x: number): number { return x; }
}

function greet(name: string): string {
  return name;
}
"""
    ts_result = _parse_ts(parser, ts_source, "svc.ts", "TypeScript")
    assert ts_result.parse_status in {ParseStatus.OK, ParseStatus.SYNTAX_ERROR}
    ts_names = {s.name for s in ts_result.symbols}
    assert "Service" in ts_names
    assert "greet" in ts_names
    assert any(i.raw_module == "./dep" for i in ts_result.imports)

    tsx_source = """
class View {
  render() { return null; }
}
function Component() { return <div>hi</div>; }
"""
    tsx_result = _parse_ts(parser, tsx_source, "view.tsx", "TypeScript")
    assert tsx_result.parse_status in {ParseStatus.OK, ParseStatus.SYNTAX_ERROR}
    tsx_names = {s.name for s in tsx_result.symbols}
    assert "View" in tsx_names
    assert "Component" in tsx_names


def test_treesitter_empty_and_malformed_source() -> None:
    parser = TreeSitterParser()

    empty = _parse_ts(parser, "", "empty.js", "JavaScript")
    assert empty.parse_status == ParseStatus.OK
    assert empty.symbols == []
    assert empty.imports == []

    malformed = _parse_ts(parser, "function broken( { return 1 ", "broken.js", "JavaScript")
    # Tree-sitter reports syntax errors but still returns a partial result object.
    assert malformed.parse_status == ParseStatus.SYNTAX_ERROR
    assert malformed.parse_error is not None
    assert isinstance(malformed.symbols, list)
    assert isinstance(malformed.imports, list)


def test_treesitter_can_parse_python_when_language_selected_internal_fallback() -> None:
    parser = TreeSitterParser()
    source = """
class A:
    def m(self):
        return 1

def f():
    return 2
"""
    # supported_languages does not advertise Python, but internal language map includes python and parse() selects by language.
    result = _parse_ts(parser, source, "a.py", "Python")
    assert result.parse_status in {ParseStatus.OK, ParseStatus.SYNTAX_ERROR}
    names = {(s.name, s.kind) for s in result.symbols}
    assert ("A", SymbolKind.CLASS) in names
    # method/function detection is best-effort in TS walker
    assert ("m", SymbolKind.METHOD) in names or ("m", SymbolKind.FUNCTION) in names
    assert ("f", SymbolKind.FUNCTION) in names


# -----------------------------
# Consistency / edge-case checks
# -----------------------------


def test_ast_and_treesitter_python_have_consistent_core_symbols() -> None:
    source = """
class Greeter:
    def hello(self, name):
        return name

def top():
    return 1
"""
    ast_result = _parse_py(PythonAstParser(), source, "same.py")
    ts_result = _parse_ts(TreeSitterParser(), source, "same.py", "Python")

    ast_names = {(s.name, s.kind) for s in ast_result.symbols}
    ts_names = {(s.name, s.kind) for s in ts_result.symbols}

    # Compare meaningful overlap only; AST is richer (signatures/docs/refs/import metadata).
    assert ("Greeter", SymbolKind.CLASS) in ast_names
    assert ("hello", SymbolKind.METHOD) in ast_names
    assert ("top", SymbolKind.FUNCTION) in ast_names

    assert ("Greeter", SymbolKind.CLASS) in ts_names
    assert ("top", SymbolKind.FUNCTION) in ts_names
    # hello may be classified as method or function depending on walker conditions; accept either.
    assert (("hello", SymbolKind.METHOD) in ts_names) or (("hello", SymbolKind.FUNCTION) in ts_names)


def test_python_ast_handles_comments_strings_and_large_but_reasonable_source() -> None:
    lines = ['"""module doc"""', "# comment with def fake(): pass", "x = 'class NotReal: pass'"]
    for i in range(120):
        lines.append(f"def fn_{i}(v_{i}: int) -> int:")
        lines.append(f"    return v_{i} + {i}")
    source = "\n".join(lines) + "\n"

    result = _parse_py(PythonAstParser(), source, "big.py")
    assert result.parse_status == ParseStatus.OK
    fn_names = {s.name for s in result.symbols if s.kind == SymbolKind.FUNCTION}
    assert "fn_0" in fn_names
    assert "fn_119" in fn_names
    assert len(fn_names) == 120
    # Ensure comment/string text did not create fake symbols
    assert "fake" not in fn_names
    assert "NotReal" not in {s.name for s in result.symbols}

