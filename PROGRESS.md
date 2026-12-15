# Project LIOR — Development Progress

## Current Status
- **Phase 0 (Research & Architecture):** Completed & Accepted
- **Phase 1 (LIOR Foundation):** Completed & Audited — **Awaiting User Acceptance before Phase 2**

---

## Milestone 1: Phase 1 — LIOR Foundation (Final Acceptance Checklist)

### Acceptance Checklist
- [x] **Real Launch Verified:** `D:\Lior\.venv\Scripts\python.exe D:\Lior\main.py` starts the native PySide6 + `qasync` workstation window and initializes `config.json`, `audit.jsonl`, and `logs/lior.log` under `%LOCALAPPDATA%\Lior\` (or `LIOR_DATA_DIR`).
- [x] **CPU-Only / Hardware Independence:** Phase 1 runs purely on Qt Widgets with zero NVIDIA/CUDA or WebGL dependencies.
- [x] **All Phase 1 Pages Functional:** Main Companion, AI Chat, Activity Center, Privacy & Permissions, and Settings (`AI Providers`, `General`, `Upcoming Modules`) verified via `pytest-qt` and live UI rendering.
- [x] **Honest Phase Boundaries:** Phase 2–6 sections render `PlannedFeaturePage` with explicit phase gates and zero fabricated metrics or dummy buttons.
- [x] **Practical Security & Secret Hygiene:** `SecretVault` (`keyring` + session-memory fallback), `PermissionGate` + `ApprovalDialog`, `AuditLog`, and `SecretRedactingFilter` verified. Zero API keys written to `config.json`, `audit.jsonl`, or `lior.log`.
- [x] **Local vs Cloud Consistency:** `is_local_url(base_url)` governs both `ChatService` cloud permission enforcement and UI `Local` / `Cloud` badges across all pages.
- [x] **Bilingual Arabic RTL + Mixed Arabic/English:** Per-paragraph `dir="auto"` rendering keeps Arabic paragraphs RTL and subsequent English paragraphs/lists LTR.
- [x] **Provider Error Resilience:** Missing API key, HTTP 401/403, HTTP 429, network connect/timeout, malformed streaming JSON, and mid-stream error payloads verified via `httpx.MockTransport`.
- [x] **Automated Lint & Tests Passing:** `ruff check` (0 errors) and `pytest` (**19 passed, 0 failed, 0 warnings**).
- [ ] **Live External API / Local Ollama Verification (Manual):** Requires user-supplied Gemini/OpenAI API key or running Ollama daemon outside offline mock tests.
- [ ] **OS Keyring Persistence Outside Sandbox (Manual):** Windows Credential Manager (`CredRead`/`CredWrite`) requires normal desktop execution outside restricted sandbox ACLs.

### Verification Summary (After Final Code Edit)
- `D:\Lior\.venv\Scripts\python.exe -m ruff check D:\Lior\src D:\Lior\tests` → **All checks passed**
- `D:\Lior\.venv\Scripts\python.exe -m pytest D:\Lior\tests -v` → **19 passed in 3.86s**
- `Start-Process D:\Lior\.venv\Scripts\python.exe D:\Lior\main.py` → **ALIVE=True**, created `config.json`, `audit.jsonl`, `logs/lior.log`.

### Next Milestone
- **Phase 2 — Project Intelligence Engine** (Blocked until explicit user approval).
