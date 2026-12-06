"""Pluggable LLM client enforcing explicit LLM_MODE without silent fallback."""

from __future__ import annotations

import json
import os
import re
import urllib.request
from typing import Any, Literal

from backend.config.settings import AppSettings


class LLMClient:
    """Lightweight LLM wrapper with explicit LLM_MODE=mock|gemini governance."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gemini-2.0-flash",
        force_mock: bool = False,
        mode: Literal["mock", "gemini"] | None = None,
    ) -> None:
        env_key = os.getenv("GEMINI_API_KEY", "")
        self.api_key = api_key if api_key is not None else env_key
        self.model = model

        if force_mock or mode == "mock":
            self.mode: Literal["mock", "gemini"] = "mock"
        elif mode == "gemini":
            if not self.api_key.strip():
                raise RuntimeError(
                    "LLMClient mode='gemini' requires GEMINI_API_KEY; silent fallback to mock is disabled."
                )
            self.mode = "gemini"
        else:
            settings = AppSettings(
                gemini_api_key=self.api_key,
                llm_mode=os.getenv("LLM_MODE"),
                app_env=os.getenv("APP_ENV", "dev"),  # type: ignore[arg-type]
            )
            self.mode = settings.resolve_llm_mode()

    def _call_gemini(self, prompt: str) -> str:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent?key={self.api_key}"
        )
        payload = json.dumps(
            {"contents": [{"parts": [{"text": prompt}]}]}
        ).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return str(
            data["candidates"][0]["content"]["parts"][0]["text"]
        ).strip()

    def extract_risk_profile(
        self,
        raw_ips_document: str,
        fallback_profile: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Extract structured RiskProfile fields from a raw IPS document."""
        if self.mode == "gemini":
            prompt = (
                "Extract JSON with keys score (int 1-10), category "
                "(Conservative|Moderate|Aggressive), max_equity (float 0-1), "
                "min_cash (float 0-1), horizon_yrs (int), tax_bracket (float 0-0.5) "
                f"from this IPS:\n\n{raw_ips_document}"
            )
            raw = self._call_gemini(prompt)
            match = re.search(r"\{.*\}", raw, flags=re.DOTALL)
            if not match:
                raise ValueError("Gemini IPS parser returned non-JSON output")
            parsed = json.loads(match.group(0))
            if not isinstance(parsed, dict):
                raise ValueError("Gemini IPS parser did not return a JSON object")
            return parsed

        return self._deterministic_ips_parse(raw_ips_document, fallback_profile)

    @staticmethod
    def _deterministic_ips_parse(
        raw_ips_document: str,
        fallback_profile: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        fallback = dict(fallback_profile or {})

        score_match = re.search(r"Score\s+(\d{1,2})\s*/\s*10", raw_ips_document, re.I)
        score = int(score_match.group(1)) if score_match else int(fallback.get("score", 5))

        cat_match = re.search(
            r"\b(Conservative|Moderate|Aggressive)\b", raw_ips_document, re.I
        )
        if cat_match:
            category = cat_match.group(1).capitalize()
        elif "category" in fallback:
            category = str(fallback["category"])
        elif score <= 3:
            category = "Conservative"
        elif score <= 6:
            category = "Moderate"
        else:
            category = "Aggressive"

        eq_match = re.search(
            r"Maximum\s+Equity[^0-9]*(\d+(?:\.\d+)?)\s*%", raw_ips_document, re.I
        )
        max_equity = (
            round(float(eq_match.group(1)) / 100.0, 4)
            if eq_match
            else float(fallback.get("max_equity", 0.55))
        )

        cash_match = re.search(
            r"Minimum\s+Cash[^0-9]*(\d+(?:\.\d+)?)\s*%", raw_ips_document, re.I
        )
        min_cash = (
            round(float(cash_match.group(1)) / 100.0, 4)
            if cash_match
            else float(fallback.get("min_cash", 0.05))
        )

        horizon_match = re.search(r"(\d+)\s*-?\s*year", raw_ips_document, re.I)
        horizon_yrs = (
            int(horizon_match.group(1))
            if horizon_match
            else int(fallback.get("horizon_yrs", 10))
        )

        tax_match = re.search(
            r"(?:tax\s+bracket|bracket)[^0-9]*(\d+(?:\.\d+)?)\s*%",
            raw_ips_document,
            re.I,
        )
        tax_bracket = (
            round(float(tax_match.group(1)) / 100.0, 4)
            if tax_match
            else float(fallback.get("tax_bracket", 0.25))
        )

        return {
            "score": score,
            "category": category,
            "max_equity": max_equity,
            "min_cash": min_cash,
            "horizon_yrs": horizon_yrs,
            "tax_bracket": tax_bracket,
        }

    def generate_text(self, prompt: str, fallback_text: str = "") -> str:
        """Generate free-form text via Gemini in gemini mode, or return fallback in mock mode."""
        if self.mode == "gemini":
            return self._call_gemini(prompt)
        return fallback_text
