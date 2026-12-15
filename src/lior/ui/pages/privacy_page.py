"""Privacy & Permissions dashboard enforcing explicit authorization policies."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from lior.app.bootstrap import ApplicationContext
from lior.contracts.events import PermissionDecisionEvent
from lior.contracts.permissions import (
    SCOPE_DESCRIPTIONS,
    PermissionPolicy,
    PermissionScope,
)


class PrivacyPage(QWidget):
    """Displays local-vs-cloud transparency and manages PermissionGate policies."""

    def __init__(self, ctx: ApplicationContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._combos: dict[PermissionScope, QComboBox] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(14)

        title = QLabel("Privacy & Permissions")
        title.setObjectName("PageTitle")
        root.addWidget(title)

        subtitle = QLabel(
            "All sensitive capabilities are governed by PermissionGate. "
            "No file writes, terminal execution, microphone access, screen capture, or external "
            "context uploads occur without explicit authorization."
        )
        subtitle.setObjectName("MutedText")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        # Data boundary summary card
        summary_card = QFrame()
        summary_card.setObjectName("Card")
        s_layout = QVBoxLayout(summary_card)
        s_layout.setContentsMargins(16, 14, 16, 14)
        s_layout.setSpacing(6)

        self._boundary_lbl = QLabel("")
        self._boundary_lbl.setWordWrap(True)
        s_layout.addWidget(self._boundary_lbl)

        self._vault_lbl = QLabel("")
        self._vault_lbl.setObjectName("MutedText")
        self._vault_lbl.setWordWrap(True)
        s_layout.addWidget(self._vault_lbl)
        root.addWidget(summary_card)

        # Permission scopes scroll list
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        container = QWidget()
        list_layout = QVBoxLayout(container)
        list_layout.setContentsMargins(0, 0, 8, 0)
        list_layout.setSpacing(10)

        for scope in PermissionScope:
            scope_title, scope_desc = SCOPE_DESCRIPTIONS[scope]
            row_card = QFrame()
            row_card.setObjectName("Card")
            row_layout = QHBoxLayout(row_card)
            row_layout.setContentsMargins(16, 12, 16, 12)
            row_layout.setSpacing(14)

            text_col = QVBoxLayout()
            text_col.setSpacing(3)
            lbl_title = QLabel(scope_title)
            lbl_title.setObjectName("SectionHeading")
            text_col.addWidget(lbl_title)

            lbl_desc = QLabel(scope_desc)
            lbl_desc.setObjectName("MutedText")
            lbl_desc.setWordWrap(True)
            text_col.addWidget(lbl_desc)
            row_layout.addLayout(text_col, 1)

            combo = QComboBox()
            combo.setMinimumWidth(130)
            combo.addItem("Ask every time", PermissionPolicy.ASK.value)
            combo.addItem("Allow", PermissionPolicy.ALLOW.value)
            combo.addItem("Deny", PermissionPolicy.DENY.value)
            combo.currentIndexChanged.connect(
                lambda _idx, s=scope, c=combo: self._on_policy_selected(s, c)
            )
            self._combos[scope] = combo
            row_layout.addWidget(combo)

            list_layout.addWidget(row_card)

        list_layout.addStretch()
        scroll.setWidget(container)
        root.addWidget(scroll, 1)

        self._ctx.event_bus.subscribe(PermissionDecisionEvent, lambda _: self.refresh())
        self.refresh()

    def _on_policy_selected(self, scope: PermissionScope, combo: QComboBox) -> None:
        raw = combo.currentData()
        if raw is not None:
            policy = raw if isinstance(raw, PermissionPolicy) else PermissionPolicy(str(raw))
            self._ctx.permission_gate.set_policy(
                scope, policy, reason="Changed in Privacy & Permissions page"
            )

    def refresh(self) -> None:
        from lior.intelligence.providers.base import is_local_url

        cfg = self._ctx.provider_registry.get_config()
        if is_local_url(cfg.base_url):
            self._boundary_lbl.setText(
                f"Active AI Route: Local Endpoint ({cfg.display_name} -> {cfg.base_url}). "
                "Conversation stays on your local network/machine."
            )
        else:
            self._boundary_lbl.setText(
                f"Active AI Route: External Cloud ({cfg.display_name} -> {cfg.base_url}). "
                "Only user chat messages and system instructions are transmitted when authorized."
            )

        self._vault_lbl.setText(
            f"API Key Storage: {self._ctx.secret_vault.backend_name} "
            f"(persistent={self._ctx.secret_vault.is_persistent})  •  "
            f"Audit Log: {self._ctx.paths.audit_path}"
        )

        policies = self._ctx.permission_gate.all_policies()
        for scope, combo in self._combos.items():
            current = policies.get(scope, PermissionPolicy.ASK)
            combo.blockSignals(True)
            for idx in range(combo.count()):
                if str(combo.itemData(idx)) == current.value:
                    combo.setCurrentIndex(idx)
                    break
            combo.blockSignals(False)
