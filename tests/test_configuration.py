"""Tests for configuration loading, atomic persistence, and corrupt-backup recovery."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from lior.app.configuration import ConfigManager
from lior.app.paths import AppPaths
from lior.core.exceptions import ConfigurationError


def test_app_paths_override(tmp_path: Path) -> None:
    paths = AppPaths.resolve(tmp_path)
    assert paths.data_dir == tmp_path
    assert paths.config_path == tmp_path / "config.json"
    assert paths.audit_path == tmp_path / "audit.jsonl"
    assert paths.logs_dir == tmp_path / "logs"


def test_config_creates_defaults_and_persists_without_secrets(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    mgr = ConfigManager(cfg_path)
    assert cfg_path.exists()
    assert mgr.config.ai.active_provider_id == "gemini"
    assert "ollama" in mgr.config.ai.providers

    mgr.config.ai.active_provider_id = "ollama"
    mgr.save()

    reloaded = ConfigManager(cfg_path)
    assert reloaded.config.ai.active_provider_id == "ollama"
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    for pdata in raw["ai"]["providers"].values():
        assert "api_key" not in pdata


def test_corrupt_config_creates_backup_instead_of_overwriting(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text("{not valid json", encoding="utf-8")

    with pytest.raises(ConfigurationError):
        ConfigManager(cfg_path)

    backups = list(tmp_path.glob("config.corrupt-*.json"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{not valid json"
