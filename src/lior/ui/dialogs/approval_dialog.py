"""Modal authorization dialog invoked by PermissionGate when policy is ASK."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from lior.contracts.permissions import (
    SCOPE_DESCRIPTIONS,
    ApprovalDecision,
    ApprovalRequest,
    PermissionPolicy,
)


class ApprovalDialog(QDialog):
    """Explicit security confirmation dialog for sensitive operations."""

    def __init__(self, request: ApprovalRequest, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("LIOR — Authorization Required")
        self.setMinimumWidth(480)
        self.setModal(True)

        self._decision = ApprovalDecision(approved=False, reason="Cancelled by user.")

        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        layout.setContentsMargins(20, 20, 20, 20)

        scope_title, scope_desc = SCOPE_DESCRIPTIONS.get(
            request.scope, (request.scope.value, "")
        )

        header = QLabel(request.action_title)
        header.setObjectName("PageTitle")
        header.setWordWrap(True)
        layout.addWidget(header)

        scope_lbl = QLabel(f"Permission Scope: {scope_title}")
        scope_lbl.setObjectName("SectionHeading")
        layout.addWidget(scope_lbl)

        if scope_desc:
            desc_lbl = QLabel(scope_desc)
            desc_lbl.setObjectName("MutedText")
            desc_lbl.setWordWrap(True)
            layout.addWidget(desc_lbl)

        card = QFrame()
        card.setObjectName("BannerWarning" if request.is_destructive else "Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        card_layout.setSpacing(6)

        if request.target:
            target_lbl = QLabel(f"Target: {request.target}")
            target_lbl.setWordWrap(True)
            target_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            card_layout.addWidget(target_lbl)

        details_lbl = QLabel(request.details)
        details_lbl.setObjectName("MutedText")
        details_lbl.setWordWrap(True)
        details_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card_layout.addWidget(details_lbl)
        layout.addWidget(card)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        deny_btn = QPushButton("Deny")
        deny_btn.setObjectName("DangerButton")
        deny_btn.clicked.connect(self._on_deny)
        btn_row.addWidget(deny_btn)

        btn_row.addStretch()

        if not request.is_destructive:
            always_btn = QPushButton("Always Allow Scope")
            always_btn.setObjectName("SecondaryButton")
            always_btn.clicked.connect(self._on_always_allow)
            btn_row.addWidget(always_btn)

        allow_once_btn = QPushButton("Allow Once")
        allow_once_btn.setObjectName("PrimaryButton")
        allow_once_btn.setDefault(True)
        allow_once_btn.clicked.connect(self._on_allow_once)
        btn_row.addWidget(allow_once_btn)

        layout.addLayout(btn_row)

    @property
    def decision(self) -> ApprovalDecision:
        return self._decision

    def _on_deny(self) -> None:
        self._decision = ApprovalDecision(approved=False, reason="Denied by user.")
        self.reject()

    def _on_allow_once(self) -> None:
        self._decision = ApprovalDecision(approved=True, reason="Approved once by user.")
        self.accept()

    def _on_always_allow(self) -> None:
        self._decision = ApprovalDecision(
            approved=True,
            remember_policy=PermissionPolicy.ALLOW,
            reason="Approved and set scope policy to allow.",
        )
        self.accept()
