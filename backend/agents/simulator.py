"""Historical Crash Stress Tester and Interactive What-If Goal Simulator."""

from __future__ import annotations

from typing import Any

from backend.engine.optimizer import (
    ASSET_CLASSES,
    _resolve_ticker_meta,
    optimize_portfolio,
)
from backend.models.schemas import ClientProfile, Holding, ProposedTrade

CRASH_SCENARIOS: dict[str, dict[str, float]] = {
    "2008_GFC": {
        "Equity": -0.48,
        "Bond": 0.05,
        "Gold": 0.04,
        "Cash": 0.00,
    },
    "2020_COVID": {
        "Equity": -0.34,
        "Bond": 0.02,
        "Gold": 0.03,
        "Cash": 0.00,
        "Crypto": -0.50,
    },
    "2022_INFLATION": {
        "Equity": -0.22,
        "Bond": -0.13,
        "Gold": -0.01,
        "Cash": 0.02,
        "Crypto": -0.65,
    },
}

# Documented proxies when an asset class lacks direct historical series for a crisis.
DOCUMENTED_PROXY_SHOCKS: dict[str, dict[str, tuple[str, float]]] = {
    "2008_GFC": {
        "Crypto": ("High-Beta Speculative Tech Proxy (no 2008 Crypto series)", -0.70),
    },
    "2020_COVID": {},
    "2022_INFLATION": {},
}


def _resolve_scenario_shock(
    scenario_name: str,
    asset_class: str,
    shock_map: dict[str, float],
) -> tuple[float, dict[str, Any] | None]:
    """Return scenario shock multiplier and optional proxy/unknown metadata."""
    if asset_class in shock_map:
        return float(shock_map[asset_class]), None

    scenario_proxies = DOCUMENTED_PROXY_SHOCKS.get(scenario_name, {})
    if asset_class in scenario_proxies:
        proxy_name, mult = scenario_proxies[asset_class]
        return float(mult), {
            "status": "proxy/unknown",
            "proxy_used": proxy_name,
            "shock_applied": float(mult),
        }

    # Unknown asset class without historical data: conservatively proxy using Equity drawdown.
    equity_proxy = float(shock_map["Equity"])
    return equity_proxy, {
        "status": "proxy/unknown",
        "proxy_used": f"Broad Equity Proxy ({scenario_name} Equity shock)",
        "shock_applied": equity_proxy,
    }


def run_crash_stress_test(
    current_weights: dict[str, float],
    proposed_weights: dict[str, float],
    portfolio_value: float,
) -> dict[str, dict[str, Any]]:
    """Simulate 2008 GFC, 2020 COVID, and 2022 Inflation shocks on current vs. proposed weights."""
    results: dict[str, dict[str, Any]] = {}
    all_classes = sorted(
        set(current_weights.keys()) | set(proposed_weights.keys()) | set(ASSET_CLASSES)
    )

    for scenario_name, shock_map in CRASH_SCENARIOS.items():
        current_return = 0.0
        proposed_return = 0.0
        flagged_assets: dict[str, dict[str, Any]] = {}

        for cls in all_classes:
            cur_w = float(current_weights.get(cls, 0.0))
            prop_w = float(proposed_weights.get(cls, 0.0))
            if cur_w <= 1e-8 and prop_w <= 1e-8:
                continue

            mult, flag_meta = _resolve_scenario_shock(scenario_name, cls, shock_map)
            current_return += cur_w * mult
            proposed_return += prop_w * mult
            if flag_meta is not None:
                flagged_assets[cls] = flag_meta

        current_drawdown_pct = round(-current_return * 100.0, 2)
        proposed_drawdown_pct = round(-proposed_return * 100.0, 2)
        current_loss_usd = round(-current_return * portfolio_value, 2)
        proposed_loss_usd = round(-proposed_return * portfolio_value, 2)
        risk_reduction_usd = round(current_loss_usd - proposed_loss_usd, 2)

        results[scenario_name] = {
            "current_drawdown_pct": current_drawdown_pct,
            "proposed_drawdown_pct": proposed_drawdown_pct,
            "current_loss_usd": current_loss_usd,
            "proposed_loss_usd": proposed_loss_usd,
            "risk_reduction_usd": risk_reduction_usd,
            "data_status": "proxy/unknown" if flagged_assets else "historical",
            "flagged_assets": flagged_assets,
        }

    return results


def run_what_if_simulation(
    client: ClientProfile,
    market_snapshot: dict[str, Any],
    withdrawal_amount: float = 0.0,
    swap_ticker: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """Recalculate portfolio trades and compliance under a cash withdrawal or ticker swap."""
    prices: dict[str, float] = market_snapshot.get("prices", {})
    proxy_etfs: dict[str, str] = market_snapshot.get("proxy_etfs", {})

    base_value = sum(
        lot.qty * float(prices[lot.ticker]) for lot in client.current_holdings
    )
    if withdrawal_amount < 0.0:
        raise ValueError("withdrawal_amount must be non-negative")
    if withdrawal_amount >= base_value and base_value > 0.0:
        raise ValueError("withdrawal_amount must be less than total portfolio value")

    sim_holdings = [lot.model_copy() for lot in client.current_holdings]
    swap_trades: list[ProposedTrade] = []

    if swap_ticker is not None:
        old_ticker, new_ticker = swap_ticker
        if old_ticker not in prices or new_ticker not in prices:
            raise ValueError(
                f"Both swap tickers ({old_ticker}, {new_ticker}) must exist in market prices"
            )

        old_price = float(prices[old_ticker])
        new_price = float(prices[new_ticker])
        new_meta = _resolve_ticker_meta(new_ticker, sim_holdings, proxy_etfs)

        updated_holdings: list[Holding] = []
        swapped_qty_total = 0.0
        for lot in sim_holdings:
            if lot.ticker == old_ticker:
                swapped_qty_total += lot.qty
                lot_val = lot.qty * old_price
                new_qty = round(lot_val / new_price, 6)
                updated_holdings.append(
                    Holding(
                        ticker=new_ticker,
                        asset_class=new_meta["asset_class"],
                        sector=new_meta["sector"],
                        qty=new_qty,
                        avg_cost=new_price,
                        purchase_date=lot.purchase_date,
                        expense_ratio=float(new_meta["expense_ratio"]),
                    )
                )
            else:
                updated_holdings.append(lot)

        sim_holdings = updated_holdings
        if swapped_qty_total > 0.0:
            new_qty_total = round((swapped_qty_total * old_price) / new_price, 4)
            swap_trades.append(
                ProposedTrade(
                    ticker=old_ticker,
                    action="SELL",
                    qty=round(swapped_qty_total, 4),
                    estimated_price=old_price,
                    reason=f"What-If simulation: swap out {old_ticker} for {new_ticker}",
                )
            )
            swap_trades.append(
                ProposedTrade(
                    ticker=new_ticker,
                    action="BUY",
                    qty=new_qty_total,
                    estimated_price=new_price,
                    reason=f"What-If simulation: swap into {new_ticker}",
                )
            )

    sim_client = client.model_copy(update={"current_holdings": sim_holdings})
    extra_constraints: dict[str, Any] = {}

    if withdrawal_amount > 0.0 and base_value > 0.0:
        post_withdrawal_value = base_value - withdrawal_amount
        required_cash_pre = (
            withdrawal_amount + client.risk_profile.min_cash * post_withdrawal_value
        )
        max_equity_pre = (
            client.risk_profile.max_equity * post_withdrawal_value
        ) / base_value
        extra_constraints["min_cash"] = min(0.99, required_cash_pre / base_value)
        extra_constraints["max_equity"] = max(0.0, max_equity_pre)

    opt_result = optimize_portfolio(
        client=sim_client,
        market_snapshot=market_snapshot,
        extra_constraints=extra_constraints or None,
    )

    pre_withdraw_weights = opt_result["post_trade_weights"]
    if withdrawal_amount > 0.0 and base_value > 0.0:
        post_value = base_value - withdrawal_amount
        post_trade_weights: dict[str, float] = {}
        for cls in ASSET_CLASSES:
            cls_usd = pre_withdraw_weights.get(cls, 0.0) * base_value
            if cls == "Cash":
                cls_usd = max(0.0, cls_usd - withdrawal_amount)
            post_trade_weights[cls] = round(cls_usd / post_value, 6)
    else:
        post_value = base_value
        post_trade_weights = pre_withdraw_weights

    all_trades = swap_trades + opt_result["proposed_trades"]

    summary_parts: list[str] = []
    if withdrawal_amount > 0.0:
        summary_parts.append(
            f"Simulated ${withdrawal_amount:,.2f} cash withdrawal "
            f"(remaining portfolio ${post_value:,.2f}, Cash={post_trade_weights['Cash']:.2%}, "
            f"Equity={post_trade_weights['Equity']:.2%})"
        )
    if swap_ticker is not None:
        summary_parts.append(f"Simulated ticker swap {swap_ticker[0]} -> {swap_ticker[1]}")
    if not summary_parts:
        summary_parts.append("Baseline what-if rebalance simulation completed")

    return {
        "proposed_trades": all_trades,
        "post_trade_weights": post_trade_weights,
        "tax_impact_summary": opt_result["tax_impact_summary"],
        "withdrawal_amount": round(withdrawal_amount, 2),
        "swap_ticker": swap_ticker,
        "post_simulation_value": round(post_value, 2),
        "summary": "; ".join(summary_parts) + ".",
    }
