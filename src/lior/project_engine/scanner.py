"""Read-only repository scanner respecting ignore rules and excluding secrets."""

from __future__ import annotations

import hashlib
import json
import os
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pathspec

DEFAULT_EXCLUDED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "env",
        ".env",
        "node_modules",
        "__pycache__",
        "dist",
        "build",
        "coverage",
        "htmlcov",
        ".cache",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".tox",
        ".nox",
        ".eggs",
        "target",
        "bin",
        "obj",
        ".idea",
        ".vscode",
    }
)

SECRET_FILENAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".npmrc",
        ".pypirc",
        ".netrc",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "secrets.json",
        "credentials.json",
        "service_account.json",
    }
)

SECRET_EXTENSIONS: frozenset[str] = frozenset(
    {".pem", ".key", ".pfx", ".p12", ".jks", ".keystore", ".kdbx"}
)

EXTENSION_LANGUAGES: dict[str, str] = {
    ".py": "Python",
    ".pyi": "Python",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "CSS",
    ".json": "JSON",
    ".toml": "TOML",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".md": "Markdown",
    ".rst": "Markdown",
    ".c": "C",
    ".h": "C",
    ".cpp": "C++",
    ".hpp": "C++",
    ".cc": "C++",
    ".java": "Java",
    ".sql": "SQL",
    ".ps1": "PowerShell",
    ".sh": "Shell",
}

CONFIG_FILENAMES: frozenset[str] = frozenset(
    {
        "pyproject.toml",
        "setup.cfg",
        "setup.py",
        "package.json",
        "tsconfig.json",
        "vite.config.ts",
        "vite.config.js",
        "dockerfile",
        "docker-compose.yml",
        "docker-compose.yaml",
        ".gitignore",
        "makefile",
        "ruff.toml",
        ".eslintrc.json",
        "pytest.ini",
    }
)

MANIFEST_FILENAMES: frozenset[str] = frozenset(
    {
        "pyproject.toml",
        "setup.py",
        "requirements.txt",
        "requirements-dev.txt",
        "pipfile",
        "poetry.lock",
        "package.json",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "cargo.toml",
        "go.mod",
        "pom.xml",
    }
)

ENTRY_POINT_NAMES: frozenset[str] = frozenset(
    {
        "main.py",
        "app.py",
        "run.py",
        "manage.py",
        "__main__.py",
        "server.py",
        "cli.py",
        "index.ts",
        "index.js",
        "main.ts",
        "main.js",
        "app.ts",
        "app.js",
    }
)


@dataclass(frozen=True, slots=True)
class ScannedFile:
    rel_path: str
    abs_path: Path
    language: str
    size_bytes: int
    mtime_ns: int
    sha256: str
    is_config: bool
    is_manifest: bool
    is_test: bool
    is_entry_point_name: bool


@dataclass(slots=True)
class ScanResult:
    root_path: Path
    files: list[ScannedFile] = field(default_factory=list)
    skipped_files: int = 0
    excluded_secret_files: int = 0
    frameworks: list[str] = field(default_factory=list)
    manifest_entry_points: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def is_secret_path(rel_path: str) -> bool:
    """Return True if a path matches known secret or credential file patterns."""
    name = Path(rel_path).name.lower()
    if name in SECRET_FILENAMES or name.startswith(".env."):
        return True
    if Path(name).suffix in SECRET_EXTENSIONS:
        return True
    return any(tok in name for tok in ("secret", "credential", "private_key")) and Path(name).suffix in {
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".txt",
    }


def _is_binary_sample(sample: bytes) -> bool:
    return b"\x00" in sample


class ProjectScanner:
    """Safely walks a local repository without executing code or reading secrets."""

    def __init__(
        self,
        *,
        extra_excluded_dirs: set[str] | None = None,
        max_file_bytes: int = 1024 * 1024,
    ) -> None:
        self._excluded_dirs = set(DEFAULT_EXCLUDED_DIRS)
        if extra_excluded_dirs:
            self._excluded_dirs.update(d.strip().lower() for d in extra_excluded_dirs if d.strip())
        self._max_file_bytes = max_file_bytes

    def scan(
        self,
        root_path: Path,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        on_progress: Callable[[int, str], None] | None = None,
    ) -> ScanResult:
        root = root_path.resolve()
        if not root.exists() or not root.is_dir():
            raise FileNotFoundError(f"Project folder does not exist or is not a directory: {root}")

        result = ScanResult(root_path=root)
        gitignore_spec = self._load_gitignore(root)

        scanned_count = 0
        for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
            if is_cancelled and is_cancelled():
                raise InterruptedError("Project scan cancelled.")

            current_dir = Path(dirpath)
            rel_dir = current_dir.relative_to(root).as_posix()

            # Prune ignored and virtual/build directories before descending
            kept_dirs: list[str] = []
            for dname in sorted(dirnames):
                lower = dname.lower()
                if lower in self._excluded_dirs or lower.endswith(".egg-info"):
                    continue
                rel_sub = dname if rel_dir == "." else f"{rel_dir}/{dname}"
                if gitignore_spec and gitignore_spec.match_file(rel_sub + "/"):
                    continue
                kept_dirs.append(dname)
            dirnames[:] = kept_dirs

            for fname in sorted(filenames):
                if is_cancelled and is_cancelled():
                    raise InterruptedError("Project scan cancelled.")

                rel_file = fname if rel_dir == "." else f"{rel_dir}/{fname}"
                if gitignore_spec and gitignore_spec.match_file(rel_file):
                    result.skipped_files += 1
                    continue

                if is_secret_path(rel_file):
                    result.excluded_secret_files += 1
                    continue

                abs_file = current_dir / fname
                try:
                    stat = abs_file.stat()
                except OSError as exc:
                    result.skipped_files += 1
                    result.warnings.append(f"Could not stat {rel_file}: {exc}")
                    continue

                if stat.st_size > self._max_file_bytes:
                    result.skipped_files += 1
                    continue

                lower_name = fname.lower()
                ext = Path(lower_name).suffix
                language = EXTENSION_LANGUAGES.get(ext, "")
                if not language and lower_name in (CONFIG_FILENAMES | MANIFEST_FILENAMES):
                    language = "Config"
                if not language:
                    result.skipped_files += 1
                    continue

                try:
                    raw_bytes = abs_file.read_bytes()
                except OSError as exc:
                    result.skipped_files += 1
                    result.warnings.append(f"Could not read {rel_file}: {exc}")
                    continue

                if _is_binary_sample(raw_bytes[:4096]):
                    result.skipped_files += 1
                    continue

                sha = hashlib.sha256(raw_bytes).hexdigest()
                is_config = lower_name in CONFIG_FILENAMES or ext in {".toml", ".yaml", ".yml", ".ini"}
                is_manifest = lower_name in MANIFEST_FILENAMES or (
                    lower_name.startswith("requirements") and ext == ".txt"
                )
                is_test = self._looks_like_test(rel_file)
                is_entry = lower_name in ENTRY_POINT_NAMES

                scanned_file = ScannedFile(
                    rel_path=rel_file,
                    abs_path=abs_file,
                    language=language,
                    size_bytes=stat.st_size,
                    mtime_ns=stat.st_mtime_ns,
                    sha256=sha,
                    is_config=is_config,
                    is_manifest=is_manifest,
                    is_test=is_test,
                    is_entry_point_name=is_entry,
                )
                result.files.append(scanned_file)
                scanned_count += 1

                if is_manifest:
                    self._inspect_manifest(rel_file, raw_bytes, result)

                if on_progress:
                    # Emit deterministic raw counts; consumers choose their own throttling.
                    on_progress(scanned_count, rel_file)

        result.frameworks = sorted(set(result.frameworks))
        result.manifest_entry_points = sorted(set(result.manifest_entry_points))
        return result

    @staticmethod
    def _load_gitignore(root: Path) -> pathspec.PathSpec | None:
        gi = root / ".gitignore"
        if not gi.exists():
            return None
        try:
            lines = gi.read_text(encoding="utf-8", errors="replace").splitlines()
            return pathspec.PathSpec.from_lines("gitwildmatch", lines)
        except OSError:
            return None

    @staticmethod
    def _looks_like_test(rel_path: str) -> bool:
        parts = [p.lower() for p in Path(rel_path).parts]
        name = parts[-1] if parts else ""
        if "tests" in parts or "test" in parts or "__tests__" in parts:
            return True
        return (
            name.startswith("test_")
            or name.endswith("_test.py")
            or name.endswith(".test.ts")
            or name.endswith(".test.js")
            or name.endswith(".spec.ts")
            or name.endswith(".spec.js")
        )

    @staticmethod
    def _inspect_manifest(rel_path: str, raw_bytes: bytes, result: ScanResult) -> None:
        name = Path(rel_path).name.lower()
        text = raw_bytes.decode("utf-8", errors="replace")
        known_frameworks = {
            "pyside6": "PySide6",
            "pyqt6": "PyQt6",
            "pyqt5": "PyQt5",
            "fastapi": "FastAPI",
            "django": "Django",
            "flask": "Flask",
            "pydantic": "Pydantic",
            "sqlalchemy": "SQLAlchemy",
            "pytest": "pytest",
            "httpx": "httpx",
            "networkx": "NetworkX",
            "tree-sitter": "Tree-sitter",
            "react": "React",
            "next": "Next.js",
            "vue": "Vue",
            "vite": "Vite",
            "express": "Express",
            "tailwindcss": "Tailwind CSS",
        }
        lower_text = text.lower()
        for pkg, label in known_frameworks.items():
            if pkg in lower_text:
                result.frameworks.append(label)

        if name == "pyproject.toml":
            try:
                parsed = tomllib.loads(text)
                scripts = ((parsed.get("project") or {}).get("scripts")) or {}
                for cmd, target in scripts.items():
                    result.manifest_entry_points.append(f"{rel_path} [script {cmd} -> {target}]")
            except Exception:
                pass
        elif name == "package.json":
            try:
                parsed_json = json.loads(text)
                if main_field := parsed_json.get("main"):
                    result.manifest_entry_points.append(str(main_field))
            except json.JSONDecodeError:
                pass
