"""Principal QA / SDET End-to-End & Edge-Case Audit Suite for FiduciaryGuard AI."""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.config.settings import get_settings
from backend.data.loader import load_client, load_market_snapshot
from backend.db.audit_ledger import AuditLedger
from backend.db.session_store import SessionStore
from backend.engine.optimizer import optimize_portfolio
from backend.engine.tax_harvesting import find_tlh_opportunities
from backend.graph.workflow import run_advisory_pipeline
from backend.main import SESSION_REGISTRY, app, get_audit_ledger, get_session_store
from backend.models.schemas import ClientProfile, Holding, KYCProfile, RiskProfile


@pytest.fixture()
def qa_client(tmp_path):
    """Isolated authenticated FastAPI TestClient backed by temporary SQLite DBs."""
    temp_ledger = AuditLedger(db_path=tmp_path / "qa_audit.db")
    temp_ledger.init_db()
    temp_store = SessionStore(db_path=tmp_path / "qa_sessions.db")
    temp_store.init_db()

    app.state.audit_ledger = temp_ledger
    app.state.session_store = temp_store
    app.dependency_overrides[get_audit_ledger] = lambda: temp_ledger
    app.dependency_overrides[get_session_store] = lambda: temp_store
    SESSION_REGISTRY.clear()

    api_key = get_settings().fiduciary_api_key
    with TestClient(
        app, headers={"X-API-Key": api_key, "X-Advisor-Id": "qa-advisor"}
    ) as client:
        yield client, temp_ledger

    app.dependency_overrides.clear()
    SESSION_REGISTRY.clear()


class TestMathAndOptimizerEdgeCases:
    """Validate weight normalization, numerical stability, determinism, and zero-trade case."""

    @pytest.mark.parametrize("client_id", ["CLIENT_A", "CLIENT_B", "CLIENT_C"])
    def test_weights_sum_to_one_and_no_nan_inf_negative(self, client_id: str) -> None:
        client = load_client(client_id)
        market = load_market_snapshot()
        res = optimize_portfolio(client, market)
        weights = res["post_trade_weights"]

        assert sum(weights.values()) == pytest.approx(1.0, abs=1e-3)
        for cls, val in weights.items():
            assert not math.isnan(val), f"NaN weight for {cls}"
            assert not math.isinf(val), f"Inf weight for {cls}"
            assert val >= 0.0, f"Negative weight for {cls}: {val}"

    @pytest.mark.parametrize("client_id", ["CLIENT_A", "CLIENT_B", "CLIENT_C"])
    def test_deterministic_repeatability(self, client_id: str) -> None:
        client = load_client(client_id)
        market = load_market_snapshot()

        run1 = optimize_portfolio(client, market)
        run2 = optimize_portfolio(client, market)

        assert [t.model_dump() for t in run1["proposed_trades"]] == [
            t.model_dump() for t in run2["proposed_trades"]
        ]
        assert run1["post_trade_weights"] == run2["post_trade_weights"]
        assert run1["tax_impact_summary"] == run2["tax_impact_summary"]

    def test_already_balanced_portfolio_emits_zero_micro_trades(self) -> None:
        market = load_market_snapshot()
        balanced = ClientProfile(
            client_id="CLIENT_ZERO_TRADE",
            name="Balanced",
            raw_ips_document="Score 2/10 Conservative. Maximum Equity 20%. Minimum Cash 5%. 5-year horizon. Tax bracket 22%.",
            kyc_profile=KYCProfile(kyc_risk_tier="Low", is_pep=False, edd_verified=True),
            risk_profile=RiskProfile(
                score=2,
                category="Conservative",
                max_equity=0.20,
                min_cash=0.05,
                horizon_yrs=5,
                tax_bracket=0.22,
            ),
            current_holdings=[
                Holding(
                    ticker="VTI",
                    asset_class="Equity",
                    sector="Broad Market",
                    qty=50.0,
                    avg_cost=200.0,
                    purchase_date="2024-01-10",
                    expense_ratio=0.0003,
                ),
                Holding(
                    ticker="TIP",
                    asset_class="Bond",
                    sector="Inflation-Protected",
                    qty=700.0,
                    avg_cost=100.0,
                    purchase_date="2024-01-10",
                    expense_ratio=0.0019,
                ),
                Holding(
                    ticker="CASH",
                    asset_class="Cash",
                    sector="Cash Equivalent",
                    qty=10600.0,
                    avg_cost=1.0,
                    purchase_date="2025-01-10",
                    expense_ratio=0.0,
                ),
            ],
        )

        res = optimize_portfolio(balanced, market)
        assert res["proposed_trades"] == []
        assert res["post_trade_weights"] == res["current_weights"]


class TestTLHAndWashSaleBoundaries:
    """Boundary checks for 30-day Wash-Sale Guard and non-losing lots."""

    def test_wash_sale_boundary_29_days_blocked_31_days_eligible(self) -> None:
        market = load_market_snapshot()
        ref = date(2026, 12, 6)
        date_29 = (ref - timedelta(days=29)).isoformat()
        date_31 = (ref - timedelta(days=31)).isoformat()

        lot_29 = [
            Holding(
                ticker="QQQ",
                asset_class="Equity",
                sector="Technology",
                qty=10.0,
                avg_cost=550.0,
                purchase_date=date_29,
                expense_ratio=0.002,
            )
        ]
        opps_29 = find_tlh_opportunities(lot_29, market, 0.35, reference_date=ref.isoformat())
        assert len(opps_29) == 1
        assert opps_29[0]["wash_sale_blocked"] is True
        assert opps_29[0]["estimated_tax_savings"] == 0.0

        lot_31 = [
            Holding(
                ticker="QQQ",
                asset_class="Equity",
                sector="Technology",
                qty=10.0,
                avg_cost=550.0,
                purchase_date=date_31,
                expense_ratio=0.002,
            )
        ]
        opps_31 = find_tlh_opportunities(lot_31, market, 0.35, reference_date=ref.isoformat())
        assert len(opps_31) == 1
        assert opps_31[0]["wash_sale_blocked"] is False
        assert opps_31[0]["proxy_ticker"] == "VGT"
        assert opps_31[0]["estimated_tax_savings"] > 0.0

    def test_gain_and_breakeven_lots_never_harvested(self) -> None:
        market = load_market_snapshot()
        holdings = [
            Holding(
                ticker="VTI",
                asset_class="Equity",
                sector="Broad Market",
                qty=20.0,
                avg_cost=200.0,  # Gain: price 290 > 200
                purchase_date="2024-01-01",
                expense_ratio=0.0003,
            ),
            Holding(
                ticker="BND",
                asset_class="Bond",
                sector="Fixed Income",
                qty=50.0,
                avg_cost=71.0,  # Breakeven: price 71 == 71
                purchase_date="2024-01-01",
                expense_ratio=0.0003,
            ),
        ]
        opps = find_tlh_opportunities(holdings, market, 0.30, reference_date="2026-12-06")
        assert opps == []


class TestComplianceAndSelfCorrectionBounds:
    """Verify PEP EDD unbypassability and retry_count <= 3 termination under impossible constraints."""

    def test_impossible_critic_constraint_terminates_at_retry_limit(self, tmp_path) -> None:
        minimal_market = {
            "as_of": "2026-12-06T09:00:00Z",
            "prices": {"HFEE": 100.0, "CASH": 1.0},
            "proxy_etfs": {},
            "macro_news": [],
        }
        impossible_client = ClientProfile(
            client_id="CLIENT_IMPOSSIBLE",
            name="Impossible",
            raw_ips_document="Score 5/10 Moderate. Maximum Equity 50%. Minimum Cash 5%. 10-year horizon. Tax bracket 25%.",
            kyc_profile=KYCProfile(kyc_risk_tier="Low", is_pep=False, edd_verified=True),
            risk_profile=RiskProfile(
                score=5,
                category="Moderate",
                max_equity=0.50,
                min_cash=0.05,
                horizon_yrs=10,
                tax_bracket=0.25,
            ),
            current_holdings=[
                Holding(
                    ticker="HFEE",
                    asset_class="Equity",
                    sector="Technology",
                    qty=400.0,  # 40% > 35% sector cap and high fee
                    avg_cost=90.0,
                    purchase_date="2025-01-01",
                    expense_ratio=0.015,
                ),
                Holding(
                    ticker="CASH",
                    asset_class="Cash",
                    sector="Cash Equivalent",
                    qty=60000.0,
                    avg_cost=1.0,
                    purchase_date="2025-01-01",
                    expense_ratio=0.0,
                ),
            ],
        )

        # Even if critic keeps failing, loop must terminate cleanly at MAX_CRITIC_RETRIES == 3
        ledger = AuditLedger(db_path=tmp_path / "impossible.db")
        final_state = run_advisory_pipeline(
            client_id="CLIENT_IMPOSSIBLE",
            audit_ledger=ledger,
            client_override=impossible_client,
            market_override=minimal_market,
        )
        assert final_state["retry_count"] <= 3


class TestAPIAndWhatIfEdgeCases:
    """Verify API error handling, HITL double-submit protection, and What-If edge cases."""

    def test_cors_headers_and_health_smoke(self, qa_client) -> None:
        client, _ = qa_client
        resp = client.get("/api/health", headers={"Origin": "http://localhost:5173"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["service"] == "FiduciaryGuard AI"
        assert body["llm_mode"] == "mock"
        assert resp.headers.get("access-control-allow-origin") == "http://localhost:5173"

    def test_unknown_ids_return_404(self, qa_client) -> None:
        client, _ = qa_client
        assert client.post("/api/sessions/start", json={"client_id": "NOPE"}).status_code == 404
        assert (
            client.post(
                "/api/clients/NOPE/what-if",
                json={"withdrawal_amount": 1000.0, "swap_ticker": None},
            ).status_code
            == 404
        )
        assert client.get("/api/audit/NOPE").status_code == 404
        assert (
            client.post(
                "/api/sessions/missing-thread/decision",
                json={"decision": "APPROVED"},
            ).status_code
            == 404
        )

    def test_what_if_extreme_and_invalid_inputs_handled_cleanly(self, qa_client) -> None:
        client, _ = qa_client

        # Equal to total portfolio value ($100,000) -> 400 (no div-by-zero / 500)
        r_equal = client.post(
            "/api/clients/CLIENT_A/what-if",
            json={"withdrawal_amount": 100000.0, "swap_ticker": None},
        )
        assert r_equal.status_code == 400

        # Greater than total portfolio value -> 400
        r_over = client.post(
            "/api/clients/CLIENT_A/what-if",
            json={"withdrawal_amount": 250000.0, "swap_ticker": None},
        )
        assert r_over.status_code == 400

        # Negative withdrawal -> 400
        r_neg = client.post(
            "/api/clients/CLIENT_A/what-if",
            json={"withdrawal_amount": -500.0, "swap_ticker": None},
        )
        assert r_neg.status_code == 400

        # Unknown swap ticker -> 400
        r_bad_swap = client.post(
            "/api/clients/CLIENT_A/what-if",
            json={"withdrawal_amount": 0.0, "swap_ticker": ["AAPL", "FAKE_ETF"]},
        )
        assert r_bad_swap.status_code == 400

    def test_double_decision_submit_blocked_with_409(self, qa_client) -> None:
        client, _ = qa_client
        start = client.post("/api/sessions/start", json={"client_id": "CLIENT_A"}).json()
        tid = start["thread_id"]

        first = client.post(f"/api/sessions/{tid}/decision", json={"decision": "APPROVED"})
        assert first.status_code == 200
        assert first.json()["advisor_approval"] == "APPROVED"

        # Second submission must return 409 Conflict and NOT flip to REJECTED
        second = client.post(f"/api/sessions/{tid}/decision", json={"decision": "REJECTED"})
        assert second.status_code == 409


class TestFullE2ELifecyclesAllDemoClients:
    """Full end-to-end API & WebSocket lifecycles for CLIENT_A, CLIENT_B, and CLIENT_C."""

    def test_full_e2e_client_a_approve_and_bilingual_narrator(self, qa_client) -> None:
        client, _ = qa_client
        clients_list = client.get("/api/clients").json()
        assert len(clients_list) == 3

        start = client.post("/api/sessions/start", json={"client_id": "CLIENT_A"}).json()
        tid = start["thread_id"]
        assert start["status"] == "PENDING_APPROVAL"
        assert start["compliance_verdict"]["passed"] is True

        what_if = client.post(
            "/api/clients/CLIENT_A/what-if",
            json={"withdrawal_amount": 5000.0, "swap_ticker": None},
        )
        assert what_if.status_code == 200

        decision = client.post(
            f"/api/sessions/{tid}/decision",
            json={"decision": "APPROVED"},
        ).json()
        assert decision["advisor_approval"] == "APPROVED"
        en = decision["client_brief_en"]
        hi = decision["client_brief_hi"]
        assert en and hi and en != hi
        assert "1,138.50" in en and "1,138.50" in hi

        audit = client.get("/api/audit/CLIENT_A").json()["logs"]
        assert len(audit) >= 5
        assert audit[-1]["action"] == "EXECUTION_APPROVED"

    def test_full_e2e_client_b_pep_cannot_be_approved_only_rejected(self, qa_client) -> None:
        client, _ = qa_client
        start = client.post("/api/sessions/start", json={"client_id": "CLIENT_B"}).json()
        tid = start["thread_id"]
        assert start["compliance_verdict"]["passed"] is False

        # Attempting to force APPROVED on an unverified PEP must be blocked (400)
        forced = client.post(
            f"/api/sessions/{tid}/decision",
            json={"decision": "APPROVED"},
        )
        assert forced.status_code == 400

        # REJECTED completes cleanly with empty client briefs
        rejected = client.post(
            f"/api/sessions/{tid}/decision",
            json={"decision": "REJECTED"},
        )
        assert rejected.status_code == 200
        body = rejected.json()
        assert body["advisor_approval"] == "REJECTED"
        assert body["client_brief_en"] == ""
        assert body["client_brief_hi"] == ""

        audit = client.get("/api/audit/CLIENT_B").json()["logs"]
        assert audit[-1]["action"] == "EXECUTION_REJECTED"

    def test_full_e2e_client_c_wash_sale_self_correction_and_ws(self, qa_client) -> None:
        client, _ = qa_client
        events: list[dict] = []
        api_key = get_settings().fiduciary_api_key
        with client.websocket_connect(
            f"/ws/sessions/CLIENT_C?api_key={api_key}&advisor_id=qa-ws"
        ) as ws:
            while True:
                msg = ws.receive_json()
                events.append(msg)
                if msg.get("stage") == "paused_for_hitl":
                    break

        stages = [e["stage"] for e in events]
        # Must include self-correction loop back to optimizer
        assert stages.count("optimizer") >= 2
        assert stages[-1] == "paused_for_hitl"

        paused = events[-1]
        assert paused["retry_count"] >= 1
        assert paused["compliance_verdict"]["passed"] is True
        tid = paused["thread_id"]

        what_if = client.post(
            "/api/clients/CLIENT_C/what-if",
            json={"withdrawal_amount": 5000.0, "swap_ticker": None},
        )
        assert what_if.status_code == 200

        approved = client.post(
            f"/api/sessions/{tid}/decision",
            json={"decision": "APPROVED"},
        )
        assert approved.status_code == 200
        assert approved.json()["advisor_approval"] == "APPROVED"
        assert approved.json()["client_brief_en"] != ""
        assert approved.json()["client_brief_hi"] != ""

    def test_websocket_unknown_client_closes_gracefully(self, qa_client) -> None:
        client, _ = qa_client
        api_key = get_settings().fiduciary_api_key
        with client.websocket_connect(
            f"/ws/sessions/UNKNOWN_CLIENT?api_key={api_key}"
        ) as ws:
            msg = ws.receive_json()
            assert msg["stage"] == "error"
            assert msg["status"] == "NOT_FOUND"
