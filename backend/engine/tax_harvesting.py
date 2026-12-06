"""Deterministic Tax-Loss Harvesting (TLH) and Jurisdiction-Aware Wash-Sale Guard."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from backend.config.settings import get_compliance_rules
from backend.models.schemas import Holding

WASH_SALE_WINDOW_DAYS = get_compliance_rules().tax_harvesting.us_wash_sale_window_days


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


def _are_substantially_identical(
    ticker_a: str,
    ticker_b: str,
    identical_groups: list[list[str]],
) -> bool:
    """Return True if two tickers are identical or belong to the same index/security group."""
    a = ticker_a.upper()
    b = ticker_b.upper()
    if a == b:
        return True
    for group in identical_groups:
        norm = {item.upper() for item in group}
        if a in norm and b in norm:
            return True
    return False


def find_tlh_opportunities(
    holdings: list[Holding],
    market_snapshot: dict[str, Any],
    tax_bracket: float,
    reference_date: str | None = None,
    linked_accounts: list[Holding] | None = None,
    jurisdiction: Literal["US", "IN"] = "US",
    pending_purchases: list[dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Identify TLH candidates enforcing jurisdiction-specific wash-sale rules.

    For US clients, enforces IRS Section 1091 across 30 days BEFORE and AFTER
    the sale date, across the primary account, all linked accounts, and scheduled
    pending purchases, and verifies the proxy ETF is neither already held nor
    substantially identical.

    For India (IN / SEBI) clients, US IRS wash-sale restrictions do not apply.
    """
    rules = get_compliance_rules()
    window_days = rules.tax_harvesting.us_wash_sale_window_days
    identical_groups = rules.substantially_identical_groups

    ref_date = _resolve_reference_date(market_snapshot, reference_date)
    prices: dict[str, float] = market_snapshot.get("prices", {})
    proxy_etfs: dict[str, str] = market_snapshot.get("proxy_etfs", {})

    all_account_holdings = list(holdings) + list(linked_accounts or [])
    all_held_tickers = {h.ticker.upper() for h in all_account_holdings}

    # Pre-compute purchase events within [ref_date - 30d, ref_date + 30d] across all accounts.
    window_purchased_tickers: set[str] = set()
    if jurisdiction == "US":
        for lot in all_account_holdings:
            lot_date = date.fromisoformat(lot.purchase_date)
            if abs((lot_date - ref_date).days) <= window_days:
                window_purchased_tickers.add(lot.ticker.upper())

        for pending in pending_purchases or []:
            p_ticker = str(pending.get("ticker", "")).upper()
            p_date_str = str(pending.get("purchase_date", ""))[:10]
            if p_ticker and p_date_str:
                p_date = date.fromisoformat(p_date_str)
                if abs((p_date - ref_date).days) <= window_days:
                    window_purchased_tickers.add(p_ticker)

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

        wash_sale_risk = False
        if jurisdiction == "US":
            wash_sale_risk = any(
                _are_substantially_identical(lot.ticker, bought_t, identical_groups)
                for bought_t in window_purchased_tickers
            )

        if wash_sale_risk:
            opportunities.append(
                {
                    "ticker": lot.ticker,
                    "asset_class": lot.asset_class,
                    "jurisdiction": jurisdiction,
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
                        f"Blocked by US {window_days}-day bidirectional Wash-Sale Guard across "
                        f"linked accounts/pending purchases for {lot.ticker}."
                    ),
                }
            )
            continue

        candidate_proxy = proxy_etfs.get(lot.ticker)
        proxy_rejection_reason = ""
        if candidate_proxy:
            if candidate_proxy.upper() in all_held_tickers:
                proxy_rejection_reason = (
                    f"Proxy {candidate_proxy} excluded because it is already held in client/linked accounts."
                )
                candidate_proxy = None
            elif _are_substantially_identical(lot.ticker, candidate_proxy, identical_groups):
                proxy_rejection_reason = (
                    f"Proxy {candidate_proxy} excluded because it is substantially identical to {lot.ticker}."
                )
                candidate_proxy = None

        estimated_tax_savings = round(unrealized_loss * tax_bracket, 2)
        base_reason = (
            f"Eligible for TLH ({jurisdiction}): harvest ${unrealized_loss:,.2f} loss "
            f"(est. tax savings ${estimated_tax_savings:,.2f})"
        )
        if candidate_proxy:
            reason = f"{base_reason} and rotate into proxy {candidate_proxy}."
        elif proxy_rejection_reason:
            reason = f"{base_reason}. {proxy_rejection_reason}"
        else:
            reason = f"{base_reason}."

        opportunities.append(
            {
                "ticker": lot.ticker,
                "asset_class": lot.asset_class,
                "jurisdiction": jurisdiction,
                "qty": lot.qty,
                "avg_cost": lot.avg_cost,
                "current_price": current_price,
                "purchase_date": lot.purchase_date,
                "days_held": days_held,
                "unrealized_loss": unrealized_loss,
                "estimated_tax_savings": estimated_tax_savings,
                "proxy_ticker": candidate_proxy,
                "wash_sale_risk": False,
                "wash_sale_blocked": False,
                "reason": reason,
            }
        )

    return opportunities
