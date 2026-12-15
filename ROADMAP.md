# Project LIOR — Development Roadmap

Each phase has strict entry and exit gates. No phase begins until the preceding phase is implemented, tested, documented, and accepted.

## Phase 0 — Research, Environment & Architecture (Current)
- [x] Evaluate requirements, hardware constraints, 3-tier options, and technical risks.
- [ ] Verify clean Python 3.12 virtual environment and base dependencies.
- [ ] Deliver foundational documents (`ARCHITECTURE.md`, `ROADMAP.md`, `TECHNICAL_DECISIONS.md`, `SECURITY.md`, `PROGRESS.md`).

## Phase 1 — LIOR Foundation (Current Target)
**Scope:**
- Native PySide6 dark workstation shell with responsive 10-section navigation.
- Honest status indicators for Phase 2–6 modules (explicitly marked as unimplemented; zero fake data).
- Core runtime: `EventBus`, `TaskManager` (cancellation & progress), `ServiceRegistry`, redacted structured logging.
- Practical security: `PermissionGate`, `ApprovalGate`, `SecretVault` (`keyring`), auditable `ActivityLog`, and Privacy & Permissions controls.
- Settings UI (General, AI, Voice/Avatar/Projects/Privacy/Advanced stubs clearly scoped).
- Provider-independent AI brain (`LLMProvider` protocol): Google Gemini, OpenAI-compatible, and Local Ollama adapters with async streaming, error handling, and cloud-permission enforcement.
- Real streaming AI Chat page with markdown/code formatting, cancellation, and error recovery.

**Acceptance Criteria:**
- Launches reliably on Windows CPU-only machines.
- Settings and API keys persist securely (`keyring` + JSON config); secrets never appear in logs or config files.
- Real streaming conversation works with configured providers; missing API keys, invalid keys, and offline endpoints recover cleanly with actionable messages.
- Automated tests (`pytest` + `pytest-qt`) verify core, security, provider error handling, and UI startup.

## Phase 2 — Project Intelligence Engine (Blocked until Phase 1 Acceptance)
- Local folder selection, `.gitignore` + automatic secret exclusion.
- Python `ast` + `tree-sitter` incremental indexer into `%LOCALAPPDATA%\Lior\indexes\`.
- SQLite + FTS5 project-wide symbol/file/text search with exact file paths & line numbers.
- `NetworkX` dependency & circular dependency analysis + interactive graph view (`Cytoscape.js` in `QWebEngineView` with native fallback).
- Grounded repository explanation citing verified source locations.

## Phase 3 — AI Programming Assistant, Change Impact, Git & Testing
- Context-budgeted RAG over indexed repository symbols (with explicit cloud-context authorization).
- Change Impact Analysis distinguishing `CONFIRMED_STATIC`, `POTENTIAL`, `INFERRED`, and `UNKNOWN_RUNTIME`.
- Unified Diff Viewer + transactional `PatchManager` + `ApprovalGate`.
- Guarded Terminal integration + Git intelligence + `pytest`/`unittest`/`coverage` runner.

## Phase 4 — Natural Voice & Virtual Character
- **Empirical Arabic & English Validation Gate:** Benchmark actual accuracy, mixed-language code-switching, latency, pronunciation, and barge-in interruption on real audio before locking default engines.
- Replaceable `STTProvider` (`sounddevice` + `silero-vad` + `faster-whisper` CPU/GPU), `TTSProvider` (`Piper`, `Kokoro-82M`, `Edge-TTS`, `ElevenLabs`), and `RealtimeVoiceProvider` (e.g., Gemini Live).
- Persistent 3D VRM avatar (`Three.js` + `@pixiv/three-vrm` in transparent `QWebEngineView`) + native `QPainter` 2D fallback.

## Phase 5 — Desktop Awareness
- Opt-in VS Code extension / workspace diagnostics bridge.
- Guarded terminal error capture.
- Explicit user-controlled window/monitor capture (`mss`) with persistent active-capture badge and instant kill switch.

## Phase 6 — Advanced Intelligence
- Additional Tree-sitter language adapters (`C`, `C++`, `Java`), optional local embeddings, task-based model routing, 5-scope Memory Management UI, avatar customization, plugin extensions.
