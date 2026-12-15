"""Append-only auditable activity log with automatic secret redaction."""

from __future__ import annotations

import json
import logging
import threading
from collections import deque
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from lior.contracts.events import AuditLoggedEvent
from lior.core.event_bus import EventBus
from lior.core.logging import redact_secrets

logger = logging.getLogger("lior.security.audit")


@dataclass(frozen=True, slots=True)
class AuditRecord:
    timestamp: str
    category: str
    action: str
    outcome: str
    details: str
    scope: str | None = None
    target: str | None = None


class AuditLog:
    """Persists security, permission, and AI provider activity in audit.jsonl."""

    def __init__(self, audit_file: Path, event_bus: EventBus, *, max_memory: int = 500) -> None:
        self._audit_file = audit_file
        self._event_bus = event_bus
        self._lock = threading.RLock()
        self._entries: deque[AuditRecord] = deque(maxlen=max_memory)
        self._load_existing()

    def _load_existing(self) -> None:
        if not self._audit_file.exists():
            return
        try:
            with self._audit_file.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        raw = json.loads(line)
                        self._entries.append(
                            AuditRecord(
                                timestamp=str(raw.get("timestamp", "")),
                                category=str(raw.get("category", "general")),
                                action=str(raw.get("action", "")),
                                outcome=str(raw.get("outcome", "")),
                                details=redact_secrets(str(raw.get("details", ""))),
                                scope=raw.get("scope"),
                                target=raw.get("target"),
                            )
                        )
                    except json.JSONDecodeError:
                        continue
        except OSError as exc:
            logger.warning("Could not read existing audit log %s: %s", self._audit_file, exc)

    def record(
        self,
        category: str,
        action: str,
        outcome: str,
        details: str,
        *,
        scope: str | None = None,
        target: str | None = None,
    ) -> AuditRecord:
        entry = AuditRecord(
            timestamp=datetime.now(UTC).isoformat(timespec="seconds"),
            category=category,
            action=action,
            outcome=outcome,
            details=redact_secrets(details),
            scope=scope,
            target=redact_secrets(target) if target else None,
        )
        with self._lock:
            self._entries.append(entry)
            try:
                self._audit_file.parent.mkdir(parents=True, exist_ok=True)
                with self._audit_file.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(asdict(entry), ensure_ascii=False) + "\n")
            except OSError as exc:
                logger.error("Failed writing audit record: %s", exc)

        self._event_bus.publish(
            AuditLoggedEvent(
                category=entry.category,
                action=entry.action,
                outcome=entry.outcome,
                details=entry.details,
            )
        )
        return entry

    def recent(self, limit: int = 200) -> list[AuditRecord]:
        with self._lock:
            items = list(self._entries)
        return items[-limit:][::-1]
