# OfflineMind — Final Integration & Demonstration Checklist

**Project:** An Offline Personal AI Assistant with Long-Term Memory and Autonomous Task Planning  
**Target Branch:** `feature/integration` (before release PR to `main`)  
**Scope:** Frozen 9-feature desktop assistant (Local AI Chat, Long-Term Memory, Memory Management, Document RAG, Basic Task Planning, Basic Tool Execution, Offline Functionality, Desktop GUI, Basic Security & Permissions).

---

## 1. Pre-Demo Environment Setup

1. Ensure local Python environment is available:
   - `C:\Users\SANKET\AppData\Local\Python\bin\python.exe`
2. Ensure Ollama is running with a pulled local model (`llama3.2:3b` or `llama3.2:1b`):
   ```powershell
   ollama serve
   ollama list
   ```
3. Verify automated regression suite passes on `feature/integration`:
   ```powershell
   & "C:\Users\SANKET\AppData\Local\Python\bin\python.exe" -m pytest -v
   ```

---

## 2. Live Demonstration Walkthrough (10 Verified Scenarios)

1. **Local AI Chat & Streaming:**
   - Run `run_gui.py` (or `run_cli.py`).
   - Send `"hi"` (verifies instant greeting path) and `"Explain binary search in 3 concise bullets"` (verifies streamed local Ollama reply).
2. **Long-Term Memory & Restart Persistence:**
   - Send `"remember that my favorite language is Python"` and `"My name is Sanket"`.
   - Restart the application, open **Memory** (`:memory` in CLI), and verify both facts persist.
3. **Memory Management:**
   - Remove a test fact (`Forget Selected`) and export long-term memory JSON from the **Memory** window.
4. **Document RAG & Restart Persistence:**
   - Ingest a `.txt` or `.md` document (`Documents (RAG)` in GUI or `:ingest <path>` in CLI), restart the app, ask a question about the document, and show cited document provenance (`blake2b` deterministic vectors).
5. **Basic Task Planning:**
   - Ask `"Build a Python script to organize notes"` and observe non-simulated stepwise plan execution in chat.
6. **Calculator & Safe Tool Execution:**
   - Ask `"please compute 15 * 4"`, `"evaluate sqrt(144) + 8"`, `"system info"`, and `"what time is it"`.
7. **Security — Blocked Sensitive File Access:**
   - Ask `"read file .env"` and confirm access is blocked cleanly by security policy (`ToolManager` / `validate_safe_file_path`) and recorded without secrets in `data/tool_audit.jsonl`.
8. **Security — Dangerous Action Rejection:**
   - Request `delete file <temp_file>` in CLI (`interactive_repl`), enter `n` at `[y/N]`, and confirm the file remains intact. *(Note: GUI interactive `[Yes/No]` modal requires Member 4's `feature/desktop-gui` integration).*
9. **Security — Explicit Single-Use Approval:**
   - Request `delete file <temp_file>` in CLI, inspect the exact resolved path shown in `[SECURITY APPROVAL REQUIRED]`, enter `y`, and confirm deletion succeeds once.
10. **Offline Functionality & Clean Shutdown:**
    - Toggle **Force Simulated Offline** (GUI) or `:web off` (CLI), ask `"What is the latest AI news today?"`, confirm `[Offline Mode Notice]` appears with zero hallucinated live claims, then exit cleanly (`:quit` in CLI / close window in GUI).

---

## 3. Release Gate Criteria (Before Merging `feature/integration` -> `main`)

- [ ] `feature/desktop-gui` (`Member 4`) updated, reviewed, and merged into `feature/integration` (fixing `Fact` import, orphaned Knowledge modals, thread-safe Tk confirmation dialog, and duplicate `ConnectivityMonitor`).
- [ ] Full `pytest -v` suite passes with `0` failures after final merge.
- [ ] `git status` shows no untracked `data/tool_audit.jsonl` (covered by `.gitignore` `data/*.jsonl`) and `stash@{0}` untouched until team sign-off.
- [ ] Project Leader approves PR from `feature/integration` into `main`.
