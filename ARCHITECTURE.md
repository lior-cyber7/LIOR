# Project LIOR — System Architecture

## 1. Architectural Style
LIOR is built as a **Modular Monolith with Hexagonal (Ports & Adapters) Boundaries and an Event-Driven Core** running inside a native Windows `PySide6` desktop application.

Key principles:
1. **Strict Dependency Direction (`contracts` inward):** Subsystems (`ui`, `intelligence`, `project_engine`, `coding`, `voice`, `avatar`, `memory`, `integrations`, `testing`) do not import concrete implementations from sibling subsystems. They depend on shared `Protocol` contracts (`lior.contracts`) and communicate through `EventBus`, `ServiceRegistry`, and `PermissionGate`.
2. **Hardware Independence:** Core desktop functionality, AI chat, settings, security controls, and static project intelligence run cleanly on **CPU-only systems** without an NVIDIA GPU. GPU acceleration (CUDA for local STT/LLMs, WebGL for 3D VRM/graphs) is strictly optional with graceful fallback.
3. **UI Thread Protection (Hybrid Concurrency):**
   - `qasync.QEventLoop` coordinates `asyncio` I/O tasks (streaming LLM HTTP/SSE responses, async events) cleanly with Qt widgets.
   - `TaskManager` offloads CPU-bound or blocking tasks via worker threads (`asyncio.to_thread` / `QThreadPool`) with explicit cancellation and progress events.
4. **Centralized Security & Authorization:** Sensitive operations must pass through `PermissionGate` and `ApprovalGate` with an auditable activity log.
5. **Strict Phase Integrity:** Unimplemented subsystems are clearly marked in the UI as future phases (`Phase 2+`) with zero fabricated data or simulated AI outputs.

## 2. Subsystem Overview

| Layer / Package | Responsibility | Phase |
| :--- | :--- | :--- |
| `lior.contracts` | Protocols, typed domain events, shared value objects (`ChatMessage`, `StreamChunk`, `PermissionScope`, `AuditEntry`) | Phase 1 |
| `lior.core` | `EventBus`, `TaskManager`, `ServiceRegistry`, structured redacted logging, error hierarchy | Phase 1 |
| `lior.security` | `PermissionGate`, `ApprovalGate`, `SecretVault` (Windows Credential Manager via `keyring`), `AuditLog`, outbound payload filter | Phase 1 |
| `lior.app` | Configuration persistence (`%LOCALAPPDATA%\Lior\config.json`), application lifecycle, dependency wiring | Phase 1 |
| `lior.intelligence` | `LLMProvider` abstraction, `ProviderRegistry`, `GeminiProvider`, `OpenAIProvider`, `OllamaProvider`, `ChatService` | Phase 1 |
| `lior.ui` | PySide6 dark workstation shell, Navigation rail, AI Chat, Activity Center, Settings, Privacy/Permissions, honest Future Phase views | Phase 1 |
| `lior.project_engine` | Local repo scanner, Python `ast` + Tree-sitter indexing, SQLite FTS5, NetworkX dependency graph | Phase 2 |
| `lior.coding` / `testing` / `integrations.git` | RAG context, Impact Analysis, Diff Viewer, transactional PatchManager, guarded Terminal, Git & test intelligence | Phase 3 |
| `lior.voice` & `lior.avatar` | Replaceable STT/TTS/Live audio pipeline + 3D VRM renderer (`QWebEngineView` + native `QPainter` fallback) | Phase 4 |
| `lior.integrations.desktop` | Opt-in VS Code bridge, terminal context, explicit window/screen capture | Phase 5 |
| `lior.memory` | Multi-scope SQLite memory manager with user CRUD & provenance | Phase 6 |

## 3. Subsystem Communication Flow (Phase 1 Active + Planned Boundaries)

```text
+-------------------------------------------------------------------------+
|                        PySide6 Presentation Layer                       |
|   MainWindow | ChatPage | ActivityPage | SettingsPage | PrivacyPage     |
+--------------------------+-------------------------------+--------------+
                           | Signals / Async Slots         | Permission Queries
                           v                               v
+-------------------------------------------------------------------------+
|                           Core & Security Layer                         |
|   EventBus (pub/sub) | TaskManager (cancel/progress) | PermissionGate   |
|   ServiceRegistry    | SecretVault (keyring)         | AuditLog         |
+------+------------------------+----------------------------------+------+
       |                        |                                  |
       v                        v (Phase 2+)                       v (Phase 4+)
+--------------+      +--------------------+             +--------------------+
| Intelligence |      | Project Engine /   |             | Voice & Avatar     |
| ChatService  |      | Coding / Git /     |             | STT / TTS / Live   |
| ModelRouter  |      | Testing            |             | VRM + 2D Fallback  |
+------+-------+      +--------------------+             +--------------------+
       |
       | Explicit Cloud Authorization (PermissionGate)
       v
+----------------------------------------------------+
| Provider Adapters (Gemini / OpenAI / Local Ollama) |
+----------------------------------------------------+
```

## 4. Storage Layout (Zero Workspace Pollution)
User application state is stored outside analyzed project repositories under `%LOCALAPPDATA%\Lior\` (overridable via `LIOR_DATA_DIR` for portable runs and tests):
- `config.json`: Non-secret application settings, provider selection, permission defaults.
- `audit.jsonl`: Append-only security & activity audit trail (redacted of secrets).
- `logs/lior.log`: Rotating application diagnostics log (redacted of secrets).
- `indexes/` (Phase 2+): Per-repository SQLite/FTS5 index databases keyed by repository path hash.
- Secrets (API keys): Stored exclusively in Windows Credential Manager via `keyring` (never written to `config.json` or logs).
