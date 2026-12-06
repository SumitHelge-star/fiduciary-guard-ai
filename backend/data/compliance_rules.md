# FiduciaryGuard AI — Regulatory & Fiduciary Compliance Rules (FINRA / SEBI)

## Rule 1: Suitability & Equity Caps
Under FINRA Rule 2111 (Suitability) and SEBI Investment Advisers Regulations, portfolio asset allocation must strictly align with the client's validated Risk Profile:
- Conservative investors (Risk Score 1–3): Equity allocation must not exceed 20% (`max_equity <= 0.20`).
- Moderate investors (Risk Score 4–6): Target Equity allocation falls within 40%–60% (`max_equity <= 0.60`).
- Aggressive investors (Risk Score 7–10): Target Equity allocation falls within 75%–90% (`max_equity <= 0.90`).
- Cash liquidity reserves must never fall below the client's IPS `min_cash` floor (minimum 5% where specified).

## Rule 2: Sector Over-Concentration
No single equity sector (e.g., Technology, Financials, Healthcare, Energy) should exceed 35% (`0.35`) of total portfolio value. Over-concentration in a single equity sector introduces uncompensated idiosyncratic risk and violates fiduciary diversification standards; when breached, the optimizer must rebalance excess exposure across diversified asset classes or sectors.

## Rule 3: Fee / Expense Ratio Guard
Under fiduciary best-interest duty and fee-reasonableness standards, advisors and automated optimizers must avoid recommending (`BUY`) or retaining high-fee funds with `expense_ratio > 0.0075` (0.75% / 75 bps) when low-cost liquid ETF alternatives exist.

## Rule 4: Prohibited Instruments & PEP Enhanced Due Diligence (EDD)
Speculative cryptocurrency instruments, crypto futures/spot ETFs (e.g., `BITO`, `IBIT`), and unapproved meme assets are strictly prohibited for non-authorized retail/fiduciary mandates and must be liquidated. Furthermore, any client flagged as a Politically Exposed Person (`is_pep = True`) or High-risk KYC tier requires verified Enhanced Due Diligence (`edd_verified = True`) before any portfolio trade execution under AML / PMLA KYC regulations.

## Rule 5: IRS 30-Day Wash-Sale Rule
Under IRS Section 1091, a tax-loss harvest sale cannot be executed if the same or a substantially identical security was purchased within 30 days before or after the sale date. When harvesting eligible losses outside the 30-day window, maintain market exposure by rotating proceeds into a legally distinct correlated proxy ETF (e.g., `QQQ -> VGT`, `AGG -> BND`).
