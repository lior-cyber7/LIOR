# LIOR — Intelligent Desktop AI Companion

**LIOR** is a native Windows desktop AI companion and programming assistant built with **Python 3.12** and **PySide6**, designed around a local-first, hardware-independent modular architecture.

> **Current Status:** Phase 0 (Architecture) & Phase 1 (Foundation) in progress. See [PROGRESS.md](PROGRESS.md) for verified capabilities and [ROADMAP.md](ROADMAP.md) for upcoming phases.

## Phase 1 Capabilities
- Native dark workstation UI (`PySide6`) with structured navigation.
- Provider-independent AI chat (`Google Gemini`, `OpenAI / Compatible`, `Local Ollama`) with real async streaming.
- Secure API key storage via Windows Credential Manager (`keyring`).
- Centralized `PermissionGate`, `ApprovalGate`, and auditable Activity Center.
- Resilient error handling for missing API keys, offline networks, and provider errors.
- Honest status views for Phase 2–6 subsystems (not yet implemented).

## Setup (Windows / Python 3.12)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

## Launch

```powershell
python main.py
```

## Testing

```powershell
pytest
```

## Documentation
- [ARCHITECTURE.md](ARCHITECTURE.md)
- [ROADMAP.md](ROADMAP.md)
- [TECHNICAL_DECISIONS.md](TECHNICAL_DECISIONS.md)
- [SECURITY.md](SECURITY.md)
- [PROGRESS.md](PROGRESS.md)
