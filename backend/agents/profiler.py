"""Fiduciary Profiler Agent node with strict LLM-to-math Pydantic boundary."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from backend.agents.llm_client import LLMClient
from backend.models.schemas import AuditEntry, KYCProfile, RiskProfile, WealthState

MAX_LLM_VALIDATION_RETRIES = 3


def run_profiler_node(
    state: WealthState,
    llm_client: LLMClient | None = None,
) -> dict[str, Any]:
    """Parse raw IPS and KYC data, strictly validate RiskProfile with retry on invalid output."""
    client_id = state.get("client_id", "UNKNOWN")
    raw_ips = state.get("raw_ips_document", "")
    raw_kyc = state.get("kyc_profile")
    existing_risk = state.get("risk_profile")

    kyc_profile = (
        raw_kyc
        if isinstance(raw_kyc, KYCProfile)
        else KYCProfile.model_validate(raw_kyc)
    )

    fallback_dict: dict[str, Any] | None = None
    if isinstance(existing_risk, RiskProfile):
        fallback_dict = existing_risk.model_dump()
    elif isinstance(existing_risk, dict):
        fallback_dict = dict(existing_risk)

    client = llm_client or LLMClient()
    risk_profile: RiskProfile | None = None
    last_error: Exception | None = None

    for attempt in range(1, MAX_LLM_VALIDATION_RETRIES + 1):
        try:
            extracted = client.extract_risk_profile(raw_ips, fallback_profile=fallback_dict)
            risk_profile = RiskProfile.model_validate(extracted)
            break
        except (ValidationError, ValueError, TypeError) as exc:
            last_error = exc

    if risk_profile is None:
        raise ValueError(
            f"LLM IPS extraction failed strict Pydantic validation after "
            f"{MAX_LLM_VALIDATION_RETRIES} attempts: {last_error}"
        )

    audit_log = list(state.get("audit_log") or [])
    audit_log.append(
        AuditEntry(
            client_id=client_id,
            node_name="profiler",
            action="PROFILE_VALIDATED",
            payload={
                "llm_mode": client.mode,
                "risk_score": risk_profile.score,
                "category": risk_profile.category,
                "max_equity": risk_profile.max_equity,
                "min_cash": risk_profile.min_cash,
                "kyc_risk_tier": kyc_profile.kyc_risk_tier,
                "is_pep": kyc_profile.is_pep,
                "edd_verified": kyc_profile.edd_verified,
            },
            status="SUCCESS",
        )
    )

    return {
        "kyc_profile": kyc_profile,
        "risk_profile": risk_profile,
        "retry_count": 0,
        "extra_constraints": dict(state.get("extra_constraints") or {}),
        "audit_log": audit_log,
    }
