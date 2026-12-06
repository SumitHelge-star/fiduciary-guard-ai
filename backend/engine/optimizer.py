"""Deterministic SciPy portfolio rebalancing engine with TLH integration."""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

import numpy as np
from scipy.optimize import minimize

from backend.config.settings import get_compliance_rules
from backend.engine.tax_harvesting import find_tlh_opportunities
from backend.models.schemas import ClientProfile, Holding, ProposedTrade

ASSET_CLASSES = ("Equity", "Bond", "Cash", "Gold", "Crypto")


class OptimizationError(RuntimeError):
    """Raised when portfolio optimization fails or constraints are infeasible."""


_DEFAULT_TICKER_METADATA: dict[str, dict[str, Any]] = {
    "VTI": {"asset_class": "Equity", "sector": "Broad Market", "expense_ratio": 0.0003},
    "ITOT": {"asset_class": "Equity", "sector": "Broad Market", "expense_ratio": 0.0003},
    "QQQ": {"asset_class": "Equity", "sector": "Technology", "expense_ratio": 0.0020},
    "VGT": {"asset_class": "Equity", "sector": "Technology", "expense_ratio": 0.0010},
    "XLK": {"asset_class": "Equity", "sector": "Technology", "expense_ratio": 0.0009},
    "AGG": {"asset_class": "Bond", "sector": "Fixed Income", "expense_ratio": 0.0003},
    "BND": {"asset_class": "Bond", "sector": "Fixed Income", "expense_ratio": 0.0003},
    "TIP": {"asset_class": "Bond", "sector": "Inflation-Protected", "expense_ratio": 0.0019},
    "SCHP": {"asset_class": "Bond", "sector": "Inflation-Protected", "expense_ratio": 0.0003},
    "GLD": {"asset_class": "Gold", "sector": "Commodities", "expense_ratio": 0.0040},
    "IAU": {"asset_class": "Gold", "sector": "Commodities", "expense_ratio": 0.0025},
    "CASH": {"asset_class": "Cash", "sector": "Cash Equivalent", "expense_ratio": 0.0},
    "SGOV": {"asset_class": "Cash", "sector": "Cash Equivalent", "expense_ratio": 0.0009},
}


def _compute_asset_class_weights(
    holdings: list[Holding],
    prices: dict[str, float],
) -> tuple[dict[str, float], float]:
    """Compute portfolio total value and normalized asset-class weights."""
    class_values: dict[str, float] = {cls: 0.0 for cls in ASSET_CLASSES}
    total_value = 0.0
    for lot in holdings:
        price = float(prices[lot.ticker])
        val = lot.qty * price
        class_values[lot.asset_class] = class_values.get(lot.asset_class, 0.0) + val
        total_value += val

    if total_value <= 0.0:
        return {cls: 0.0 for cls in ASSET_CLASSES}, 0.0

    weights = {cls: round(class_values[cls] / total_value, 6) for cls in ASSET_CLASSES}
    return weights, round(total_value, 2)


def _resolve_ticker_meta(
    ticker: str,
    holdings: list[Holding],
    proxy_etfs: dict[str, str],
) -> dict[str, Any]:
    """Resolve asset_class, sector, and expense_ratio for any candidate ticker."""
    for lot in holdings:
        if lot.ticker == ticker:
            return {
                "asset_class": lot.asset_class,
                "sector": lot.sector,
                "expense_ratio": lot.expense_ratio,
            }
    if ticker in _DEFAULT_TICKER_METADATA:
        return dict(_DEFAULT_TICKER_METADATA[ticker])

    for src_ticker, dst_ticker in proxy_etfs.items():
        if dst_ticker == ticker:
            for lot in holdings:
                if lot.ticker == src_ticker:
                    return {
                        "asset_class": lot.asset_class,
                        "sector": lot.sector,
                        "expense_ratio": lot.expense_ratio,
                    }
    return {"asset_class": "Bond", "sector": "Fixed Income", "expense_ratio": 0.001}


def _verify_weights_feasible(
    weights: np.ndarray,
    tickers: list[str],
    ticker_meta: dict[str, dict[str, Any]],
    max_equity: float,
    min_cash: float,
    min_equity: float,
    max_sector_weight: float | None,
    tol: float = 1e-4,
) -> tuple[bool, str]:
    """Verify solved weight vector satisfies every constraint within tolerance."""
    if np.any(np.isnan(weights)) or np.any(np.isinf(weights)):
        return False, "Optimization produced NaN or Inf weights."
    if abs(float(np.sum(weights)) - 1.0) > 1e-3:
        return False, f"Weights do not sum to 1.0 (sum={float(np.sum(weights)):.4f})."
    if np.any(weights < -tol):
        return False, "Negative asset weights are not permitted."

    eq_w = sum(
        float(weights[i])
        for i, t in enumerate(tickers)
        if ticker_meta[t]["asset_class"] == "Equity"
    )
    cash_w = sum(
        float(weights[i])
        for i, t in enumerate(tickers)
        if ticker_meta[t]["asset_class"] == "Cash"
    )
    if eq_w > max_equity + tol:
        return False, f"Equity weight {eq_w:.4f} exceeds max_equity {max_equity:.4f}."
    if eq_w < min_equity - tol:
        return False, f"Equity weight {eq_w:.4f} below min_equity {min_equity:.4f}."
    if cash_w < min_cash - tol:
        return False, f"Cash weight {cash_w:.4f} below min_cash {min_cash:.4f}."

    if max_sector_weight is not None:
        eq_sectors: dict[str, float] = defaultdict(float)
        for i, t in enumerate(tickers):
            if ticker_meta[t]["asset_class"] == "Equity":
                eq_sectors[ticker_meta[t]["sector"]] += float(weights[i])
        for sector, s_w in eq_sectors.items():
            if s_w > max_sector_weight + tol:
                return (
                    False,
                    f"Equity sector '{sector}' weight {s_w:.4f} exceeds max_sector_weight {max_sector_weight:.4f}.",
                )
    return True, ""


def _solve_target_weights(
    tickers: list[str],
    ticker_meta: dict[str, dict[str, Any]],
    anchor_weights: np.ndarray,
    current_ticker_weights: np.ndarray,
    lower_bounds: np.ndarray,
    max_equity: float,
    min_cash: float,
    min_equity: float,
    max_sector_weight: float | None,
    tx_cost_bps: float,
) -> np.ndarray:
    """Solve constrained quadratic + transaction-cost optimization via SciPy SLSQP."""
    n = len(tickers)
    if n == 0:
        raise OptimizationError("No investable candidate tickers available for optimization.")

    equity_mask = np.array(
        [1.0 if ticker_meta[t]["asset_class"] == "Equity" else 0.0 for t in tickers]
    )
    cash_mask = np.array(
        [1.0 if ticker_meta[t]["asset_class"] == "Cash" else 0.0 for t in tickers]
    )
    expense_ratios = np.array([float(ticker_meta[t]["expense_ratio"]) for t in tickers])
    tx_cost_rate = tx_cost_bps / 10000.0

    # Pre-check fundamental constraint feasibility before invoking SLSQP.
    if min_cash < -1e-9 or min_cash > 1.0 + 1e-9:
        raise OptimizationError(f"Infeasible min_cash constraint: {min_cash}.")
    if max_equity < -1e-9 or max_equity > 1.0 + 1e-9:
        raise OptimizationError(f"Infeasible max_equity constraint: {max_equity}.")
    if min_equity > max_equity + 1e-9:
        raise OptimizationError(
            f"Conflicting constraints: min_equity ({min_equity:.2%}) > max_equity ({max_equity:.2%})."
        )
    if min_equity + min_cash > 1.0 + 1e-6:
        raise OptimizationError(
            f"Conflicting constraints: min_equity ({min_equity:.2%}) + min_cash ({min_cash:.2%}) > 100%."
        )
    if min_cash > 1e-6 and float(np.sum(cash_mask)) == 0.0:
        raise OptimizationError(
            "Infeasible constraints: min_cash > 0 requested but no Cash instrument is permitted."
        )
    if min_equity > 1e-6 and float(np.sum(equity_mask)) == 0.0:
        raise OptimizationError(
            "Infeasible constraints: min_equity > 0 requested but no Equity instrument is permitted."
        )

    def objective(w: np.ndarray) -> float:
        tracking_diff = w - anchor_weights
        # Smooth L1 approximation for turnover transaction cost (bps).
        smooth_turnover = float(np.sum(np.sqrt((w - current_ticker_weights) ** 2 + 1e-8)))
        return float(
            np.sum(tracking_diff ** 2)
            + 0.05 * np.dot(w, expense_ratios)
            + tx_cost_rate * smooth_turnover
        )

    constraints: list[dict[str, Any]] = [
        {"type": "eq", "fun": lambda w: float(np.sum(w) - 1.0)},
        {"type": "ineq", "fun": lambda w: float(max_equity - np.dot(w, equity_mask))},
        {"type": "ineq", "fun": lambda w: float(np.dot(w, equity_mask) - min_equity)},
        {"type": "ineq", "fun": lambda w: float(np.dot(w, cash_mask) - min_cash)},
    ]

    if max_sector_weight is not None:
        sectors: dict[str, np.ndarray] = {}
        for idx, ticker in enumerate(tickers):
            if ticker_meta[ticker]["asset_class"] == "Cash":
                continue
            sector = ticker_meta[ticker]["sector"]
            if sector not in sectors:
                sectors[sector] = np.zeros(n)
            sectors[sector][idx] = 1.0

        for mask in sectors.values():
            if len(sectors) > 1 or any(
                ticker_meta[tickers[i]]["asset_class"] == "Equity"
                for i in range(n)
                if mask[i] > 0
            ):
                constraints.append(
                    {
                        "type": "ineq",
                        "fun": lambda w, m=mask: float(max_sector_weight - np.dot(w, m)),
                    }
                )

    bounds = [(float(lower_bounds[i]), 1.0) for i in range(n)]
    x0 = np.clip(anchor_weights.copy(), lower_bounds, 1.0)
    if np.sum(x0) > 0:
        x0 = x0 / np.sum(x0)
    else:
        x0 = np.ones(n) / n

    result = minimize(
        objective,
        x0=x0,
        method="SLSQP",
        bounds=bounds,
        constraints=constraints,
        options={"ftol": 1e-10, "maxiter": 500},
    )

    if result.success:
        weights = np.clip(result.x, 0.0, 1.0)
        if np.sum(weights) > 0:
            weights = weights / np.sum(weights)
            ok, reason = _verify_weights_feasible(
                weights,
                tickers,
                ticker_meta,
                max_equity,
                min_cash,
                min_equity,
                max_sector_weight,
            )
            if ok:
                return weights

    # Retry once dropping non-equity sector caps if only a single bond sector exists.
    equity_sector_constraints = constraints[:4]
    if max_sector_weight is not None:
        eq_sectors: dict[str, np.ndarray] = {}
        for idx, ticker in enumerate(tickers):
            if ticker_meta[ticker]["asset_class"] == "Equity":
                sector = ticker_meta[ticker]["sector"]
                if sector not in eq_sectors:
                    eq_sectors[sector] = np.zeros(n)
                eq_sectors[sector][idx] = 1.0
        for mask in eq_sectors.values():
            equity_sector_constraints.append(
                {
                    "type": "ineq",
                    "fun": lambda w, m=mask: float(max_sector_weight - np.dot(w, m)),
                }
            )

    fallback = minimize(
        objective,
        x0=x0,
        method="SLSQP",
        bounds=bounds,
        constraints=equity_sector_constraints,
        options={"ftol": 1e-10, "maxiter": 500},
    )
    if not fallback.success:
        raise OptimizationError(
            f"SLSQP optimization failed ({fallback.message}); no compliant rebalance available."
        )

    weights = np.clip(fallback.x, 0.0, 1.0)
    if np.sum(weights) <= 0:
        raise OptimizationError("SLSQP optimization returned zero total weight.")
    weights = weights / np.sum(weights)

    ok, reason = _verify_weights_feasible(
        weights,
        tickers,
        ticker_meta,
        max_equity,
        min_cash,
        min_equity,
        max_sector_weight,
    )
    if not ok:
        raise OptimizationError(f"Solved portfolio is infeasible: {reason}")
    return weights


def optimize_portfolio(
    client: ClientProfile,
    market_snapshot: dict[str, Any],
    extra_constraints: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deterministically rebalance a client portfolio with TLH, whole-share rounding, and hard constraints."""
    rules = get_compliance_rules()
    prices: dict[str, float] = market_snapshot.get("prices", {})
    proxy_etfs: dict[str, str] = market_snapshot.get("proxy_etfs", {})
    extra = extra_constraints or {}

    current_weights, total_value = _compute_asset_class_weights(
        client.current_holdings, prices
    )
    if total_value <= 0.0:
        return {
            "proposed_trades": [],
            "current_weights": current_weights,
            "post_trade_weights": current_weights,
            "tlh_opportunities": [],
            "tax_impact_summary": {
                "realized_gains": 0.0,
                "harvested_losses": 0.0,
                "net_tax_impact": 0.0,
                "estimated_tax_saved": 0.0,
                "estimated_tx_cost": 0.0,
            },
            "total_portfolio_value": 0.0,
            "optimization_status": "empty_portfolio",
        }

    max_equity = min(
        client.risk_profile.max_equity,
        float(extra.get("max_equity", client.risk_profile.max_equity)),
    )
    min_cash = max(
        client.risk_profile.min_cash,
        float(extra.get("min_cash", client.risk_profile.min_cash)),
    )
    min_equity = float(extra.get("min_equity", 0.0))
    blocked_tickers: set[str] = set(extra.get("blocked_tickers", []))
    max_sector_weight = (
        float(extra["max_sector_weight"]) if "max_sector_weight" in extra else None
    )
    min_trade_usd = float(extra.get("min_trade_usd", rules.tax_harvesting.min_trade_usd))
    tx_cost_bps = float(extra.get("tx_cost_bps", rules.tax_harvesting.tx_cost_bps))

    tlh_opportunities = find_tlh_opportunities(
        holdings=client.current_holdings,
        market_snapshot=market_snapshot,
        tax_bracket=client.risk_profile.tax_bracket,
        linked_accounts=client.linked_accounts,
        jurisdiction=client.jurisdiction,
        pending_purchases=client.pending_purchases,
    )

    tlh_sell_qty_by_ticker: dict[str, float] = defaultdict(float)
    tlh_proxy_by_ticker: dict[str, str] = {}
    wash_sale_blocked_tickers: set[str] = set()

    for opp in tlh_opportunities:
        ticker = opp["ticker"]
        if opp["wash_sale_blocked"]:
            wash_sale_blocked_tickers.add(ticker)
            continue
        if opp["asset_class"] == "Crypto":
            continue
        proxy = opp.get("proxy_ticker")
        if proxy and proxy in prices and proxy not in blocked_tickers:
            tlh_sell_qty_by_ticker[ticker] += float(opp["qty"])
            tlh_proxy_by_ticker[ticker] = proxy

    # Early exit if already compliant with zero TLH swaps or blocked/crypto holdings.
    has_crypto = current_weights.get("Crypto", 0.0) > 1e-6
    has_blocked = any(lot.ticker in blocked_tickers for lot in client.current_holdings)
    equity_ok = (
        min_equity - 1e-6
        <= current_weights.get("Equity", 0.0)
        <= max_equity + 1e-6
    )
    cash_ok = current_weights.get("Cash", 0.0) >= min_cash - 1e-6
    sector_ok = True
    if max_sector_weight is not None and total_value > 0.0:
        sector_totals: dict[str, float] = defaultdict(float)
        for lot in client.current_holdings:
            if lot.asset_class == "Equity":
                sector_totals[lot.sector] += lot.qty * float(prices[lot.ticker])
        sector_ok = all(
            (val / total_value) <= max_sector_weight + 1e-6
            for val in sector_totals.values()
        )

    if (
        not has_crypto
        and not has_blocked
        and not tlh_sell_qty_by_ticker
        and equity_ok
        and cash_ok
        and sector_ok
    ):
        return {
            "proposed_trades": [],
            "current_weights": current_weights,
            "post_trade_weights": current_weights,
            "tlh_opportunities": tlh_opportunities,
            "tax_impact_summary": {
                "realized_gains": 0.0,
                "harvested_losses": 0.0,
                "net_tax_impact": 0.0,
                "estimated_tax_saved": 0.0,
                "estimated_tx_cost": 0.0,
            },
            "total_portfolio_value": total_value,
            "optimization_status": "compliant_no_trades",
        }

    qty_by_ticker: dict[str, float] = defaultdict(float)
    lots_by_ticker: dict[str, list[Holding]] = defaultdict(list)
    for lot in client.current_holdings:
        qty_by_ticker[lot.ticker] += lot.qty
        lots_by_ticker[lot.ticker].append(lot)

    forced_sell_qty: dict[str, float] = defaultdict(float)
    forced_sell_reason: dict[str, str] = {}

    for ticker, lots in lots_by_ticker.items():
        asset_class = lots[0].asset_class
        if asset_class == "Crypto":
            forced_sell_qty[ticker] = qty_by_ticker[ticker]
            forced_sell_reason[ticker] = (
                f"Liquidate unauthorized Crypto asset class ({ticker})"
            )
        elif ticker in blocked_tickers:
            forced_sell_qty[ticker] = qty_by_ticker[ticker]
            forced_sell_reason[ticker] = (
                f"Liquidate restricted ticker ({ticker}) per compliance constraint"
            )
        elif ticker in tlh_sell_qty_by_ticker:
            sell_q = min(qty_by_ticker[ticker], tlh_sell_qty_by_ticker[ticker])
            forced_sell_qty[ticker] = sell_q
            proxy = tlh_proxy_by_ticker[ticker]
            forced_sell_reason[ticker] = (
                f"Tax-loss harvest {ticker} and rotate into proxy ETF {proxy}"
            )

    virtual_values: dict[str, float] = defaultdict(float)
    for ticker, qty in qty_by_ticker.items():
        remaining_qty = max(0.0, qty - forced_sell_qty.get(ticker, 0.0))
        if remaining_qty > 1e-8:
            virtual_values[ticker] += remaining_qty * float(prices[ticker])

    for ticker, sell_q in tlh_sell_qty_by_ticker.items():
        if ticker in blocked_tickers:
            continue
        lots = lots_by_ticker[ticker]
        if lots[0].asset_class == "Crypto":
            continue
        proxy = tlh_proxy_by_ticker[ticker]
        virtual_values[proxy] += sell_q * float(prices[ticker])

    candidate_set: set[str] = set(virtual_values.keys())
    for fallback_ticker in ("CASH", "BND", "AGG", "TIP", "VTI"):
        if fallback_ticker in prices and fallback_ticker not in blocked_tickers:
            candidate_set.add(fallback_ticker)
    for ticker, sell_q in forced_sell_qty.items():
        if abs(sell_q - qty_by_ticker[ticker]) < 1e-8 and ticker in candidate_set:
            if ticker != "CASH":
                candidate_set.discard(ticker)

    candidates = sorted(candidate_set)
    ticker_meta = {
        t: _resolve_ticker_meta(t, client.current_holdings, proxy_etfs)
        for t in candidates
    }

    current_ticker_weights = np.array(
        [(qty_by_ticker.get(t, 0.0) * float(prices[t])) / total_value for t in candidates]
    )
    anchor = np.array([virtual_values.get(t, 0.0) / total_value for t in candidates])
    equity_idx = [i for i, t in enumerate(candidates) if ticker_meta[t]["asset_class"] == "Equity"]
    bond_idx = [i for i, t in enumerate(candidates) if ticker_meta[t]["asset_class"] == "Bond"]
    cash_idx = [i for i, t in enumerate(candidates) if ticker_meta[t]["asset_class"] == "Cash"]

    cur_eq = float(np.sum(anchor[equity_idx])) if equity_idx else 0.0
    if cur_eq > max_equity and cur_eq > 0.0:
        excess_eq = cur_eq - max_equity
        anchor[equity_idx] *= max_equity / cur_eq
        if bond_idx:
            held_bond = [i for i in bond_idx if anchor[i] > 0]
            dest = held_bond if held_bond else [bond_idx[0]]
            for i in dest:
                anchor[i] += excess_eq / len(dest)
        elif cash_idx:
            anchor[cash_idx[0]] += excess_eq

    cur_cash = float(np.sum(anchor[cash_idx])) if cash_idx else 0.0
    if cur_cash < min_cash and cash_idx:
        anchor[cash_idx[0]] += min_cash - cur_cash

    if np.sum(anchor) > 0:
        anchor = anchor / np.sum(anchor)

    lower_bounds = np.zeros(len(candidates))
    for i, t in enumerate(candidates):
        if t in wash_sale_blocked_tickers and cur_eq <= max_equity:
            if max_sector_weight is None:
                lower_bounds[i] = min(anchor[i], virtual_values.get(t, 0.0) / total_value)

    target_weights_arr = _solve_target_weights(
        tickers=candidates,
        ticker_meta=ticker_meta,
        anchor_weights=anchor,
        current_ticker_weights=current_ticker_weights,
        lower_bounds=lower_bounds,
        max_equity=max_equity,
        min_cash=min_cash,
        min_equity=min_equity,
        max_sector_weight=max_sector_weight,
        tx_cost_bps=tx_cost_bps,
    )
    target_val_by_ticker = {
        candidates[i]: float(target_weights_arr[i]) * total_value
        for i in range(len(candidates))
    }

    # Generate SELL trades with whole-share rounding for securities (exact liquidation for forced).
    proposed_trades: list[ProposedTrade] = []
    post_qty = dict(qty_by_ticker)
    sell_proceeds = 0.0

    for ticker in sorted(set(qty_by_ticker.keys()) | set(candidates)):
        held_q = qty_by_ticker.get(ticker, 0.0)
        if held_q <= 0.0:
            continue
        price = float(prices[ticker])
        meta = _resolve_ticker_meta(ticker, client.current_holdings, proxy_etfs)

        if ticker in forced_sell_qty and abs(forced_sell_qty[ticker] - held_q) < 1e-8:
            sell_q = round(held_q, 6)
            proposed_trades.append(
                ProposedTrade(
                    ticker=ticker,
                    action="SELL",
                    qty=sell_q,
                    estimated_price=price,
                    reason=forced_sell_reason[ticker],
                )
            )
            post_qty[ticker] = max(0.0, held_q - sell_q)
            sell_proceeds += sell_q * price
            continue

        target_v = target_val_by_ticker.get(ticker, 0.0)
        current_v = held_q * price
        delta_v = target_v - current_v

        if delta_v < -min_trade_usd or (
            ticker in forced_sell_qty and forced_sell_qty[ticker] > 0.0
        ):
            min_trim_q = forced_sell_qty.get(ticker, 0.0)
            desired_trim_q = max(min_trim_q, abs(delta_v) / price if delta_v < 0 else 0.0)
            if meta["asset_class"] == "Cash":
                sell_q = min(held_q, round(desired_trim_q, 2))
            elif meta["asset_class"] == "Equity":
                # Ceil to whole shares so post-rounding equity strictly respects max_equity.
                sell_q = min(held_q, float(math.ceil(desired_trim_q)))
            else:
                sell_q = min(held_q, float(round(desired_trim_q)))

            if sell_q > 0.0 and (sell_q * price >= min_trade_usd or ticker in forced_sell_qty):
                reason = forced_sell_reason.get(
                    ticker,
                    f"Rebalance overweight {meta['asset_class']} ({ticker}) to satisfy IPS constraints",
                )
                proposed_trades.append(
                    ProposedTrade(
                        ticker=ticker,
                        action="SELL",
                        qty=sell_q,
                        estimated_price=price,
                        reason=reason,
                    )
                )
                post_qty[ticker] = max(0.0, held_q - sell_q)
                sell_proceeds += sell_q * price

    # Allocate sell proceeds across BUY candidates using whole-share rounding for securities.
    buy_deficits: dict[str, float] = {}
    for ticker in candidates:
        price = float(prices[ticker])
        post_sell_v = post_qty.get(ticker, 0.0) * price
        deficit = target_val_by_ticker.get(ticker, 0.0) - post_sell_v
        if deficit > min_trade_usd:
            buy_deficits[ticker] = deficit

    total_deficit = sum(buy_deficits.values())
    remaining_cash_to_deploy = sell_proceeds

    if sell_proceeds > 1.0 and total_deficit > 0.0:
        non_cash_buys = [t for t in buy_deficits if ticker_meta[t]["asset_class"] != "Cash"]
        for ticker in non_cash_buys:
            price = float(prices[ticker])
            alloc = sell_proceeds * (buy_deficits[ticker] / total_deficit)
            alloc = min(alloc, remaining_cash_to_deploy)
            buy_q = float(math.floor(alloc / price))
            if buy_q >= 1.0 and buy_q * price >= min_trade_usd:
                meta = ticker_meta[ticker]
                is_proxy = ticker in tlh_proxy_by_ticker.values()
                reason = (
                    f"Buy TLH proxy ETF {ticker} to maintain {meta['asset_class']} exposure"
                    if is_proxy
                    else f"Reinvest proceeds into {ticker} ({meta['asset_class']}) per target allocation"
                )
                proposed_trades.append(
                    ProposedTrade(
                        ticker=ticker,
                        action="BUY",
                        qty=buy_q,
                        estimated_price=price,
                        reason=reason,
                    )
                )
                post_qty[ticker] = post_qty.get(ticker, 0.0) + buy_q
                remaining_cash_to_deploy -= buy_q * price

    if remaining_cash_to_deploy >= 1.0 and "CASH" in prices:
        cash_price = float(prices["CASH"])
        buy_cash_q = round(remaining_cash_to_deploy / cash_price, 2)
        if buy_cash_q > 0.0:
            proposed_trades.append(
                ProposedTrade(
                    ticker="CASH",
                    action="BUY",
                    qty=buy_cash_q,
                    estimated_price=cash_price,
                    reason="Retain residual rebalance proceeds in Cash reserve",
                )
            )
            post_qty["CASH"] = post_qty.get("CASH", 0.0) + buy_cash_q

    # Build post-trade holdings and re-verify IPS constraints after rounding.
    post_holdings: list[Holding] = []
    for ticker, qty in post_qty.items():
        if qty <= 1e-8:
            continue
        meta = _resolve_ticker_meta(ticker, client.current_holdings, proxy_etfs)
        post_holdings.append(
            Holding(
                ticker=ticker,
                asset_class=meta["asset_class"],
                sector=meta["sector"],
                qty=qty,
                avg_cost=float(prices[ticker]),
                purchase_date="2026-12-06",
                expense_ratio=float(meta["expense_ratio"]),
            )
        )

    post_trade_weights, post_total_val = _compute_asset_class_weights(post_holdings, prices)
    if post_trade_weights.get("Equity", 0.0) > max_equity + 1e-4:
        raise OptimizationError(
            f"Post-rounding Equity ({post_trade_weights['Equity']:.2%}) exceeds max_equity ({max_equity:.2%})."
        )
    if post_trade_weights.get("Cash", 0.0) < min_cash - 1e-4:
        raise OptimizationError(
            f"Post-rounding Cash ({post_trade_weights['Cash']:.2%}) falls below min_cash ({min_cash:.2%})."
        )
    if post_trade_weights.get("Crypto", 0.0) > 1e-4:
        raise OptimizationError("Post-rounding portfolio retains prohibited Crypto allocation.")
    if max_sector_weight is not None and post_total_val > 0.0:
        eq_sec: dict[str, float] = defaultdict(float)
        for h in post_holdings:
            if h.asset_class == "Equity":
                eq_sec[h.sector] += h.qty * float(prices[h.ticker])
        for sec, sec_v in eq_sec.items():
            if (sec_v / post_total_val) > max_sector_weight + 1e-3:
                raise OptimizationError(
                    f"Post-rounding Equity sector '{sec}' ({sec_v / post_total_val:.2%}) exceeds {max_sector_weight:.2%}."
                )

    realized_gains = 0.0
    harvested_losses = 0.0
    total_notional = sum(t.qty * t.estimated_price for t in proposed_trades if t.ticker != "CASH")
    estimated_tx_cost = round(total_notional * (tx_cost_bps / 10000.0), 2)

    mutable_lots: dict[str, list[tuple[float, float]]] = {
        t: [(lot.qty, lot.avg_cost) for lot in lots]
        for t, lots in lots_by_ticker.items()
    }

    for trade in proposed_trades:
        if trade.action != "SELL":
            continue
        qty_to_match = trade.qty
        ticker_lots = mutable_lots.get(trade.ticker, [])
        if trade.ticker in tlh_sell_qty_by_ticker:
            ticker_lots.sort(key=lambda item: item[1], reverse=True)

        updated_lots: list[tuple[float, float]] = []
        for lot_qty, lot_cost in ticker_lots:
            if qty_to_match <= 1e-8:
                updated_lots.append((lot_qty, lot_cost))
                continue
            matched = min(lot_qty, qty_to_match)
            pnl = (trade.estimated_price - lot_cost) * matched
            if pnl >= 0.0:
                realized_gains += pnl
            else:
                harvested_losses += abs(pnl)
            qty_to_match -= matched
            if lot_qty - matched > 1e-8:
                updated_lots.append((lot_qty - matched, lot_cost))
        mutable_lots[trade.ticker] = updated_lots

    realized_gains = round(realized_gains, 2)
    harvested_losses = round(harvested_losses, 2)
    net_tax_impact = round(realized_gains - harvested_losses, 2)
    estimated_tax_saved = round(harvested_losses * client.risk_profile.tax_bracket, 2)

    return {
        "proposed_trades": proposed_trades,
        "current_weights": current_weights,
        "post_trade_weights": post_trade_weights,
        "tlh_opportunities": tlh_opportunities,
        "tax_impact_summary": {
            "realized_gains": realized_gains,
            "harvested_losses": harvested_losses,
            "net_tax_impact": net_tax_impact,
            "estimated_tax_saved": estimated_tax_saved,
            "estimated_tx_cost": estimated_tx_cost,
        },
        "total_portfolio_value": total_value,
        "optimization_status": "rebalanced",
    }
