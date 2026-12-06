"""Centralized configuration and single-source-of-truth compliance rules."""

from __future__ import annotations

import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_CONFIG_DIR = Path(__file__).resolve().parent
_DEFAULT_RULES_FILE = _CONFIG_DIR / "rules.yaml"


class SuitabilityRules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conservative_max_equity: float = Field(..., ge=0.0, le=1.0)
    moderate_equity_range: tuple[float, float]
    aggressive_equity_range: tuple[float, float]
    default_min_cash: float = Field(..., ge=0.0, le=1.0)


class ConcentrationRules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_sector_weight: float = Field(..., gt=0.0, le=1.0)


class FeeRules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_expense_ratio: float = Field(..., ge=0.0, le=1.0)


class TaxHarvestingRules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    us_wash_sale_window_days: int = Field(..., ge=1)
    min_trade_usd: float = Field(..., ge=0.0)
    tx_cost_bps: float = Field(..., ge=0.0)


class WorkflowRules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_critic_retries: int = Field(..., ge=1, le=10)
    drift_threshold: float = Field(..., ge=0.0, le=1.0)


class ProhibitedRules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    banned_speculative_tickers: tuple[str, ...]
    banned_asset_classes: tuple[str, ...]


class ComplianceRulesConfig(BaseModel):
    """Single source of truth loaded from backend/config/rules.yaml."""

    model_config = ConfigDict(extra="forbid")

    suitability: SuitabilityRules
    concentration: ConcentrationRules
    fees: FeeRules
    tax_harvesting: TaxHarvestingRules
    workflow: WorkflowRules
    prohibited: ProhibitedRules
    substantially_identical_groups: list[list[str]] = Field(default_factory=list)


@lru_cache(maxsize=1)
def get_compliance_rules(rules_path: Path | None = None) -> ComplianceRulesConfig:
    """Load and validate regulatory thresholds from rules.yaml."""
    path = rules_path or _DEFAULT_RULES_FILE
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return ComplianceRulesConfig.model_validate(raw)


class AppSettings(BaseSettings):
    """Application environment settings for FiduciaryGuard AI."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["test", "dev", "prod"] = Field(
        default="dev", validation_alias="APP_ENV"
    )
    llm_mode: str | None = Field(default=None, validation_alias="LLM_MODE")
    gemini_api_key: str = Field(default="", validation_alias="GEMINI_API_KEY")
    fiduciary_api_key: str = Field(
        default="dev-fiduciary-key", validation_alias="FIDUCIARY_API_KEY"
    )
    jwt_secret: str = Field(
        default="dev-fiduciary-jwt-secret-key-32bytes",
        validation_alias="ADVISOR_JWT_SECRET",
    )
    cors_origins: str = Field(
        default="http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173,http://127.0.0.1:5173",
        validation_alias="CORS_ORIGINS",
    )
    session_ttl_seconds: int = Field(
        default=3600, validation_alias="SESSION_TTL_SECONDS"
    )
    checkpoint_db_path: str = Field(
        default=str(_CONFIG_DIR.parent / "db" / "sessions.db"),
        validation_alias="CHECKPOINT_DB_PATH",
    )

    def parsed_cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def is_test_env(self) -> bool:
        return (
            self.app_env == "test"
            or "PYTEST_CURRENT_TEST" in os.environ
            or "pytest" in sys.modules
        )

    def resolve_llm_mode(self) -> Literal["mock", "gemini"]:
        """Resolve explicit LLM_MODE without silent fallback in non-test environments."""
        raw_mode = (self.llm_mode or os.getenv("LLM_MODE") or "").strip().lower()
        api_key = (self.gemini_api_key or os.getenv("GEMINI_API_KEY") or "").strip()

        if raw_mode == "gemini":
            if not api_key:
                raise RuntimeError(
                    "LLM_MODE=gemini requires GEMINI_API_KEY to be set; refusing to silently fall back to mock."
                )
            return "gemini"
        if raw_mode == "mock":
            return "mock"
        if raw_mode:
            raise ValueError(f"Invalid LLM_MODE='{raw_mode}'. Must be 'mock' or 'gemini'.")

        # Unset LLM_MODE: allow mock default only in test environments.
        if self.is_test_env():
            return "mock"
        if api_key:
            return "gemini"
        raise RuntimeError(
            "GEMINI_API_KEY is missing and LLM_MODE=mock was not explicitly configured."
        )


def get_settings() -> AppSettings:
    """Return fresh AppSettings reflecting current environment variables."""
    return AppSettings()
