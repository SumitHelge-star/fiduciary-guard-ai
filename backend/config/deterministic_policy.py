"""Enforced deterministic-vs-LLM authority boundary policy."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DecisionBoundary:
    """Documents a single decision category and its sole permitted authority."""

    decision_key: str
    authority: str
    rationale: str


DETERMINISTIC_ONLY_DECISIONS: dict[str, DecisionBoundary] = {
    "trade_sizes": DecisionBoundary(
        decision_key="trade_sizes",
        authority="backend.engine.optimizer",
        rationale="All BUY/SELL quantities and rounding must be solved deterministically by SciPy SLSQP.",
    ),
    "portfolio_weights": DecisionBoundary(
        decision_key="portfolio_weights",
        authority="backend.engine.optimizer",
        rationale="Current and post-trade asset allocations must derive from exact lot valuations.",
    ),
    "tax_loss_harvesting": DecisionBoundary(
        decision_key="tax_loss_harvesting",
        authority="backend.engine.tax_harvesting",
        rationale="Realized gains, harvested losses, and tax savings require exact cost-basis arithmetic.",
    ),
    "wash_sale_enforcement": DecisionBoundary(
        decision_key="wash_sale_enforcement",
        authority="backend.engine.tax_harvesting",
        rationale="30-day bidirectional wash-sale & jurisdiction gates cannot be delegated to an LLM.",
    ),
    "hard_compliance_blocks": DecisionBoundary(
        decision_key="hard_compliance_blocks",
        authority="backend.engine.guardrails",
        rationale="Equity caps, cash buffers, crypto bans, and PEP EDD gates must be deterministic.",
    ),
    "stress_test_drawdowns": DecisionBoundary(
        decision_key="stress_test_drawdowns",
        authority="backend.agents.simulator",
        rationale="Historical crisis scenario losses must use deterministic drawdown multipliers.",
    ),
    "audit_hash_chain": DecisionBoundary(
        decision_key="audit_hash_chain",
        authority="backend.db.audit_ledger",
        rationale="SHA-256 hash chaining and SQLite immutability enforcement are strictly deterministic.",
    ),
}

LLM_PERMITTED_DECISIONS: frozenset[str] = frozenset(
    {
        "ips_text_parsing",
        "client_narrative_briefs",
    }
)
