"""Behavior-organized hardening, governance, property-based, and security tests."""

from __future__ import annotations

import os
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st
from pydantic import ValidationError
from starlette.websockets import WebSocketDisconnect

from backend.agents.critic import MAX_EXPENSE_RATIO, MAX_SECTOR_WEIGHT, run_compliance_critic_node
from backend.agents.llm_client import LLMClient
from backend.agents.profiler import run_profiler_node
from backend.agents.simulator import run_crash_stress_test
from backend.config.deterministic_policy import (
    DETERMINISTIC_ONLY_DECISIONS,
    LLM_PERMITTED_DECISIONS,
)
from backend.config.settings import AppSettings, get_compliance_rules, get_settings
from backend.data.loader import load_client, load_market_snapshot
from backend.db.audit_ledger import AuditLedger
from backend.db.session_store import SessionExpiredError, SessionStore
from backend.engine.guardrails import BANNED_SPECULATIVE_TICKERS
from backend.engine.optimizer import OptimizationError, optimize_portfolio
from backend.engine.tax_harvesting import WASH_SALE_WINDOW_DAYS, find_tlh_opportunities
from backend.graph.workflow import (
    MAX_CRITIC_RETRIES,
    build_hitl_wealth_graph,
    resume_hitl_session,
    start_hitl_session,
)
from backend.main import app, get_audit_ledger, get_session_store
from backend.models.schemas import ClientProfile, Holding, KYCProfile, RiskProfile
from backend.rag.compliance_rag import ComplianceRAG
from backend.security import create_advisor_jwt


class TestOptimizerFeasibilityAndRounding:
    """Priority 1 #1: OptimizationError, whole-share rounding, tx costs, and post-rounding verification."""

    def test_infeasible_constraints_raise_optimization_error(self) -> None:
        client_a = load_client("CLIENT_A")
        market = load_market_snapshot()

        with pytest.raises(OptimizationError, match="Conflicting constraints"):
            optimize_portfolio(
                client_a,
                market,
                extra_constraints={"min_equity": 0.60, "max_equity": 0.20},
            )

        with pytest.raises(OptimizationError, match="Infeasible min_cash"):
            optimize_portfolio(
                client_a,
                market,
                extra_constraints={"min_cash": 1.25},
            )

        with pytest.raises(OptimizationError, match="no Cash instrument"):
            optimize_portfolio(
                client_a,
                market,
                extra_constraints={"blocked_tickers": ["CASH"]},
            )

    def test_whole_share_rounding_and_tx_cost_recorded(self) -> None:
        client_a = load_client("CLIENT_A")
        market = load_market_snapshot()
        res = optimize_portfolio(client_a, market)

        for trade in res["proposed_trades"]:
            if trade.ticker != "CASH":
                assert trade.qty == float(int(trade.qty)), (
                    f"Expected whole shares for {trade.ticker}, got {trade.qty}"
                )
        assert res["tax_impact_summary"]["estimated_tx_cost"] > 0.0
        assert res["post_trade_weights"]["Equity"] <= client_a.risk_profile.max_equity + 1e-4
        assert res["post_trade_weights"]["Cash"] >= client_a.risk_profile.min_cash - 1e-4

    def test_workflow_optimizer_node_returns_no_compliant_rebalance_on_error(
        self, tmp_path: Path
    ) -> None:
        client_a = load_client("CLIENT_A")
        market = load_market_snapshot()
        ledger = AuditLedger(db_path=tmp_path / "opt_fail.db")
        store = SessionStore(db_path=tmp_path / "opt_fail_sess.db")
        graph = build_hitl_wealth_graph(
            audit_ledger=ledger,
            checkpointer=store.create_checkpointer(),
        )
        config = {"configurable": {"thread_id": "infeasible-1"}}
        state = {
            "client_id": client_a.client_id,
            "raw_ips_document": client_a.raw_ips_document,
            "kyc_profile": client_a.kyc_profile,
            "risk_profile": client_a.risk_profile,
            "current_holdings": client_a.current_holdings,
            "market_snapshot": market,
            "extra_constraints": {"blocked_tickers": ["CASH"]},
            "retry_count": 0,
            "audit_log": [],
        }
        result = graph.invoke(state, config=config)
        assert result["optimization_status"] == "no_compliant_rebalance"
        assert result["proposed_trades"] == []
        assert result["compliance_verdict"].passed is False


class TestTaxHarvestingJurisdictionAndLinkedAccounts:
    """Priority 1 #2: Bidirectional 30d wash-sale, linked accounts, proxy checks, US vs IN."""

    def test_post_sale_pending_purchase_within_30_days_blocks_tlh(self) -> None:
        market = load_market_snapshot()
        ref = date(2026, 12, 6)
        old_lot = [
            Holding(
                ticker="QQQ",
                asset_class="Equity",
                sector="Technology",
                qty=20.0,
                avg_cost=560.0,
                purchase_date=(ref - timedelta(days=90)).isoformat(),
                expense_ratio=0.002,
            )
        ]
        pending_after = [
            {
                "ticker": "QQQ",
                "purchase_date": (ref + timedelta(days=20)).isoformat(),
            }
        ]
        opps = find_tlh_opportunities(
            holdings=old_lot,
            market_snapshot=market,
            tax_bracket=0.35,
            reference_date=ref.isoformat(),
            pending_purchases=pending_after,
        )
        assert len(opps) == 1
        assert opps[0]["wash_sale_blocked"] is True
        assert opps[0]["estimated_tax_savings"] == 0.0

    def test_linked_account_recent_purchase_blocks_wash_sale(self) -> None:
        market = load_market_snapshot()
        ref = date(2026, 12, 6)
        primary = [
            Holding(
                ticker="AGG",
                asset_class="Bond",
                sector="Fixed Income",
                qty=100.0,
                avg_cost=105.0,
                purchase_date=(ref - timedelta(days=180)).isoformat(),
                expense_ratio=0.0003,
            )
        ]
        spouse_ira = [
            Holding(
                ticker="AGG",
                asset_class="Bond",
                sector="Fixed Income",
                qty=10.0,
                avg_cost=96.0,
                purchase_date=(ref - timedelta(days=10)).isoformat(),
                expense_ratio=0.0003,
            )
        ]
        opps = find_tlh_opportunities(
            holdings=primary,
            market_snapshot=market,
            tax_bracket=0.22,
            reference_date=ref.isoformat(),
            linked_accounts=spouse_ira,
        )
        assert opps[0]["wash_sale_blocked"] is True

    def test_proxy_already_held_or_substantially_identical_is_excluded(self) -> None:
        market = load_market_snapshot()
        ref = date(2026, 12, 6)
        # VTI -> ITOT are in the same substantially identical group in rules.yaml
        vti_lot = [
            Holding(
                ticker="VTI",
                asset_class="Equity",
                sector="Broad Market",
                qty=10.0,
                avg_cost=320.0,
                purchase_date=(ref - timedelta(days=120)).isoformat(),
                expense_ratio=0.0003,
            )
        ]
        opps_vti = find_tlh_opportunities(vti_lot, market, 0.30, reference_date=ref.isoformat())
        assert opps_vti[0]["proxy_ticker"] is None
        assert "substantially identical" in opps_vti[0]["reason"]

        # QQQ -> VGT, but VGT is already held in linked account
        qqq_lot = [
            Holding(
                ticker="QQQ",
                asset_class="Equity",
                sector="Technology",
                qty=10.0,
                avg_cost=550.0,
                purchase_date=(ref - timedelta(days=120)).isoformat(),
                expense_ratio=0.002,
            )
        ]
        opps_qqq = find_tlh_opportunities(
            qqq_lot,
            market,
            0.30,
            reference_date=ref.isoformat(),
            linked_accounts=[
                Holding(
                    ticker="VGT",
                    asset_class="Equity",
                    sector="Technology",
                    qty=5.0,
                    avg_cost=600.0,
                    purchase_date=(ref - timedelta(days=90)).isoformat(),
                    expense_ratio=0.001,
                )
            ],
        )
        assert opps_qqq[0]["proxy_ticker"] is None
        assert "already held" in opps_qqq[0]["reason"]

    def test_india_jurisdiction_does_not_apply_us_wash_sale_rule(self) -> None:
        market = load_market_snapshot()
        ref = date(2026, 12, 6)
        recent_loss = [
            Holding(
                ticker="QQQ",
                asset_class="Equity",
                sector="Technology",
                qty=10.0,
                avg_cost=560.0,
                purchase_date=(ref - timedelta(days=5)).isoformat(),
                expense_ratio=0.002,
            )
        ]
        opps_in = find_tlh_opportunities(
            recent_loss,
            market,
            0.30,
            reference_date=ref.isoformat(),
            jurisdiction="IN",
        )
        assert opps_in[0]["jurisdiction"] == "IN"
        assert opps_in[0]["wash_sale_blocked"] is False
        assert opps_in[0]["estimated_tax_savings"] > 0.0


class TestSingleSourceOfTruthAndDeterministicPolicy:
    """Priority 1 #3 & Priority 3 #14: Rules consistency & deterministic authority boundary."""

    def test_rules_yaml_matches_code_and_compliance_markdown(self) -> None:
        rules = get_compliance_rules()
        md_text = (
            Path(__file__).resolve().parent.parent
            / "backend"
            / "data"
            / "compliance_rules.md"
        ).read_text(encoding="utf-8")

        assert MAX_SECTOR_WEIGHT == rules.concentration.max_sector_weight
        assert MAX_EXPENSE_RATIO == rules.fees.max_expense_ratio
        assert WASH_SALE_WINDOW_DAYS == rules.tax_harvesting.us_wash_sale_window_days
        assert MAX_CRITIC_RETRIES == rules.workflow.max_critic_retries
        assert BANNED_SPECULATIVE_TICKERS == frozenset(rules.prohibited.banned_speculative_tickers)

        assert f"`{rules.concentration.max_sector_weight:.2f}`" in md_text
        assert f"expense_ratio > {rules.fees.max_expense_ratio:.4f}" in md_text
        assert f"`max_equity <= {rules.suitability.conservative_max_equity:.2f}`" in md_text
        assert f"{rules.tax_harvesting.us_wash_sale_window_days} days" in md_text

    def test_deterministic_only_decisions_policy_enforced(self) -> None:
        required_deterministic = {
            "trade_sizes",
            "portfolio_weights",
            "tax_loss_harvesting",
            "wash_sale_enforcement",
            "hard_compliance_blocks",
            "stress_test_drawdowns",
            "audit_hash_chain",
        }
        assert required_deterministic.issubset(DETERMINISTIC_ONLY_DECISIONS.keys())
        assert required_deterministic.isdisjoint(LLM_PERMITTED_DECISIONS)

        llm_methods = {m for m in dir(LLMClient) if not m.startswith("_")}
        assert "optimize_portfolio" not in llm_methods
        assert "evaluate_hard_guardrails" not in llm_methods
        assert "find_tlh_opportunities" not in llm_methods


class TestRAGFailClosedAndLLMBoundary:
    """Priority 1 #4 & #5: RAG insufficient evidence & strict LLM-to-math validation."""

    def test_rag_keyword_fallback_empty_query_returns_insufficient_evidence(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        rag = ComplianceRAG()
        # Force keyword fallback path by disabling Chroma collection
        monkeypatch.setattr(rag, "_collection", None)

        hits = rag.retrieve_rules("xyznonexistenttoken999", top_k=3)
        assert hits == []
        assert rag.last_backend_used == "insufficient_evidence"

        # Verify critic blocks with "Insufficient evidence" when RAG yields no rules
        client_a = load_client("CLIENT_A")
        market = load_market_snapshot()
        monkeypatch.setattr(rag, "retrieve_rules", lambda *a, **kw: [])
        state = {
            "client_id": client_a.client_id,
            "raw_ips_document": client_a.raw_ips_document,
            "kyc_profile": client_a.kyc_profile,
            "risk_profile": client_a.risk_profile,
            "current_holdings": client_a.current_holdings,
            "market_snapshot": market,
            "proposed_trades": [],
            "post_trade_weights": {"Equity": 0.15, "Bond": 0.75, "Cash": 0.10, "Gold": 0.0, "Crypto": 0.0},
            "audit_log": [],
        }
        out = run_compliance_critic_node(state, rag=rag)
        assert out["compliance_verdict"].passed is False
        assert any("Insufficient evidence" in v for v in out["compliance_verdict"].hard_violations)

    def test_hallucinated_llm_output_rejected_and_retried(self) -> None:
        client_a = load_client("CLIENT_A")

        class HallucinatingLLM(LLMClient):
            def __init__(self) -> None:
                super().__init__(force_mock=True)
                self.calls = 0

            def extract_risk_profile(
                self,
                raw_ips_document: str,
                fallback_profile: dict[str, Any] | None = None,
            ) -> dict[str, Any]:
                self.calls += 1
                # Always return hallucinated out-of-range + extra fields
                return {
                    "score": 99,
                    "category": "Conservative",
                    "max_equity": 1.8,
                    "min_cash": 0.05,
                    "horizon_yrs": 5,
                    "tax_bracket": 0.22,
                    "hallucinated_leverage": 5.0,
                }

        bad_llm = HallucinatingLLM()
        with pytest.raises(ValueError, match="failed strict Pydantic validation"):
            run_profiler_node(
                {
                    "client_id": client_a.client_id,
                    "raw_ips_document": client_a.raw_ips_document,
                    "kyc_profile": client_a.kyc_profile,
                    "risk_profile": client_a.risk_profile,
                },
                llm_client=bad_llm,
            )
        assert bad_llm.calls == 3

        # Extra fields directly rejected by strict Pydantic RiskProfile
        with pytest.raises(ValidationError):
            RiskProfile(
                score=2,
                category="Conservative",
                max_equity=0.20,
                min_cash=0.05,
                horizon_yrs=5,
                tax_bracket=0.22,
                unexpected_field="x",  # type: ignore[call-arg]
            )


class TestFailClosedEscalationAndStressProxy:
    """Priority 1 #6 & Priority 3 #12: Fail-closed human_escalation and proxy/unknown stress flags."""

    def test_three_failed_critic_retries_route_to_human_escalation_not_finalize(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client_a = load_client("CLIENT_A")
        market = load_market_snapshot()
        ledger = AuditLedger(db_path=tmp_path / "escalate.db")
        store = SessionStore(db_path=tmp_path / "escalate_sess.db")

        # Force critic to fail on every attempt so retries hit MAX_CRITIC_RETRIES (3)
        import backend.graph.workflow as wf

        def always_fail_critic(state, rag=None):
            return {
                "compliance_verdict": {
                    "passed": False,
                    "hard_violations": ["Simulated persistent policy conflict"],
                    "critic_warnings": ["Persistent concentration warning"],
                },
                "extra_constraints": state.get("extra_constraints", {}),
                "audit_log": list(state.get("audit_log") or []),
            }

        # Note: _create_shared_nodes imports run_compliance_critic_node into workflow module
        monkeypatch.setattr(wf, "run_compliance_critic_node", always_fail_critic)

        graph = build_hitl_wealth_graph(
            audit_ledger=ledger,
            checkpointer=store.create_checkpointer(),
        )
        config = {"configurable": {"thread_id": "escalate-thread-1"}}
        final_state = graph.invoke(
            {
                "client_id": client_a.client_id,
                "raw_ips_document": client_a.raw_ips_document,
                "kyc_profile": client_a.kyc_profile,
                "risk_profile": client_a.risk_profile,
                "current_holdings": client_a.current_holdings,
                "market_snapshot": market,
                "retry_count": 0,
                "extra_constraints": {},
                "audit_log": [],
            },
            config=config,
        )
        snapshot = graph.get_state(config)
        assert snapshot.next == ()  # Never paused at finalize_execution
        assert final_state["retry_count"] == MAX_CRITIC_RETRIES
        assert final_state["advisor_approval"] == "ESCALATED"
        assert "ESCALATED TO COMPLIANCE OFFICER" in final_state["advisor_dossier"]

        logs = ledger.get_logs_by_client("CLIENT_A")
        assert any(e["node_name"] == "human_escalation" for e in logs)
        assert not any(e["node_name"] == "finalize_execution" for e in logs)

    def test_stress_tester_flags_crypto_2008_and_unknown_asset_as_proxy_unknown(self) -> None:
        stress = run_crash_stress_test(
            current_weights={"Equity": 0.50, "Crypto": 0.20, "PrivateCredit": 0.20, "Cash": 0.10},
            proposed_weights={"Equity": 0.50, "Bond": 0.40, "Cash": 0.10},
            portfolio_value=100000.0,
        )
        gfc = stress["2008_GFC"]
        assert gfc["data_status"] == "proxy/unknown"
        assert "Crypto" in gfc["flagged_assets"]
        assert "PrivateCredit" in gfc["flagged_assets"]
        assert gfc["flagged_assets"]["Crypto"]["status"] == "proxy/unknown"
        assert gfc["current_loss_usd"] > gfc["proposed_loss_usd"]


class TestSecurityPersistenceAndLLMMode:
    """Priority 2 #7, #8, #9, #10: Hash chain, Auth/JWT/WS, SqliteSaver persistence, LLM_MODE."""

    def test_audit_ledger_hash_chain_and_tamper_detection(self, tmp_path: Path) -> None:
        db_file = tmp_path / "tamper.db"
        ledger = AuditLedger(db_path=db_file)
        ledger.init_db()
        ledger.log_event("CLIENT_A", "sentinel", "CHECK", {"k": 1}, "ALERT", advisor_id="sys")
        ledger.log_event("CLIENT_A", "optimizer", "OPT", {"k": 2}, "SUCCESS", advisor_id="sys")
        ledger.log_event("CLIENT_A", "finalize_execution", "APPROVED", {"k": 3}, "APPROVED", advisor_id="ria-42")

        assert ledger.verify_chain() is True

        # Simulate out-of-band tampering: drop immutability trigger and alter row payload
        with sqlite3.connect(db_file) as conn:
            conn.execute("DROP TRIGGER IF EXISTS prevent_audit_logs_update")
            conn.execute(
                "UPDATE audit_logs SET payload_json = '{\"k\": 999}' WHERE id = 2"
            )

        assert ledger.verify_chain() is False
        details = ledger.verify_chain_details()
        assert details["valid"] is False
        assert details["broken_id"] == 2

    def test_rest_and_websocket_require_auth_and_record_jwt_advisor_id(
        self, tmp_path: Path
    ) -> None:
        ledger = AuditLedger(db_path=tmp_path / "auth_audit.db")
        store = SessionStore(db_path=tmp_path / "auth_sess.db")
        app.state.audit_ledger = ledger
        app.state.session_store = store
        app.dependency_overrides[get_audit_ledger] = lambda: ledger
        app.dependency_overrides[get_session_store] = lambda: store

        try:
            # Unauthenticated REST -> 401
            with TestClient(app) as unauth:
                assert unauth.get("/health").status_code == 200
                assert unauth.get("/api/clients").status_code == 401
                assert unauth.post("/api/sessions/start", json={"client_id": "CLIENT_A"}).status_code == 401

                # Unauthenticated WebSocket -> closed 1008
                with pytest.raises(WebSocketDisconnect) as exc_info:
                    with unauth.websocket_connect("/ws/sessions/CLIENT_A") as ws:
                        ws.receive_json()
                assert exc_info.value.code == 1008

            # Authenticated via JWT Bearer token -> records exact advisor_id in ledger
            token = create_advisor_jwt("ria-alice-99")
            with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as authed:
                start = authed.post("/api/sessions/start", json={"client_id": "CLIENT_A"}).json()
                tid = start["thread_id"]
                res = authed.post(
                    f"/api/sessions/{tid}/decision",
                    json={"decision": "APPROVED"},
                )
                assert res.status_code == 200
                assert res.json()["advisor_id"] == "ria-alice-99"

            logs = ledger.get_logs_by_client("CLIENT_A")
            assert logs[-1]["advisor_id"] == "ria-alice-99"
            assert ledger.verify_chain() is True
        finally:
            app.dependency_overrides.clear()

    def test_sqlite_saver_survives_graph_restart_and_session_expiry(self, tmp_path: Path) -> None:
        ledger = AuditLedger(db_path=tmp_path / "restart_audit.db")
        db_path = str(tmp_path / "restart_sessions.db")
        store = SessionStore(db_path)

        # Start session and discard the graph instance to simulate process restart
        session = start_hitl_session(
            client_id="CLIENT_A",
            thread_id="persist-thread-1",
            audit_ledger=ledger,
            checkpoint_db_path=db_path,
        )
        store.save_session("persist-thread-1", "CLIENT_A", "ria-1", ttl_seconds=3600)
        del session

        # Reconstruct fresh graph from SQLite checkpointer and resume
        fresh_graph = build_hitl_wealth_graph(
            audit_ledger=ledger,
            checkpoint_db_path=db_path,
        )
        final_state = resume_hitl_session(
            thread_id="persist-thread-1",
            decision="APPROVED",
            graph=fresh_graph,
            audit_ledger=ledger,
            advisor_id="ria-restarted",
        )
        assert final_state["advisor_approval"] == "APPROVED"

        # Verify TTL expiry raises SessionExpiredError
        store.save_session("expired-thread", "CLIENT_A", "ria-1", ttl_seconds=-5)
        with pytest.raises(SessionExpiredError):
            store.get_session("expired-thread")

    def test_explicit_llm_mode_no_silent_fallback_in_prod(self) -> None:
        with pytest.raises(RuntimeError, match="silent fallback to mock is disabled"):
            LLMClient(mode="gemini", api_key="")

        prod_missing = AppSettings(app_env="prod", llm_mode=None, gemini_api_key="")
        with pytest.MonkeyPatch.context() as mp:
            import sys

            mp.delitem(sys.modules, "pytest", raising=False)
            mp.delenv("PYTEST_CURRENT_TEST", raising=False)
            mp.delenv("GEMINI_API_KEY", raising=False)
            mp.delenv("LLM_MODE", raising=False)
            with pytest.raises(RuntimeError, match="LLM_MODE=mock"):
                prod_missing.resolve_llm_mode()

        assert get_settings().resolve_llm_mode() == "mock"


class TestPropertyBasedAndEdgeCases:
    """Priority 3 #13: Hypothesis property tests, edge cases, and opt-in Gemini test."""

    @h_settings(max_examples=20, deadline=None)
    @given(
        max_eq=st.floats(min_value=0.10, max_value=0.80),
        min_cash=st.floats(min_value=0.05, max_value=0.15),
        aapl_qty=st.integers(min_value=10, max_value=300),
        agg_qty=st.integers(min_value=100, max_value=800),
    )
    def test_optimizer_invariants_property_based(
        self, max_eq: float, min_cash: float, aapl_qty: int, agg_qty: int
    ) -> None:
        market = load_market_snapshot()
        client = ClientProfile(
            client_id="HYP_CLIENT",
            name="Prop Test",
            raw_ips_document="IPS",
            kyc_profile=KYCProfile(kyc_risk_tier="Low", is_pep=False, edd_verified=True),
            risk_profile=RiskProfile(
                score=5,
                category="Moderate",
                max_equity=round(max_eq, 4),
                min_cash=round(min_cash, 4),
                horizon_yrs=10,
                tax_bracket=0.25,
            ),
            current_holdings=[
                Holding(
                    ticker="AAPL",
                    asset_class="Equity",
                    sector="Technology",
                    qty=float(aapl_qty),
                    avg_cost=150.0,
                    purchase_date="2024-01-10",
                    expense_ratio=0.0,
                ),
                Holding(
                    ticker="AGG",
                    asset_class="Bond",
                    sector="Fixed Income",
                    qty=float(agg_qty),
                    avg_cost=105.0,
                    purchase_date="2024-01-10",
                    expense_ratio=0.0003,
                ),
                Holding(
                    ticker="CASH",
                    asset_class="Cash",
                    sector="Cash Equivalent",
                    qty=25000.0,
                    avg_cost=1.0,
                    purchase_date="2025-01-10",
                    expense_ratio=0.0,
                ),
            ],
        )
        res = optimize_portfolio(client, market)
        w = res["post_trade_weights"]
        assert sum(w.values()) == pytest.approx(1.0, abs=1e-3)
        assert w["Equity"] <= client.risk_profile.max_equity + 1e-4
        assert w["Cash"] >= client.risk_profile.min_cash - 1e-4
        assert w["Crypto"] == pytest.approx(0.0)

    def test_edge_cases_empty_zero_cash_and_all_loss_portfolios(self) -> None:
        market = load_market_snapshot()
        base_kyc = KYCProfile(kyc_risk_tier="Low", is_pep=False, edd_verified=True)
        base_risk = RiskProfile(
            score=5, category="Moderate", max_equity=0.50, min_cash=0.05, horizon_yrs=10, tax_bracket=0.30
        )

        # Empty portfolio
        empty_client = ClientProfile(
            client_id="EMPTY", name="Empty", raw_ips_document="IPS",
            kyc_profile=base_kyc, risk_profile=base_risk, current_holdings=[],
        )
        res_empty = optimize_portfolio(empty_client, market)
        assert res_empty["optimization_status"] == "empty_portfolio"
        assert res_empty["proposed_trades"] == []

        # Zero-cash client -> optimizer raises Cash >= 0.05
        zero_cash_client = ClientProfile(
            client_id="ZERO_CASH", name="Zero Cash", raw_ips_document="IPS",
            kyc_profile=base_kyc, risk_profile=base_risk,
            current_holdings=[
                Holding(ticker="VTI", asset_class="Equity", sector="Broad Market", qty=200.0, avg_cost=250.0, purchase_date="2024-01-01", expense_ratio=0.0003),
                Holding(ticker="TIP", asset_class="Bond", sector="Inflation-Protected", qty=400.0, avg_cost=100.0, purchase_date="2024-01-01", expense_ratio=0.0019),
            ],
        )
        res_zc = optimize_portfolio(zero_cash_client, market)
        assert res_zc["post_trade_weights"]["Cash"] >= 0.05 - 1e-4

        # All positions at a loss (purchased >60 days ago)
        all_loss_client = ClientProfile(
            client_id="ALL_LOSS", name="All Loss", raw_ips_document="IPS",
            kyc_profile=base_kyc, risk_profile=base_risk,
            current_holdings=[
                Holding(ticker="QQQ", asset_class="Equity", sector="Technology", qty=50.0, avg_cost=600.0, purchase_date="2025-01-10", expense_ratio=0.002),
                Holding(ticker="AGG", asset_class="Bond", sector="Fixed Income", qty=500.0, avg_cost=110.0, purchase_date="2025-01-10", expense_ratio=0.0003),
                Holding(ticker="CASH", asset_class="Cash", sector="Cash Equivalent", qty=10000.0, avg_cost=1.0, purchase_date="2025-01-10", expense_ratio=0.0),
            ],
        )
        res_loss = optimize_portfolio(all_loss_client, market)
        assert res_loss["tax_impact_summary"]["harvested_losses"] > 0.0

    def test_websocket_disconnect_mid_run_handled_cleanly(self, tmp_path: Path) -> None:
        ledger = AuditLedger(db_path=tmp_path / "ws_disc_audit.db")
        store = SessionStore(db_path=tmp_path / "ws_disc_sess.db")
        app.state.audit_ledger = ledger
        app.state.session_store = store
        app.dependency_overrides[get_audit_ledger] = lambda: ledger
        app.dependency_overrides[get_session_store] = lambda: store

        try:
            api_key = get_settings().fiduciary_api_key
            with TestClient(app) as client:
                with client.websocket_connect(
                    f"/ws/sessions/CLIENT_A?api_key={api_key}"
                ) as ws:
                    first_msg = ws.receive_json()
                    assert first_msg["stage"] == "sentinel"
                    ws.close()
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.skipif(
        not os.getenv("GEMINI_API_KEY") or os.getenv("LLM_MODE") != "gemini",
        reason="Opt-in real Gemini integration test (requires LLM_MODE=gemini and GEMINI_API_KEY)",
    )
    def test_opt_in_real_gemini_ips_extraction(self) -> None:
        client = load_client("CLIENT_A")
        llm = LLMClient(mode="gemini")
        parsed = llm.extract_risk_profile(client.raw_ips_document)
        validated = RiskProfile.model_validate(parsed)
        assert validated.category == "Conservative"
