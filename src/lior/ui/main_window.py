"""Main PySide6 workstation window for LIOR."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from lior.app.bootstrap import ApplicationContext
from lior.contracts.events import SettingsUpdatedEvent
from lior.contracts.permissions import ApprovalDecision, ApprovalRequest
from lior.ui.dialogs.approval_dialog import ApprovalDialog
from lior.ui.pages.activity_page import ActivityPage
from lior.ui.pages.chat_page import ChatPage
from lior.ui.pages.codebase_explorer_page import CodebaseExplorerPage
from lior.ui.pages.companion_page import CompanionPage
from lior.ui.pages.dependency_graph_page import DependencyGraphPage
from lior.ui.pages.planned_page import PlannedFeaturePage
from lior.ui.pages.privacy_page import PrivacyPage
from lior.ui.pages.project_intelligence_page import ProjectIntelligencePage
from lior.ui.pages.settings_page import SettingsPage


class _QtEventBridge(QObject):
    """Marshals EventBus callbacks onto the Qt GUI thread via queued signal."""

    invoke = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.invoke.connect(self._run, Qt.ConnectionType.QueuedConnection)

    def dispatch(self, fn: Callable[[], None]) -> None:
        self.invoke.emit(fn)

    @staticmethod
    def _run(fn: Callable[[], None]) -> None:
        fn()


class MainWindow(QMainWindow):
    """Primary desktop window hosting navigation, top status bar, and subsystem pages."""

    def __init__(self, ctx: ApplicationContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._nav_buttons: dict[str, QPushButton] = {}
        self._pages: dict[str, QWidget] = {}
        self._page_order: list[str] = []

        self._bridge = _QtEventBridge(self)
        self._ctx.event_bus.set_main_dispatcher(self._bridge.dispatch)
        self._ctx.permission_gate.set_prompter(self._prompt_approval)

        self.setWindowTitle("LIOR — Intelligent Desktop AI Companion (Phase 2)")
        win_cfg = self._ctx.config_manager.config.window
        self.resize(win_cfg.width, win_cfg.height)
        self.setMinimumSize(1024, 680)

        root = QWidget()
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Left navigation sidebar
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(250)
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(14, 18, 14, 14)
        sb_layout.setSpacing(6)

        brand = QLabel("LIOR")
        brand.setObjectName("BrandTitle")
        sb_layout.addWidget(brand)

        brand_sub = QLabel("Desktop AI Companion • Phase 2")
        brand_sub.setObjectName("BrandSubtitle")
        sb_layout.addWidget(brand_sub)
        sb_layout.addSpacing(12)

        active_lbl = QLabel("ACTIVE WORKSPACE")
        active_lbl.setObjectName("BrandSubtitle")
        sb_layout.addWidget(active_lbl)

        self._stack = QStackedWidget()

        self._companion_page = CompanionPage(self._ctx, self.select_page)
        self._chat_page = ChatPage(self._ctx, lambda: self.select_page("settings"))
        self._explorer_page = CodebaseExplorerPage(self._ctx)
        self._projects_page = ProjectIntelligencePage(
            self._ctx, self.open_codebase_location, self.select_page
        )
        self._dependencies_page = DependencyGraphPage(self._ctx, self.open_codebase_location)
        self._activity_page = ActivityPage(self._ctx)
        self._privacy_page = PrivacyPage(self._ctx)
        self._settings_page = SettingsPage(self._ctx)

        self._register_page("companion", "Main Companion", self._companion_page, sb_layout)
        self._register_page("projects", "Project Intelligence", self._projects_page, sb_layout)
        self._register_page("explorer", "Codebase Explorer", self._explorer_page, sb_layout)
        self._register_page("dependencies", "Dependency Graph", self._dependencies_page, sb_layout)
        self._register_page("chat", "AI Chat", self._chat_page, sb_layout)
        self._register_page("activity", "Activity Center", self._activity_page, sb_layout)
        self._register_page("privacy", "Privacy && Permissions", self._privacy_page, sb_layout)
        self._register_page("settings", "Settings", self._settings_page, sb_layout)

        sb_layout.addSpacing(12)
        future_lbl = QLabel("UPCOMING PHASES")
        future_lbl.setObjectName("BrandSubtitle")
        sb_layout.addWidget(future_lbl)
        self._register_page(
            "voice",
            "Voice && Avatar (P4)",
            PlannedFeaturePage(
                title="Voice Interaction & 3D Avatar",
                phase_label="Phase 4",
                summary="Replaceable STT/TTS/Live voice pipeline and persistent virtual character.",
                planned_capabilities=[
                    "Empirical Arabic and English STT/TTS validation (including mixed-language speech).",
                    "Push-to-talk and opt-in continuous mode with echo gating and barge-in.",
                    "VRM 3D character renderer with native QPainter 2D fallback for CPU-only systems.",
                ],
                prerequisites=["Scheduled after Phase 3 Coding Assistant acceptance."],
            ),
            sb_layout,
            planned=True,
        )
        self._register_page(
            "memory",
            "Memory && Integrations (P5–6)",
            PlannedFeaturePage(
                title="Memory Management & Desktop Integrations",
                phase_label="Phase 5–6",
                summary="Opt-in VS Code / terminal / window awareness and 5-scope editable memory.",
                planned_capabilities=[
                    "Explicit user-controlled window capture with instant stop switch (Phase 5).",
                    "View, edit, and delete Project, Conversation, Decision, and Preference memory (Phase 6).",
                ],
                prerequisites=["Scheduled for Phases 5 and 6."],
            ),
            sb_layout,
            planned=True,
        )

        sb_layout.addStretch()

        self._sidebar_footer = QLabel("CPU-Only Compatible")
        self._sidebar_footer.setObjectName("BrandSubtitle")
        sb_layout.addWidget(self._sidebar_footer)

        outer.addWidget(sidebar)

        # Right main area (TopBar + Stacked Pages)
        right_col = QWidget()
        right_layout = QVBoxLayout(right_col)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        topbar = QFrame()
        topbar.setObjectName("TopBar")
        topbar.setFixedHeight(52)
        tb_layout = QHBoxLayout(topbar)
        tb_layout.setContentsMargins(20, 8, 20, 8)
        tb_layout.setSpacing(10)

        self._top_status_lbl = QLabel("")
        self._top_status_lbl.setObjectName("MutedText")
        tb_layout.addWidget(self._top_status_lbl)

        tb_layout.addStretch()

        self._top_mode_badge = QLabel("Cloud")
        self._top_mode_badge.setObjectName("BadgeCloud")
        tb_layout.addWidget(self._top_mode_badge)

        quick_settings = QPushButton("AI Settings")
        quick_settings.setObjectName("SecondaryButton")
        quick_settings.clicked.connect(lambda: self.select_page("settings"))
        tb_layout.addWidget(quick_settings)

        right_layout.addWidget(topbar)
        right_layout.addWidget(self._stack, 1)
        outer.addWidget(right_col, 1)

        self._ctx.event_bus.subscribe(SettingsUpdatedEvent, lambda _: self._refresh_status_bar())
        self._refresh_status_bar()

        initial_page = win_cfg.last_page if win_cfg.last_page in self._pages else "chat"
        self.select_page(initial_page)

    def _register_page(
        self,
        page_id: str,
        label: str,
        widget: QWidget,
        sidebar_layout: QVBoxLayout,
        *,
        planned: bool = False,
    ) -> None:
        idx = self._stack.addWidget(widget)
        self._pages[page_id] = widget
        self._page_order.append(page_id)

        btn = QPushButton(label)
        btn.setObjectName("NavButton")
        btn.setProperty("planned", planned)
        btn.setProperty("active", False)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda _checked=False, pid=page_id: self.select_page(pid))
        sidebar_layout.addWidget(btn)
        self._nav_buttons[page_id] = btn
        assert idx >= 0

    def select_page(self, page_id: str) -> None:
        if page_id not in self._pages:
            return
        widget = self._pages[page_id]
        self._stack.setCurrentWidget(widget)
        for pid, btn in self._nav_buttons.items():
            btn.setProperty("active", pid == page_id)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        if page_id == "companion":
            self._companion_page.refresh()
        elif page_id == "activity":
            self._activity_page.refresh()
        elif page_id == "privacy":
            self._privacy_page.refresh()
        elif page_id == "settings":
            self._settings_page.refresh()

        self._refresh_status_bar()
        self._ctx.config_manager.config.window.last_page = page_id

    def open_codebase_location(self, rel_path: str, line_number: int = 1) -> None:
        """Navigate directly to Codebase Explorer and open a file at a specific line."""
        self.select_page("explorer")
        self._explorer_page.open_file(rel_path, line_number)

    def _refresh_status_bar(self) -> None:
        from lior.intelligence.providers.base import is_local_url

        cfg = self._ctx.provider_registry.get_config()
        is_local = is_local_url(cfg.base_url)
        needs_key = cfg.requires_api_key and not is_local
        has_key = True if not needs_key else self._ctx.secret_vault.has_api_key(cfg.id)
        key_txt = "" if not needs_key else (" • Key OK" if has_key else " • Key Missing")
        self._top_status_lbl.setText(f"Provider: {cfg.display_name} ({cfg.model}){key_txt}")

        if is_local:
            self._top_mode_badge.setText("Local")
            self._top_mode_badge.setObjectName("BadgeLocal")
        else:
            self._top_mode_badge.setText("Cloud")
            self._top_mode_badge.setObjectName("BadgeCloud")
        self._top_mode_badge.style().unpolish(self._top_mode_badge)
        self._top_mode_badge.style().polish(self._top_mode_badge)

    def _prompt_approval(self, request: ApprovalRequest) -> ApprovalDecision:
        dialog = ApprovalDialog(request, parent=self)
        dialog.exec()
        return dialog.decision

    def closeEvent(self, event: QCloseEvent) -> None:
        running = [t for t in self._ctx.task_manager.list_tasks() if t.status == "running"]
        if running and self._ctx.config_manager.config.general.confirm_on_exit_with_active_tasks:
            reply = QMessageBox.question(
                self,
                "Active Background Tasks",
                f"{len(running)} background task(s) are still running. Cancel them and exit LIOR?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                event.ignore()
                return

        self._ctx.config_manager.config.window.width = self.width()
        self._ctx.config_manager.config.window.height = self.height()
        self._ctx.config_manager.save()
        super().closeEvent(event)
