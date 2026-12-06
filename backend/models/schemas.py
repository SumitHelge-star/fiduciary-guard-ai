"""Pydantic v2 data schemas and LangGraph state definition for FiduciaryGuard AI."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field, field_validator


class KYCProfile(BaseModel):
    """Know-Your-Customer and Enhanced Due Diligence (EDD) metadata."""

    model_config = ConfigDict(extra="forbid")

    kyc_risk_tier: Literal["Low", "Medium", "High"]
    is_pep: bool
    edd_verified: bool


class RiskProfile(BaseModel):
    """Client investment risk tolerance, constraints, and tax profile."""

    model_config = ConfigDict(extra="forbid")

    score: int = Field(..., ge=1, le=10, description="Risk tolerance score from 1 to 10.")
    category: Literal["Conservative", "Moderate", "Aggressive"]
    max_equity: float = Field(..., ge=0.0, le=1.0, description="Maximum allowed equity allocation (0.0-1.0).")
    min_cash: float = Field(..., ge=0.0, le=1.0, description="Minimum required cash allocation (0.0-1.0).")
    horizon_yrs: int = Field(..., ge=1, description="Investment time horizon in years.")
    tax_bracket: float = Field(..., ge=0.0, le=0.5, description="Marginal tax bracket (0.0-0.5).")


class Holding(BaseModel):
    """Individual tax-lot holding inside a client portfolio."""

    model_config = ConfigDict(extra="forbid")

    ticker: str = Field(..., min_length=1)
    asset_class: Literal["Equity", "Bond", "Cash", "Gold", "Crypto"]
    sector: str = Field(..., min_length=1)
    qty: float = Field(..., gt=0.0)
    avg_cost: float = Field(..., ge=0.0)
    purchase_date: str = Field(..., description="ISO-8601 date string (YYYY-MM-DD).")
    expense_ratio: float = Field(..., ge=0.0, le=1.0)

    @field_validator("purchase_date")
    @classmethod
    def validate_iso_date(cls, value: str) -> str:
        """Ensure purchase_date is a strict YYYY-MM-DD ISO-8601 calendar date."""
        if len(value) != 10:
            raise ValueError("purchase_date must be in YYYY-MM-DD format")
        date.fromisoformat(value)
        return value


class ProposedTrade(BaseModel):
    """A candidate buy or sell trade generated during portfolio rebalancing."""

    model_config = ConfigDict(extra="forbid")

    ticker: str = Field(..., min_length=1)
    action: Literal["BUY", "SELL"]
    qty: float = Field(..., gt=0.0)
    estimated_price: float = Field(..., gt=0.0)
    reason: str = Field(..., min_length=1)


class ComplianceVerdict(BaseModel):
    """Output from fiduciary rules and compliance critic checks."""

    model_config = ConfigDict(extra="forbid")

    passed: bool
    hard_violations: list[str] = Field(default_factory=list)
    critic_warnings: list[str] = Field(default_factory=list)


class ClientProfile(BaseModel):
    """Complete client profile including IPS text, KYC, risk, and holdings."""

    model_config = ConfigDict(extra="forbid")

    client_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    raw_ips_document: str = Field(..., min_length=1)
    kyc_profile: KYCProfile
    risk_profile: RiskProfile
    current_holdings: list[Holding] = Field(default_factory=list)
    jurisdiction: Literal["US", "IN"] = "US"
    linked_accounts: list[Holding] = Field(default_factory=list)
    pending_purchases: list[dict[str, str]] = Field(default_factory=list)


class AuditEntry(BaseModel):
    """Single immutable audit trail record for an agent or workflow action."""

    model_config = ConfigDict(extra="forbid")

    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    client_id: str = Field(..., min_length=1)
    node_name: str = Field(..., min_length=1)
    action: str = Field(..., min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)
    status: str = Field(..., min_length=1)

    @field_validator("timestamp")
    @classmethod
    def validate_iso_timestamp(cls, value: str) -> str:
        """Ensure timestamp is a valid ISO-8601 datetime string."""
        datetime.fromisoformat(value)
        return value


class WealthState(TypedDict, total=False):
    """Shared LangGraph workflow state across all FiduciaryGuard AI nodes."""

    client_id: str
    raw_ips_document: str
    kyc_profile: KYCProfile
    risk_profile: RiskProfile
    current_holdings: list[Holding]
    market_snapshot: dict[str, Any]
    drift_alert: dict[str, Any]
    tlh_opportunities: list[dict[str, Any]]
    proposed_trades: list[ProposedTrade]
    optimization_status: str
    current_weights: dict[str, float]
    post_trade_weights: dict[str, float]
    extra_constraints: dict[str, Any]
    tax_impact_summary: dict[str, Any]
    compliance_verdict: ComplianceVerdict
    retry_count: int
    stress_test_results: dict[str, Any]
    advisor_id: str
    advisor_approval: str | dict[str, Any] | bool
    advisor_dossier: str
    client_brief_en: str
    client_brief_hi: str
    audit_log: list[AuditEntry]
