"""Honest placeholder view for subsystems scheduled in Phases 2–6."""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget


class PlannedFeaturePage(QWidget):
    """Clearly explains an unimplemented future subsystem without fabricated data."""

    def __init__(
        self,
        *,
        title: str,
        phase_label: str,
        summary: str,
        planned_capabilities: list[str],
        prerequisites: list[str],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        header = QLabel(title)
        header.setObjectName("PageTitle")
        layout.addWidget(header)

        badge = QLabel(f"{phase_label} — Not Yet Implemented")
        badge.setObjectName("BadgePlanned")
        badge.setFixedWidth(badge.sizeHint().width() + 16)
        layout.addWidget(badge)

        summary_lbl = QLabel(summary)
        summary_lbl.setObjectName("MutedText")
        summary_lbl.setWordWrap(True)
        layout.addWidget(summary_lbl)

        cap_card = QFrame()
        cap_card.setObjectName("Card")
        cap_layout = QVBoxLayout(cap_card)
        cap_layout.setContentsMargins(18, 16, 18, 16)
        cap_layout.setSpacing(8)

        cap_title = QLabel("Planned Real Capabilities")
        cap_title.setObjectName("SectionHeading")
        cap_layout.addWidget(cap_title)
        for item in planned_capabilities:
            lbl = QLabel(f"•  {item}")
            lbl.setWordWrap(True)
            cap_layout.addWidget(lbl)
        layout.addWidget(cap_card)

        pre_card = QFrame()
        pre_card.setObjectName("Card")
        pre_layout = QVBoxLayout(pre_card)
        pre_layout.setContentsMargins(18, 16, 18, 16)
        pre_layout.setSpacing(8)

        pre_title = QLabel("Phase Gate & Prerequisites")
        pre_title.setObjectName("SectionHeading")
        pre_layout.addWidget(pre_title)
        for item in prerequisites:
            lbl = QLabel(f"•  {item}")
            lbl.setObjectName("MutedText")
            lbl.setWordWrap(True)
            pre_layout.addWidget(lbl)
        layout.addWidget(pre_card)

        layout.addStretch()
