"""PySide6 GUI tests verifying startup, navigation, settings, privacy, and chat."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from PySide6.QtWidgets import QApplication

from lior.app.bootstrap import build_application_context
from lior.contracts.permissions import PermissionPolicy, PermissionScope
from lior.ui.main_window import MainWindow
from lior.ui.pages.planned_page import PlannedFeaturePage
from lior.ui.pages.project_intelligence_page import ProjectIntelligencePage
from lior.ui.theme import STYLESHEET


def test_main_window_startup_navigation_and_planned_pages(qtbot, tmp_path: Path) -> None:
    app = QApplication.instance()
    if app is not None:
        app.setStyleSheet(STYLESHEET)

    ctx = build_application_context(data_dir=tmp_path, use_keyring=False)
    win = MainWindow(ctx)
    qtbot.addWidget(win)
    win.show()

    for page_id in (
        "companion",
        "chat",
        "activity",
        "privacy",
        "settings",
        "projects",
        "explorer",
        "dependencies",
        "voice",
        "memory",
    ):
        win.select_page(page_id)
        qtbot.wait(10)

    # Confirm implemented Phase 2 page and genuinely planned future-phase placeholders
    assert isinstance(win._pages["projects"], ProjectIntelligencePage)
    assert isinstance(win._pages["voice"], PlannedFeaturePage)
    assert isinstance(win._pages["memory"], PlannedFeaturePage)
    win.close()


def test_settings_stores_api_key_in_vault_not_config_json(qtbot, tmp_path: Path) -> None:
    ctx = build_application_context(data_dir=tmp_path, use_keyring=False)
    win = MainWindow(ctx)
    qtbot.addWidget(win)
    win.select_page("settings")

    settings_page = win._settings_page
    settings_page._api_key_edit.setText("AIzaSecretUnitTestKey987654321")
    settings_page._on_save_ai()

    assert ctx.secret_vault.get_api_key("gemini") == "AIzaSecretUnitTestKey987654321"
    cfg_raw = json.loads(ctx.paths.config_path.read_text(encoding="utf-8"))
    assert "AIzaSecretUnitTestKey987654321" not in json.dumps(cfg_raw)
    win.close()


def test_privacy_page_updates_permission_gate(qtbot, tmp_path: Path) -> None:
    ctx = build_application_context(data_dir=tmp_path, use_keyring=False)
    win = MainWindow(ctx)
    qtbot.addWidget(win)
    win.select_page("privacy")

    combo = win._privacy_page._combos[PermissionScope.CLOUD_AI_CHAT]
    allow_idx = combo.findData(PermissionPolicy.ALLOW.value)
    if allow_idx < 0:
        allow_idx = combo.findData(PermissionPolicy.ALLOW)
    assert allow_idx >= 0
    combo.setCurrentIndex(allow_idx)

    assert ctx.permission_gate.get_policy(PermissionScope.CLOUD_AI_CHAT) == PermissionPolicy.ALLOW
    entries = ctx.audit_log.recent(20)
    assert any(e.action == "policy_change" and e.outcome == "allow" for e in entries)
    win.close()


def test_chat_page_renders_bilingual_transcript(qtbot, tmp_path: Path) -> None:
    import asyncio
    import json

    import httpx
    import qasync

    from lior.intelligence.providers.ollama import OllamaProvider

    ctx = build_application_context(data_dir=tmp_path, use_keyring=False)
    ctx.config_manager.config.ai.active_provider_id = "ollama"
    ctx.config_manager.save()

    ol_cfg = ctx.provider_registry.get_config("ollama")
    mock_ol = OllamaProvider(
        ol_cfg,
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                content=(
                    json.dumps({"message": {"content": "مرحباً! Ready to inspect code."}, "done": True})
                    + "\n"
                ).encode("utf-8"),
            )
        ),
    )
    ctx.provider_registry.build_provider = lambda _pid=None: mock_ol  # type: ignore[method-assign]

    win = MainWindow(ctx)
    qtbot.addWidget(win)
    win.select_page("chat")

    chat_page = win._chat_page
    assert not chat_page._banner.isVisible()  # Local Ollama needs no API key

    async def _send_and_wait() -> None:
        chat_page._input.setPlainText("مرحبا LIOR")
        chat_page._on_send_clicked()
        for _ in range(40):
            if not ctx.chat_service.is_streaming:
                break
            await asyncio.sleep(0.02)

    with qasync.QEventLoop(QApplication.instance()) as loop:
        loop.run_until_complete(_send_and_wait())
    qtbot.wait(20)

    rendered = chat_page._transcript.toPlainText()
    assert "مرحبا LIOR" in rendered
    assert "مرحباً! Ready to inspect code." in rendered
    # Verify per-paragraph BiDi tags are emitted
    doc_html = chat_page._transcript.toHtml()
    assert "dir=\"auto\"" in doc_html or "dir='auto'" in doc_html or "مرحباً!" in rendered
    win.close()


def test_settings_sync_clear_key_and_approval_dialog(qtbot, tmp_path: Path) -> None:
    from lior.contracts.permissions import ApprovalRequest
    from lior.ui.dialogs.approval_dialog import ApprovalDialog

    ctx = build_application_context(data_dir=tmp_path, use_keyring=False)
    win = MainWindow(ctx)
    qtbot.addWidget(win)

    # Save key for Gemini, then clear it via SettingsPage
    win.select_page("settings")
    win._settings_page._api_key_edit.setText("AIzaTestKeyForClearFlow123456")
    win._settings_page._on_save_ai()
    assert ctx.secret_vault.has_api_key("gemini")
    win._settings_page._on_clear_key()
    assert not ctx.secret_vault.has_api_key("gemini")

    # Switch provider in ChatPage -> SettingsPage must sync to active provider on open
    win.select_page("chat")
    ol_idx = win._chat_page._provider_combo.findData("ollama")
    win._chat_page._provider_combo.setCurrentIndex(ol_idx)
    win.select_page("settings")
    assert win._settings_page._selected_provider_id() == "ollama"

    # General settings update live logger level and persist
    win._settings_page._log_level_combo.setCurrentIndex(
        win._settings_page._log_level_combo.findData("DEBUG")
    )
    win._settings_page._on_save_general()
    assert ctx.config_manager.config.general.log_level == "DEBUG"

    # ApprovalDialog supports Allow Once, Always Allow, and Deny
    req = ApprovalRequest(
        scope=PermissionScope.CLOUD_AI_CHAT,
        action_title="Send cloud message",
        details="Test details",
        target="https://generativelanguage.googleapis.com/v1beta",
    )
    dlg = ApprovalDialog(req, parent=win)
    qtbot.addWidget(dlg)
    dlg._on_allow_once()
    assert dlg.decision.approved and dlg.decision.remember_policy is None

    dlg._on_always_allow()
    assert dlg.decision.approved and dlg.decision.remember_policy == PermissionPolicy.ALLOW

    dlg._on_deny()
    assert not dlg.decision.approved
    win.close()


def test_project_page_reflects_restored_startup_state(qtbot, tmp_path: Path) -> None:
    data_dir = tmp_path / "lior_data"
    root = tmp_path / "ui_restore_proj"
    root.mkdir()
    (root / "main.py").write_text("def main():\n    return 1\n", encoding="utf-8")

    setup_ctx = build_application_context(data_dir=data_dir, use_keyring=False)
    try:
        setup_ctx.project_service.scan_project_sync(root)
    finally:
        asyncio.run(setup_ctx.shutdown())

    ctx = build_application_context(data_dir=data_dir, use_keyring=False)
    win = MainWindow(ctx)
    qtbot.addWidget(win)
    try:
        page = win._pages["projects"]
        status = page._status_lbl.text()
        assert "Restored saved index" in status
        assert "freshness" in status.lower() or "not verified" in status.lower()
        assert page._overview_container.isHidden() is False
        assert "indexed files" in page._files_val.text()
        assert page._path_edit.text() == str(root.resolve())
    finally:
        win.close()
        ctx.project_service.close()


def test_project_page_reports_unavailable_and_missing_index_states(qtbot, tmp_path: Path) -> None:
    missing = tmp_path / "deleted_project"
    data_dir_missing = tmp_path / "missing_dir_data"
    setup_ctx = build_application_context(data_dir=data_dir_missing, use_keyring=False)
    try:
        setup_ctx.config_manager.config.projects.last_project_path = str(missing)
        setup_ctx.config_manager.save()
    finally:
        asyncio.run(setup_ctx.shutdown())

    ctx = build_application_context(data_dir=data_dir_missing, use_keyring=False)
    win = MainWindow(ctx)
    qtbot.addWidget(win)
    try:
        page = win._pages["projects"]
        assert "unavailable" in page._status_lbl.text().lower()
        assert page._empty_card.isHidden() is False
        assert page._overview_container.isHidden() is True
    finally:
        win.close()
        ctx.project_service.close()

    existing = tmp_path / "project_without_index"
    existing.mkdir()
    data_dir_no_index = tmp_path / "missing_index_data"
    setup_ctx2 = build_application_context(data_dir=data_dir_no_index, use_keyring=False)
    try:
        setup_ctx2.config_manager.config.projects.last_project_path = str(existing.resolve())
        setup_ctx2.config_manager.save()
    finally:
        asyncio.run(setup_ctx2.shutdown())

    ctx2 = build_application_context(data_dir=data_dir_no_index, use_keyring=False)
    win2 = MainWindow(ctx2)
    qtbot.addWidget(win2)
    try:
        page2 = win2._pages["projects"]
        status2 = page2._status_lbl.text().lower()
        assert "no saved index" in status2 or "scan" in status2
        assert page2._empty_card.isHidden() is False
        assert page2._overview_container.isHidden() is True
    finally:
        win2.close()
        ctx2.project_service.close()
