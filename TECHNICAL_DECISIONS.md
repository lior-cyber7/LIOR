# Project LIOR — Technical Decisions Log

## TD-001: Python Runtime Version (Python 3.12)
- **Decision:** Target Python `3.12` (`3.12.10` verified locally) with `requires-python = ">=3.12,<3.14"`.
- **Rationale:** Python 3.12 offers mature binary wheel coverage across `PySide6`, `qasync`, `tree-sitter`, `faster-whisper`, and `torch` (for later phases), avoiding preview-version wheel gaps (such as 3.15).

## TD-002: Native Desktop Shell (`PySide6` + `qasync`)
- **Decision:** Use `PySide6` (Qt 6 Widgets) bridged with `asyncio` via `qasync.QEventLoop`.
- **Rationale:** Genuine native Windows look, direct in-process Python integration, clean async HTTP streaming without freezing the GUI thread, and isolated `QWebEngineView` integration reserved strictly for WebGL 3D/graph views in later phases.
- **CPU/Hardware Guarantee:** Phase 1 uses pure Qt Widgets (`QWidget`, `QStackedWidget`, `QSplitter`, `QTextBrowser`/`QPlainTextEdit`) so startup does not require WebGL or dedicated GPU acceleration.

## TD-003: Minimal Core Dependencies & Direct `httpx` Provider Adapters
- **Decision:** Use `httpx` async SSE streaming directly inside `GeminiProvider`, `OpenAIProvider`, and `OllamaProvider` behind the `LLMProvider` protocol instead of pulling multiple heavy vendor SDKs into the core package.
- **Rationale:** Keeps core installation lean, gives exact control over request timeouts, stream cancellation, HTTP error classification (401/403/429/5xx/offline), and outbound payload inspection/redaction, while remaining trivial to test deterministically with `httpx.MockTransport`.

## TD-004: Practical Security via `PermissionGate`, `ApprovalGate`, and `keyring`
- **Decision:** Centralize sensitive capability checks (`cloud_ai_chat`, `cloud_project_context`, `file_write`, `terminal_exec`, `git_mutate`, `microphone`, `screen_capture`) in `lior.security.PermissionGate` backed by an append-only `AuditLog`. Store API keys in Windows Credential Manager via `keyring`.
- **Rationale:** Ensures security is enforced architecturally, never written to plain-text config/logs, and provides the user with clear visibility and immediate revocation.

## TD-005: Arabic & English Voice Validation Strategy (Deferred to Phase 4 Gate)
- **Decision:** Define `STTProvider`, `TTSProvider`, and `RealtimeVoiceProvider` interfaces early, but **do not** lock final default voice engines until empirical testing in Phase 4 measures Arabic, English, and mixed-language (Arabic + code identifiers) accuracy, latency, pronunciation, and echo/interruption behavior on CPU and optional GPU.
