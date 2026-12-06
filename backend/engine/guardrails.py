"""Layer-1 deterministic fiduciary suitability and compliance guardrails."""

from __future__ import annotations

from backend.models.schemas import ClientProfile, ComplianceVerdict, ProposedTrade

BANNED_SPECULATIVE_TICKERS = frozenset(
    {
        "BITO",
        "IBIT",
        "FBTC",
        "GBTC",
        "ARKB",
        "BITB",
        "ETHE",
        "ETHA",
        "BTC",
        "ETH",
        "SOL",
        "DOGE",
    }
)


def evaluate_hard_guardrails(
    client: ClientProfile,
    proposed_trades: list[ProposedTrade],
    post_trade_weights: dict[str, float],
) -> ComplianceVerdict:
    """Evaluate hard deterministic fiduciary, suitability, and KYC/PEP constraints.

    Args:
        client: Client profile with KYC status and IPS risk constraints.
        proposed_trades: Candidate BUY/SELL trades from the optimizer.
        post_trade_weights: Post-trade asset-class weights.

    Returns:
        ComplianceVerdict with ``passed`` flag and any ``hard_violations``.
    """
    hard_violations: list[str] = []

    # 1. Equity Cap Breach
    post_equity = float(post_trade_weights.get("Equity", 0.0))
    if post_equity > client.risk_profile.max_equity + 1e-4:
        hard_violations.append(
            f"Equity cap breach: post-trade Equity ({post_equity:.2%}) exceeds "
            f"IPS max_equity ({client.risk_profile.max_equity:.2%})."
        )

    # 2. Cash Buffer Breach
    post_cash = float(post_trade_weights.get("Cash", 0.0))
    if post_cash < client.risk_profile.min_cash - 1e-4:
        hard_violations.append(
            f"Cash buffer breach: post-trade Cash ({post_cash:.2%}) falls below "
            f"IPS min_cash ({client.risk_profile.min_cash:.2%})."
        )

    # 3. Banned / Speculative Assets Check
    crypto_tickers_held = {
        h.ticker.upper() for h in client.current_holdings if h.asset_class == "Crypto"
    }
    banned_tickers = BANNED_SPECULATIVE_TICKERS | crypto_tickers_held

    for trade in proposed_trades:
        if trade.action == "BUY" and (
            trade.ticker.upper() in banned_tickers
            or "crypto" in trade.reason.lower()
        ):
            hard_violations.append(
                f"Banned asset violation: BUY trade for speculative/Crypto asset {trade.ticker} is prohibited."
            )

    post_crypto = float(post_trade_weights.get("Crypto", 0.0))
    if post_crypto > 1e-4:
        hard_violations.append(
            f"Banned asset violation: post-trade Crypto allocation ({post_crypto:.2%}) must be 0.00%."
        )

    # 4. High-Risk KYC / PEP Check
    if client.kyc_profile.is_pep and not client.kyc_profile.edd_verified:
        hard_violations.append(
            "PEP Enhanced Due Diligence (EDD) verification required before execution"
        )

    return ComplianceVerdict(
        passed=len(hard_violations) == 0,
        hard_violations=hard_violations,
        critic_warnings=[],
    )
