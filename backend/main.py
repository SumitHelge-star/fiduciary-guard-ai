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
from backend.config.settings import get_settings
from backend.data.loader import load_all_clients, load_client, load_market_snapshot
from backend.db.audit_ledger import AuditLedger
from backend.db.session_store import SessionExpiredError, SessionStore
from backend.graph.workflow import (
    _build_initial_state,
    build_hitl_wealth_graph,
    resume_hitl_session,
    start_hitl_session,
)
from backend.security import (
    AdvisorIdentity,
    verify_rest_advisor,
    verify_websocket_advisor,
)

_settings = get_settings()

app = FastAPI(title="FiduciaryGuard AI")

app.add_middleware(
    CORSMiddleware,
    allow_origins=_settings.parsed_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_default_ledger = AuditLedger()
_default_ledger.init_db()
app.state.audit_ledger = _default_ledger

_default_session_store = SessionStore(_settings.checkpoint_db_path)
_default_session_store.init_db()
app.state.session_store = _default_session_store


def get_audit_ledger() -> AuditLedger:
    """Resolve the active AuditLedger instance (overridable via app.state or Depends)."""
    ledger = getattr(app.state, "audit_ledger", None)
    if ledger is None:
        ledger = AuditLedger()
        app.state.audit_ledger = ledger
    ledger.init_db()
    return ledger


def get_session_store() -> SessionStore:
    """Resolve the active persistent SQLite SessionStore."""
    store = getattr(app.state, "session_store", None)
    if store is None:
        store = SessionStore(get_settings().checkpoint_db_path)
        app.state.session_store = store
    store.init_db()
    return store


class _SessionRegistryProxy:
    """Backward-compatible proxy delegating session cleanup to persistent SessionStore."""

    def clear(self) -> None:
        get_session_store().clear_sessions()


SESSION_REGISTRY = _SessionRegistryProxy()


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


@app.get("/health")
@app.get("/api/health")
def health_check() -> dict[str, str]:
    """Health check endpoint exposing explicit active LLM mode."""
    active_mode = get_settings().resolve_llm_mode()
    return {
        "status": "ok",
        "service": "FiduciaryGuard AI",
        "llm_mode": active_mode,
    }


@app.get("/api/clients")
def list_clients(
    _advisor: AdvisorIdentity = Depends(verify_rest_advisor),
) -> list[dict[str, Any]]:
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
def get_client(
    client_id: str,
    _advisor: AdvisorIdentity = Depends(verify_rest_advisor),
) -> dict[str, Any]:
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
    advisor: AdvisorIdentity = Depends(verify_rest_advisor),
    ledger: AuditLedger = Depends(get_audit_ledger),
    store: SessionStore = Depends(get_session_store),
) -> dict[str, Any]:
    """Start a persistent LangGraph HITL advisory session and pause before execution."""
    try:
        load_client(body.client_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    settings = get_settings()
    thread_id = f"{body.client_id.lower()}-{uuid4().hex[:8]}"
    checkpointer = store.create_checkpointer()
    session = start_hitl_session(
        client_id=body.client_id,
        thread_id=thread_id,
        audit_ledger=ledger,
        checkpointer=checkpointer,
    )
    store.save_session(
        thread_id=thread_id,
        client_id=body.client_id,
        advisor_id=advisor.advisor_id,
        status="PENDING_APPROVAL",
        ttl_seconds=settings.session_ttl_seconds,
    )
    return _serialize_paused_payload(thread_id, body.client_id, session["state"])


@app.post("/api/sessions/{thread_id}/decision")
def submit_session_decision(
    thread_id: str,
    body: SessionDecisionRequest,
    advisor: AdvisorIdentity = Depends(verify_rest_advisor),
    ledger: AuditLedger = Depends(get_audit_ledger),
    store: SessionStore = Depends(get_session_store),
) -> dict[str, Any]:
    """Resume a paused persistent HITL session with APPROVED or REJECTED decision."""
    try:
        meta = store.get_session(thread_id)
    except SessionExpiredError as exc:
        raise HTTPException(status_code=410, detail=str(exc)) from exc

    if meta is None:
        raise HTTPException(status_code=404, detail=f"Session '{thread_id}' not found")

    if meta["status"] != "PENDING_APPROVAL":
        raise HTTPException(
            status_code=409,
            detail=f"Session '{thread_id}' is already finalized ({meta['status']})",
        )

    normalized = body.decision.strip().upper()
    if normalized not in ("APPROVED", "REJECTED"):
        raise HTTPException(
            status_code=400,
            detail="Invalid decision: must be 'APPROVED' or 'REJECTED'",
        )

    graph = build_hitl_wealth_graph(
        audit_ledger=ledger,
        checkpointer=store.create_checkpointer(),
    )
    try:
        final_state = resume_hitl_session(
            thread_id=thread_id,
            decision=normalized,
            graph=graph,
            audit_ledger=ledger,
            advisor_id=advisor.advisor_id,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    store.update_status(thread_id, normalized, advisor_id=advisor.advisor_id)

    return jsonable_encoder(
        {
            "thread_id": thread_id,
            "client_id": meta["client_id"],
            "advisor_id": advisor.advisor_id,
            "advisor_approval": final_state.get("advisor_approval"),
            "advisor_dossier": final_state.get("advisor_dossier", ""),
            "client_brief_en": final_state.get("client_brief_en", ""),
            "client_brief_hi": final_state.get("client_brief_hi", ""),
            "compliance_verdict": final_state.get("compliance_verdict"),
            "proposed_trades": final_state.get("proposed_trades", []),
        }
    )


@app.post("/api/clients/{client_id}/what-if")
def simulate_what_if(
    client_id: str,
    body: WhatIfRequest,
    _advisor: AdvisorIdentity = Depends(verify_rest_advisor),
) -> dict[str, Any]:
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
    _advisor: AdvisorIdentity = Depends(verify_rest_advisor),
    ledger: AuditLedger = Depends(get_audit_ledger),
) -> dict[str, Any]:
    """Retrieve chronological immutable audit ledger entries for a client."""
    logs = ledger.get_logs_by_client(client_id)
    if not logs:
        try:
            load_client(client_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return jsonable_encoder(
        {
            "client_id": client_id,
            "chain_valid": ledger.verify_chain(),
            "logs": logs,
        }
    )


@app.websocket("/ws/sessions/{client_id}")
async def websocket_advisory_session(websocket: WebSocket, client_id: str) -> None:
    """Authenticate and stream real-time LangGraph pipeline stage updates until HITL pause."""
    advisor = verify_websocket_advisor(websocket)
    if advisor is None:
        await websocket.close(code=1008, reason="Unauthorized")
        return

    await websocket.accept()
    try:
        client = load_client(client_id)
    except ValueError as exc:
        await websocket.send_json({"stage": "error", "status": "NOT_FOUND", "detail": str(exc)})
        await websocket.close(code=1008)
        return

    settings = get_settings()
    ledger = get_audit_ledger()
    store = get_session_store()
    market = load_market_snapshot()
    thread_id = f"{client_id.lower()}-{uuid4().hex[:8]}"
    graph = build_hitl_wealth_graph(
        audit_ledger=ledger,
        checkpointer=store.create_checkpointer(),
    )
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

        store.save_session(
            thread_id=thread_id,
            client_id=client_id,
            advisor_id=advisor.advisor_id,
            status="PENDING_APPROVAL",
            ttl_seconds=settings.session_ttl_seconds,
        )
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
