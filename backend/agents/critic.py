"""Layer-2 Adversarial Red-Team Compliance Critic Agent."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from backend.config.settings import get_compliance_rules
from backend.engine.guardrails import evaluate_hard_guardrails
from backend.engine.optimizer import ASSET_CLASSES, _resolve_ticker_meta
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
from backend.rag.compliance_rag import ComplianceRAG

_RULES = get_compliance_rules()
MAX_SECTOR_WEIGHT = _RULES.concentration.max_sector_weight
MAX_EXPENSE_RATIO = _RULES.fees.max_expense_ratio


def _reconstruct_post_trade_holdings(
    holdings: list[Holding],
    trades: list[ProposedTrade],
    market_snapshot: dict[str, Any],
) -> tuple[list[Holding], dict[str, float]]:
    """Compute post-trade holdings and asset-class weights from holdings + trades."""
    prices: dict[str, float] = market_snapshot.get("prices", {})
    proxy_etfs: dict[str, str] = market_snapshot.get("proxy_etfs", {})

    qty_by_ticker: dict[str, float] = defaultdict(float)
    meta_by_ticker: dict[str, dict[str, Any]] = {}

    for lot in holdings:
        qty_by_ticker[lot.ticker] += lot.qty
        meta_by_ticker[lot.ticker] = {
            "asset_class": lot.asset_class,
            "sector": lot.sector,
            "expense_ratio": lot.expense_ratio,
        }

    for trade in trades:
        if trade.ticker not in meta_by_ticker:
            meta_by_ticker[trade.ticker] = _resolve_ticker_meta(
                trade.ticker, holdings, proxy_etfs
            )
        if trade.action == "BUY":
            qty_by_ticker[trade.ticker] += trade.qty
        elif trade.action == "SELL":
            qty_by_ticker[trade.ticker] = max(0.0, qty_by_ticker[trade.ticker] - trade.qty)

    post_holdings: list[Holding] = []
    class_values: dict[str, float] = {cls: 0.0 for cls in ASSET_CLASSES}
    total_value = 0.0

    for ticker, qty in qty_by_ticker.items():
        if qty <= 1e-8:
            continue
        meta = meta_by_ticker[ticker]
        price = float(prices.get(ticker, 1.0))
        val = qty * price
        class_values[meta["asset_class"]] = class_values.get(meta["asset_class"], 0.0) + val
        total_value += val
        post_holdings.append(
            Holding(
                ticker=ticker,
                asset_class=meta["asset_class"],
                sector=meta["sector"],
                qty=qty,
                avg_cost=price,
                purchase_date="2026-12-06",
                expense_ratio=float(meta["expense_ratio"]),
            )
        )

    if total_value <= 0.0:
        return post_holdings, {cls: 0.0 for cls in ASSET_CLASSES}

    weights = {cls: round(class_values[cls] / total_value, 6) for cls in ASSET_CLASSES}
    return post_holdings, weights


def run_compliance_critic_node(
    state: WealthState,
    rag: ComplianceRAG | None = None,
) -> dict[str, Any]:
    """Run Layer-1 hard guardrails + Layer-2 RAG-backed red-team critique."""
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
    proposed_trades = [
        t if isinstance(t, ProposedTrade) else ProposedTrade.model_validate(t)
        for t in state.get("proposed_trades", [])
    ]
    market_snapshot: dict[str, Any] = state.get("market_snapshot", {})
    prices: dict[str, float] = market_snapshot.get("prices", {})

    client_profile = ClientProfile(
        client_id=client_id,
        name=client_id,
        raw_ips_document=state.get("raw_ips_document", "IPS"),
        kyc_profile=kyc_profile,
        risk_profile=risk_profile,
        current_holdings=holdings,
    )

    post_holdings, computed_weights = _reconstruct_post_trade_holdings(
        holdings, proposed_trades, market_snapshot
    )
    post_trade_weights = state.get("post_trade_weights") or computed_weights

    # Step A: Layer-1 Deterministic Suitability Gate
    layer1_verdict = evaluate_hard_guardrails(
        client=client_profile,
        proposed_trades=proposed_trades,
        post_trade_weights=post_trade_weights,
    )
    hard_violations = list(layer1_verdict.hard_violations)
    if state.get("optimization_status") == "no_compliant_rebalance":
        hard_violations.append(
            "Optimizer could not find a compliant rebalance within IPS constraints."
        )

    # Step B: Layer-2 Adversarial Red-Team Critique backed by ComplianceRAG
    retriever = rag or ComplianceRAG()
    retrieved_rules = retriever.retrieve_rules(
        "equity sector over-concentration 35% high expense ratio fee 0.0075 PEP EDD wash-sale",
        top_k=3,
    )
    rag_backend = getattr(retriever, "last_backend_used", "unknown")

    critic_warnings: list[str] = []
    extra_constraints = dict(state.get("extra_constraints") or {})
    blocked_tickers = set(extra_constraints.get("blocked_tickers", []))
    needs_retry = bool(hard_violations)

    if not retrieved_rules:
        hard_violations.append(
            "Insufficient evidence: compliance RAG returned no applicable regulatory rules."
        )
        needs_retry = True

    total_value = sum(
        h.qty * float(prices.get(h.ticker, h.avg_cost)) for h in post_holdings
    )

    # Check Equity Sector Over-Concentration (> 35% of total portfolio value)
    if total_value > 0.0:
        equity_sector_values: dict[str, float] = defaultdict(float)
        for h in post_holdings:
            if h.asset_class == "Equity":
                equity_sector_values[h.sector] += h.qty * float(
                    prices.get(h.ticker, h.avg_cost)
                )

        for sector, sec_val in equity_sector_values.items():
            sec_weight = sec_val / total_value
            if sec_weight > MAX_SECTOR_WEIGHT + 1e-4:
                critic_warnings.append(
                    f"Sector over-concentration warning: Equity sector '{sector}' is "
                    f"{sec_weight:.2%}, exceeding the {MAX_SECTOR_WEIGHT:.0%} policy guideline."
                )
                extra_constraints["max_sector_weight"] = MAX_SECTOR_WEIGHT
                needs_retry = True

    # Check High Expense Ratio (> 0.0075) on BUY trades or retained non-Crypto holdings
    proxy_etfs: dict[str, str] = market_snapshot.get("proxy_etfs", {})
    for h in post_holdings:
        if h.asset_class != "Crypto" and h.expense_ratio > MAX_EXPENSE_RATIO:
            critic_warnings.append(
                f"High expense ratio warning: retained holding {h.ticker} has "
                f"expense_ratio={h.expense_ratio:.4f} (> {MAX_EXPENSE_RATIO:.4f})."
            )
            blocked_tickers.add(h.ticker)
            needs_retry = True

    for trade in proposed_trades:
        if trade.action == "BUY":
            # Look up expense_ratio from post_holdings or _resolve_ticker_meta
            er = next(
                (h.expense_ratio for h in post_holdings if h.ticker == trade.ticker),
                float(
                    _resolve_ticker_meta(
                        trade.ticker, holdings, proxy_etfs
                    ).get("expense_ratio", 0.0)
                ),
            )
            if er > MAX_EXPENSE_RATIO:
                msg = (
                    f"High expense ratio warning: proposed BUY {trade.ticker} has "
                    f"expense_ratio={er:.4f} (> {MAX_EXPENSE_RATIO:.4f})."
                )
                if msg not in critic_warnings:
                    critic_warnings.append(msg)
                blocked_tickers.add(trade.ticker)
                needs_retry = True

    if blocked_tickers:
        extra_constraints["blocked_tickers"] = sorted(blocked_tickers)

    # Combined ComplianceVerdict: hard failures or actionable Layer-2 triggers set passed=False
    # when critic self-correction is needed, while preserving hard_violations vs critic_warnings.
    combined_passed = (len(hard_violations) == 0) and not needs_retry
    verdict = ComplianceVerdict(
        passed=combined_passed,
        hard_violations=hard_violations,
        critic_warnings=critic_warnings,
    )

    audit_log = list(state.get("audit_log") or [])
    audit_log.append(
        AuditEntry(
            client_id=client_id,
            node_name="compliance_critic",
            action="COMPLIANCE_EVALUATED",
            payload={
                "passed": verdict.passed,
                "hard_violations": verdict.hard_violations,
                "critic_warnings": verdict.critic_warnings,
                "retrieved_rules_count": len(retrieved_rules),
                "rag_backend": rag_backend,
                "extra_constraints": extra_constraints,
            },
            status="PASS" if verdict.passed else "FAIL",
        )
    )

    return {
        "compliance_verdict": verdict,
        "extra_constraints": extra_constraints,
        "post_trade_weights": post_trade_weights,
        "audit_log": audit_log,
    }
