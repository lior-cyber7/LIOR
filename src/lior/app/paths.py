"""Resolved local data directories (kept outside analyzed repositories)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class AppPaths:
    data_dir: Path
    config_path: Path
    audit_path: Path
    logs_dir: Path
    indexes_dir: Path

    @classmethod
    def resolve(cls, override_dir: Path | None = None) -> AppPaths:
        if override_dir is not None:
            base = override_dir
        elif env_dir := os.environ.get("LIOR_DATA_DIR"):
            base = Path(env_dir)
        elif local_app_data := os.environ.get("LOCALAPPDATA"):
            base = Path(local_app_data) / "Lior"
        else:
            base = Path.home() / ".lior"

        return cls(
            data_dir=base,
            config_path=base / "config.json",
            audit_path=base / "audit.jsonl",
            logs_dir=base / "logs",
            indexes_dir=base / "indexes",
        )
