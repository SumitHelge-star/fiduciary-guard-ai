"""Proactive Drift & Macro News Sentinel Agent."""

from __future__ import annotations

from typing import Any

from backend.engine.optimizer import _compute_asset_class_weights
from backend.models.schemas import (
    AuditEntry,
    ClientProfile,
    Holding,
    KYCProfile,
    RiskProfile,
    WealthState,
)


def evaluate_drift_and_news(
    client: ClientProfile,
    market_snapshot: dict[str, Any],
    drift_threshold: float = 0.03,
) -> dict[str, Any]:
    """Evaluate portfolio allocation drift, policy breaches, and impacted macro news.

    Args:
        client: Client profile with IPS constraints and current holdings.
        market_snapshot: Market prices and macro news headlines.
        drift_threshold: Allocation drift threshold triggering a rebalance alert.

    Returns:
        Structured ``drift_alert`` dictionary with ``triggered``, ``urgency``,
        ``equity_drift``, ``reasons``, and ``impacted_news``.
    """
    prices: dict[str, float] = market_snapshot.get("prices", {})
    current_weights, total_value = _compute_asset_class_weights(
        client.current_holdings, prices
    )

    equity_weight = current_weights.get("Equity", 0.0)
    cash_weight = current_weights.get("Cash", 0.0)
    crypto_weight = current_weights.get("Crypto", 0.0)

    equity_drift = round(equity_weight - client.risk_profile.max_equity, 6)
    cash_shortfall = round(client.risk_profile.min_cash - cash_weight, 6)

    reasons: list[str] = []
    triggered = False
    high_urgency = False

    if equity_weight > client.risk_profile.max_equity + 1e-4:
        triggered = True
        reasons.append(
            f"Equity allocation ({equity_weight:.2%}) exceeds IPS max_equity "
            f"({client.risk_profile.max_equity:.2%}) by {equity_drift:.2%}."
        )
        if equity_drift > drift_threshold:
            high_urgency = True

    if cash_weight < client.risk_profile.min_cash - 1e-4:
        triggered = True
        reasons.append(
            f"Cash reserve ({cash_weight:.2%}) is below IPS min_cash "
            f"({client.risk_profile.min_cash:.2%}) by {cash_shortfall:.2%}."
        )
        if cash_shortfall > drift_threshold:
            high_urgency = True

    if crypto_weight > 1e-4:
        triggered = True
        high_urgency = True
        reasons.append(
            f"Prohibited Crypto allocation ({crypto_weight:.2%}) detected in portfolio."
        )

    # Scan macro headlines for HIGH-severity events affecting held tickers/sectors.
    news_items: list[dict[str, Any]] = (
        market_snapshot.get("news") or market_snapshot.get("macro_news") or []
    )
    held_tickers = {h.ticker.upper() for h in client.current_holdings}
    held_sectors = {h.sector.lower() for h in client.current_holdings}
    held_classes = {h.asset_class.lower() for h in client.current_holdings}

    impacted_news: list[dict[str, Any]] = []
    for item in news_items:
        severity = str(item.get("severity", "LOW")).upper()
        headline = str(item.get("headline") or item.get("title") or "")
        item_sectors = {str(s).lower() for s in item.get("impacted_sectors", [])}
        item_tickers = {str(t).upper() for t in item.get("impacted_tickers", [])}
        item_classes = {str(c).lower() for c in item.get("impacted_asset_classes", [])}

        hits_holding = bool(
            (held_tickers & item_tickers)
            or (held_sectors & item_sectors)
            or (held_classes & item_classes)
            or any(t in headline.upper() for t in held_tickers if t != "CASH")
        )
        if hits_holding and severity == "HIGH":
            impacted_news.append(dict(item))
            triggered = True
            high_urgency = True
            reasons.append(
                f"High-severity macro news impacts holdings: {headline}"
            )

    if not triggered:
        urgency = "LOW"
    elif high_urgency:
        urgency = "HIGH"
    else:
        urgency = "MEDIUM"

    return {
        "triggered": triggered,
        "urgency": urgency,
        "equity_drift": equity_drift,
        "current_weights": current_weights,
        "total_portfolio_value": total_value,
        "reasons": reasons,
        "impacted_news": impacted_news,
    }


def run_sentinel_node(state: WealthState) -> dict[str, Any]:
    """LangGraph node running proactive drift and macro news monitoring."""
    client_id = state.get("client_id", "UNKNOWN")
    raw_kyc = state["kyc_profile"]
    raw_risk = state["risk_profile"]
    kyc_profile = (
        raw_kyc if isinstance(raw_kyc, KYCProfile) else KYCProfile.model_validate(raw_kyc)
    )
    risk_profile = (
        raw_risk if isinstance(raw_risk, RiskProfile) else RiskProfile.model_validate(raw_risk)
    )
    holdings = [
        h if isinstance(h, Holding) else Holding.model_validate(h)
        for h in state.get("current_holdings", [])
    ]
    client_profile = ClientProfile(
        client_id=client_id,
        name=client_id,
        raw_ips_document=state.get("raw_ips_document", "IPS"),
        kyc_profile=kyc_profile,
        risk_profile=risk_profile,
        current_holdings=holdings,
    )
    market_snapshot: dict[str, Any] = state.get("market_snapshot", {})
    drift_alert = evaluate_drift_and_news(client_profile, market_snapshot)

    audit_log = list(state.get("audit_log") or [])
    audit_log.append(
        AuditEntry(
            client_id=client_id,
            node_name="sentinel",
            action="DRIFT_AND_NEWS_EVALUATED",
            payload={
                "triggered": drift_alert["triggered"],
                "urgency": drift_alert["urgency"],
                "equity_drift": drift_alert["equity_drift"],
                "reasons": drift_alert["reasons"],
            },
            status="ALERT" if drift_alert["triggered"] else "CLEAR",
        )
    )

    return {
        "drift_alert": drift_alert,
        "current_weights": drift_alert["current_weights"],
        "audit_log": audit_log,
    }
