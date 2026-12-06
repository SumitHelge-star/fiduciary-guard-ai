# FiduciaryGuard AI — Engineering & Compliance Audit Findings (`FINDINGS.md`)

**Baseline Verification:** Ran `pytest -v` across the repository prior to modifications — **70 passed in 21.59s** (with mock LLM mode active).
**Scope Audited:** `backend/` (models, data, db, engine, rag, agents, graph, main.py), `frontend/src/`, `tests/`, and root configuration.

---

## Verified Issues & Gaps

### Priority 1 — Safety and Correctness
1. **Optimizer (`backend/engine/optimizer.py`):**
   - `_solve_target_weights` (lines 156–171) silently falls back to `x0` when both the primary `SLSQP` solve and fallback solve fail (`result.success == False`), rather than raising a typed `OptimizationError` or returning a `"no compliant rebalance"` state.
   - Trade sizing (`round(..., 4)`) allows fractional equity/ETF shares instead of whole-share rounding, lacks a transaction-cost objective term and configurable minimum trade size, and does not re-verify post-rounding that all IPS constraints still hold.
2. **Tax-Loss Harvesting (`backend/engine/tax_harvesting.py` & `backend/models/schemas.py`):**
   - Wash-sale check (`0 <= days_since_purchase <= 30`) only looks *backward* 30 days on a single account's `holdings`. It does not check 30 days *after* the sale (scheduled/recent transactions), linked accounts (`linked_accounts`), whether the proxy ETF is already held, or whether the proxy ETF is substantially identical.
   - US IRS Section 1091 wash-sale logic is applied unconditionally; there is no client `jurisdiction` (`US` vs. `IN`/SEBI) configuration.
3. **Single Source of Truth for Rules:**
   - Thresholds are duplicated across `backend/agents/critic.py` (`MAX_SECTOR_WEIGHT = 0.35`, `MAX_EXPENSE_RATIO = 0.0075`), `backend/engine/guardrails.py` (`BANNED_SPECULATIVE_TICKERS`), `backend/engine/tax_harvesting.py` (`WASH_SALE_WINDOW_DAYS = 30`), `backend/graph/workflow.py` (`MAX_CRITIC_RETRIES = 3`), and `backend/data/compliance_rules.md`.
4. **RAG (`backend/rag/compliance_rag.py` & `backend/agents/critic.py`):**
   - When ChromaDB is unavailable and `_keyword_retrieve` finds zero overlapping terms (`overlap == 0`), it still returns arbitrary chunks sorted by `-idx` instead of returning `[]`.
   - `ComplianceRAG` does not log which backend answered (`chromadb` vs. `keyword` vs. `none`), and `run_compliance_critic_node` does not block with `"insufficient evidence"` when no relevant rules are retrieved.
5. **LLM-to-Math Boundary (`backend/models/schemas.py`, `backend/agents/profiler.py`):**
   - Pydantic schemas (`KYCProfile`, `RiskProfile`, `Holding`, etc.) do not set `ConfigDict(extra="forbid")`, allowing unrecognized hallucinated keys from LLM extraction to be silently ignored.
   - `run_profiler_node` does not reject and retry invalid/hallucinated LLM outputs before passing `RiskProfile` downstream.
6. **Critic Loop Fail-Closed Routing (`backend/graph/workflow.py`):**
   - In `build_hitl_wealth_graph`, `route_after_critic` routes to `pass_target="stress_tester"` (which leads to `finalize_execution`) once `retry_count >= MAX_CRITIC_RETRIES` even when `compliance_verdict.passed` is `False`, instead of failing closed to a dedicated `human_escalation` node.

### Priority 2 — Security and Governance
7. **AuditLedger (`backend/db/audit_ledger.py`):**
   - *Already fine:* SQLite `BEFORE UPDATE` and `BEFORE DELETE` triggers (`prevent_audit_logs_update`, `prevent_audit_logs_delete`) are already implemented and tested.
   - *Missing:* Cryptographic hash chaining (`prev_hash`, `row_hash` using SHA-256) and a `verify_chain()` integrity-checking method.
8. **HITL Approval & Transport Security (`backend/main.py`, `frontend/`):**
   - *Already fine (partial):* `CORSMiddleware` is present, and `409` double-submit protection plus unresolved hard-violation `400` checks are implemented.
   - *Missing:* API authentication (API key / JWT) on protected endpoints and WebSocket `/ws/sessions/{client_id}`, recording authenticated advisor identity (`advisor_id`) in `AuditLedger`, env-configurable CORS origins, and explicit verification that `/decision` only resumes an active pending interrupt at `finalize_execution`.
9. **State Persistence (`backend/main.py`, `backend/graph/workflow.py`):**
   - `SESSION_REGISTRY` is an in-memory dictionary and `build_hitl_wealth_graph` defaults to `MemorySaver()`, so paused HITL sessions are lost on restart, have no expiry, and are unsafe across multiple workers.
10. **LLM Mode Governance (`backend/agents/llm_client.py`, `backend/main.py`, `frontend/`):**
    - `LLMClient` silently falls back to `mode="mock"` when `GEMINI_API_KEY` is absent or when a Gemini call errors, without an explicit `LLM_MODE=mock|gemini` contract.
    - `/api/health` (and `/health`) does not expose active `llm_mode`, and the frontend has no visible mock-mode banner.

### Priority 3 — Quality, Stress Testing & Repo Hygiene
11. **Packaging, CI & Hygiene:**
    - Missing `pyproject.toml`, `tests/conftest.py`, pinned `requirements.txt`, `.env.example`, `LICENSE`, architecture/limitations sections in `README.md`, and `.github/workflows/ci.yml`.
12. **Crash Stress Tester (`backend/agents/simulator.py`):**
    - Unknown asset classes/tickers silently evaluate to `0%` loss, and assets lacking historical data for a given crisis (e.g., `Crypto` in `2008_GFC`) are not flagged as `"proxy/unknown"` with a documented proxy.
13. **Tests:**
    - Missing `hypothesis` property-based tests for optimizer invariants, empty portfolio, zero-cash client, all-positions-at-loss, mid-run WebSocket disconnect, and an opt-in real Gemini integration test.
14. **Deterministic-Only Decision Boundary:**
    - No documented and test-enforced policy specifying which decisions only deterministic code may make (trade sizes, tax calculations, hard blocks, wash-sale windows, stress math, audit hash chain).
