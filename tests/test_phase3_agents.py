"""Unit and integration tests for Phase 3 RAG, Agents, and LangGraph Workflow."""

from __future__ import annotations

import pytest

from backend.data.loader import load_client, load_market_snapshot
from backend.db.audit_ledger import AuditLedger
from backend.graph.workflow import run_advisory_pipeline
from backend.models.schemas import ClientProfile, Holding, KYCProfile, RiskProfile
from backend.rag.compliance_rag import ComplianceRAG


class TestComplianceRAG:
    """Verify regulatory knowledge-base retrieval for key compliance queries."""

    def test_retrieve_rules_for_sector_wash_sale_pep_and_fees(self) -> None:
        rag = ComplianceRAG()

        sector_rules = rag.retrieve_rules("single equity sector concentration above 35%", top_k=2)
        assert any("Rule 2" in r and "35%" in r for r in sector_rules)

        wash_rules = rag.retrieve_rules("IRS 30-day wash-sale rule tax-loss harvest proxy", top_k=2)
        assert any("Rule 5" in r and "Wash-Sale" in r for r in wash_rules)

        pep_rules = rag.retrieve_rules("PEP politically exposed person EDD verification crypto", top_k=2)
        assert any("Rule 4" in r and "Enhanced Due Diligence" in r for r in pep_rules)

        fee_rules = rag.retrieve_rules("high expense ratio fee 0.0075 fund", top_k=2)
        assert any("Rule 3" in r and "0.0075" in r for r in fee_rules)


class TestLangGraphEndToEnd:
    """End-to-end LangGraph pipeline execution and self-correction tests."""

    def test_client_a_end_to_end_passes_and_logs_audit(self, tmp_path) -> None:
        ledger = AuditLedger(db_path=tmp_path / "phase3_a.db")
        final_state = run_advisory_pipeline("CLIENT_A", audit_ledger=ledger)

        verdict = final_state["compliance_verdict"]
        assert verdict.passed is True
        assert verdict.hard_violations == []
        assert verdict.critic_warnings == []
        assert final_state["post_trade_weights"]["Equity"] <= 0.20 + 1e-6
        assert final_state["post_trade_weights"]["Cash"] >= 0.05 - 1e-6
        assert final_state["retry_count"] == 0

        logs = ledger.get_logs_by_client("CLIENT_A")
        nodes_logged = [entry["node_name"] for entry in logs]
        assert nodes_logged == ["profiler", "optimizer", "compliance_critic"]
        assert logs[-1]["status"] == "PASS"

    def test_client_b_unverified_pep_stops_cleanly_without_infinite_loop(self, tmp_path) -> None:
        ledger = AuditLedger(db_path=tmp_path / "phase3_b.db")
        final_state = run_advisory_pipeline("CLIENT_B", audit_ledger=ledger)

        verdict = final_state["compliance_verdict"]
        assert verdict.passed is False
        assert any(
            "PEP Enhanced Due Diligence (EDD) verification required before execution" in v
            for v in verdict.hard_violations
        )
        # Must terminate immediately without pointless retry loops
        assert final_state["retry_count"] == 0

        logs = ledger.get_logs_by_client("CLIENT_B")
        assert [entry["node_name"] for entry in logs] == [
            "profiler",
            "optimizer",
            "compliance_critic",
        ]
        assert logs[-1]["status"] == "FAIL"

    def test_self_correction_loop_resolves_sector_overconcentration(self, tmp_path) -> None:
        ledger = AuditLedger(db_path=tmp_path / "phase3_c.db")
        final_state = run_advisory_pipeline("CLIENT_C", audit_ledger=ledger)

        verdict = final_state["compliance_verdict"]
        assert final_state["retry_count"] >= 1
        assert final_state["retry_count"] <= 3
        assert final_state["extra_constraints"].get("max_sector_weight") == pytest.approx(0.35)
        assert verdict.passed is True
        assert verdict.critic_warnings == []

        logs = ledger.get_logs_by_client("CLIENT_C")
        critic_statuses = [
            entry["status"] for entry in logs if entry["node_name"] == "compliance_critic"
        ]
        assert critic_statuses[0] == "FAIL"
        assert critic_statuses[-1] == "PASS"

    def test_self_correction_loop_blocks_high_expense_ratio_fund(self, tmp_path) -> None:
        ledger = AuditLedger(db_path=tmp_path / "phase3_fee.db")
        market = load_market_snapshot()
        market["prices"]["HFEE"] = 100.0

        high_fee_client = ClientProfile(
            client_id="CLIENT_HIGH_FEE",
            name="High Fee Client",
            raw_ips_document=(
                "Score 5/10 Moderate investor. Maximum Equity exposure 50%. "
                "Minimum Cash 5%. 10-year horizon. Tax bracket 25%."
            ),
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
                    sector="Global Equity",
                    qty=200.0,
                    avg_cost=95.0,
                    purchase_date="2025-01-10",
                    expense_ratio=0.0125,
                ),
                Holding(
                    ticker="BND",
                    asset_class="Bond",
                    sector="Fixed Income",
                    qty=1000.0,
                    avg_cost=70.0,
                    purchase_date="2025-01-10",
                    expense_ratio=0.0003,
                ),
                Holding(
                    ticker="CASH",
                    asset_class="Cash",
                    sector="Cash Equivalent",
                    qty=9000.0,
                    avg_cost=1.0,
                    purchase_date="2025-01-10",
                    expense_ratio=0.0,
                ),
            ],
        )

        final_state = run_advisory_pipeline(
            client_id="CLIENT_HIGH_FEE",
            audit_ledger=ledger,
            client_override=high_fee_client,
            market_override=market,
        )

        assert final_state["retry_count"] >= 1
        assert final_state["retry_count"] <= 3
        assert "HFEE" in final_state["extra_constraints"].get("blocked_tickers", [])
        assert final_state["compliance_verdict"].passed is True
        assert any(
            t.ticker == "HFEE" and t.action == "SELL"
            for t in final_state["proposed_trades"]
        )
