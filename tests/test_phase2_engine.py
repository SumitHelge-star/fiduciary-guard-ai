"""Comprehensive unit tests for Phase 2 Deterministic Math Engine & Guardrails."""

from __future__ import annotations

import pytest

from backend.data.loader import load_client, load_market_snapshot
from backend.engine.guardrails import evaluate_hard_guardrails
from backend.engine.optimizer import optimize_portfolio
from backend.engine.tax_harvesting import find_tlh_opportunities
from backend.models.schemas import Holding, ProposedTrade


class TestClientAConservativeRebalance:
    """CLIENT_A: Equity drift trim, bond TLH, and Layer-1 guardrail pass."""

    def test_client_a_rebalance_tlh_and_guardrails(self) -> None:
        client_a = load_client("CLIENT_A")
        market = load_market_snapshot()

        result = optimize_portfolio(client_a, market)
        trades = result["proposed_trades"]
        post_weights = result["post_trade_weights"]
        tax_summary = result["tax_impact_summary"]

        assert result["current_weights"]["Equity"] == pytest.approx(0.27025, abs=0.01)
        assert post_weights["Equity"] <= client_a.risk_profile.max_equity + 1e-6
        assert post_weights["Cash"] >= client_a.risk_profile.min_cash - 1e-6
        assert post_weights["Crypto"] == pytest.approx(0.0)

        # Verify AAPL was trimmed and AGG was tax-loss harvested into BND
        assert any(t.ticker == "AAPL" and t.action == "SELL" for t in trades)
        assert any(t.ticker == "AGG" and t.action == "SELL" for t in trades)
        assert any(t.ticker == "BND" and t.action == "BUY" for t in trades)

        assert tax_summary["harvested_losses"] > 0.0
        assert tax_summary["estimated_tax_saved"] > 0.0
        assert tax_summary["realized_gains"] > 0.0

        verdict = evaluate_hard_guardrails(client_a, trades, post_weights)
        assert verdict.passed is True
        assert verdict.hard_violations == []


class TestClientBPEPAndCrypto:
    """CLIENT_B: Crypto liquidation and unverified PEP hard block."""

    def test_client_b_crypto_liquidation_and_pep_gate(self) -> None:
        client_b = load_client("CLIENT_B")
        market = load_market_snapshot()

        result = optimize_portfolio(client_b, market)
        trades = result["proposed_trades"]
        post_weights = result["post_trade_weights"]

        # Unauthorized Crypto (BITO) must be fully liquidated
        bito_sells = [t for t in trades if t.ticker == "BITO" and t.action == "SELL"]
        assert len(bito_sells) == 1
        assert bito_sells[0].qty == pytest.approx(500.0)
        assert post_weights["Crypto"] == pytest.approx(0.0)
        assert post_weights["Equity"] <= client_b.risk_profile.max_equity + 1e-6
        assert post_weights["Cash"] >= client_b.risk_profile.min_cash - 1e-6

        # Unverified PEP must be hard-blocked by guardrails
        verdict_blocked = evaluate_hard_guardrails(client_b, trades, post_weights)
        assert verdict_blocked.passed is False
        assert (
            "PEP Enhanced Due Diligence (EDD) verification required before execution"
            in verdict_blocked.hard_violations
        )

        # Once EDD is verified and Crypto is removed, guardrails pass
        verified_kyc = client_b.kyc_profile.model_copy(update={"edd_verified": True})
        client_b_verified = client_b.model_copy(update={"kyc_profile": verified_kyc})
        verdict_passed = evaluate_hard_guardrails(
            client_b_verified, trades, post_weights
        )
        assert verdict_passed.passed is True
        assert verdict_passed.hard_violations == []


class TestClientCWashSaleGuard:
    """CLIENT_C: 30-day Wash-Sale Guard and proxy ETF substitution."""

    def test_client_c_blocks_recent_qqq_and_harvests_eligible_lot(self) -> None:
        client_c = load_client("CLIENT_C")
        market = load_market_snapshot()

        opportunities = find_tlh_opportunities(
            holdings=client_c.current_holdings,
            market_snapshot=market,
            tax_bracket=client_c.risk_profile.tax_bracket,
            reference_date="2026-12-06",
        )

        qqq_opps = [o for o in opportunities if o["ticker"] == "QQQ"]
        assert len(qqq_opps) == 2
        assert all(o["wash_sale_blocked"] is True for o in qqq_opps)
        assert all(o["wash_sale_risk"] is True for o in qqq_opps)
        assert all(o["estimated_tax_savings"] == 0.0 for o in qqq_opps)

        bnd_opps = [o for o in opportunities if o["ticker"] == "BND"]
        assert len(bnd_opps) == 1
        assert bnd_opps[0]["wash_sale_blocked"] is False
        assert bnd_opps[0]["proxy_ticker"] == "AGG"
        assert bnd_opps[0]["estimated_tax_savings"] > 0.0

        # Optimizer respects wash-sale guard (does not sell QQQ) while harvesting BND -> AGG
        result = optimize_portfolio(client_c, market)
        trades = result["proposed_trades"]
        assert not any(t.ticker == "QQQ" and t.action == "SELL" for t in trades)
        assert any(t.ticker == "BND" and t.action == "SELL" for t in trades)
        assert any(t.ticker == "AGG" and t.action == "BUY" for t in trades)

        verdict = evaluate_hard_guardrails(
            client_c, trades, result["post_trade_weights"]
        )
        assert verdict.passed is True

    def test_eligible_qqq_lot_maps_to_vgt_proxy(self) -> None:
        market = load_market_snapshot()
        old_qqq_only = [
            Holding(
                ticker="QQQ",
                asset_class="Equity",
                sector="Technology",
                qty=50.0,
                avg_cost=560.0,
                purchase_date="2026-09-01",
                expense_ratio=0.002,
            )
        ]

        opps = find_tlh_opportunities(
            holdings=old_qqq_only,
            market_snapshot=market,
            tax_bracket=0.35,
            reference_date="2026-12-06",
        )
        assert len(opps) == 1
        assert opps[0]["wash_sale_blocked"] is False
        assert opps[0]["proxy_ticker"] == "VGT"
        assert opps[0]["unrealized_loss"] == pytest.approx(2250.0)
        assert opps[0]["estimated_tax_savings"] == pytest.approx(787.5)


class TestHardGuardrailFailureCases:
    """Explicit failure cases for Layer-1 hard suitability guardrails."""

    def test_equity_cap_breach_blocked(self) -> None:
        client_a = load_client("CLIENT_A")
        bad_weights = {"Equity": 0.35, "Bond": 0.55, "Cash": 0.10, "Gold": 0.0, "Crypto": 0.0}
        verdict = evaluate_hard_guardrails(client_a, [], bad_weights)

        assert verdict.passed is False
        assert any("Equity cap breach" in v for v in verdict.hard_violations)

    def test_cash_buffer_breach_blocked(self) -> None:
        client_a = load_client("CLIENT_A")
        bad_weights = {"Equity": 0.15, "Bond": 0.84, "Cash": 0.01, "Gold": 0.0, "Crypto": 0.0}
        verdict = evaluate_hard_guardrails(client_a, [], bad_weights)

        assert verdict.passed is False
        assert any("Cash buffer breach" in v for v in verdict.hard_violations)

    def test_buying_crypto_blocked(self) -> None:
        client_a = load_client("CLIENT_A")
        bad_trades = [
            ProposedTrade(
                ticker="BITO",
                action="BUY",
                qty=100.0,
                estimated_price=22.5,
                reason="Speculative crypto allocation",
            )
        ]
        bad_weights = {"Equity": 0.15, "Bond": 0.70, "Cash": 0.10, "Gold": 0.0, "Crypto": 0.05}
        verdict = evaluate_hard_guardrails(client_a, bad_trades, bad_weights)

        assert verdict.passed is False
        assert any("Banned asset violation" in v for v in verdict.hard_violations)

    def test_extra_constraints_blocked_tickers_and_sector_cap(self) -> None:
        client_c = load_client("CLIENT_C")
        market = load_market_snapshot()

        result = optimize_portfolio(
            client_c,
            market,
            extra_constraints={"blocked_tickers": ["QQQ"], "max_sector_weight": 0.40},
        )
        trades = result["proposed_trades"]
        assert any(t.ticker == "QQQ" and t.action == "SELL" for t in trades)
        verdict = evaluate_hard_guardrails(
            client_c, trades, result["post_trade_weights"]
        )
        assert verdict.passed is True
