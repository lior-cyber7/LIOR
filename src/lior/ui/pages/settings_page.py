"""Application Settings page (AI providers, keyring API keys, connection test, general)."""

from __future__ import annotations

import asyncio
import logging

from PySide6.QtCore import QLocale, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from lior.app.bootstrap import ApplicationContext
from lior.contracts.events import SettingsUpdatedEvent
from lior.core.exceptions import SecurityError
from lior.intelligence.providers.base import is_local_url


class SettingsPage(QWidget):
    """Manages persistent settings and secure Windows Credential Manager API keys."""

    def __init__(self, ctx: ApplicationContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctx = ctx

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        title = QLabel("Settings")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

        tabs = QTabWidget()
        tabs.addTab(self._build_ai_tab(), "AI Providers")
        tabs.addTab(self._build_general_tab(), "General")
        tabs.addTab(self._build_scope_tab(), "Upcoming Modules (Phase 2–6)")
        layout.addWidget(tabs, 1)

        self._load_provider_fields()

    def _build_ai_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        form_card = QFrame()
        form_card.setObjectName("Card")
        form = QFormLayout(form_card)
        form.setContentsMargins(18, 16, 18, 16)
        form.setSpacing(12)

        self._provider_combo = QComboBox()
        for pcfg in self._ctx.provider_registry.list_configs():
            self._provider_combo.addItem(pcfg.display_name, pcfg.id)
        self._provider_combo.currentIndexChanged.connect(lambda _: self._load_provider_fields())
        form.addRow("Provider Profile:", self._provider_combo)

        self._model_edit = QLineEdit()
        form.addRow("Model ID:", self._model_edit)

        self._base_url_edit = QLineEdit()
        form.addRow("Base URL:", self._base_url_edit)

        key_row = QHBoxLayout()
        key_row.setSpacing(8)
        self._api_key_edit = QLineEdit()
        self._api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._api_key_edit.setPlaceholderText("Enter API key (stored in OS Credential Manager)")
        key_row.addWidget(self._api_key_edit, 1)

        self._clear_key_btn = QPushButton("Clear Stored Key")
        self._clear_key_btn.setObjectName("DangerButton")
        self._clear_key_btn.clicked.connect(self._on_clear_key)
        key_row.addWidget(self._clear_key_btn)
        form.addRow("API Key:", key_row)

        self._key_status_lbl = QLabel("")
        self._key_status_lbl.setObjectName("MutedText")
        form.addRow("Vault Status:", self._key_status_lbl)

        self._temp_spin = QDoubleSpinBox()
        self._temp_spin.setLocale(QLocale.c())
        self._temp_spin.setRange(0.0, 2.0)
        self._temp_spin.setSingleStep(0.1)
        form.addRow("Temperature:", self._temp_spin)

        self._tokens_spin = QSpinBox()
        self._tokens_spin.setLocale(QLocale.c())
        self._tokens_spin.setRange(64, 65536)
        self._tokens_spin.setSingleStep(256)
        form.addRow("Max Output Tokens:", self._tokens_spin)

        self._timeout_spin = QDoubleSpinBox()
        self._timeout_spin.setLocale(QLocale.c())
        self._timeout_spin.setRange(5.0, 600.0)
        self._timeout_spin.setSingleStep(5.0)
        form.addRow("Request Timeout (s):", self._timeout_spin)

        self._system_prompt_edit = QPlainTextEdit()
        self._system_prompt_edit.setFixedHeight(86)
        self._system_prompt_edit.setPlainText(self._ctx.config_manager.config.ai.system_prompt)
        form.addRow("System Instruction:", self._system_prompt_edit)

        layout.addWidget(form_card)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self._save_ai_btn = QPushButton("Save && Set Active Provider")
        self._save_ai_btn.setObjectName("PrimaryButton")
        self._save_ai_btn.clicked.connect(self._on_save_ai)
        btn_row.addWidget(self._save_ai_btn)

        self._test_btn = QPushButton("Test Connection")
        self._test_btn.setObjectName("SecondaryButton")
        self._test_btn.clicked.connect(self._on_test_connection)
        btn_row.addWidget(self._test_btn)

        btn_row.addStretch()
        layout.addLayout(btn_row)

        self._test_result_lbl = QLabel("")
        self._test_result_lbl.setWordWrap(True)
        self._test_result_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._test_result_lbl)

        layout.addStretch()
        return page

    def _build_general_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        card = QFrame()
        card.setObjectName("Card")
        form = QFormLayout(card)
        form.setContentsMargins(18, 16, 18, 16)
        form.setSpacing(12)

        self._lang_combo = QComboBox()
        self._lang_combo.addItem("English (UI & Chat)", "en")
        self._lang_combo.addItem("Arabic / English Bilingual Chat (UI stays English)", "ar-en")
        cur_lang = self._ctx.config_manager.config.general.language
        idx = self._lang_combo.findData(cur_lang)
        if idx >= 0:
            self._lang_combo.setCurrentIndex(idx)
        form.addRow("Language Preference:", self._lang_combo)

        self._log_level_combo = QComboBox()
        for lvl in ("INFO", "DEBUG", "WARNING"):
            self._log_level_combo.addItem(lvl, lvl)
        lvl_idx = self._log_level_combo.findData(
            self._ctx.config_manager.config.general.log_level.upper()
        )
        if lvl_idx >= 0:
            self._log_level_combo.setCurrentIndex(lvl_idx)
        form.addRow("Log Level:", self._log_level_combo)

        self._confirm_exit_cb = QCheckBox("Warn before closing while background tasks are active")
        self._confirm_exit_cb.setChecked(
            self._ctx.config_manager.config.general.confirm_on_exit_with_active_tasks
        )
        form.addRow("Lifecycle:", self._confirm_exit_cb)

        form.addRow("Data Directory:", QLabel(str(self._ctx.paths.data_dir)))
        layout.addWidget(card)

        save_btn = QPushButton("Save General Settings")
        save_btn.setObjectName("PrimaryButton")
        save_btn.setFixedWidth(180)
        save_btn.clicked.connect(self._on_save_general)
        layout.addWidget(save_btn)

        self._general_status_lbl = QLabel("")
        self._general_status_lbl.setObjectName("MutedText")
        layout.addWidget(self._general_status_lbl)

        layout.addStretch()
        return page

    def _build_scope_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)

        items = [
            ("Projects & Indexing", "Phase 2 Active — Repository scanner, AST/Tree-sitter, SQLite FTS5, Dependency Graph."),
            ("Coding, Diffs, Git & Tests", "Phase 3 — Context-aware changes, diff viewer, transactional patches, test runner."),
            ("Voice & 3D Avatar", "Phase 4 — Empirical AR/EN STT/TTS validation, audio pipeline, VRM + 2D fallback."),
            ("Desktop Awareness", "Phase 5 — Opt-in VS Code bridge, terminal context, explicit window capture."),
            ("Memory & Plugins", "Phase 6 — 5-scope editable memory store, task-based model routing, plugin API."),
        ]
        for heading, desc in items:
            card = QFrame()
            card.setObjectName("Card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(14, 12, 14, 12)
            h = QLabel(heading)
            h.setObjectName("SectionHeading")
            cl.addWidget(h)
            d = QLabel(desc)
            d.setObjectName("MutedText")
            d.setWordWrap(True)
            cl.addWidget(d)
            layout.addWidget(card)
        layout.addStretch()
        return page

    def refresh(self) -> None:
        active_id = self._ctx.config_manager.config.ai.active_provider_id
        idx = self._provider_combo.findData(active_id)
        if idx >= 0 and idx != self._provider_combo.currentIndex():
            self._provider_combo.blockSignals(True)
            self._provider_combo.setCurrentIndex(idx)
            self._provider_combo.blockSignals(False)
        self._load_provider_fields()

    def _selected_provider_id(self) -> str:
        return str(self._provider_combo.currentData() or self._ctx.config_manager.config.ai.active_provider_id)

    def _load_provider_fields(self) -> None:
        pid = self._selected_provider_id()
        cfg = self._ctx.provider_registry.get_config(pid)
        is_local = is_local_url(cfg.base_url)
        needs_key = cfg.requires_api_key and not is_local
        self._model_edit.setText(cfg.model)
        self._base_url_edit.setText(cfg.base_url)
        self._temp_spin.setValue(cfg.temperature)
        self._tokens_spin.setValue(cfg.max_tokens)
        self._timeout_spin.setValue(cfg.timeout_seconds)

        self._api_key_edit.clear()
        self._api_key_edit.setEnabled(needs_key)
        self._clear_key_btn.setEnabled(needs_key)
        if not needs_key:
            self._key_status_lbl.setText("Not required for local loopback endpoint.")
        elif self._ctx.secret_vault.has_api_key(pid):
            self._key_status_lbl.setText(
                f"API key stored securely ({self._ctx.secret_vault.backend_name}). Enter a new value to replace."
            )
        else:
            self._key_status_lbl.setText("No API key stored for this provider.")
        self._test_result_lbl.clear()

    def _apply_ai_form_to_config(self) -> str:
        pid = self._selected_provider_id()
        cfg = self._ctx.provider_registry.get_config(pid)
        cfg.model = self._model_edit.text().strip() or cfg.model
        cfg.base_url = self._base_url_edit.text().strip() or cfg.base_url
        cfg.temperature = float(self._temp_spin.value())
        cfg.max_tokens = int(self._tokens_spin.value())
        cfg.timeout_seconds = float(self._timeout_spin.value())
        self._ctx.config_manager.config.ai.active_provider_id = pid
        self._ctx.config_manager.config.ai.system_prompt = self._system_prompt_edit.toPlainText().strip()
        self._ctx.config_manager.save()

        new_key = self._api_key_edit.text().strip()
        needs_key = cfg.requires_api_key and not is_local_url(cfg.base_url)
        if needs_key and new_key:
            self._ctx.secret_vault.set_api_key(pid, new_key)
            self._api_key_edit.clear()
        return pid

    def _on_save_ai(self) -> None:
        try:
            pid = self._apply_ai_form_to_config()
        except SecurityError as exc:
            self._test_result_lbl.setText(f"[ERROR] {exc}")
            return
        self._ctx.audit_log.record(
            "settings",
            "update_ai_provider",
            "ok",
            f"Active provider set to {pid} ({self._ctx.provider_registry.get_config(pid).model}).",
        )
        self._ctx.event_bus.publish(SettingsUpdatedEvent(section="ai"))
        self._load_provider_fields()
        self._test_result_lbl.setText("Settings saved.")

    def _on_clear_key(self) -> None:
        pid = self._selected_provider_id()
        self._ctx.secret_vault.delete_api_key(pid)
        self._ctx.audit_log.record("settings", "clear_api_key", "ok", f"Cleared stored key for {pid}.")
        self._ctx.event_bus.publish(SettingsUpdatedEvent(section="ai"))
        self._load_provider_fields()

    def _on_test_connection(self) -> None:
        try:
            pid = self._apply_ai_form_to_config()
        except SecurityError as exc:
            self._test_result_lbl.setText(f"[ERROR] {exc}")
            return
        self._test_btn.setEnabled(False)
        self._test_result_lbl.setText("Testing connection...")

        async def _probe() -> None:
            try:
                health = await self._ctx.chat_service.test_provider(pid)
                latency = f" ({health.latency_ms} ms)" if health.latency_ms is not None else ""
                models_preview = (
                    f"\nSample models: {', '.join(health.available_models[:6])}"
                    if health.available_models
                    else ""
                )
                prefix = "PASS" if health.ok else "FAILED"
                self._test_result_lbl.setText(f"[{prefix}]{latency} {health.message}{models_preview}")
            except Exception as exc:
                self._test_result_lbl.setText(f"[FAILED] {exc}")
            finally:
                self._test_btn.setEnabled(True)

        asyncio.create_task(_probe())

    def _on_save_general(self) -> None:
        gen = self._ctx.config_manager.config.general
        gen.language = str(self._lang_combo.currentData())
        gen.log_level = str(self._log_level_combo.currentData())
        gen.confirm_on_exit_with_active_tasks = self._confirm_exit_cb.isChecked()
        logging.getLogger("lior").setLevel(getattr(logging, gen.log_level.upper(), logging.INFO))
        self._ctx.config_manager.save()
        self._ctx.audit_log.record("settings", "update_general", "ok", "Saved general settings.")
        self._ctx.event_bus.publish(SettingsUpdatedEvent(section="general"))
        self._general_status_lbl.setText("General settings saved.")
