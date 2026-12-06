"""Deterministic math, tax-loss harvesting, and hard guardrail engine."""

from backend.engine.guardrails import evaluate_hard_guardrails
from backend.engine.optimizer import OptimizationError, optimize_portfolio
from backend.engine.tax_harvesting import find_tlh_opportunities

__all__ = [
    "OptimizationError",
    "evaluate_hard_guardrails",
    "find_tlh_opportunities",
    "optimize_portfolio",
]
