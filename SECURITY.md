# Project LIOR — Security & Privacy Model

## 1. Core Privacy Principles
1. **Local-First by Default:** Configuration, audit logs, and (in Phase 2+) repository indexes live locally under `%LOCALAPPDATA%\Lior\`. No telemetry, analytics, or silent background uploads exist.
2. **Explicit Authorization (`PermissionGate`):** Sensitive capabilities are governed by explicit permission policies:
   - `cloud_ai_chat`: Sending user prompts to external cloud AI APIs (`ask` / `allow` / `deny`).
   - `cloud_project_context`: Sending repository snippets to cloud AI APIs (defaults to `ask`).
   - `file_write`: Creating, editing, or deleting project files (defaults to `ask` — always requires diff approval).
   - `terminal_exec`: Executing shell commands (defaults to `ask`).
   - `git_mutate`: Commits, checkouts, resets, pushes (defaults to `ask`).
   - `microphone`: Audio capture (defaults to `deny` / `ask`).
   - `screen_capture`: Window or monitor capture (defaults to `deny` / `ask`).
   - Local AI endpoints (`localhost` / `127.0.0.1`, e.g., Ollama) can run without transmitting data off-machine, while still appearing clearly in the audit trail.
3. **Secret Protection:**
   - API keys are stored via OS credential storage (`keyring` → Windows Credential Manager) and referenced only by `provider_id`.
   - When OS credential storage is unavailable (e.g., restricted/headless test environment), an explicit in-memory fallback is supported with a clear warning—never silently writing plain-text secrets to disk.
   - Logging filters redact bearer tokens, `AIza...`, `sk-...`, and `x-goog-api-key` headers before writing logs or audit entries.
4. **Auditable Activity Log:** Every permission check, authorization decision, provider request (metadata only, no secrets), and failure is recorded in `%LOCALAPPDATA%\Lior\audit.jsonl` and surfaced in the Activity Center & Privacy Dashboard.
5. **User Data Safety:** LIOR never overwrites or deletes user project files without explicit diff approval.
