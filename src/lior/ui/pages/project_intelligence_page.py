"""Project Intelligence overview page: folder picker, async scan/cancel, and metrics."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from lior.app.bootstrap import ApplicationContext
from lior.contracts.events import (
    ProjectIndexedEvent,
    ProjectScanFailedEvent,
    ProjectScanProgressEvent,
    ProjectScanStartedEvent,
)
from lior.contracts.project import ProjectOverview


class ProjectIntelligencePage(QWidget):
    """Selects a local repository, scans it safely, and displays verified project facts."""

    def __init__(
        self,
        ctx: ApplicationContext,
        on_open_file: Callable[[str, int], None],
        on_navigate: Callable[[str], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._on_open_file = on_open_file
        self._on_navigate = on_navigate

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(14)

        title = QLabel("Project Intelligence")
        title.setObjectName("PageTitle")
        root.addWidget(title)

        subtitle = QLabel(
            "Select any local repository to index its structure, symbols, and static dependencies. "
            "Scanning is strictly read-only, excludes secrets and virtualenvs by default, and stores "
            "indexes outside your repository."
        )
        subtitle.setObjectName("MutedText")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        # Folder picker & controls card
        ctrl_card = QFrame()
        ctrl_card.setObjectName("Card")
        ctrl_layout = QVBoxLayout(ctrl_card)
        ctrl_layout.setContentsMargins(16, 14, 16, 14)
        ctrl_layout.setSpacing(10)

        row = QHBoxLayout()
        row.setSpacing(8)

        self._path_edit = QLineEdit()
        self._path_edit.setPlaceholderText("Select a local project folder...")
        if last := self._ctx.config_manager.config.projects.last_project_path:
            self._path_edit.setText(last)
        row.addWidget(self._path_edit, 1)

        self._browse_btn = QPushButton("Select Folder...")
        self._browse_btn.setObjectName("SecondaryButton")
        self._browse_btn.clicked.connect(self._on_browse)
        row.addWidget(self._browse_btn)

        self._scan_btn = QPushButton("Scan / Rescan")
        self._scan_btn.setObjectName("PrimaryButton")
        self._scan_btn.clicked.connect(self._on_scan)
        row.addWidget(self._scan_btn)

        self._cancel_btn = QPushButton("Cancel")
        self._cancel_btn.setObjectName("DangerButton")
        self._cancel_btn.setVisible(False)
        self._cancel_btn.clicked.connect(self._on_cancel)
        row.addWidget(self._cancel_btn)
        ctrl_layout.addLayout(row)

        self._progress_bar = QProgressBar()
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setVisible(False)
        ctrl_layout.addWidget(self._progress_bar)

        self._status_lbl = QLabel("No project scanned in this session yet.")
        self._status_lbl.setObjectName("MutedText")
        self._status_lbl.setWordWrap(True)
        ctrl_layout.addWidget(self._status_lbl)
        root.addWidget(ctrl_card)

        # Scrollable overview area
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 8, 0)
        body_layout.setSpacing(14)

        # Empty state card
        self._empty_card = QFrame()
        self._empty_card.setObjectName("Card")
        empty_layout = QVBoxLayout(self._empty_card)
        empty_layout.setContentsMargins(20, 20, 20, 20)
        empty_title = QLabel("Ready to Analyze a Local Codebase")
        empty_title.setObjectName("SectionHeading")
        empty_layout.addWidget(empty_title)
        empty_hint = QLabel(
            "Choose a project folder above and click Scan / Rescan. LIOR will identify languages, "
            "frameworks, entry points, Python AST / Tree-sitter symbols, and static module imports."
        )
        empty_hint.setObjectName("MutedText")
        empty_hint.setWordWrap(True)
        empty_layout.addWidget(empty_hint)
        body_layout.addWidget(self._empty_card)

        # Populated overview container
        self._overview_container = QWidget()
        ov_layout = QVBoxLayout(self._overview_container)
        ov_layout.setContentsMargins(0, 0, 0, 0)
        ov_layout.setSpacing(14)

        grid = QGridLayout()
        grid.setSpacing(12)
        self._files_card, self._files_val, self._files_hint = self._make_stat_card("Files & Safety", "—", "—")
        self._langs_card, self._langs_val, self._langs_hint = self._make_stat_card("Languages", "—", "—")
        self._fw_card, self._fw_val, self._fw_hint = self._make_stat_card("Frameworks & Manifests", "—", "—")
        self._graph_card, self._graph_val, self._graph_hint = self._make_stat_card("Symbols & Dependencies", "—", "—")
        grid.addWidget(self._files_card, 0, 0)
        grid.addWidget(self._langs_card, 0, 1)
        grid.addWidget(self._fw_card, 1, 0)
        grid.addWidget(self._graph_card, 1, 1)
        ov_layout.addLayout(grid)

        # Quick actions
        act_row = QHBoxLayout()
        act_row.setSpacing(10)
        exp_btn = QPushButton("Open in Codebase Explorer")
        exp_btn.setObjectName("SecondaryButton")
        exp_btn.clicked.connect(lambda: self._on_navigate("explorer"))
        act_row.addWidget(exp_btn)

        graph_btn = QPushButton("Open Dependency Graph")
        graph_btn.setObjectName("SecondaryButton")
        graph_btn.clicked.connect(lambda: self._on_navigate("dependencies"))
        act_row.addWidget(graph_btn)

        chat_btn = QPushButton("Ask AI About This Project")
        chat_btn.setObjectName("PrimaryButton")
        chat_btn.clicked.connect(lambda: self._on_navigate("chat"))
        act_row.addWidget(chat_btn)
        act_row.addStretch()
        ov_layout.addLayout(act_row)

        # Entry points, configs, cycles/warnings
        lists_grid = QGridLayout()
        lists_grid.setSpacing(12)

        self._entry_list = self._make_list_panel(
            "Detected Entry Points (Click to inspect)", lists_grid, 0, 0
        )
        self._entry_list.itemClicked.connect(self._on_entry_clicked)

        self._config_list = self._make_list_panel(
            "Configuration & Manifest Files", lists_grid, 0, 1
        )
        self._config_list.itemClicked.connect(self._on_config_clicked)

        self._cycles_list = self._make_list_panel(
            "Circular Imports & Scan Warnings", lists_grid, 1, 0, col_span=2
        )

        ov_layout.addLayout(lists_grid)
        self._overview_container.setVisible(False)
        body_layout.addWidget(self._overview_container)
        body_layout.addStretch()

        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        self._ctx.event_bus.subscribe(ProjectScanStartedEvent, self._on_scan_started)
        self._ctx.event_bus.subscribe(ProjectScanProgressEvent, self._on_scan_progress)
        self._ctx.event_bus.subscribe(ProjectIndexedEvent, self._on_project_indexed)
        self._ctx.event_bus.subscribe(ProjectScanFailedEvent, self._on_scan_failed)

        self._apply_startup_restore_state()

    def _apply_startup_restore_state(self) -> None:
        """Reflect the service's actual startup restoration state (never a guessed success)."""
        restore = self._ctx.project_service.last_restore_result
        if restore.status == "restored":
            if restore.root_path:
                self._path_edit.setText(restore.root_path)
            overview = restore.overview or self._ctx.project_service.get_overview()
            name = overview.name if overview else Path(restore.root_path or "").name
            files_detail = f" — {overview.indexed_files} indexed files" if overview else ""
            self._status_lbl.setText(
                f"Restored saved index for '{name}'{files_detail}. "
                "Freshness not verified; use Scan / Rescan to refresh."
            )
            if overview is not None:
                self._render_overview(overview)
            return

        if restore.status == "none":
            self._status_lbl.setText("No previous project selected. Choose a folder to scan.")
        elif restore.status == "missing_directory":
            self._status_lbl.setText(
                f"Previous project folder is unavailable: {restore.root_path or 'unknown'}. "
                "Select another folder."
            )
        elif restore.status == "missing_index":
            self._status_lbl.setText(
                "Previous project has no saved index. Run Scan / Rescan to index it."
            )
        elif restore.status == "invalid_index":
            self._status_lbl.setText(
                f"Could not restore the saved index: {restore.message} "
                "Existing index was not changed. Run Scan / Rescan to recover."
            )
        else:
            self._status_lbl.setText(f"Project restoration failed: {restore.message}")

        self._empty_card.setVisible(True)
        self._overview_container.setVisible(False)

    @staticmethod
    def _make_stat_card(title: str, val: str, hint: str) -> tuple[QFrame, QLabel, QLabel]:
        card = QFrame()
        card.setObjectName("StatusCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 14, 16, 14)
        cl.setSpacing(5)
        t = QLabel(title)
        t.setObjectName("MutedText")
        v = QLabel(val)
        v.setObjectName("SectionHeading")
        v.setWordWrap(True)
        h = QLabel(hint)
        h.setObjectName("MutedText")
        h.setWordWrap(True)
        cl.addWidget(t)
        cl.addWidget(v)
        cl.addWidget(h)
        return card, v, h

    @staticmethod
    def _make_list_panel(
        title: str,
        grid: QGridLayout,
        row: int,
        col: int,
        *,
        col_span: int = 1,
    ) -> QListWidget:
        card = QFrame()
        card.setObjectName("Card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(8)
        lbl = QLabel(title)
        lbl.setObjectName("SectionHeading")
        cl.addWidget(lbl)
        lst = QListWidget()
        lst.setMaximumHeight(170)
        lst.setStyleSheet(
            "QListWidget { background-color: #0E131D; border: 1px solid #1E283A; border-radius: 6px; padding: 4px; }"
        )
        cl.addWidget(lst)
        grid.addWidget(card, row, col, 1, col_span)
        return lst

    def _on_browse(self) -> None:
        start_dir = self._path_edit.text().strip() or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Select Project Folder", start_dir)
        if chosen:
            self._path_edit.setText(chosen)
            self._on_scan()

    def _on_scan(self) -> None:
        raw_path = self._path_edit.text().strip()
        if not raw_path:
            self._status_lbl.setText("Select a project folder first.")
            return
        folder = Path(raw_path)
        if not folder.exists() or not folder.is_dir():
            self._status_lbl.setText(f"Directory does not exist: {raw_path}")
            return
        self._ctx.project_service.scan_project_async(folder)

    def _on_cancel(self) -> None:
        self._ctx.project_service.cancel_scan()
        self._status_lbl.setText("Cancelling scan...")

    def _on_scan_started(self, event: ProjectScanStartedEvent) -> None:
        self._scan_btn.setEnabled(False)
        self._browse_btn.setEnabled(False)
        self._cancel_btn.setVisible(True)
        self._progress_bar.setRange(0, 0)
        self._progress_bar.setVisible(True)
        self._status_lbl.setText(f"Scanning {event.root_path} (read-only)...")

    def _on_scan_progress(self, event: ProjectScanProgressEvent) -> None:
        if event.total > 0:
            self._progress_bar.setRange(0, event.total)
            self._progress_bar.setValue(event.scanned)
        self._status_lbl.setText(
            f"Indexing {event.scanned}/{event.total}: {event.current_file}"
        )

    def _on_project_indexed(self, event: ProjectIndexedEvent) -> None:
        self._reset_scan_controls()
        self._status_lbl.setText(
            f"Indexed '{event.overview.name}' — {event.overview.indexed_files} files, "
            f"{sum(event.overview.symbol_counts.values())} symbols, {event.overview.edge_count} static edges."
        )
        self._render_overview(event.overview)

    def _on_scan_failed(self, event: ProjectScanFailedEvent) -> None:
        self._reset_scan_controls()
        self._status_lbl.setText(f"Scan failed: {event.error}")

    def _reset_scan_controls(self) -> None:
        self._scan_btn.setEnabled(True)
        self._browse_btn.setEnabled(True)
        self._cancel_btn.setVisible(False)
        self._progress_bar.setVisible(False)

    def _render_overview(self, ov: ProjectOverview) -> None:
        self._empty_card.setVisible(False)
        self._overview_container.setVisible(True)

        self._files_val.setText(f"{ov.indexed_files} indexed files")
        self._files_hint.setText(
            f"Skipped (ignored/binary/unsupported): {ov.skipped_files}  •  "
            f"Excluded secrets (.env/keys): {ov.excluded_secret_files}"
        )

        lang_summary = ", ".join(f"{k}: {v}" for k, v in list(ov.languages.items())[:5]) or "None"
        self._langs_val.setText(f"{len(ov.languages)} language/format type(s)")
        self._langs_hint.setText(lang_summary)

        fw_txt = ", ".join(ov.frameworks) if ov.frameworks else "None detected in manifests"
        self._fw_val.setText(fw_txt)
        self._fw_hint.setText(
            f"Manifests: {', '.join(ov.dependency_manifests[:5]) or 'None'}  •  Tests: {len(ov.test_files)}"
        )

        total_syms = sum(ov.symbol_counts.values())
        self._graph_val.setText(f"{total_syms} symbols  •  {ov.edge_count} edges")
        sym_parts = ", ".join(f"{k}: {v}" for k, v in ov.symbol_counts.items()) or "No symbols"
        self._graph_hint.setText(f"{sym_parts}  •  Import cycles: {ov.cycle_count}")

        self._entry_list.clear()
        for ep in ov.entry_points:
            item = QListWidgetItem(ep)
            item.setData(Qt.ItemDataRole.UserRole, ep.split(" ")[0])
            self._entry_list.addItem(item)
        if not ov.entry_points:
            self._entry_list.addItem("No standard entry point detected statically.")

        self._config_list.clear()
        for cf in ov.config_files:
            item = QListWidgetItem(cf)
            item.setData(Qt.ItemDataRole.UserRole, cf)
            self._config_list.addItem(item)
        if not ov.config_files:
            self._config_list.addItem("No configuration files detected.")

        self._cycles_list.clear()
        for cyc in ov.cycles:
            self._cycles_list.addItem("Cycle: " + " -> ".join(cyc + [cyc[0]]))
        for warn in ov.warnings:
            self._cycles_list.addItem(f"Warning: {warn}")
        if not ov.cycles and not ov.warnings:
            self._cycles_list.addItem("No circular imports or parse errors detected.")

    def _on_entry_clicked(self, item: QListWidgetItem) -> None:
        rel = item.data(Qt.ItemDataRole.UserRole)
        if rel:
            self._on_open_file(str(rel), 1)

    def _on_config_clicked(self, item: QListWidgetItem) -> None:
        rel = item.data(Qt.ItemDataRole.UserRole)
        if rel:
            self._on_open_file(str(rel), 1)
