import React from "react";
import { AlertOctagon, AlertTriangle, ShieldCheck, TrendingDown } from "lucide-react";

const SCENARIO_LABELS = {
  "2008_GFC": "2008 Global Financial Crisis",
  "2020_COVID": "2020 COVID Shock",
  "2022_INFLATION": "2022 Rate & Inflation Shock",
};

export default function ComplianceAndStress({ complianceVerdict, stressTestResults }) {
  const verdict = complianceVerdict;
  const stress = stressTestResults || {};
  const scenarios = Object.entries(stress);

  return (
    <div className="grid grid-cols-1 xl:grid-cols-12 gap-5">
      {/* Adversarial Compliance Verdict */}
      <section className="xl:col-span-5 rounded-xl border border-slate-200 bg-white p-5">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-semibold text-slate-900">
            Adversarial Compliance Verdict
          </h3>
          {verdict ? (
            <span
              className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] font-semibold ${
                verdict.passed
                  ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                  : "border-rose-200 bg-rose-50 text-rose-700"
              }`}
            >
              {verdict.passed ? (
                <>
                  <ShieldCheck className="h-3.5 w-3.5" /> PASSED
                </>
              ) : (
                <>
                  <AlertOctagon className="h-3.5 w-3.5" /> BLOCKED
                </>
              )}
            </span>
          ) : null}
        </div>

        {!verdict ? (
          <div className="mt-4 rounded-lg border border-dashed border-slate-200 p-6 text-center text-xs text-slate-500">
            Layer-1 suitability guardrails and Layer-2 RAG critic results will appear after review.
          </div>
        ) : (
          <div className="mt-4 space-y-3">
            <div>
              <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                Layer-1 Hard Violations ({verdict.hard_violations?.length || 0})
              </p>
              {verdict.hard_violations?.length ? (
                <ul className="mt-2 space-y-1.5">
                  {verdict.hard_violations.map((v, i) => (
                    <li
                      key={i}
                      className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800"
                    >
                      <AlertOctagon className="h-4 w-4 shrink-0 mt-0.5 text-rose-600" />
                      <span>{v}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-1.5 text-xs text-emerald-700 bg-emerald-50/60 border border-emerald-200 rounded-lg px-3 py-2">
                  All deterministic IPS suitability, cash, crypto, and KYC/PEP gates passed.
                </p>
              )}
            </div>

            <div>
              <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                Layer-2 Red-Team Critic Warnings ({verdict.critic_warnings?.length || 0})
              </p>
              {verdict.critic_warnings?.length ? (
                <ul className="mt-2 space-y-1.5">
                  {verdict.critic_warnings.map((w, i) => (
                    <li
                      key={i}
                      className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900"
                    >
                      <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5 text-amber-600" />
                      <span>{w}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-1.5 text-xs text-slate-600 bg-slate-50 border border-slate-200 rounded-lg px-3 py-2">
                  No unresolved sector concentration or high-fee fund warnings.
                </p>
              )}
            </div>
          </div>
        )}
      </section>

      {/* Historical Crash Stress Tester */}
      <section className="xl:col-span-7 rounded-xl border border-slate-200 bg-white p-5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <TrendingDown className="h-4 w-4 text-slate-500" />
            <h3 className="text-sm font-semibold text-slate-900">
              Historical Crash Stress Tester
            </h3>
          </div>
          <span className="text-[11px] text-slate-500">
            Deterministic Drawdown & Dollar Protection
          </span>
        </div>

        {scenarios.length === 0 ? (
          <div className="mt-4 rounded-lg border border-dashed border-slate-200 p-6 text-center text-xs text-slate-500">
            Stress-test metrics for 2008 GFC, 2020 COVID, and 2022 Inflation will appear after review.
          </div>
        ) : (
          <div className="mt-4 grid grid-cols-1 md:grid-cols-3 gap-3">
            {scenarios.map(([key, metrics]) => {
              const reduced = Number(metrics.risk_reduction_usd || 0);
              return (
                <div
                  key={key}
                  className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5 flex flex-col justify-between"
                >
                  <div>
                    <div className="flex items-center justify-between gap-1">
                      <p className="text-[11px] font-mono font-semibold text-slate-500">
                        {key}
                      </p>
                      {metrics.data_status === "proxy/unknown" ? (
                        <span className="rounded border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[10px] font-mono text-amber-800">
                          proxy/unknown
                        </span>
                      ) : null}
                    </div>
                    <p className="text-xs font-semibold text-slate-900 mt-0.5">
                      {SCENARIO_LABELS[key] || key}
                    </p>
                  </div>

                  <div className="mt-3 space-y-1.5 text-xs">
                    <div className="flex justify-between">
                      <span className="text-slate-500">Current Drawdown</span>
                      <span className="font-mono text-rose-700 font-medium">
                        -{Number(metrics.current_drawdown_pct).toFixed(2)}% ($
                        {Number(metrics.current_loss_usd).toLocaleString()})
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-500">Proposed Drawdown</span>
                      <span className="font-mono text-slate-900 font-semibold">
                        -{Number(metrics.proposed_drawdown_pct).toFixed(2)}% ($
                        {Number(metrics.proposed_loss_usd).toLocaleString()})
                      </span>
                    </div>
                  </div>

                  <div
                    className={`mt-3 pt-2.5 border-t border-slate-200 flex items-center justify-between text-xs font-semibold ${
                      reduced >= 0 ? "text-emerald-700" : "text-amber-700"
                    }`}
                  >
                    <span>Risk Reduction</span>
                    <span className="font-mono">
                      {reduced >= 0 ? "+" : ""}${reduced.toLocaleString()}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
