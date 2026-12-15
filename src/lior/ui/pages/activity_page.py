"""Activity Center page showing live background tasks and the auditable security log."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from lior.app.bootstrap import ApplicationContext
from lior.contracts.events import (
    AuditLoggedEvent,
    TaskCancelledEvent,
    TaskCompletedEvent,
    TaskFailedEvent,
    TaskStartedEvent,
)


class ActivityPage(QWidget):
    """Displays active/recent background tasks and the append-only security audit log."""

    def __init__(self, ctx: ApplicationContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctx = ctx

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        title = QLabel("Activity Center & Audit Log")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

        tasks_hdr = QHBoxLayout()
        tasks_lbl = QLabel("Background Tasks")
        tasks_lbl.setObjectName("SectionHeading")
        tasks_hdr.addWidget(tasks_lbl)
        tasks_hdr.addStretch()
        cancel_all_btn = QPushButton("Cancel Active Tasks")
        cancel_all_btn.setObjectName("SecondaryButton")
        cancel_all_btn.clicked.connect(self._cancel_running_tasks)
        tasks_hdr.addWidget(cancel_all_btn)
        layout.addLayout(tasks_hdr)

        self._tasks_table = QTableWidget(0, 4)
        self._tasks_table.setHorizontalHeaderLabels(["Task ID", "Title", "Status", "Error / Detail"])
        self._tasks_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._tasks_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tasks_table.setAlternatingRowColors(True)
        self._tasks_table.setMaximumHeight(175)
        layout.addWidget(self._tasks_table)

        audit_hdr = QHBoxLayout()
        audit_lbl = QLabel("Auditable Activity & Permission Log (Secrets Redacted)")
        audit_lbl.setObjectName("SectionHeading")
        audit_hdr.addWidget(audit_lbl)
        audit_hdr.addStretch()

        self._filter_edit = QLineEdit()
        self._filter_edit.setPlaceholderText("Filter audit entries...")
        self._filter_edit.setFixedWidth(240)
        self._filter_edit.textChanged.connect(lambda _: self.refresh_audit())
        audit_hdr.addWidget(self._filter_edit)

        refresh_btn = QPushButton("Refresh")
        refresh_btn.setObjectName("SecondaryButton")
        refresh_btn.clicked.connect(self.refresh)
        audit_hdr.addWidget(refresh_btn)
        layout.addLayout(audit_hdr)

        self._audit_table = QTableWidget(0, 6)
        self._audit_table.setHorizontalHeaderLabels(
            ["Timestamp (UTC)", "Category", "Action", "Outcome", "Scope / Target", "Details"]
        )
        hdr = self._audit_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self._audit_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._audit_table.setAlternatingRowColors(True)
        layout.addWidget(self._audit_table, 1)

        for ev in (TaskStartedEvent, TaskCompletedEvent, TaskFailedEvent, TaskCancelledEvent):
            self._ctx.event_bus.subscribe(ev, lambda _: self.refresh_tasks())
        self._ctx.event_bus.subscribe(AuditLoggedEvent, lambda _: self.refresh_audit())

        self.refresh()

    def _cancel_running_tasks(self) -> None:
        for rec in self._ctx.task_manager.list_tasks():
            if rec.status == "running" and rec.cancellable:
                self._ctx.task_manager.cancel(rec.task_id)
        self.refresh_tasks()

    def refresh(self) -> None:
        self.refresh_tasks()
        self.refresh_audit()

    def refresh_tasks(self) -> None:
        records = list(reversed(self._ctx.task_manager.list_tasks()))
        self._tasks_table.setRowCount(len(records))
        for row, rec in enumerate(records):
            self._tasks_table.setItem(row, 0, QTableWidgetItem(rec.task_id))
            self._tasks_table.setItem(row, 1, QTableWidgetItem(rec.title))
            self._tasks_table.setItem(row, 2, QTableWidgetItem(rec.status))
            self._tasks_table.setItem(row, 3, QTableWidgetItem(rec.error or ""))

    def refresh_audit(self) -> None:
        query = self._filter_edit.text().strip().lower()
        entries = self._ctx.audit_log.recent(250)
        if query:
            entries = [
                e
                for e in entries
                if query in e.category.lower()
                or query in e.action.lower()
                or query in e.outcome.lower()
                or query in e.details.lower()
                or query in (e.scope or "").lower()
                or query in (e.target or "").lower()
            ]
        self._audit_table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            scope_target = " / ".join(p for p in (entry.scope, entry.target) if p)
            values = [
                entry.timestamp,
                entry.category,
                entry.action,
                entry.outcome,
                scope_target,
                entry.details,
            ]
            for col, val in enumerate(values):
                item = QTableWidgetItem(val)
                if col == 3:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self._audit_table.setItem(row, col, item)
