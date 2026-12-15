"""Real streaming AI Chat page with provider switching, cancellation, and error banners."""

from __future__ import annotations

import html
from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent, QTextOption
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from lior.app.bootstrap import ApplicationContext
from lior.contracts.events import (
    ChatStreamCompletedEvent,
    ChatStreamDeltaEvent,
    ChatStreamFailedEvent,
    ChatStreamStartedEvent,
    ProjectIndexedEvent,
    SettingsUpdatedEvent,
)
from lior.contracts.models import ChatRole


class _ChatInputEdit(QPlainTextEdit):
    """Multiline composer that submits on Enter and inserts newline on Shift+Enter."""

    submit_requested = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            event.accept()
            self.submit_requested.emit()
            return
        super().keyPressEvent(event)


class ChatPage(QWidget):
    """Streaming AI conversation view supporting English and Arabic RTL messages."""

    def __init__(
        self,
        ctx: ApplicationContext,
        on_open_settings: Callable[[], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._on_open_settings = on_open_settings
        self._streaming_msg_id: str | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        # Header controls
        header_row = QHBoxLayout()
        header_row.setSpacing(10)

        title = QLabel("AI Chat")
        title.setObjectName("PageTitle")
        header_row.addWidget(title)

        header_row.addStretch()

        provider_lbl = QLabel("Provider:")
        provider_lbl.setObjectName("MutedText")
        header_row.addWidget(provider_lbl)

        self._provider_combo = QComboBox()
        self._provider_combo.setMinimumWidth(220)
        self._provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        header_row.addWidget(self._provider_combo)

        self._mode_badge = QLabel("Cloud")
        self._mode_badge.setObjectName("BadgeCloud")
        header_row.addWidget(self._mode_badge)

        self._clear_btn = QPushButton("Clear Chat")
        self._clear_btn.setObjectName("SecondaryButton")
        self._clear_btn.clicked.connect(self._on_clear_clicked)
        header_row.addWidget(self._clear_btn)

        layout.addLayout(header_row)

        # Active Project Context bar
        proj_row = QHBoxLayout()
        proj_row.setSpacing(10)

        self._use_project_cb = QCheckBox("Use Active Project Context (bounded + cited)")
        self._use_project_cb.setChecked(
            self._ctx.config_manager.config.projects.include_project_context_in_chat
        )
        self._use_project_cb.stateChanged.connect(self._on_project_context_toggled)
        proj_row.addWidget(self._use_project_cb)

        self._project_badge = QLabel("No project indexed")
        self._project_badge.setObjectName("BadgePlanned")
        proj_row.addWidget(self._project_badge)

        proj_row.addStretch()
        for label, prompt in (
            ("Explain Project", "Explain what this project does and its overall architecture."),
            ("Entry Point", "Where is the main application entry point and how does startup work?"),
        ):
            qbtn = QPushButton(label)
            qbtn.setObjectName("SecondaryButton")
            qbtn.clicked.connect(lambda _c=False, p=prompt: self._insert_quick_prompt(p))
            proj_row.addWidget(qbtn)

        layout.addLayout(proj_row)

        # Actionable warning/error banner (hidden when not needed)
        self._banner = QFrame()
        self._banner.setObjectName("BannerWarning")
        banner_layout = QHBoxLayout(self._banner)
        banner_layout.setContentsMargins(14, 10, 14, 10)
        banner_layout.setSpacing(10)

        self._banner_label = QLabel("")
        self._banner_label.setWordWrap(True)
        banner_layout.addWidget(self._banner_label, 1)

        self._banner_settings_btn = QPushButton("Open AI Settings")
        self._banner_settings_btn.setObjectName("SecondaryButton")
        self._banner_settings_btn.clicked.connect(self._on_open_settings)
        banner_layout.addWidget(self._banner_settings_btn)

        layout.addWidget(self._banner)

        # Transcript display
        self._transcript = QTextBrowser()
        self._transcript.setOpenExternalLinks(False)
        self._transcript.setReadOnly(True)
        opt = self._transcript.document().defaultTextOption()
        opt.setWrapMode(QTextOption.WrapMode.WordWrap)
        self._transcript.document().setDefaultTextOption(opt)
        self._transcript.setStyleSheet(
            "QTextBrowser { background-color: #0E131D; border: 1px solid #1E283A; "
            "border-radius: 10px; padding: 14px; }"
        )
        layout.addWidget(self._transcript, 1)

        # Composer area
        composer_row = QHBoxLayout()
        composer_row.setSpacing(10)

        self._input = _ChatInputEdit()
        self._input.setPlaceholderText(
            "Ask LIOR anything (Enter to send, Shift+Enter for new line)..."
        )
        self._input.setFixedHeight(78)
        self._input.submit_requested.connect(self._on_send_clicked)
        composer_row.addWidget(self._input, 1)

        btn_col = QVBoxLayout()
        btn_col.setSpacing(6)

        self._send_btn = QPushButton("Send")
        self._send_btn.setObjectName("PrimaryButton")
        self._send_btn.setFixedWidth(104)
        self._send_btn.clicked.connect(self._on_send_clicked)
        btn_col.addWidget(self._send_btn)

        self._stop_btn = QPushButton("Stop")
        self._stop_btn.setObjectName("DangerButton")
        self._stop_btn.setFixedWidth(104)
        self._stop_btn.setVisible(False)
        self._stop_btn.clicked.connect(self._on_stop_clicked)
        btn_col.addWidget(self._stop_btn)

        btn_col.addStretch()
        composer_row.addLayout(btn_col)
        layout.addLayout(composer_row)

        # Subscribe to streaming events
        self._ctx.event_bus.subscribe(ChatStreamStartedEvent, self._on_stream_started)
        self._ctx.event_bus.subscribe(ChatStreamDeltaEvent, self._on_stream_delta)
        self._ctx.event_bus.subscribe(ChatStreamCompletedEvent, self._on_stream_completed)
        self._ctx.event_bus.subscribe(ChatStreamFailedEvent, self._on_stream_failed)
        self._ctx.event_bus.subscribe(SettingsUpdatedEvent, lambda _: self.refresh_providers())
        self._ctx.event_bus.subscribe(ProjectIndexedEvent, lambda _: self._refresh_project_status())

        self.refresh_providers()
        self._refresh_project_status()
        self._render_transcript()

    def refresh_providers(self) -> None:
        self._provider_combo.blockSignals(True)
        self._provider_combo.clear()
        active_id = self._ctx.config_manager.config.ai.active_provider_id
        selected_idx = 0
        for idx, pcfg in enumerate(self._ctx.provider_registry.list_configs()):
            self._provider_combo.addItem(f"{pcfg.display_name} — {pcfg.model}", pcfg.id)
            if pcfg.id == active_id:
                selected_idx = idx
        self._provider_combo.setCurrentIndex(selected_idx)
        self._provider_combo.blockSignals(False)
        self._update_provider_status()

    def _update_provider_status(self) -> None:
        from lior.intelligence.providers.base import is_local_url

        cfg = self._ctx.provider_registry.get_config()
        is_local = is_local_url(cfg.base_url)
        needs_key = cfg.requires_api_key and not is_local
        if is_local:
            self._mode_badge.setText("Local")
            self._mode_badge.setObjectName("BadgeLocal")
        else:
            self._mode_badge.setText("Cloud")
            self._mode_badge.setObjectName("BadgeCloud")
        self._mode_badge.style().unpolish(self._mode_badge)
        self._mode_badge.style().polish(self._mode_badge)

        if needs_key and not self._ctx.secret_vault.has_api_key(cfg.id):
            self._banner.setObjectName("BannerWarning")
            self._banner.style().unpolish(self._banner)
            self._banner.style().polish(self._banner)
            self._banner_label.setText(
                f"No API key is stored for {cfg.display_name}. Configure your key in AI Settings "
                "or switch to a local Ollama provider."
            )
            self._banner.setVisible(True)
        else:
            self._banner.setVisible(False)

    def _on_provider_changed(self, index: int) -> None:
        if index < 0:
            return
        provider_id = self._provider_combo.itemData(index)
        if not provider_id:
            return
        self._ctx.config_manager.config.ai.active_provider_id = str(provider_id)
        self._ctx.config_manager.save()
        self._ctx.event_bus.publish(SettingsUpdatedEvent(section="ai"))
        self._update_provider_status()

    def _on_project_context_toggled(self) -> None:
        self._ctx.config_manager.config.projects.include_project_context_in_chat = (
            self._use_project_cb.isChecked()
        )
        self._ctx.config_manager.save()

    def _refresh_project_status(self) -> None:
        ov = self._ctx.project_service.get_overview()
        if ov is None:
            self._project_badge.setText("No project indexed")
            self._project_badge.setObjectName("BadgePlanned")
        else:
            self._project_badge.setText(f"Project: {ov.name} ({ov.indexed_files} files)")
            self._project_badge.setObjectName("BadgeLocal")
        self._project_badge.style().unpolish(self._project_badge)
        self._project_badge.style().polish(self._project_badge)

    def _insert_quick_prompt(self, text: str) -> None:
        self._input.setPlainText(text)
        self._input.setFocus()

    def _on_send_clicked(self) -> None:
        if self._ctx.chat_service.is_streaming:
            return
        text = self._input.toPlainText().strip()
        if not text:
            return
        self._input.clear()
        self._ctx.chat_service.send_user_message(
            text,
            include_project_context=self._use_project_cb.isChecked(),
        )
        self._set_streaming_ui(True)
        self._render_transcript()

    def _on_stop_clicked(self) -> None:
        self._ctx.chat_service.cancel_active()

    def _on_clear_clicked(self) -> None:
        self._ctx.chat_service.clear_history()
        self._set_streaming_ui(False)
        self._render_transcript()

    def _on_stream_started(self, event: ChatStreamStartedEvent) -> None:
        self._streaming_msg_id = event.message_id
        self._set_streaming_ui(True)
        self._render_transcript()

    def _on_stream_delta(self, _event: ChatStreamDeltaEvent) -> None:
        self._render_transcript()

    def _on_stream_completed(self, _event: ChatStreamCompletedEvent) -> None:
        self._streaming_msg_id = None
        self._set_streaming_ui(False)
        self._render_transcript()

    def _on_stream_failed(self, event: ChatStreamFailedEvent) -> None:
        self._streaming_msg_id = None
        self._set_streaming_ui(False)
        self._banner.setObjectName("BannerError")
        self._banner.style().unpolish(self._banner)
        self._banner.style().polish(self._banner)
        self._banner_label.setText(event.error)
        self._banner.setVisible(True)
        self._render_transcript()

    def _set_streaming_ui(self, active: bool) -> None:
        self._send_btn.setEnabled(not active)
        self._provider_combo.setEnabled(not active)
        self._stop_btn.setVisible(active)

    def _render_transcript(self) -> None:
        history = self._ctx.chat_service.history
        if not history:
            self._transcript.setHtml(
                "<div style='color:#7E8BA3; padding:24px; text-align:center;'>"
                "<p style='font-size:15px; color:#DCE6F7; margin-bottom:6px;'>Ready for conversation</p>"
                "<p>Messages are sent only to your selected AI provider. "
                "Cloud providers require explicit permission via PermissionGate.</p>"
                "</div>"
            )
            return

        blocks: list[str] = []
        for msg in history:
            is_user = msg.role == ChatRole.USER
            speaker = "You" if is_user else f"LIOR ({msg.model or msg.provider_id or 'AI'})"
            bg = "#162033" if is_user else "#121824"
            border = "#284066" if is_user else "#1F2A3E"
            badge = ""
            if not is_user and msg.is_local is not None:
                badge_color = "#34D399" if msg.is_local else "#60A5FA"
                badge_txt = "LOCAL" if msg.is_local else "CLOUD"
                badge = (
                    f"<span style='font-size:10px; color:{badge_color}; "
                    f"margin-left:8px;'>[{badge_txt}]</span>"
                )

            if not msg.content and not msg.error:
                body_html = "<span style='color:#7E8BA3;'>Thinking / streaming...</span>"
            else:
                lines = msg.content.splitlines() or [msg.content]
                para_html = "".join(
                    f"<p dir='auto' style='margin:0 0 4px 0;'>{html.escape(line) or '&nbsp;'}</p>"
                    for line in lines
                )
                body_html = para_html
            if msg.error:
                err_html = html.escape(msg.error)
                body_html += (
                    f"<div dir='auto' style='margin-top:8px; color:#FCA5A5; "
                    f"background:#2A1418; padding:8px; border-radius:6px;'>{err_html}</div>"
                )

            blocks.append(
                f"<div style='background:{bg}; border:1px solid {border}; "
                f"border-radius:10px; padding:12px 14px; margin-bottom:10px;'>"
                f"<div style='font-size:11px; color:#8D9BB0; margin-bottom:6px;'>"
                f"<b>{html.escape(speaker)}</b>{badge}</div>"
                f"<div style='color:#E6EDF7; line-height:1.45;'>{body_html}</div>"
                f"</div>"
            )

        self._transcript.setHtml("".join(blocks))
        sb = self._transcript.verticalScrollBar()
        sb.setValue(sb.maximum())
