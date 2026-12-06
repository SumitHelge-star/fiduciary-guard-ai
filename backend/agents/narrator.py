"""Advisor Dossier and Bilingual (English/Hindi) Client Narrator Agent."""

from __future__ import annotations

from typing import Any

from backend.agents.llm_client import LLMClient
from backend.models.schemas import (
    ComplianceVerdict,
    ProposedTrade,
    RiskProfile,
    WealthState,
)


def _as_dict(obj: Any) -> dict[str, Any]:
    if obj is None:
        return {}
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if isinstance(obj, dict):
        return obj
    return {}


def _get_trades(state: WealthState) -> list[dict[str, Any]]:
    return [_as_dict(t) for t in (state.get("proposed_trades") or [])]


def generate_advisor_dossier(state: WealthState) -> str:
    """Generate a structured technical fiduciary dossier for the human RIA."""
    client_id = str(state.get("client_id", "UNKNOWN"))
    risk = _as_dict(state.get("risk_profile"))
    drift = _as_dict(state.get("drift_alert"))
    tax = _as_dict(state.get("tax_impact_summary"))
    verdict = _as_dict(state.get("compliance_verdict"))
    stress = _as_dict(state.get("stress_test_results"))
    trades = _get_trades(state)
    post_weights = state.get("post_trade_weights") or {}

    trade_lines = [
        f"  - {t['action']} {t['qty']} {t['ticker']} @ ${t['estimated_price']:,.2f} ({t['reason']})"
        for t in trades
    ] or ["  - No rebalance trades required."]

    gfc = stress.get("2008_GFC", {})
    covid = stress.get("2020_COVID", {})

    lines = [
        f"=== FIDUCIARYGUARD AI — ADVISOR EXECUTION DOSSIER ({client_id}) ===",
        f"Advisor Decision: {str(state.get('advisor_approval', 'APPROVED')).upper()}",
        "",
        "1. Client Risk Profile:",
        (
            f"   Category: {risk.get('category', 'N/A')} | Score: {risk.get('score', 'N/A')}/10 | "
            f"Max Equity: {float(risk.get('max_equity', 0.0)):.0%} | "
            f"Min Cash: {float(risk.get('min_cash', 0.0)):.0%} | "
            f"Tax Bracket: {float(risk.get('tax_bracket', 0.0)):.0%}"
        ),
        "",
        "2. Sentinel Drift & News Trigger:",
        (
            f"   Triggered: {drift.get('triggered', False)} | Urgency: {drift.get('urgency', 'N/A')} | "
            f"Equity Drift: {float(drift.get('equity_drift', 0.0)):+.2%}"
        ),
        *[f"   - {r}" for r in drift.get("reasons", [])],
        "",
        "3. Proposed Rebalance & TLH Trades:",
        *trade_lines,
        "",
        "4. Post-Trade Allocation & Tax-Loss Harvesting Summary:",
        (
            f"   Post-Trade Weights: Equity={float(post_weights.get('Equity', 0.0)):.2%}, "
            f"Bond={float(post_weights.get('Bond', 0.0)):.2%}, "
            f"Cash={float(post_weights.get('Cash', 0.0)):.2%}, "
            f"Crypto={float(post_weights.get('Crypto', 0.0)):.2%}"
        ),
        (
            f"   Realized Gains: ${float(tax.get('realized_gains', 0.0)):,.2f} | "
            f"Harvested Losses: ${float(tax.get('harvested_losses', 0.0)):,.2f} | "
            f"Net Tax Impact: ${float(tax.get('net_tax_impact', 0.0)):,.2f} | "
            f"Estimated Tax Saved: ${float(tax.get('estimated_tax_saved', 0.0)):,.2f}"
        ),
        "",
        "5. Two-Layer Compliance Verdict:",
        (
            f"   Passed: {verdict.get('passed', False)} | "
            f"Hard Violations: {len(verdict.get('hard_violations', []))} | "
            f"Critic Warnings: {len(verdict.get('critic_warnings', []))}"
        ),
        "",
        "6. Historical Crash Risk Reduction:",
        (
            f"   2008_GFC: Current Loss ${float(gfc.get('current_loss_usd', 0.0)):,.2f} -> "
            f"Proposed Loss ${float(gfc.get('proposed_loss_usd', 0.0)):,.2f} "
            f"(Risk Reduction: ${float(gfc.get('risk_reduction_usd', 0.0)):,.2f})"
        ),
        (
            f"   2020_COVID: Current Loss ${float(covid.get('current_loss_usd', 0.0)):,.2f} -> "
            f"Proposed Loss ${float(covid.get('proposed_loss_usd', 0.0)):,.2f} "
            f"(Risk Reduction: ${float(covid.get('risk_reduction_usd', 0.0)):,.2f})"
        ),
    ]
    return "\n".join(lines)


def generate_client_briefs(
    state: WealthState,
    llm_client: LLMClient | None = None,
) -> dict[str, str]:
    """Generate empathetic, jargon-free English and Hindi 1-minute client briefs."""
    client_id = str(state.get("client_id", "Client"))
    risk = _as_dict(state.get("risk_profile"))
    tax = _as_dict(state.get("tax_impact_summary"))
    stress = _as_dict(state.get("stress_test_results"))
    trades = _get_trades(state)

    category = str(risk.get("category", "policy"))
    max_equity_pct = float(risk.get("max_equity", 0.0)) * 100.0
    tax_saved = float(tax.get("estimated_tax_saved", 0.0))
    gfc_saved = float(stress.get("2008_GFC", {}).get("risk_reduction_usd", 0.0))
    covid_saved = float(stress.get("2020_COVID", {}).get("risk_reduction_usd", 0.0))

    sold_tickers = [t["ticker"] for t in trades if t["action"] == "SELL"]
    bought_tickers = [t["ticker"] for t in trades if t["action"] == "BUY"]

    sold_str = ", ".join(sold_tickers) if sold_tickers else "none"
    bought_str = ", ".join(bought_tickers) if bought_tickers else "cash reserves"

    fallback_en = (
        f"Hello ({client_id}), we reviewed your {category} investment plan to keep your "
        f"money protected and aligned with your goals.\n\n"
        f"What changed: We adjusted your portfolio by trimming/selling {sold_str} and "
        f"reinvesting into {bought_str}.\n"
        f"Why it changed: Market movements pushed your stock exposure above your "
        f"{max_equity_pct:.0f}% safety limit, so we rebalanced back to policy compliance "
        f"for stronger downside risk protection.\n"
        f"Tax & risk impact: This update captures an estimated ${tax_saved:,.2f} in tax "
        f"savings through smart tax-loss harvesting and reduces projected losses by "
        f"${gfc_saved:,.2f} in a 2008-style market crash (${covid_saved:,.2f} in a 2020-style downturn)."
    )

    fallback_hi = (
        f"नमस्ते ({client_id}), आपके {category} निवेश लक्ष्य और सुरक्षा को ध्यान में रखते हुए "
        f"हमने आपके पोर्टफोलियो की समीक्षा की है।\n\n"
        f"पोर्टफोलियो में क्या बदला: हमने {sold_str} को कम/बेचकर {bought_str} में संतुलित निवेश किया है।\n"
        f"यह बदलाव क्यों किया गया: बाजार में उतार-चढ़ाव के कारण आपका इक्विटी निवेश आपकी "
        f"{max_equity_pct:.0f}% की सुरक्षित सीमा से ऊपर चला गया था। जोखिम सुरक्षा और नीति "
        f"अनुपालन (compliance) बनाए रखने के लिए यह रीबैलेंसिंग की गई है।\n"
        f"कर बचत और जोखिम में कमी: स्मार्ट टैक्स-लॉस हार्वेस्टिंग से लगभग ${tax_saved:,.2f} की "
        f"कर बचत अनुमानित है, और 2008 जैसे बाजार संकट में संभावित नुकसान ${gfc_saved:,.2f} "
        f"(तथा 2020 जैसे संकट में ${covid_saved:,.2f}) तक कम हो जाता है।"
    )

    client = llm_client or LLMClient()
    if client.mode == "gemini":
        prompt_en = (
            "Write a concise, empathetic, jargon-free 1-minute client brief in English "
            "explaining: (1) what changed, (2) why (risk protection & policy compliance), "
            "(3) exact tax saved and crash risk reduction.\n\n"
            f"Facts:\n{fallback_en}"
        )
        prompt_hi = (
            "Write a concise, empathetic, jargon-free 1-minute client brief in Hindi "
            "(Devanagari script) explaining: (1) what changed, (2) why (risk protection & "
            "policy compliance), (3) exact tax saved and crash risk reduction.\n\n"
            f"Facts:\n{fallback_hi}"
        )
        brief_en = client.generate_text(prompt_en, fallback_text=fallback_en)
        brief_hi = client.generate_text(prompt_hi, fallback_text=fallback_hi)
    else:
        brief_en = fallback_en
        brief_hi = fallback_hi

    return {
        "client_brief_en": brief_en,
        "client_brief_hi": brief_hi,
    }
