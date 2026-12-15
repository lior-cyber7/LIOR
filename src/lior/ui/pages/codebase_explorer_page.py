"""Codebase Explorer page: file tree, read-only source viewer, symbol structure & search."""

from __future__ import annotations

from pathlib import PurePosixPath

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from lior.app.bootstrap import ApplicationContext
from lior.contracts.events import ProjectIndexedEvent


class CodebaseExplorerPage(QWidget):
    """Browse indexed project files, inspect symbols/imports/references, and search."""

    def __init__(self, ctx: ApplicationContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._current_file: str | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        # Top title + search controls
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        title = QLabel("Codebase Explorer")
        title.setObjectName("PageTitle")
        hdr.addWidget(title)
        hdr.addStretch()

        self._search_edit = QLineEdit()
        self._search_edit.setPlaceholderText("Search files, symbols, functions, classes, text, or imports...")
        self._search_edit.setMinimumWidth(320)
        self._search_edit.returnPressed.connect(self._on_search)
        hdr.addWidget(self._search_edit)

        self._mode_combo = QComboBox()
        for label, mode in (
            ("All", "all"),
            ("Symbols", "symbol"),
            ("Files", "file"),
            ("Text", "text"),
            ("Imports", "import"),
            ("References", "reference"),
        ):
            self._mode_combo.addItem(label, mode)
        hdr.addWidget(self._mode_combo)

        search_btn = QPushButton("Search")
        search_btn.setObjectName("PrimaryButton")
        search_btn.clicked.connect(self._on_search)
        hdr.addWidget(search_btn)

        clear_search_btn = QPushButton("Clear")
        clear_search_btn.setObjectName("SecondaryButton")
        clear_search_btn.clicked.connect(self._on_clear_search)
        hdr.addWidget(clear_search_btn)
        layout.addLayout(hdr)

        # Collapsible search results strip
        self._search_results = QListWidget()
        self._search_results.setMaximumHeight(150)
        self._search_results.setVisible(False)
        self._search_results.itemClicked.connect(self._on_search_result_clicked)
        self._search_results.setStyleSheet(
            "QListWidget { background-color: #0E131D; border: 1px solid #25344E; border-radius: 8px; padding: 4px; }"
        )
        layout.addWidget(self._search_results)

        # Main 3-pane splitter: File Tree | Source Viewer | Structure & Relations
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left pane: files
        left_w = QWidget()
        left_l = QVBoxLayout(left_w)
        left_l.setContentsMargins(0, 0, 0, 0)
        left_l.setSpacing(6)
        left_lbl = QLabel("Project Files")
        left_lbl.setObjectName("SectionHeading")
        left_l.addWidget(left_lbl)

        self._file_tree = QTreeWidget()
        self._file_tree.setHeaderLabels(["Path", "Language"])
        self._file_tree.setColumnWidth(0, 210)
        self._file_tree.itemClicked.connect(self._on_file_tree_clicked)
        left_l.addWidget(self._file_tree, 1)
        splitter.addWidget(left_w)

        # Center pane: read-only source preview
        center_w = QWidget()
        center_l = QVBoxLayout(center_w)
        center_l.setContentsMargins(0, 0, 0, 0)
        center_l.setSpacing(6)
        self._file_header_lbl = QLabel("Select a file to inspect (read-only)")
        self._file_header_lbl.setObjectName("SectionHeading")
        center_l.addWidget(self._file_header_lbl)

        self._source_view = QPlainTextEdit()
        self._source_view.setReadOnly(True)
        self._source_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        mono = QFont("Consolas", 10)
        mono.setStyleHint(QFont.StyleHint.Monospace)
        self._source_view.setFont(mono)
        center_l.addWidget(self._source_view, 1)
        splitter.addWidget(center_w)

        # Right pane: discovered structure & relationships
        right_w = QWidget()
        right_l = QVBoxLayout(right_w)
        right_l.setContentsMargins(0, 0, 0, 0)
        right_l.setSpacing(6)
        right_lbl = QLabel("Discovered Structure & Relations")
        right_lbl.setObjectName("SectionHeading")
        right_l.addWidget(right_lbl)

        self._structure_tree = QTreeWidget()
        self._structure_tree.setHeaderLabels(["Element", "Detail / Line"])
        self._structure_tree.setColumnWidth(0, 185)
        self._structure_tree.itemClicked.connect(self._on_structure_clicked)
        right_l.addWidget(self._structure_tree, 1)
        splitter.addWidget(right_w)

        splitter.setSizes([280, 560, 320])
        layout.addWidget(splitter, 1)

        self._ctx.event_bus.subscribe(ProjectIndexedEvent, lambda _: self.refresh())
        self.refresh()

    def refresh(self) -> None:
        self._file_tree.clear()
        self._structure_tree.clear()
        index = self._ctx.project_service.active_index
        if index is None:
            self._file_header_lbl.setText("No project indexed yet. Scan a folder in Project Intelligence.")
            self._source_view.setPlainText("")
            return

        files = index.list_files()
        dir_nodes: dict[str, QTreeWidgetItem] = {}

        for f in files:
            parts = PurePosixPath(f.rel_path).parts
            parent_item: QTreeWidgetItem | None = None
            accum = ""
            for folder in parts[:-1]:
                accum = f"{accum}/{folder}" if accum else folder
                if accum not in dir_nodes:
                    node = QTreeWidgetItem([folder, ""])
                    if parent_item is None:
                        self._file_tree.addTopLevelItem(node)
                    else:
                        parent_item.addChild(node)
                    dir_nodes[accum] = node
                parent_item = dir_nodes[accum]

            file_item = QTreeWidgetItem([parts[-1], f.language])
            file_item.setData(0, Qt.ItemDataRole.UserRole, f.rel_path)
            if parent_item is None:
                self._file_tree.addTopLevelItem(file_item)
            else:
                parent_item.addChild(file_item)

        self._file_tree.expandToDepth(1)
        if files and self._current_file is None:
            self.open_file(files[0].rel_path, 1)

    def open_file(self, rel_path: str, line_number: int = 1) -> None:
        index = self._ctx.project_service.active_index
        root = self._ctx.project_service.active_root
        if index is None or root is None:
            return

        abs_path = (root / rel_path).resolve()
        if not abs_path.is_relative_to(root.resolve()) or not abs_path.exists():
            self._file_header_lbl.setText(f"File unavailable: {rel_path}")
            return

        # Verify file belongs to indexed corpus (never expose excluded secret files)
        files = {f.rel_path: f for f in index.list_files()}
        meta = files.get(rel_path)
        if meta is None:
            self._file_header_lbl.setText(f"Refused unindexed or excluded file: {rel_path}")
            self._source_view.setPlainText("")
            return

        self._current_file = rel_path
        status_note = f" • {meta.parse_error}" if meta.parse_error else ""
        self._file_header_lbl.setText(
            f"{rel_path}  ({meta.language}, {meta.line_count} lines{status_note})"
        )

        text = abs_path.read_text(encoding="utf-8", errors="replace")
        numbered = "\n".join(f"{i:4d} | {line}" for i, line in enumerate(text.splitlines(), start=1))
        self._source_view.setPlainText(numbered)
        self._highlight_line(line_number)
        self._populate_structure(rel_path)

    def _highlight_line(self, line_number: int) -> None:
        block = self._source_view.document().findBlockByLineNumber(max(0, line_number - 1))
        if not block.isValid():
            return
        cursor = QTextCursor(block)
        self._source_view.setTextCursor(cursor)
        self._source_view.centerCursor()

        extra = QTextEdit.ExtraSelection()
        extra.format = QTextCharFormat()
        extra.format.setBackground(QColor("#1E2D4A"))
        extra.format.setProperty(QTextCharFormat.Property.FullWidthSelection, True)
        extra.cursor = cursor
        self._source_view.setExtraSelections([extra])

    def _populate_structure(self, rel_path: str) -> None:
        self._structure_tree.clear()
        index = self._ctx.project_service.active_index
        if index is None:
            return

        symbols = index.get_file_symbols(rel_path)
        sym_root = QTreeWidgetItem(["Symbols", str(len(symbols))])
        for s in symbols:
            label = s.qualname
            detail = f"{s.kind.value} • L{s.start_line}–{s.end_line}"
            if s.decorators:
                detail += f" • @{', @'.join(s.decorators)}"
            item = QTreeWidgetItem([label, detail])
            item.setToolTip(0, s.signature or s.qualname)
            item.setToolTip(1, s.docstring or s.signature)
            item.setData(0, Qt.ItemDataRole.UserRole, ("line", rel_path, s.start_line))
            sym_root.addChild(item)
        self._structure_tree.addTopLevelItem(sym_root)

        imports = index.get_file_imports(rel_path)
        imp_root = QTreeWidgetItem(["Imports", str(len(imports))])
        for imp in imports:
            mod_txt = imp.raw_module or ", ".join(imp.imported_names)
            target_txt = imp.resolved_file or "external / unresolved"
            item = QTreeWidgetItem([mod_txt, f"L{imp.line_number} -> {target_txt}"])
            if imp.resolved_file:
                item.setData(0, Qt.ItemDataRole.UserRole, ("file", imp.resolved_file, 1))
            else:
                item.setData(0, Qt.ItemDataRole.UserRole, ("line", rel_path, imp.line_number))
            imp_root.addChild(item)
        self._structure_tree.addTopLevelItem(imp_root)

        outgoing_refs = index.get_file_references(rel_path)
        ref_root = QTreeWidgetItem(["Detected Calls / Inherits", str(len(outgoing_refs))])
        for ref in outgoing_refs[:80]:
            target_note = f" -> {ref.target_file}" if ref.target_file else ""
            item = QTreeWidgetItem(
                [ref.target_name, f"{ref.ref_kind} ({ref.confidence.value}) L{ref.line_number}{target_note}"]
            )
            if ref.target_file:
                item.setData(0, Qt.ItemDataRole.UserRole, ("file", ref.target_file, 1))
            else:
                item.setData(0, Qt.ItemDataRole.UserRole, ("line", rel_path, ref.line_number))
            ref_root.addChild(item)
        self._structure_tree.addTopLevelItem(ref_root)

        incoming_refs = index.get_incoming_references(rel_path)
        in_root = QTreeWidgetItem(["Incoming References", str(len(incoming_refs))])
        for ref in incoming_refs[:80]:
            item = QTreeWidgetItem(
                [f"{ref.source_file}:{ref.line_number}", f"{ref.source_symbol} -> {ref.target_name} ({ref.confidence.value})"]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, ("file", ref.source_file, ref.line_number))
            in_root.addChild(item)
        self._structure_tree.addTopLevelItem(in_root)

        self._structure_tree.expandAll()

    def _on_file_tree_clicked(self, item: QTreeWidgetItem) -> None:
        rel = item.data(0, Qt.ItemDataRole.UserRole)
        if rel:
            self.open_file(str(rel), 1)

    def _on_structure_clicked(self, item: QTreeWidgetItem) -> None:
        payload = item.data(0, Qt.ItemDataRole.UserRole)
        if not payload:
            return
        kind, path, line = payload
        if kind == "file":
            self.open_file(str(path), int(line))
        elif kind == "line":
            self._highlight_line(int(line))

    def _on_search(self) -> None:
        query = self._search_edit.text().strip()
        if not query:
            self._search_results.setVisible(False)
            return
        mode = str(self._mode_combo.currentData() or "all")
        hits = self._ctx.project_service.search(query, mode=mode, limit=60)
        self._search_results.clear()
        if not hits:
            self._search_results.addItem("No matching indexed files, symbols, imports, or lines found.")
        else:
            for hit in hits:
                item = QListWidgetItem(
                    f"[{hit.kind.upper()} | {hit.confidence.value}] {hit.file_path}:{hit.line_number} — {hit.snippet}"
                )
                item.setData(Qt.ItemDataRole.UserRole, (hit.file_path, hit.line_number))
                self._search_results.addItem(item)
        self._search_results.setVisible(True)

    def _on_clear_search(self) -> None:
        self._search_edit.clear()
        self._search_results.clear()
        self._search_results.setVisible(False)

    def _on_search_result_clicked(self, item: QListWidgetItem) -> None:
        payload = item.data(Qt.ItemDataRole.UserRole)
        if payload:
            rel, line = payload
            self.open_file(str(rel), int(line))
