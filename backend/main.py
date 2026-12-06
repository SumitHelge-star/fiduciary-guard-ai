"""FastAPI REST + WebSocket backend for FiduciaryGuard AI."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from backend.agents.sentinel import evaluate_drift_and_news
from backend.agents.simulator import run_what_if_simulation
from backend.data.loader import load_all_clients, load_client, load_market_snapshot
from backend.db.audit_ledger import AuditLedger
from backend.graph.workflow import (
    _build_initial_state,
    build_hitl_wealth_graph,
    resume_hitl_session,
    start_hitl_session,
)

app = FastAPI(title="FiduciaryGuard AI")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory registry mapping thread_id -> (compiled_graph, client_id)
SESSION_REGISTRY: dict[str, tuple[Any, str]] = {}

_default_ledger = AuditLedger()
_default_ledger.init_db()
app.state.audit_ledger = _default_ledger


def get_audit_ledger() -> AuditLedger:
    """Resolve the active AuditLedger instance (overridable via app.state or Depends)."""
    ledger = getattr(app.state, "audit_ledger", None)
    if ledger is None:
        ledger = AuditLedger()
        app.state.audit_ledger = ledger
    ledger.init_db()
    return ledger


class SessionStartRequest(BaseModel):
    client_id: str = Field(..., min_length=1)


class SessionDecisionRequest(BaseModel):
    decision: str = Field(..., min_length=1)


class WhatIfRequest(BaseModel):
    withdrawal_amount: float = 0.0
    swap_ticker: tuple[str, str] | None = None


def _serialize_paused_payload(
    thread_id: str,
    client_id: str,
    state: dict[str, Any],
) -> dict[str, Any]:
    return jsonable_encoder(
        {
            "thread_id": thread_id,
            "client_id": client_id,
            "status": "PENDING_APPROVAL",
            "retry_count": state.get("retry_count", 0),
            "proposed_trades": state.get("proposed_trades", []),
            "tax_impact_summary": state.get("tax_impact_summary", {}),
            "compliance_verdict": state.get("compliance_verdict"),
            "stress_test_results": state.get("stress_test_results", {}),
            "drift_alert": state.get("drift_alert", {}),
            "current_weights": state.get("current_weights", {}),
            "post_trade_weights": state.get("post_trade_weights", {}),
        }
    )


@app.get("/api/health")
def health_check() -> dict[str, str]:
    """Health check endpoint."""
    return {"status": "ok", "service": "FiduciaryGuard AI"}


@app.get("/api/clients")
def list_clients() -> list[dict[str, Any]]:
    """Return all demo clients enriched with live Sentinel drift and news alerts."""
    market = load_market_snapshot()
    clients = load_all_clients()
    enriched: list[dict[str, Any]] = []
    for client in clients:
        payload = client.model_dump()
        payload["drift_alert"] = evaluate_drift_and_news(client, market)
        enriched.append(payload)
    return jsonable_encoder(enriched)


@app.get("/api/clients/{client_id}")
def get_client(client_id: str) -> dict[str, Any]:
    """Return a single client profile enriched with live Sentinel alerts."""
    try:
        client = load_client(client_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    market = load_market_snapshot()
    payload = client.model_dump()
    payload["drift_alert"] = evaluate_drift_and_news(client, market)
    return jsonable_encoder(payload)


@app.post("/api/sessions/start")
def start_session(
    body: SessionStartRequest,
    ledger: AuditLedger = Depends(get_audit_ledger),
) -> dict[str, Any]:
    """Start a LangGraph HITL advisory session and pause before execution."""
    try:
        load_client(body.client_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    thread_id = f"{body.client_id.lower()}-{uuid4().hex[:8]}"
    session = start_hitl_session(
        client_id=body.client_id,
        thread_id=thread_id,
        audit_ledger=ledger,
    )
    SESSION_REGISTRY[thread_id] = (session["graph"], body.client_id)
    return _serialize_paused_payload(thread_id, body.client_id, session["state"])


@app.post("/api/sessions/{thread_id}/decision")
def submit_session_decision(
    thread_id: str,
    body: SessionDecisionRequest,
    ledger: AuditLedger = Depends(get_audit_ledger),
) -> dict[str, Any]:
    """Resume a paused HITL session with APPROVED or REJECTED advisor decision."""
    if thread_id not in SESSION_REGISTRY:
        raise HTTPException(status_code=404, detail=f"Session '{thread_id}' not found")

    normalized = body.decision.strip().upper()
    if normalized not in ("APPROVED", "REJECTED"):
        raise HTTPException(
            status_code=400,
            detail="Invalid decision: must be 'APPROVED' or 'REJECTED'",
        )

    graph, client_id = SESSION_REGISTRY[thread_id]
    try:
        final_state = resume_hitl_session(
            thread_id=thread_id,
            decision=normalized,
            graph=graph,
            audit_ledger=ledger,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return jsonable_encoder(
        {
            "thread_id": thread_id,
            "client_id": client_id,
            "advisor_approval": final_state.get("advisor_approval"),
            "advisor_dossier": final_state.get("advisor_dossier", ""),
            "client_brief_en": final_state.get("client_brief_en", ""),
            "client_brief_hi": final_state.get("client_brief_hi", ""),
            "compliance_verdict": final_state.get("compliance_verdict"),
            "proposed_trades": final_state.get("proposed_trades", []),
        }
    )


@app.post("/api/clients/{client_id}/what-if")
def simulate_what_if(client_id: str, body: WhatIfRequest) -> dict[str, Any]:
    """Run an interactive deterministic What-If withdrawal or ticker-swap simulation."""
    try:
        client = load_client(client_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    market = load_market_snapshot()
    try:
        sim = run_what_if_simulation(
            client=client,
            market_snapshot=market,
            withdrawal_amount=body.withdrawal_amount,
            swap_ticker=body.swap_ticker,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return jsonable_encoder(sim)


@app.get("/api/audit/{client_id}")
def get_client_audit_logs(
    client_id: str,
    ledger: AuditLedger = Depends(get_audit_ledger),
) -> dict[str, Any]:
    """Retrieve chronological immutable audit ledger entries for a client."""
    logs = ledger.get_logs_by_client(client_id)
    if not logs:
        try:
            load_client(client_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return jsonable_encoder({"client_id": client_id, "logs": logs})


@app.websocket("/ws/sessions/{client_id}")
async def websocket_advisory_session(websocket: WebSocket, client_id: str) -> None:
    """Stream real-time LangGraph pipeline stage updates until HITL pause."""
    await websocket.accept()
    try:
        client = load_client(client_id)
    except ValueError as exc:
        await websocket.send_json({"stage": "error", "status": "NOT_FOUND", "detail": str(exc)})
        await websocket.close(code=1008)
        return

    ledger = get_audit_ledger()
    market = load_market_snapshot()
    thread_id = f"{client_id.lower()}-{uuid4().hex[:8]}"
    graph = build_hitl_wealth_graph(audit_ledger=ledger)
    config = {"configurable": {"thread_id": thread_id}}
    initial_state = _build_initial_state(client, market)

    try:
        for chunk in graph.stream(initial_state, config=config, stream_mode="updates"):
            for stage_name, stage_updates in chunk.items():
                if stage_name == "__interrupt__" or not isinstance(stage_updates, dict):
                    continue
                await websocket.send_json(
                    jsonable_encoder(
                        {
                            "stage": stage_name,
                            "status": "COMPLETED",
                            "thread_id": thread_id,
                            "client_id": client_id,
                            "retry_count": stage_updates.get("retry_count"),
                        }
                    )
                )

        SESSION_REGISTRY[thread_id] = (graph, client_id)
        snapshot = graph.get_state(config)
        paused_payload = _serialize_paused_payload(
            thread_id, client_id, dict(snapshot.values)
        )
        paused_payload["stage"] = "paused_for_hitl"
        paused_payload["next_nodes"] = list(snapshot.next)
        await websocket.send_json(paused_payload)
        await websocket.close()
    except WebSocketDisconnect:
        return
