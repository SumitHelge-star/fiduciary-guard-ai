"""Comprehensive unit tests for Phase 1 Foundation of FiduciaryGuard AI."""

from __future__ import annotations

import sqlite3
from datetime import date

import pytest
from pydantic import ValidationError

from backend.data.loader import load_all_clients, load_client, load_market_snapshot
from backend.db.audit_ledger import AuditLedger
from backend.models.schemas import (
    AuditEntry,
    ClientProfile,
    ComplianceVerdict,
    Holding,
    KYCProfile,
    ProposedTrade,
    RiskProfile,
    WealthState,
)


class TestPydanticSchemas:
    """Validate strict Pydantic v2 models and WealthState structure."""

    def test_valid_models_and_wealth_state(self) -> None:
        kyc = KYCProfile(kyc_risk_tier="Low", is_pep=False, edd_verified=True)
        risk = RiskProfile(
            score=5,
            category="Moderate",
            max_equity=0.55,
            min_cash=0.05,
            horizon_yrs=10,
            tax_bracket=0.30,
        )
        holding = Holding(
            ticker="VTI",
            asset_class="Equity",
            sector="Broad Market",
            qty=100.0,
            avg_cost=250.0,
            purchase_date="2025-01-15",
            expense_ratio=0.0003,
        )
        trade = ProposedTrade(
            ticker="VTI",
            action="SELL",
            qty=10.0,
            estimated_price=290.0,
            reason="Rebalance equity drift",
        )
        verdict = ComplianceVerdict(
            passed=True,
            hard_violations=[],
            critic_warnings=["Minor concentration in Broad Market"],
        )
        client = ClientProfile(
            client_id="CLIENT_TEST",
            name="Test Investor",
            raw_ips_document="Conservative mandate.",
            kyc_profile=kyc,
            risk_profile=risk,
            current_holdings=[holding],
        )
        audit = AuditEntry(
            client_id="CLIENT_TEST",
            node_name="ips_parser",
            action="PARSED_IPS",
            payload={"max_equity": 0.55},
            status="SUCCESS",
        )

        state: WealthState = {
            "client_id": client.client_id,
            "raw_ips_document": client.raw_ips_document,
            "kyc_profile": kyc,
            "risk_profile": risk,
            "current_holdings": [holding],
            "market_snapshot": {"prices": {"VTI": 290.0}},
            "drift_alert": {"drifted": False},
            "tlh_opportunities": [],
            "proposed_trades": [trade],
            "tax_impact_summary": {"estimated_tax": 0.0},
            "compliance_verdict": verdict,
            "retry_count": 0,
            "stress_test_results": {"var_95": -0.08},
            "advisor_approval": {"approved": True},
            "advisor_dossier": "Summary dossier",
            "client_brief_en": "English brief",
            "client_brief_hi": "Hindi brief",
            "audit_log": [audit],
        }

        assert state["client_id"] == "CLIENT_TEST"
        assert len(state) == 18
        assert audit.timestamp is not None

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"score": 15, "category": "Aggressive", "max_equity": 0.8, "min_cash": 0.05, "horizon_yrs": 10, "tax_bracket": 0.25},
            {"score": 0, "category": "Conservative", "max_equity": 0.2, "min_cash": 0.05, "horizon_yrs": 10, "tax_bracket": 0.25},
            {"score": 5, "category": "Moderate", "max_equity": 1.5, "min_cash": 0.05, "horizon_yrs": 10, "tax_bracket": 0.25},
            {"score": 5, "category": "Moderate", "max_equity": 0.5, "min_cash": -0.01, "horizon_yrs": 10, "tax_bracket": 0.25},
            {"score": 5, "category": "Moderate", "max_equity": 0.5, "min_cash": 0.05, "horizon_yrs": 0, "tax_bracket": 0.25},
            {"score": 5, "category": "Moderate", "max_equity": 0.5, "min_cash": 0.05, "horizon_yrs": 10, "tax_bracket": 0.65},
            {"score": 5, "category": "UltraAggressive", "max_equity": 0.5, "min_cash": 0.05, "horizon_yrs": 10, "tax_bracket": 0.25},
        ],
    )
    def test_risk_profile_invalid_cases(self, kwargs: dict) -> None:
        with pytest.raises(ValidationError):
            RiskProfile(**kwargs)

    def test_kyc_profile_invalid_tier(self) -> None:
        with pytest.raises(ValidationError):
            KYCProfile(kyc_risk_tier="Extreme", is_pep=False, edd_verified=True)  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        "kwargs",
        [
            {
                "ticker": "AAPL",
                "asset_class": "RealEstate",
                "sector": "Tech",
                "qty": 10.0,
                "avg_cost": 100.0,
                "purchase_date": "2025-01-10",
                "expense_ratio": 0.0,
            },
            {
                "ticker": "AAPL",
                "asset_class": "Equity",
                "sector": "Tech",
                "qty": 0.0,
                "avg_cost": 100.0,
                "purchase_date": "2025-01-10",
                "expense_ratio": 0.0,
            },
            {
                "ticker": "AAPL",
                "asset_class": "Equity",
                "sector": "Tech",
                "qty": 10.0,
                "avg_cost": 100.0,
                "purchase_date": "2025-13-45",
                "expense_ratio": 0.0,
            },
            {
                "ticker": "AAPL",
                "asset_class": "Equity",
                "sector": "Tech",
                "qty": 10.0,
                "avg_cost": 100.0,
                "purchase_date": "10-01-2025",
                "expense_ratio": 0.0,
            },
            {
                "ticker": "AAPL",
                "asset_class": "Equity",
                "sector": "Tech",
                "qty": 10.0,
                "avg_cost": 100.0,
                "purchase_date": "2025-01-10",
                "expense_ratio": 1.2,
            },
        ],
    )
    def test_holding_invalid_cases(self, kwargs: dict) -> None:
        with pytest.raises(ValidationError):
            Holding(**kwargs)

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"ticker": "QQQ", "action": "HOLD", "qty": 5.0, "estimated_price": 500.0, "reason": "Test"},
            {"ticker": "QQQ", "action": "BUY", "qty": -5.0, "estimated_price": 500.0, "reason": "Test"},
            {"ticker": "QQQ", "action": "SELL", "qty": 5.0, "estimated_price": 0.0, "reason": "Test"},
        ],
    )
    def test_proposed_trade_invalid_cases(self, kwargs: dict) -> None:
        with pytest.raises(ValidationError):
            ProposedTrade(**kwargs)


class TestMockDataAndLoader:
    """Validate mock clients, market snapshot, and loader functions."""

    def test_load_all_clients_and_market_coverage(self) -> None:
        clients = load_all_clients()
        market = load_market_snapshot()

        assert len(clients) == 3
        assert {c.client_id for c in clients} == {"CLIENT_A", "CLIENT_B", "CLIENT_C"}

        prices = market["prices"]
        for client in clients:
            assert isinstance(client, ClientProfile)
            for holding in client.current_holdings:
                assert holding.ticker in prices

        assert market["proxy_etfs"]["QQQ"] == "VGT"
        assert len(market["macro_news"]) == 3
        for item in market["macro_news"]:
            assert "severity" in item
            assert item["severity"] in {"LOW", "MEDIUM", "HIGH"}

    def test_client_a_conservative_drift_and_bond_loss(self) -> None:
        client_a = load_client("CLIENT_A")
        prices = load_market_snapshot()["prices"]

        assert client_a.risk_profile.score == 2
        assert client_a.risk_profile.max_equity == pytest.approx(0.20)
        assert client_a.risk_profile.min_cash == pytest.approx(0.05)
        assert client_a.kyc_profile.kyc_risk_tier == "Low"

        total_val = sum(h.qty * prices[h.ticker] for h in client_a.current_holdings)
        equity_val = sum(
            h.qty * prices[h.ticker]
            for h in client_a.current_holdings
            if h.asset_class == "Equity"
        )
        equity_weight = equity_val / total_val
        assert equity_weight == pytest.approx(0.27025, abs=0.01)

        losing_bonds = [
            h
            for h in client_a.current_holdings
            if h.asset_class == "Bond" and prices[h.ticker] < h.avg_cost
        ]
        assert len(losing_bonds) >= 1

    def test_client_b_pep_and_unauthorized_crypto(self) -> None:
        client_b = load_client("CLIENT_B")

        assert client_b.risk_profile.score == 5
        assert client_b.risk_profile.max_equity == pytest.approx(0.55)
        assert client_b.kyc_profile.kyc_risk_tier == "High"
        assert client_b.kyc_profile.is_pep is True
        assert client_b.kyc_profile.edd_verified is False

        crypto_holdings = [
            h for h in client_b.current_holdings if h.asset_class == "Crypto"
        ]
        assert any(h.ticker == "BITO" for h in crypto_holdings)

    def test_client_c_wash_sale_lots(self) -> None:
        client_c = load_client("CLIENT_C")
        market = load_market_snapshot()
        prices = market["prices"]
        as_of_date = date.fromisoformat(market["as_of"][:10])

        assert client_c.risk_profile.score == 8
        assert client_c.risk_profile.max_equity == pytest.approx(0.85)
        assert client_c.kyc_profile.kyc_risk_tier == "Low"

        qqq_lots = [h for h in client_c.current_holdings if h.ticker == "QQQ"]
        assert len(qqq_lots) == 2

        ages_days = [
            (as_of_date - date.fromisoformat(lot.purchase_date)).days
            for lot in qqq_lots
        ]
        assert any(age > 60 for age in ages_days)
        assert any(age < 15 for age in ages_days)
        assert all(prices[lot.ticker] < lot.avg_cost for lot in qqq_lots)

    def test_load_missing_client_raises(self) -> None:
        with pytest.raises(ValueError, match="CLIENT_UNKNOWN"):
            load_client("CLIENT_UNKNOWN")


class TestAuditLedger:
    """Validate SQLite append-only audit ledger behavior using tmp_path."""

    def test_init_log_and_retrieve_events(self, tmp_path) -> None:
        db_file = tmp_path / "test_audit.db"
        ledger = AuditLedger(db_path=db_file)
        ledger.init_db()

        payload_1 = {
            "drift_pct": 0.07025,
            "holdings_checked": ["AAPL", "AGG", "TIP", "CASH"],
            "nested": {"max_equity": 0.20, "flag": True},
        }
        payload_2 = {
            "trades": [{"ticker": "AAPL", "action": "SELL", "qty": 30.0}],
            "note": "Trimmed equity to comply with IPS",
        }

        row_id_1 = ledger.log_event(
            client_id="CLIENT_A",
            node_name="drift_detector",
            action="DRIFT_CHECK",
            payload=payload_1,
            status="ALERT",
        )
        row_id_2 = ledger.log_event(
            client_id="CLIENT_A",
            node_name="optimizer",
            action="PROPOSE_TRADES",
            payload=payload_2,
            status="SUCCESS",
        )
        other_id = ledger.log_event(
            client_id="CLIENT_B",
            node_name="kyc_gate",
            action="PEP_CHECK",
            payload={"edd_verified": False},
            status="BLOCKED",
        )

        assert row_id_1 == 1
        assert row_id_2 == 2
        assert other_id == 3

        client_a_logs = ledger.get_logs_by_client("CLIENT_A")
        assert len(client_a_logs) == 2
        assert client_a_logs[0]["id"] == 1
        assert client_a_logs[0]["node_name"] == "drift_detector"
        assert client_a_logs[0]["action"] == "DRIFT_CHECK"
        assert client_a_logs[0]["payload"] == payload_1
        assert client_a_logs[0]["status"] == "ALERT"

        assert client_a_logs[1]["id"] == 2
        assert client_a_logs[1]["payload"] == payload_2
        assert client_a_logs[1]["status"] == "SUCCESS"

        client_b_logs = ledger.get_logs_by_client("CLIENT_B")
        assert len(client_b_logs) == 1
        assert client_b_logs[0]["payload"] == {"edd_verified": False}
        assert ledger.get_logs_by_client("CLIENT_C") == []

    def test_append_only_immutability_enforced(self, tmp_path) -> None:
        db_file = tmp_path / "immutable_audit.db"
        ledger = AuditLedger(db_path=db_file)
        ledger.init_db()
        row_id = ledger.log_event(
            client_id="CLIENT_B",
            node_name="compliance_guard",
            action="CRYPTO_BLOCK",
            payload={"ticker": "BITO"},
            status="REJECTED",
        )

        # Ensure no update/delete methods are exposed on AuditLedger
        public_methods = [m for m in dir(ledger) if not m.startswith("_")]
        assert not any("update" in m.lower() or "delete" in m.lower() for m in public_methods)

        # Ensure SQLite triggers also block direct SQL UPDATE and DELETE mutations
        with sqlite3.connect(db_file) as conn:
            with pytest.raises(sqlite3.DatabaseError, match="append-only"):
                conn.execute(
                    "UPDATE audit_logs SET status = 'APPROVED' WHERE id = ?",
                    (row_id,),
                )
            with pytest.raises(sqlite3.DatabaseError, match="append-only"):
                conn.execute("DELETE FROM audit_logs WHERE id = ?", (row_id,))
