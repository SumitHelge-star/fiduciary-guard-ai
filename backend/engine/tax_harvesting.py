"""Deterministic Tax-Loss Harvesting (TLH) and 30-day Wash-Sale Guard."""

from __future__ import annotations

from datetime import date
from typing import Any

from backend.models.schemas import Holding

WASH_SALE_WINDOW_DAYS = 30


def _resolve_reference_date(
    market_snapshot: dict[str, Any],
    reference_date: str | None,
) -> date:
    """Resolve the reference date from explicit override, market snapshot, or today."""
    if reference_date:
        return date.fromisoformat(reference_date[:10])
    as_of = market_snapshot.get("as_of")
    if isinstance(as_of, str) and len(as_of) >= 10:
        return date.fromisoformat(as_of[:10])
    return date.today()


def find_tlh_opportunities(
    holdings: list[Holding],
    market_snapshot: dict[str, Any],
    tax_bracket: float,
    reference_date: str | None = None,
) -> list[dict[str, Any]]:
    """Identify tax-loss harvesting candidates while enforcing the 30-day Wash-Sale Guard.

    Args:
        holdings: Client tax-lot holdings.
        market_snapshot: Market snapshot containing ``prices`` and ``proxy_etfs``.
        tax_bracket: Client marginal tax rate (0.0 to 0.5).
        reference_date: Optional ISO date string (YYYY-MM-DD) for deterministic evaluation.

    Returns:
        Structured list of losing tax lots with wash-sale status, proxy ETF, and tax savings.
    """
    ref_date = _resolve_reference_date(market_snapshot, reference_date)
    prices: dict[str, float] = market_snapshot.get("prices", {})
    proxy_etfs: dict[str, str] = market_snapshot.get("proxy_etfs", {})

    # Pre-compute tickers that have a recent purchase within the 30-day wash-sale window.
    recent_purchase_tickers: set[str] = set()
    for lot in holdings:
        lot_date = date.fromisoformat(lot.purchase_date)
        days_since_purchase = (ref_date - lot_date).days
        if 0 <= days_since_purchase <= WASH_SALE_WINDOW_DAYS:
            recent_purchase_tickers.add(lot.ticker)

    opportunities: list[dict[str, Any]] = []
    for lot in holdings:
        if lot.asset_class == "Cash" or lot.ticker not in prices:
            continue

        current_price = float(prices[lot.ticker])
        unrealized_pnl = (current_price - lot.avg_cost) * lot.qty
        if unrealized_pnl >= 0.0:
            continue

        unrealized_loss = round(abs(unrealized_pnl), 2)
        lot_date = date.fromisoformat(lot.purchase_date)
        days_held = (ref_date - lot_date).days
        wash_sale_risk = lot.ticker in recent_purchase_tickers

        if wash_sale_risk:
            opportunities.append(
                {
                    "ticker": lot.ticker,
                    "asset_class": lot.asset_class,
                    "qty": lot.qty,
                    "avg_cost": lot.avg_cost,
                    "current_price": current_price,
                    "purchase_date": lot.purchase_date,
                    "days_held": days_held,
                    "unrealized_loss": unrealized_loss,
                    "estimated_tax_savings": 0.0,
                    "proxy_ticker": None,
                    "wash_sale_risk": True,
                    "wash_sale_blocked": True,
                    "reason": (
                        f"Blocked by 30-day Wash-Sale Guard: {lot.ticker} was purchased "
                        f"within the last {WASH_SALE_WINDOW_DAYS} days."
                    ),
                }
            )
        else:
            proxy_ticker = proxy_etfs.get(lot.ticker)
            estimated_tax_savings = round(unrealized_loss * tax_bracket, 2)
            opportunities.append(
                {
                    "ticker": lot.ticker,
                    "asset_class": lot.asset_class,
                    "qty": lot.qty,
                    "avg_cost": lot.avg_cost,
                    "current_price": current_price,
                    "purchase_date": lot.purchase_date,
                    "days_held": days_held,
                    "unrealized_loss": unrealized_loss,
                    "estimated_tax_savings": estimated_tax_savings,
                    "proxy_ticker": proxy_ticker,
                    "wash_sale_risk": False,
                    "wash_sale_blocked": False,
                    "reason": (
                        f"Eligible for TLH: harvest ${unrealized_loss:,.2f} loss "
                        f"(est. tax savings ${estimated_tax_savings:,.2f})"
                        + (f" and rotate into proxy {proxy_ticker}." if proxy_ticker else ".")
                    ),
                }
            )

    return opportunities
