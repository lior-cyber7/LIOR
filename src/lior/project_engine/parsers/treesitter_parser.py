"""Tree-sitter multi-language static parser (JavaScript, TypeScript, Python fallback)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from tree_sitter import Language, Node, Parser

from lior.contracts.project import (
    ConfidenceLevel,
    ImportRecord,
    ParsedFileResult,
    ParseStatus,
    ReferenceRecord,
    SymbolKind,
    SymbolRecord,
)

logger = logging.getLogger("lior.project_engine.treesitter")


def _load_languages() -> dict[str, Language]:
    langs: dict[str, Language] = {}
    try:
        import tree_sitter_javascript as tsjs

        langs["javascript"] = Language(tsjs.language())
    except Exception as exc:
        logger.warning("tree-sitter-javascript unavailable: %s", exc)

    try:
        import tree_sitter_typescript as tsts

        langs["typescript"] = Language(tsts.language_typescript())
        langs["tsx"] = Language(tsts.language_tsx())
    except Exception as exc:
        logger.warning("tree-sitter-typescript unavailable: %s", exc)

    try:
        import tree_sitter_python as tspy

        langs["python"] = Language(tspy.language())
    except Exception as exc:
        logger.warning("tree-sitter-python unavailable: %s", exc)

    return langs


class TreeSitterParser:
    """Extracts classes, functions, methods, imports, and calls via Tree-sitter."""

    def __init__(self) -> None:
        self._languages = _load_languages()

    @property
    def supported_languages(self) -> tuple[str, ...]:
        supported: list[str] = []
        if "javascript" in self._languages:
            supported.append("JavaScript")
        if "typescript" in self._languages or "tsx" in self._languages:
            supported.append("TypeScript")
        return tuple(supported)

    def _select_language(self, rel_path: str, language: str) -> Language | None:
        lower = language.lower()
        if lower == "typescript" and Path(rel_path).suffix.lower() == ".tsx" and "tsx" in self._languages:
            return self._languages["tsx"]
        return self._languages.get(lower)

    def parse(self, rel_path: str, source: bytes, language: str) -> ParsedFileResult:
        ts_lang = self._select_language(rel_path, language)
        if ts_lang is None:
            return ParsedFileResult(parse_status=ParseStatus.UNSUPPORTED)

        parser = Parser(ts_lang)
        tree = parser.parse(source)
        root = tree.root_node

        result = ParsedFileResult()
        if root.has_error:
            result.parse_status = ParseStatus.SYNTAX_ERROR
            result.parse_error = "Tree-sitter detected syntax errors; partial symbols extracted."

        self._walk(root, source, rel_path, result, class_name=None)
        return result

    def _node_text(self, node: Node | None, source: bytes) -> str:
        if node is None:
            return ""
        return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")

    def _walk(
        self,
        node: Node,
        source: bytes,
        rel_path: str,
        result: ParsedFileResult,
        *,
        class_name: str | None,
    ) -> None:
        ntype = node.type

        if ntype in {"class_declaration", "class_definition"}:
            name_node = node.child_by_field_name("name")
            cname = self._node_text(name_node, source) or "<anonymous>"
            result.symbols.append(
                SymbolRecord(
                    file_path=rel_path,
                    name=cname,
                    qualname=cname,
                    kind=SymbolKind.CLASS,
                    signature=f"class {cname}",
                    start_line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                )
            )
            for child in node.children:
                self._walk(child, source, rel_path, result, class_name=cname)
            return

        if ntype in {"function_declaration", "function_definition", "method_definition"}:
            name_node = node.child_by_field_name("name")
            fname = self._node_text(name_node, source) or "<anonymous>"
            params = self._node_text(node.child_by_field_name("parameters"), source)
            is_method = ntype == "method_definition" or class_name is not None
            qual = f"{class_name}.{fname}" if class_name else fname
            result.symbols.append(
                SymbolRecord(
                    file_path=rel_path,
                    name=fname,
                    qualname=qual,
                    kind=SymbolKind.METHOD if is_method else SymbolKind.FUNCTION,
                    signature=f"{fname}{params}",
                    start_line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                    parent_name=class_name,
                )
            )

        elif ntype == "variable_declarator":
            name_node = node.child_by_field_name("name")
            val_node = node.child_by_field_name("value")
            if name_node is not None and val_node is not None and val_node.type in {
                "arrow_function",
                "function_expression",
            }:
                vname = self._node_text(name_node, source)
                params = self._node_text(val_node.child_by_field_name("parameters"), source) or "()"
                result.symbols.append(
                    SymbolRecord(
                        file_path=rel_path,
                        name=vname,
                        qualname=vname,
                        kind=SymbolKind.FUNCTION,
                        signature=f"const {vname} = {params} => ...",
                        start_line=node.start_point[0] + 1,
                        end_line=node.end_point[0] + 1,
                    )
                )

        elif ntype == "import_statement":
            src_node = node.child_by_field_name("source")
            mod = self._node_text(src_node, source).strip("'\"")
            if mod:
                result.imports.append(
                    ImportRecord(
                        source_file=rel_path,
                        raw_module=mod,
                        line_number=node.start_point[0] + 1,
                        is_relative=mod.startswith("."),
                        confidence=ConfidenceLevel.CONFIRMED_STATIC
                        if not mod.startswith(".")
                        else ConfidenceLevel.POTENTIAL,
                    )
                )

        elif ntype == "call_expression":
            fn_node = node.child_by_field_name("function")
            callee = self._node_text(fn_node, source)
            if callee == "require":
                args_node: Any = node.child_by_field_name("arguments")
                if args_node and args_node.named_child_count >= 1:
                    mod = self._node_text(args_node.named_children[0], source).strip("'\"")
                    if mod:
                        result.imports.append(
                            ImportRecord(
                                source_file=rel_path,
                                raw_module=mod,
                                line_number=node.start_point[0] + 1,
                                is_relative=mod.startswith("."),
                                confidence=ConfidenceLevel.POTENTIAL,
                            )
                        )
            elif callee and len(callee) < 80:
                result.references.append(
                    ReferenceRecord(
                        source_file=rel_path,
                        source_symbol=class_name or "<module>",
                        target_name=callee.split(".")[-1] if "." in callee else callee,
                        line_number=node.start_point[0] + 1,
                        ref_kind="call",
                        confidence=ConfidenceLevel.INFERRED,
                    )
                )

        for child in node.children:
            self._walk(child, source, rel_path, result, class_name=class_name)
