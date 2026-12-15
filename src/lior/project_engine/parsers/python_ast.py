"""Python static parser built on the standard-library ast module."""

from __future__ import annotations

import ast

from lior.contracts.project import (
    ConfidenceLevel,
    ImportRecord,
    ParsedFileResult,
    ParseStatus,
    ReferenceRecord,
    SymbolKind,
    SymbolRecord,
)


def _format_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    prefix = "async def " if isinstance(node, ast.AsyncFunctionDef) else "def "
    args = node.args
    parts: list[str] = []

    pos_args = list(args.posonlyargs) + list(args.args)
    defaults_offset = len(pos_args) - len(args.defaults)
    for idx, arg in enumerate(pos_args):
        if idx == len(args.posonlyargs) and args.posonlyargs:
            parts.append("/")
        text = arg.arg
        if arg.annotation is not None:
            text += f": {ast.unparse(arg.annotation)}"
        default_idx = idx - defaults_offset
        if 0 <= default_idx < len(args.defaults):
            text += f" = {ast.unparse(args.defaults[default_idx])}"
        parts.append(text)

    if args.vararg is not None:
        v = f"*{args.vararg.arg}"
        if args.vararg.annotation is not None:
            v += f": {ast.unparse(args.vararg.annotation)}"
        parts.append(v)
    elif args.kwonlyargs:
        parts.append("*")

    for kw_arg, kw_default in zip(args.kwonlyargs, args.kw_defaults, strict=False):
        text = kw_arg.arg
        if kw_arg.annotation is not None:
            text += f": {ast.unparse(kw_arg.annotation)}"
        if kw_default is not None:
            text += f" = {ast.unparse(kw_default)}"
        parts.append(text)

    if args.kwarg is not None:
        k = f"**{args.kwarg.arg}"
        if args.kwarg.annotation is not None:
            k += f": {ast.unparse(args.kwarg.annotation)}"
        parts.append(k)

    ret = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
    return f"{prefix}{node.name}({', '.join(parts)}){ret}"


def _doc_summary(node: ast.AST) -> str | None:
    if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
        return None
    doc = ast.get_docstring(node, clean=True)
    if not doc:
        return None
    first_line = doc.splitlines()[0].strip()
    return first_line[:240] if first_line else None


class _PythonAstVisitor(ast.NodeVisitor):
    """Collects symbols, imports, inheritance, exports, and call references."""

    def __init__(self, rel_path: str) -> None:
        self.rel_path = rel_path
        self.result = ParsedFileResult()
        self._scope_stack: list[str] = []
        self._class_stack: list[str] = []

    def _current_scope(self) -> str:
        return ".".join(self._scope_stack) if self._scope_stack else "<module>"

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.result.imports.append(
                ImportRecord(
                    source_file=self.rel_path,
                    raw_module=alias.name,
                    imported_names=[],
                    alias=alias.asname,
                    line_number=node.lineno,
                    is_relative=False,
                    relative_level=0,
                    confidence=ConfidenceLevel.CONFIRMED_STATIC,
                )
            )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            self.result.imports.append(
                ImportRecord(
                    source_file=self.rel_path,
                    raw_module=node.module or "",
                    imported_names=[alias.name],
                    alias=alias.asname,
                    line_number=node.lineno,
                    is_relative=node.level > 0,
                    relative_level=node.level,
                    confidence=ConfidenceLevel.POTENTIAL,
                )
            )

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        bases = [ast.unparse(b) for b in node.bases]
        decorators = [ast.unparse(d) for d in node.decorator_list]
        qualname = ".".join([*self._scope_stack, node.name])
        parent = self._scope_stack[-1] if self._scope_stack else None

        self.result.symbols.append(
            SymbolRecord(
                file_path=self.rel_path,
                name=node.name,
                qualname=qualname,
                kind=SymbolKind.CLASS,
                signature=f"class {node.name}({', '.join(bases)})" if bases else f"class {node.name}",
                start_line=node.lineno,
                end_line=node.end_lineno or node.lineno,
                parent_name=parent,
                decorators=decorators,
                bases=bases,
                docstring=_doc_summary(node),
            )
        )

        for base in bases:
            self.result.references.append(
                ReferenceRecord(
                    source_file=self.rel_path,
                    source_symbol=qualname,
                    target_name=base.split(".")[-1],
                    line_number=node.lineno,
                    ref_kind="inherit",
                    confidence=ConfidenceLevel.POTENTIAL,
                )
            )

        self._scope_stack.append(node.name)
        self._class_stack.append(node.name)
        self.generic_visit(node)
        self._class_stack.pop()
        self._scope_stack.pop()

    def _visit_func(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        decorators = [ast.unparse(d) for d in node.decorator_list]
        is_method = bool(self._class_stack) and (
            not self._scope_stack or self._scope_stack[-1] == self._class_stack[-1]
        )
        qualname = ".".join([*self._scope_stack, node.name])
        parent = self._scope_stack[-1] if self._scope_stack else None

        self.result.symbols.append(
            SymbolRecord(
                file_path=self.rel_path,
                name=node.name,
                qualname=qualname,
                kind=SymbolKind.METHOD if is_method else SymbolKind.FUNCTION,
                signature=_format_signature(node),
                start_line=node.lineno,
                end_line=node.end_lineno or node.lineno,
                parent_name=parent,
                decorators=decorators,
                docstring=_doc_summary(node),
            )
        )

        self._scope_stack.append(node.name)
        self.generic_visit(node)
        self._scope_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_func(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_func(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        if not self._scope_stack:
            for target in node.targets:
                if isinstance(target, ast.Name):
                    if target.id == "__all__" and isinstance(node.value, (ast.List, ast.Tuple)):
                        for elt in node.value.elts:
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                self.result.exports.append(elt.value)
                    self.result.symbols.append(
                        SymbolRecord(
                            file_path=self.rel_path,
                            name=target.id,
                            qualname=target.id,
                            kind=SymbolKind.VARIABLE,
                            signature=target.id,
                            start_line=node.lineno,
                            end_line=node.end_lineno or node.lineno,
                        )
                    )
        self.generic_visit(node)

    def visit_If(self, node: ast.If) -> None:
        if not self._scope_stack:
            try:
                cond = ast.unparse(node.test).replace("'", '"')
                if '__name__ == "__main__"' in cond:
                    self.result.is_entry_point_hint = True
            except Exception:
                pass
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        target_name = self._call_target_name(node.func)
        if target_name:
            self.result.references.append(
                ReferenceRecord(
                    source_file=self.rel_path,
                    source_symbol=self._current_scope(),
                    target_name=target_name,
                    line_number=node.lineno,
                    ref_kind="call",
                    confidence=ConfidenceLevel.INFERRED,
                )
            )
        self.generic_visit(node)

    @staticmethod
    def _call_target_name(func_node: ast.AST) -> str | None:
        if isinstance(func_node, ast.Name):
            return func_node.id
        if isinstance(func_node, ast.Attribute):
            if isinstance(func_node.value, ast.Name):
                if func_node.value.id in {"self", "cls"}:
                    return func_node.attr
                return f"{func_node.value.id}.{func_node.attr}"
            return func_node.attr
        return None


class PythonAstParser:
    """Parses Python source files with stdlib ast, falling back to Tree-sitter on SyntaxError."""

    def __init__(self, fallback_parser: LanguageParserFallback | None = None) -> None:
        self._fallback = fallback_parser

    @property
    def supported_languages(self) -> tuple[str, ...]:
        return ("Python",)

    def parse(self, rel_path: str, source: bytes, language: str) -> ParsedFileResult:
        text = source.decode("utf-8", errors="replace")
        try:
            tree = ast.parse(text, filename=rel_path)
        except SyntaxError as exc:
            err_msg = f"SyntaxError at line {exc.lineno or '?'}: {exc.msg}"
            if self._fallback is not None:
                fb = self._fallback.parse(rel_path, source, language)
                fb.parse_status = ParseStatus.SYNTAX_ERROR
                fb.parse_error = err_msg
                return fb
            return ParsedFileResult(parse_status=ParseStatus.SYNTAX_ERROR, parse_error=err_msg)

        visitor = _PythonAstVisitor(rel_path)
        visitor.visit(tree)
        return visitor.result


class LanguageParserFallback:
    """Structural typing helper for optional Tree-sitter fallback."""

    def parse(self, rel_path: str, source: bytes, language: str) -> ParsedFileResult: ...

