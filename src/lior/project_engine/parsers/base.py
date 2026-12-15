"""Parser registry dispatching source files to language-specific adapters."""

from __future__ import annotations

from lior.contracts.project import LanguageParser, ParsedFileResult, ParseStatus


class ParserRegistry:
    """Selects the best registered static parser for a file language."""

    def __init__(self) -> None:
        self._parsers: dict[str, LanguageParser] = {}

    def register(self, parser: LanguageParser) -> None:
        for lang in parser.supported_languages:
            self._parsers[lang.lower()] = parser

    def supports(self, language: str) -> bool:
        return language.lower() in self._parsers

    def parse(self, rel_path: str, source: bytes, language: str) -> ParsedFileResult:
        parser = self._parsers.get(language.lower())
        if parser is None:
            return ParsedFileResult(parse_status=ParseStatus.UNSUPPORTED)
        return parser.parse(rel_path, source, language)
