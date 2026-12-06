# FiduciaryGuard AI

**Autonomous Multi-Agent Wealth Advisory & Governed Portfolio Rebalancer** built with Python, LangGraph, Pydantic v2, SciPy (`SLSQP`), ChromaDB, FastAPI, WebSockets, SQLite, and React/Tailwind CSS.

---

## Architecture

```mermaid
flowchart TD
    START([Start / WS Trigger]) --> Sentinel["Sentinel Agent<br/>(Drift & Macro News)"]
    Sentinel --> Profiler["Profiler Agent<br/>(Strict Pydantic LLM Boundary)"]
    Profiler --> Optimizer["SciPy SLSQP Optimizer<br/>(+ Bidirectional TLH & Whole-Share Rounding)"]
    Optimizer --> Critic["Layer-1 Guardrails + Layer-2 RAG Critic<br/>(rules.yaml + ChromaDB)"]
    Critic -->|Fixable violation & retries < 3| Optimizer
    Critic -->|Failed after 3 retries| Escalation["Human Escalation<br/>(Fail Closed -> END)"]
    Critic -->|Pass or PEP Gate| Stress["Crash Stress Tester<br/>(2008 / 2020 / 2022 + Proxy Flags)"]
    Stress --> HITL{{"HITL Pause<br/>(SqliteSaver interrupt_before)"}}
    HITL -->|Authenticated Advisor APPROVED / REJECTED| Finalize["Finalize Execution + Bilingual Narrator<br/>(SHA-256 Hash-Chained AuditLedger)"]
    Finalize --> END([End])
```

## Enforced Deterministic vs. LLM Boundary
All financial math, trade sizing, and hard compliance decisions are **exclusively deterministic** (see `backend/config/deterministic_policy.py` and `backend/config/rules.yaml`):
- **Deterministic-only:** `trade_sizes`, `portfolio_weights`, `tax_loss_harvesting`, `wash_sale_enforcement` (US 30-day bidirectional vs. India/SEBI), `hard_compliance_blocks`, `stress_test_drawdowns`, and `audit_hash_chain`.
- **LLM-permitted (strictly schema-validated):** `ips_text_parsing` (validated with `ConfigDict(extra="forbid")` and retry on error) and `client_narrative_briefs` (English / Hindi summaries).

---

## Quickstart

### 1. Environment Configuration
Copy `.env.example` to `.env` (optional for dev/mock mode):
```bash
cp .env.example .env
```
In non-test environments, `LLM_MODE` must be explicitly configured (`LLM_MODE=mock` for offline deterministic mode, or `LLM_MODE=gemini` with `GEMINI_API_KEY`).

### 2. Backend Setup & Run
```bash
pip install -r requirements.txt
LLM_MODE=mock uvicorn backend.main:app --reload
```
- Swagger API Docs: `http://localhost:8000/docs`
- Health endpoint (exposes active `llm_mode`): `http://localhost:8000/health`

### 3. Frontend Setup & Run
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173`. In mock mode, the dashboard displays a banner confirming deterministic offline execution.

### 4. Verification Commands
```bash
pytest -v
ruff check backend tests
mypy backend
cd frontend && npm run build
```

---

## Known Limitations
- **Simulated Market Data & Execution:** Uses deterministic mock market snapshots (`mock_market.json`) rather than live brokerage order routing.
- **Historical Stress Scenarios:** Crisis shocks are parametric asset-class models; assets without historical series for a crisis (e.g., Crypto in `2008_GFC` or custom asset classes) are flagged as `proxy/unknown` and evaluated via documented equity/tech proxies.
- **SQLite Persistence:** Suitable for single-node or multi-worker local deployments (WAL + `busy_timeout`), whereas high-concurrency multi-host deployments should migrate `AuditLedger` and `SessionStore` to PostgreSQL.
