# FiduciaryGuard AI

**Autonomous Multi-Agent Wealth Advisory & Governed Portfolio Rebalancer** built with Python, LangGraph, Pydantic v2, SciPy (`SLSQP`), ChromaDB, FastAPI, WebSockets, SQLite, and React/Tailwind CSS.

## Key Capabilities
- **Proactive Drift & Macro News Sentinel**: Detects IPS allocation drift, policy violations (e.g., prohibited Crypto exposure), and high-severity macro headlines impacting held positions.
- **Deterministic SciPy Portfolio Rebalancer & Smart TLH**: Optimizes target weights strictly within IPS constraints (`max_equity`, `min_cash`, `Crypto = 0%`) and harvests tax losses with a **30-day IRS Wash-Sale Guard** and proxy ETF substitution (`QQQ -> VGT`, `AGG -> BND`).
- **Two-Layer Compliance Gate**:
  - **Layer 1**: Deterministic hard suitability guardrails (Equity cap, Cash buffer, banned assets, PEP Enhanced Due Diligence block).
  - **Layer 2**: Adversarial Red-Team Critic backed by **ChromaDB RAG** (`compliance_rules.md`) with a LangGraph self-correction loop (up to 3 retries).
- **Historical Crash Stress Tester & Interactive What-If Simulator**: Quantifies drawdown reduction across `2008_GFC`, `2020_COVID`, and `2022_INFLATION`, plus live cash withdrawal and ticker-swap recalculation.
- **Human-in-the-Loop (HITL) Governance & Bilingual Narrator**: Pauses via LangGraph `interrupt_before=["finalize_execution"]` until an advisor clicks **Approve** or **Reject**, then generates a technical Advisor Dossier and empathetic English & Hindi client briefs while recording every step in an append-only SQLite `AuditLedger`.

---

## Quickstart

### 1. Backend Setup & Run
From the `fiduciary-guard-ai/` directory:

```bash
pip install -r requirements.txt
uvicorn backend.main:app --reload
```

The FastAPI server starts on `http://localhost:8000` (with WebSocket endpoint at `ws://localhost:8000/ws/sessions/{client_id}`).
Optional: set `GEMINI_API_KEY` in your environment to enable Gemini narrative enrichment; otherwise the system runs deterministically in offline mock mode.

### 2. Frontend Setup & Run
In a separate terminal:

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173` in your browser. To point the frontend to a custom backend URL, set `VITE_API_URL` (defaults to `http://localhost:8000`).

### 3. Run Automated Tests
From the `fiduciary-guard-ai/` directory:

```bash
pytest -v
```

Build the frontend production bundle:

```bash
cd frontend
npm run build
```
