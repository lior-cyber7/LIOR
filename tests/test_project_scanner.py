"""Focused automated tests for ProjectScanner (read-only, deterministic)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from lior.project_engine.scanner import ProjectScanner, is_secret_path


def _relpaths(result) -> list[str]:
    return sorted(f.rel_path for f in result.files)


def test_scan_basic_detects_source_files_and_relative_paths(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('hello')\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    (tmp_path / "ignored.txt").write_text("plain text\n", encoding="utf-8")  # unsupported extension

    result = ProjectScanner().scan(tmp_path)

    assert result.root_path == tmp_path.resolve()
    assert _relpaths(result) == ["README.md", "src/main.py"]

    py = next(f for f in result.files if f.rel_path == "src/main.py")
    assert py.language == "Python"
    assert py.abs_path == (tmp_path / "src" / "main.py").resolve()
    assert py.size_bytes > 0
    assert len(py.sha256) == 64
    assert py.is_entry_point_name is True
    assert py.is_manifest is False
    assert result.skipped_files == 1  # ignored.txt unsupported


def test_scan_empty_project_returns_empty_result(tmp_path: Path) -> None:
    result = ProjectScanner().scan(tmp_path)

    assert result.files == []
    assert result.skipped_files == 0
    assert result.excluded_secret_files == 0
    assert result.frameworks == []
    assert result.manifest_entry_points == []
    assert result.warnings == []


def test_scan_missing_or_invalid_project_raises_filenotfound(tmp_path: Path) -> None:
    missing = tmp_path / "nope"
    with pytest.raises(FileNotFoundError):
        ProjectScanner().scan(missing)

    file_path = tmp_path / "not_a_dir.py"
    file_path.write_text("x=1\n", encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        ProjectScanner().scan(file_path)


def test_gitignore_excludes_ignored_files_and_directories(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("ignored_dir/\nignored.py\n*.log\n", encoding="utf-8")
    (tmp_path / "ignored_dir").mkdir()
    (tmp_path / "ignored_dir" / "inside.py").write_text("print('ignored')\n", encoding="utf-8")
    (tmp_path / "ignored.py").write_text("print('ignored')\n", encoding="utf-8")
    (tmp_path / "notes.log").write_text("log\n", encoding="utf-8")
    (tmp_path / "keep.py").write_text("print('keep')\n", encoding="utf-8")

    result = ProjectScanner().scan(tmp_path)

    assert _relpaths(result) == [".gitignore", "keep.py"]
    # ignored.py, notes.log are skipped by gitignore; ignored_dir is pruned (no file-level skip recorded)
    assert result.skipped_files == 2


def test_gitignore_nested_rules_and_negation_behavior(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("*.md\n!keep.md\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / ".gitignore").write_text("local_only.py\n", encoding="utf-8")
    (tmp_path / "keep.md").write_text("keep\n", encoding="utf-8")
    (tmp_path / "drop.md").write_text("drop\n", encoding="utf-8")
    (tmp_path / "sub" / "local_only.py").write_text("print('local')\n", encoding="utf-8")
    (tmp_path / "sub" / "keep.py").write_text("print('ok')\n", encoding="utf-8")

    result = ProjectScanner().scan(tmp_path)

    # Actual implementation loads only root .gitignore (no nested .gitignore support).
    # Root negation is supported by pathspec gitwildmatch.
    rels = _relpaths(result)
    assert "keep.md" in rels
    assert "drop.md" not in rels
    assert "sub/keep.py" in rels
    assert "sub/local_only.py" in rels  # nested .gitignore not applied by current scanner


def test_default_exclusions_and_egg_info_are_pruned(tmp_path: Path) -> None:
    # Representative defaults from implementation (not exhaustive)
    excluded = [
        ".git",
        ".venv",
        "node_modules",
        "__pycache__",
        "dist",
        "build",
        ".pytest_cache",
    ]
    for name in excluded:
        d = tmp_path / name
        d.mkdir()
        (d / "hidden.py").write_text("print('hidden')\n", encoding="utf-8")

    (tmp_path / "mypkg.egg-info").mkdir()
    (tmp_path / "mypkg.egg-info" / "PKG-INFO").write_text("Name: demo\n", encoding="utf-8")  # no ext, but dir pruned

    (tmp_path / "visible.py").write_text("print('visible')\n", encoding="utf-8")

    result = ProjectScanner().scan(tmp_path)

    assert _relpaths(result) == ["visible.py"]
    assert result.skipped_files == 0


def test_extra_excluded_dirs_are_respected_case_insensitively(tmp_path: Path) -> None:
    (tmp_path / "CustomTmp").mkdir()
    (tmp_path / "CustomTmp" / "note.py").write_text("print('x')\n", encoding="utf-8")
    (tmp_path / "keep.py").write_text("print('ok')\n", encoding="utf-8")

    result = ProjectScanner(extra_excluded_dirs={" customtmp "}).scan(tmp_path)

    assert _relpaths(result) == ["keep.py"]


def test_secret_filtering_excludes_sensitive_files_but_not_normal_files(tmp_path: Path) -> None:
    # Should be excluded by scanner secret rules
    secret_files = [
        ".env",
        ".env.local",
        "secrets.json",
        "credentials.json",
        "id_rsa",
        "private_key.pem",
        "server.key",
        "notes.secret.json",
        "db_credentials.yaml",
    ]
    for name in secret_files:
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("DUMMY_TEST_VALUE_NOT_A_REAL_SECRET\n", encoding="utf-8")

    # Should NOT be excluded as secrets by current implementation
    (tmp_path / "secret_notes.md").write_text("safe placeholder\n", encoding="utf-8")
    (tmp_path / "config.json").write_text('{"ok": true}\n', encoding="utf-8")

    result = ProjectScanner().scan(tmp_path)

    rels = _relpaths(result)
    assert "config.json" in rels
    assert "secret_notes.md" in rels  # markdown not in secret name+suffix rule
    assert result.excluded_secret_files == len(secret_files)
    for name in secret_files:
        assert name not in rels


def test_is_secret_path_direct_cases() -> None:
    assert is_secret_path(".env") is True
    assert is_secret_path(".env.production") is True
    assert is_secret_path("certs/private.pem") is True
    assert is_secret_path("config/credentials.json") is True
    assert is_secret_path("config/db_credentials.yaml") is True
    assert is_secret_path("notes/secret_notes.md") is False  # current rule is extension-gated for keyword matches
    assert is_secret_path("src/app.py") is False


def test_binary_files_are_skipped(tmp_path: Path) -> None:
    (tmp_path / "good.py").write_text("print('ok')\n", encoding="utf-8")
    (tmp_path / "binary_like.py").write_bytes(b"print('hi')\x00\x01\x02")

    result = ProjectScanner().scan(tmp_path)

    assert _relpaths(result) == ["good.py"]
    assert result.skipped_files == 1


def test_max_file_size_limit_skips_large_files(tmp_path: Path) -> None:
    (tmp_path / "small.py").write_text("a=1\n", encoding="utf-8")
    (tmp_path / "large.py").write_text("x" * 200, encoding="utf-8")

    result = ProjectScanner(max_file_bytes=50).scan(tmp_path)

    assert _relpaths(result) == ["small.py"]
    assert result.skipped_files == 1


def test_unsupported_extension_and_unknown_config_name_handling(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("hello\n", encoding="utf-8")  # unsupported
    (tmp_path / "Makefile").write_text("all:\n\t@echo hi\n", encoding="utf-8")  # config filename, no ext
    (tmp_path / "randomfile").write_text("???\n", encoding="utf-8")  # unsupported no ext

    result = ProjectScanner().scan(tmp_path)

    rels = _relpaths(result)
    assert "Makefile" in rels
    assert "notes.txt" not in rels
    assert "randomfile" not in rels
    mk = next(f for f in result.files if f.rel_path == "Makefile")
    assert mk.language == "Config"
    assert mk.is_config is True
    assert result.skipped_files == 2


def test_manifest_and_framework_detection_and_entrypoint_flags(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        """
[project]
name = "demo"
dependencies = ["fastapi>=0.1", "pydantic>=2"]

[project.scripts]
demo = "demo.main:main"
""".strip(),
        encoding="utf-8",
    )
    (tmp_path / "package.json").write_text(
        '{"name":"demo","main":"src/index.js","dependencies":{"react":"18.0.0","vite":"5.0.0"}}',
        encoding="utf-8",
    )
    (tmp_path / "requirements-dev.txt").write_text("pytest>=8\nhttpx>=0.27\n", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('run')\n", encoding="utf-8")

    result = ProjectScanner().scan(tmp_path)

    rels = _relpaths(result)
    assert "pyproject.toml" in rels
    assert "package.json" in rels
    assert "requirements-dev.txt" in rels
    assert "src/main.py" in rels

    pyproj = next(f for f in result.files if f.rel_path == "pyproject.toml")
    assert pyproj.is_manifest is True
    assert pyproj.is_config is True
    main = next(f for f in result.files if f.rel_path == "src/main.py")
    assert main.is_entry_point_name is True

    # Frameworks are collected from inspected manifest text (lowercased match)
    assert "FastAPI" in result.frameworks
    assert "Pydantic" in result.frameworks
    assert "React" in result.frameworks
    assert "Vite" in result.frameworks
    assert "pytest" in result.frameworks
    assert "httpx" in result.frameworks

    # Entry points declared in manifests
    assert "pyproject.toml [script demo -> demo.main:main]" in result.manifest_entry_points
    assert "src/index.js" in result.manifest_entry_points


def test_cancellation_raises_interrupted_error(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("a=1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("b=2\n", encoding="utf-8")

    calls = {"n": 0}

    def cancel_after_first() -> bool:
        calls["n"] += 1
        return calls["n"] > 1

    # Cancellation is checked before each file; this should interrupt deterministically.
    with pytest.raises(InterruptedError):
        ProjectScanner().scan(tmp_path, is_cancelled=cancel_after_first)


def test_progress_callback_invoked_for_each_scanned_file(tmp_path: Path) -> None:
    for i in range(12):
        (tmp_path / f"f{i:02d}.py").write_text(f"x={i}\n", encoding="utf-8")

    progress: list[tuple[int, str]] = []
    result = ProjectScanner().scan(tmp_path, on_progress=lambda n, rel: progress.append((n, rel)))

    assert len(result.files) == 12
    # Scanner emits deterministic raw counts; consumers apply their own throttling.
    assert progress == [(i + 1, f"f{i:02d}.py") for i in range(12)]


def test_cancellation_before_traversal_does_no_work(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("x=1\n", encoding="utf-8")
    progress: list[tuple[int, str]] = []

    with pytest.raises(InterruptedError):
        ProjectScanner().scan(
            tmp_path,
            is_cancelled=lambda: True,
            on_progress=lambda n, rel: progress.append((n, rel)),
        )

    assert progress == []


def test_cancellation_during_directory_traversal_is_deterministic(tmp_path: Path) -> None:
    for name in ("sub", "other"):
        sub = tmp_path / name
        sub.mkdir()
        (sub / "file.py").write_text("x=1\n", encoding="utf-8")
    checks = {"n": 0}

    def cancel_on_second_directory() -> bool:
        checks["n"] += 1
        return checks["n"] >= 2

    with pytest.raises(InterruptedError):
        ProjectScanner().scan(tmp_path, is_cancelled=cancel_on_second_directory)

    assert checks["n"] == 2


def test_repeated_cancellation_checks_are_idempotent(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("x=1\n", encoding="utf-8")
    checks = {"n": 0}

    def always_cancel() -> bool:
        checks["n"] += 1
        return True

    for _ in range(3):
        with pytest.raises(InterruptedError):
            ProjectScanner().scan(tmp_path, is_cancelled=always_cancel)

    assert checks["n"] == 3


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="os.symlink not available on this platform")
def test_symlinked_directory_is_not_followed(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (real / "inside.py").write_text("print('inside')\n", encoding="utf-8")
    (tmp_path / "root.py").write_text("print('root')\n", encoding="utf-8")

    link = tmp_path / "linked"
    try:
        os.symlink(real, link, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation not permitted: {exc}")

    result = ProjectScanner().scan(tmp_path)

    rels = _relpaths(result)
    assert "root.py" in rels
    assert "real/inside.py" in rels
    assert "linked/inside.py" not in rels  # followlinks=False
