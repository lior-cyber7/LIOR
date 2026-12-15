"""Companion Overview page — honest Phase 1 status hub without fabricated metrics."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from lior.app.bootstrap import ApplicationContext


class CompanionPage(QWidget):
    """Displays verified Phase 1 runtime status and quick workstation actions."""

    def __init__(
        self,
        ctx: ApplicationContext,
        on_navigate: Callable[[str], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._on_navigate = on_navigate

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(18)

        title = QLabel("LIOR Workstation — Companion Overview")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

        subtitle = QLabel(
            "Phases 1–2 Foundation & Project Intelligence are active. Local-first indexing, "
            "static AST/Tree-sitter parsing, dependency visualization, and permission-gated AI chat are operational."
        )
        subtitle.setObjectName("MutedText")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)

        grid = QGridLayout()
        grid.setSpacing(14)

        self._provider_card, self._provider_val, self._provider_hint = self._make_card(
            "Active AI Provider", "—", "—"
        )
        self._vault_card, self._vault_val, self._vault_hint = self._make_card(
            "Secret Vault", "—", "—"
        )
        self._perm_card, self._perm_val, self._perm_hint = self._make_card(
            "Permission Gate", "—", "—"
        )
        self._phase_card, self._phase_val, self._phase_hint = self._make_card(
            "Subsystem Availability", "Phases 1–2 Active", "Phases 3–6 remain disabled until accepted."
        )

        grid.addWidget(self._provider_card, 0, 0)
        grid.addWidget(self._vault_card, 0, 1)
        grid.addWidget(self._perm_card, 1, 0)
        grid.addWidget(self._phase_card, 1, 1)
        layout.addLayout(grid)

        actions_card = QFrame()
        actions_card.setObjectName("Card")
        actions_layout = QVBoxLayout(actions_card)
        actions_layout.setContentsMargins(18, 16, 18, 16)
        actions_layout.setSpacing(12)

        actions_heading = QLabel("Quick Actions")
        actions_heading.setObjectName("SectionHeading")
        actions_layout.addWidget(actions_heading)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        chat_btn = QPushButton("Open AI Chat")
        chat_btn.setObjectName("PrimaryButton")
        chat_btn.clicked.connect(lambda: self._on_navigate("chat"))
        btn_row.addWidget(chat_btn)

        proj_btn = QPushButton("Analyze a Project")
        proj_btn.setObjectName("SecondaryButton")
        proj_btn.clicked.connect(lambda: self._on_navigate("projects"))
        btn_row.addWidget(proj_btn)

        settings_btn = QPushButton("Configure AI Provider && Keys")
        settings_btn.setObjectName("SecondaryButton")
        settings_btn.clicked.connect(lambda: self._on_navigate("settings"))
        btn_row.addWidget(settings_btn)

        privacy_btn = QPushButton("Review Privacy && Permissions")
        privacy_btn.setObjectName("SecondaryButton")
        privacy_btn.clicked.connect(lambda: self._on_navigate("privacy"))
        btn_row.addWidget(privacy_btn)

        activity_btn = QPushButton("View Activity && Audit Log")
        activity_btn.setObjectName("SecondaryButton")
        activity_btn.clicked.connect(lambda: self._on_navigate("activity"))
        btn_row.addWidget(activity_btn)
        btn_row.addStretch()

        actions_layout.addLayout(btn_row)
        layout.addWidget(actions_card)

        avatar_notice = QFrame()
        avatar_notice.setObjectName("Card")
        av_layout = QVBoxLayout(avatar_notice)
        av_layout.setContentsMargins(18, 14, 18, 14)
        av_layout.setSpacing(6)
        av_title = QLabel("Virtual Character & Voice (Scheduled for Phase 4)")
        av_title.setObjectName("SectionHeading")
        av_layout.addWidget(av_title)
        av_desc = QLabel(
            "3D VRM rendering, lip synchronization, and Arabic/English speech pipelines are intentionally "
            "held until Phase 4 so Phase 1–3 core intelligence and safety are verified first."
        )
        av_desc.setObjectName("MutedText")
        av_desc.setWordWrap(True)
        av_layout.addWidget(av_desc)
        layout.addWidget(avatar_notice)

        layout.addStretch()
        self.refresh()

    @staticmethod
    def _make_card(title: str, value: str, hint: str) -> tuple[QFrame, QLabel, QLabel]:
        card = QFrame()
        card.setObjectName("StatusCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 14, 16, 14)
        card_layout.setSpacing(6)

        title_lbl = QLabel(title)
        title_lbl.setObjectName("MutedText")
        card_layout.addWidget(title_lbl)

        value_lbl = QLabel(value)
        value_lbl.setObjectName("SectionHeading")
        value_lbl.setWordWrap(True)
        card_layout.addWidget(value_lbl)

        hint_lbl = QLabel(hint)
        hint_lbl.setObjectName("MutedText")
        hint_lbl.setWordWrap(True)
        card_layout.addWidget(hint_lbl)
        return card, value_lbl, hint_lbl

    def refresh(self) -> None:
        from lior.intelligence.providers.base import is_local_url

        cfg = self._ctx.provider_registry.get_config()
        is_local = is_local_url(cfg.base_url)
        needs_key = cfg.requires_api_key and not is_local
        has_key = self._ctx.secret_vault.has_api_key(cfg.id) if needs_key else True
        mode = "Local endpoint" if is_local else "Cloud endpoint"
        key_state = "Not required" if not needs_key else ("Key stored" if has_key else "API key missing")
        self._provider_val.setText(f"{cfg.display_name} ({cfg.model})")
        self._provider_hint.setText(f"{mode} • {key_state}")

        vault_mode = (
            f"OS Keyring ({self._ctx.secret_vault.backend_name})"
            if self._ctx.secret_vault.is_persistent
            else "Session Memory Only (OS keyring unavailable)"
        )
        self._vault_val.setText(vault_mode)
        self._vault_hint.setText(f"Config path: {self._ctx.paths.config_path}")

        policies = self._ctx.permission_gate.all_policies()
        counts = {"allow": 0, "ask": 0, "deny": 0}
        for p in policies.values():
            counts[p.value] = counts.get(p.value, 0) + 1
        self._perm_val.setText(
            f"{counts['ask']} Ask  •  {counts['deny']} Deny  •  {counts['allow']} Allow"
        )
        self._perm_hint.setText(f"Audit records stored: {len(self._ctx.audit_log.recent(500))}")
