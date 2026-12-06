"""Unit and integration tests for Phase 4 Sentinel, Simulator, and HITL Gate."""

from __future__ import annotations

import pytest

from backend.agents.sentinel import evaluate_drift_and_news
from backend.agents.simulator import run_crash_stress_test, run_what_if_simulation
from backend.data.loader import load_client, load_market_snapshot
from backend.db.audit_ledger import AuditLedger
from backend.engine.guardrails import evaluate_hard_guardrails
from backend.engine.optimizer import optimize_portfolio
from backend.graph.workflow import resume_hitl_session, start_hitl_session
from backend.models.schemas import ClientProfile, Holding, KYCProfile, RiskProfile


class TestProactiveSentinel:
    """Validate drift detection, prohibited asset flags, and macro news alerts."""

    def test_client_a_triggers_equity_drift_alert(self) -> None:
        client_a = load_client("CLIENT_A")
        market = load_market_snapshot()

        alert = evaluate_drift_and_news(client_a, market)
        assert alert["triggered"] is True
        assert alert["urgency"] == "HIGH"
        assert alert["equity_drift"] == pytest.approx(0.07025, abs=0.01)
        assert any("Equity allocation" in r for r in alert["reasons"])

    def test_client_b_triggers_due_to_unauthorized_crypto(self) -> None:
        client_b = load_client("CLIENT_B")
        market = load_market_snapshot()

        alert = evaluate_drift_and_news(client_b, market)
        assert alert["triggered"] is True
        assert alert["urgency"] == "HIGH"
        assert any("Crypto" in r for r in alert["reasons"])

    def test_balanced_compliant_portfolio_does_not_trigger(self) -> None:
        market = load_market_snapshot()
        compliant_client = ClientProfile(
            client_id="CLIENT_BALANCED",
            name="Balanced Client",
            raw_ips_document="Conservative 20% max equity, 5% min cash.",
            kyc_profile=KYCProfile(kyc_risk_tier="Low", is_pep=False, edd_verified=True),
            risk_profile=RiskProfile(
                score=2,
                category="Conservative",
                max_equity=0.20,
                min_cash=0.05,
                horizon_yrs=8,
                tax_bracket=0.22,
            ),
            current_holdings=[
                Holding(
                    ticker="VTI",
                    asset_class="Equity",
                    sector="Broad Market",
                    qty=50.0,
                    avg_cost=280.0,
                    purchase_date="2025-01-10",
                    expense_ratio=0.0003,
                ),
                Holding(
                    ticker="TIP",
                    asset_class="Bond",
                    sector="Inflation-Protected",
                    qty=700.0,
                    avg_cost=105.0,
                    purchase_date="2025-01-10",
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

        alert = evaluate_drift_and_news(compliant_client, market)
        assert alert["triggered"] is False
        assert alert["urgency"] == "LOW"
        assert alert["reasons"] == []
        assert alert["impacted_news"] == []

    def test_high_severity_news_triggers_alert_on_held_sector(self) -> None:
        market = load_market_snapshot()
        market["news"] = [
            {
                "id": "SHOCK_1",
                "headline": "Broad Market ETF liquidity shock warning",
                "severity": "HIGH",
                "impacted_sectors": ["Broad Market"],
            }
        ]
        client = ClientProfile(
            client_id="CLIENT_NEWS",
            name="News Test",
            raw_ips_document="Moderate",
            kyc_profile=KYCProfile(kyc_risk_tier="Low", is_pep=False, edd_verified=True),
            risk_profile=RiskProfile(
                score=5,
                category="Moderate",
                max_equity=0.55,
                min_cash=0.05,
                horizon_yrs=10,
                tax_bracket=0.25,
            ),
            current_holdings=[
                Holding(
                    ticker="VTI",
                    asset_class="Equity",
                    sector="Broad Market",
                    qty=100.0,
                    avg_cost=280.0,
                    purchase_date="2025-01-10",
                    expense_ratio=0.0003,
                ),
                Holding(
                    ticker="CASH",
                    asset_class="Cash",
                    sector="Cash Equivalent",
                    qty=71000.0,
                    avg_cost=1.0,
                    purchase_date="2025-01-10",
                    expense_ratio=0.0,
                ),
            ],
        )

        alert = evaluate_drift_and_news(client, market)
        assert alert["triggered"] is True
        assert alert["urgency"] == "HIGH"
        assert len(alert["impacted_news"]) == 1


class TestCrashStressAndWhatIfSimulator:
    """Validate historical crash multipliers and interactive what-if simulations."""

    def test_client_a_crash_stress_test_reduces_drawdown(self) -> None:
        client_a = load_client("CLIENT_A")
        market = load_market_snapshot()
        opt = optimize_portfolio(client_a, market)

        stress = run_crash_stress_test(
            current_weights=opt["current_weights"],
            proposed_weights=opt["post_trade_weights"],
            portfolio_value=opt["total_portfolio_value"],
        )

        assert set(stress.keys()) == {"2008_GFC", "2020_COVID", "2022_INFLATION"}

        for scenario in ("2008_GFC", "2020_COVID"):
            s = stress[scenario]
            assert s["proposed_drawdown_pct"] < s["current_drawdown_pct"]
            assert s["proposed_loss_usd"] < s["current_loss_usd"]
            assert s["risk_reduction_usd"] > 0.0

    def test_what_if_withdrawal_recalculates_and_preserves_compliance(self) -> None:
        client_a = load_client("CLIENT_A")
        market = load_market_snapshot()

        sim = run_what_if_simulation(
            client=client_a,
            market_snapshot=market,
            withdrawal_amount=10000.0,
        )

        assert sim["post_simulation_value"] == pytest.approx(90000.0)
        assert sim["post_trade_weights"]["Equity"] <= client_a.risk_profile.max_equity + 1e-4
        assert sim["post_trade_weights"]["Cash"] >= client_a.risk_profile.min_cash - 1e-4
        assert len(sim["proposed_trades"]) > 0

        verdict = evaluate_hard_guardrails(
            client_a, sim["proposed_trades"], sim["post_trade_weights"]
        )
        assert verdict.passed is True

    def test_what_if_ticker_swap_recalculates_weights_and_trades(self) -> None:
        client_a = load_client("CLIENT_A")
        market = load_market_snapshot()

        sim = run_what_if_simulation(
            client=client_a,
            market_snapshot=market,
            swap_ticker=("AAPL", "VTI"),
        )

        assert any(t.ticker == "AAPL" and t.action == "SELL" for t in sim["proposed_trades"])
        assert any(t.ticker == "VTI" and t.action == "BUY" for t in sim["proposed_trades"])
        assert sim["post_trade_weights"]["Equity"] <= client_a.risk_profile.max_equity + 1e-4
        assert sim["post_trade_weights"]["Cash"] >= client_a.risk_profile.min_cash - 1e-4
        assert "AAPL -> VTI" in sim["summary"]


class TestHITLPauseAndResume:
    """Validate LangGraph interrupt_before pause and APPROVED / REJECTED resumption."""

    def test_hitl_pause_and_approve_completes_and_logs(self, tmp_path) -> None:
        ledger = AuditLedger(db_path=tmp_path / "hitl_approve.db")
        session = start_hitl_session(
            client_id="CLIENT_A",
            thread_id="thread-approve-1",
            audit_ledger=ledger,
        )

        assert session["next_nodes"] == ["finalize_execution"]
        paused_state = session["state"]
        assert paused_state["advisor_approval"] == "PENDING"
        assert "2008_GFC" in paused_state["stress_test_results"]
        assert "2020_COVID" in paused_state["stress_test_results"]
        assert "2022_INFLATION" in paused_state["stress_test_results"]

        final_state = resume_hitl_session(
            thread_id="thread-approve-1",
            decision="APPROVED",
            graph=session["graph"],
            audit_ledger=ledger,
        )
        assert final_state["advisor_approval"] == "APPROVED"
        assert "APPROVED" in final_state["advisor_dossier"]

        logs = ledger.get_logs_by_client("CLIENT_A")
        final_logs = [e for e in logs if e["node_name"] == "finalize_execution"]
        assert len(final_logs) == 1
        assert final_logs[0]["action"] == "EXECUTION_APPROVED"
        assert final_logs[0]["status"] == "APPROVED"
        assert final_logs[0]["payload"]["executed_trades"] > 0

    def test_hitl_pause_and_reject_records_rejection_without_executing(self, tmp_path) -> None:
        ledger = AuditLedger(db_path=tmp_path / "hitl_reject.db")
        session = start_hitl_session(
            client_id="CLIENT_A",
            thread_id="thread-reject-1",
            audit_ledger=ledger,
        )

        assert session["next_nodes"] == ["finalize_execution"]

        final_state = resume_hitl_session(
            thread_id="thread-reject-1",
            decision="REJECTED",
            graph=session["graph"],
            audit_ledger=ledger,
        )
        assert final_state["advisor_approval"] == "REJECTED"
        assert "0 trades executed" in final_state["advisor_dossier"]

        logs = ledger.get_logs_by_client("CLIENT_A")
        final_logs = [e for e in logs if e["node_name"] == "finalize_execution"]
        assert len(final_logs) == 1
        assert final_logs[0]["action"] == "EXECUTION_REJECTED"
        assert final_logs[0]["status"] == "REJECTED"
        assert final_logs[0]["payload"]["executed_trades"] == 0
        assert not any(e["action"] == "EXECUTION_APPROVED" for e in logs)
