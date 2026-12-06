"""Unit and API tests for Phase 5 Narrator Agent, FastAPI REST, and WebSockets."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.config.settings import get_settings
from backend.db.audit_ledger import AuditLedger
from backend.db.session_store import SessionStore
from backend.graph.workflow import resume_hitl_session, start_hitl_session
from backend.main import SESSION_REGISTRY, app, get_audit_ledger, get_session_store


@pytest.fixture()
def api_client(tmp_path):
    """Provide an authenticated FastAPI TestClient wired to isolated temp SQLite DBs."""
    temp_ledger = AuditLedger(db_path=tmp_path / "api_audit.db")
    temp_ledger.init_db()
    temp_store = SessionStore(db_path=tmp_path / "api_sessions.db")
    temp_store.init_db()

    app.state.audit_ledger = temp_ledger
    app.state.session_store = temp_store
    app.dependency_overrides[get_audit_ledger] = lambda: temp_ledger
    app.dependency_overrides[get_session_store] = lambda: temp_store
    SESSION_REGISTRY.clear()

    api_key = get_settings().fiduciary_api_key
    with TestClient(
        app, headers={"X-API-Key": api_key, "X-Advisor-Id": "test-advisor"}
    ) as client:
        yield client, temp_ledger

    app.dependency_overrides.clear()
    SESSION_REGISTRY.clear()


class TestNarratorAgent:
    """Verify Advisor Dossier and English/Hindi Client Brief generation on HITL resume."""

    def test_narrator_generates_dossier_and_bilingual_briefs_on_approved(self, tmp_path) -> None:
        ledger = AuditLedger(db_path=tmp_path / "narrator_approved.db")
        session = start_hitl_session(
            client_id="CLIENT_A",
            thread_id="narrator-approve-1",
            audit_ledger=ledger,
        )
        final_state = resume_hitl_session(
            thread_id="narrator-approve-1",
            decision="APPROVED",
            graph=session["graph"],
            audit_ledger=ledger,
        )

        dossier = final_state["advisor_dossier"]
        brief_en = final_state["client_brief_en"]
        brief_hi = final_state["client_brief_hi"]

        assert "CLIENT_A" in dossier
        assert "2008_GFC" in dossier
        assert "2020_COVID" in dossier
        assert "Tax" in dossier or "Tax-Loss" in dossier

        assert "AAPL" in brief_en
        assert "tax" in brief_en.lower()
        assert "2008" in brief_en

        assert "AAPL" in brief_hi
        assert "कर बचत" in brief_hi
        assert "2008" in brief_hi

    def test_narrator_leaves_client_briefs_empty_on_rejected(self, tmp_path) -> None:
        ledger = AuditLedger(db_path=tmp_path / "narrator_rejected.db")
        session = start_hitl_session(
            client_id="CLIENT_A",
            thread_id="narrator-reject-1",
            audit_ledger=ledger,
        )
        final_state = resume_hitl_session(
            thread_id="narrator-reject-1",
            decision="REJECTED",
            graph=session["graph"],
            audit_ledger=ledger,
        )

        assert final_state["advisor_approval"] == "REJECTED"
        assert final_state["client_brief_en"] == ""
        assert final_state["client_brief_hi"] == ""
        assert "0 trades executed" in final_state["advisor_dossier"]


class TestFastAPIEndpoints:
    """Verify REST endpoints, error handling, HITL lifecycle, What-If, and Audit logs."""

    def test_health_and_clients_endpoints(self, api_client) -> None:
        client, _ = api_client

        health = client.get("/api/health")
        assert health.status_code == 200
        health_json = health.json()
        assert health_json["status"] == "ok"
        assert health_json["service"] == "FiduciaryGuard AI"
        assert health_json["llm_mode"] == "mock"

        all_clients = client.get("/api/clients")
        assert all_clients.status_code == 200
        data = all_clients.json()
        assert len(data) == 3
        assert all("drift_alert" in item for item in data)

        client_a = client.get("/api/clients/CLIENT_A")
        assert client_a.status_code == 200
        assert client_a.json()["client_id"] == "CLIENT_A"
        assert client_a.json()["drift_alert"]["triggered"] is True

        missing = client.get("/api/clients/CLIENT_DOES_NOT_EXIST")
        assert missing.status_code == 404

    def test_hitl_lifecycle_approved_and_rejected_plus_audit(self, api_client) -> None:
        client, _ = api_client

        # 1. Start and APPROVE
        start_resp = client.post("/api/sessions/start", json={"client_id": "CLIENT_A"})
        assert start_resp.status_code == 200
        start_data = start_resp.json()
        thread_id = start_data["thread_id"]
        assert start_data["status"] == "PENDING_APPROVAL"
        assert len(start_data["proposed_trades"]) > 0
        assert "2008_GFC" in start_data["stress_test_results"]
        assert start_data["compliance_verdict"]["passed"] is True

        # Invalid decision -> 400
        bad_decision = client.post(
            f"/api/sessions/{thread_id}/decision",
            json={"decision": "MAYBE"},
        )
        assert bad_decision.status_code == 400

        # Unknown thread -> 404
        unknown_thread = client.post(
            "/api/sessions/unknown-thread-999/decision",
            json={"decision": "APPROVED"},
        )
        assert unknown_thread.status_code == 404

        # Valid APPROVED decision
        approve_resp = client.post(
            f"/api/sessions/{thread_id}/decision",
            json={"decision": "APPROVED"},
        )
        assert approve_resp.status_code == 200
        approve_data = approve_resp.json()
        assert approve_data["advisor_approval"] == "APPROVED"
        assert len(approve_data["advisor_dossier"]) > 20
        assert len(approve_data["client_brief_en"]) > 20
        assert len(approve_data["client_brief_hi"]) > 20

        # 2. Start and REJECT
        start_resp_2 = client.post("/api/sessions/start", json={"client_id": "CLIENT_A"})
        assert start_resp_2.status_code == 200
        thread_id_2 = start_resp_2.json()["thread_id"]

        reject_resp = client.post(
            f"/api/sessions/{thread_id_2}/decision",
            json={"decision": "REJECTED"},
        )
        assert reject_resp.status_code == 200
        reject_data = reject_resp.json()
        assert reject_data["advisor_approval"] == "REJECTED"
        assert reject_data["client_brief_en"] == ""
        assert reject_data["client_brief_hi"] == ""

        # 3. Verify chronological audit logs endpoint
        audit_resp = client.get("/api/audit/CLIENT_A")
        assert audit_resp.status_code == 200
        logs = audit_resp.json()["logs"]
        actions = [entry["action"] for entry in logs]
        assert "EXECUTION_APPROVED" in actions
        assert "EXECUTION_REJECTED" in actions
        ids = [entry["id"] for entry in logs]
        assert ids == sorted(ids)

    def test_what_if_endpoint(self, api_client) -> None:
        client, _ = api_client
        resp = client.post(
            "/api/clients/CLIENT_A/what-if",
            json={"withdrawal_amount": 10000.0, "swap_ticker": None},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["post_simulation_value"] == pytest.approx(90000.0)
        assert data["post_trade_weights"]["Equity"] <= 0.20 + 1e-4
        assert data["post_trade_weights"]["Cash"] >= 0.05 - 1e-4
        assert len(data["proposed_trades"]) > 0


class TestWebSocketStreaming:
    """Verify WebSocket streaming emits ordered stages and registers HITL session."""

    def test_websocket_streams_ordered_stages_and_pauses_for_hitl(self, api_client) -> None:
        client, _ = api_client
        events: list[dict] = []

        api_key = get_settings().fiduciary_api_key
        with client.websocket_connect(
            f"/ws/sessions/CLIENT_A?api_key={api_key}&advisor_id=ws-advisor"
        ) as ws:
            while True:
                msg = ws.receive_json()
                events.append(msg)
                if msg.get("stage") == "paused_for_hitl":
                    break

        stages = [e["stage"] for e in events]
        assert stages == [
            "sentinel",
            "profiler",
            "optimizer",
            "compliance_critic",
            "stress_tester",
            "paused_for_hitl",
        ]

        final_event = events[-1]
        assert final_event["status"] == "PENDING_APPROVAL"
        assert final_event["next_nodes"] == ["finalize_execution"]
        thread_id = final_event["thread_id"]

        # Confirm streamed session can immediately accept HITL decision via REST
        decision_resp = client.post(
            f"/api/sessions/{thread_id}/decision",
            json={"decision": "APPROVED"},
        )
        assert decision_resp.status_code == 200
        assert decision_resp.json()["advisor_approval"] == "APPROVED"
