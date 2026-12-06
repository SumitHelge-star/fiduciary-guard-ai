import React from "react";
import { ArrowRight, Receipt } from "lucide-react";

const ASSET_CLASSES = ["Equity", "Bond", "Cash", "Gold", "Crypto"];

const BAR_COLORS = {
  Equity: "bg-slate-900",
  Bond: "bg-sky-600",
  Cash: "bg-emerald-600",
  Gold: "bg-amber-500",
  Crypto: "bg-rose-600",
};

export default function AllocationAndTrades({
  currentWeights,
  postTradeWeights,
  proposedTrades,
  taxImpactSummary,
  maxEquity,
  minCash,
}) {
  const cur = currentWeights || {};
  const post = postTradeWeights || {};
  const trades = proposedTrades || [];
  const tax = taxImpactSummary || {};

  return (
    <div className="grid grid-cols-1 xl:grid-cols-12 gap-5">
      {/* Side-by-side Asset Allocation Bars */}
      <section className="xl:col-span-5 rounded-xl border border-slate-200 bg-white p-5">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-semibold text-slate-900">
            Current vs. Proposed Allocation
          </h3>
          <span className="text-[11px] font-mono text-slate-500">
            Cap: {(Number(maxEquity || 0) * 100).toFixed(0)}% Eq · Min{" "}
            {(Number(minCash || 0) * 100).toFixed(0)}% Cash
          </span>
        </div>

        <div className="mt-4 space-y-4">
          {ASSET_CLASSES.map((cls) => {
            const curPct = (Number(cur[cls] || 0) * 100).toFixed(1);
            const postPct = (Number(post[cls] || 0) * 100).toFixed(1);

            return (
              <div key={cls} className="space-y-1.5">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-medium text-slate-700">{cls}</span>
                  <div className="flex items-center gap-1.5 font-mono text-slate-600">
                    <span>{curPct}%</span>
                    {postTradeWeights ? (
                      <>
                        <ArrowRight className="h-3 w-3 text-slate-400" />
                        <span className="font-semibold text-slate-900">{postPct}%</span>
                      </>
                    ) : null}
                  </div>
                </div>

                <div className="space-y-1">
                  <div className="h-2 w-full rounded-full bg-slate-100 overflow-hidden">
                    <div
                      className="h-full bg-slate-300 transition-all duration-300"
                      style={{ width: `${Math.min(100, Number(curPct))}%` }}
                      title={`Current ${cls}: ${curPct}%`}
                    />
                  </div>
                  {postTradeWeights ? (
                    <div className="h-2 w-full rounded-full bg-slate-100 overflow-hidden">
                      <div
                        className={`h-full transition-all duration-300 ${BAR_COLORS[cls]}`}
                        style={{ width: `${Math.min(100, Number(postPct))}%` }}
                        title={`Proposed ${cls}: ${postPct}%`}
                      />
                    </div>
                  ) : null}
                </div>
              </div>
            );
          })}
        </div>

        <div className="mt-4 pt-3 border-t border-slate-100 flex items-center gap-4 text-[11px] text-slate-500">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-3 rounded-sm bg-slate-300" /> Current
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-3 rounded-sm bg-slate-900" /> Proposed Post-Trade
          </span>
        </div>
      </section>

      {/* Deterministic Trade Ticket + TLH Summary */}
      <section className="xl:col-span-7 rounded-xl border border-slate-200 bg-white p-5 flex flex-col justify-between">
        <div>
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-slate-900">
              Deterministic Proposed Trade Ticket
            </h3>
            <span className="text-xs font-mono text-slate-500">
              {trades.length} {trades.length === 1 ? "order" : "orders"}
            </span>
          </div>

          {trades.length === 0 ? (
            <div className="mt-4 rounded-lg border border-dashed border-slate-200 p-6 text-center text-xs text-slate-500">
              Run Autonomous Review to generate SciPy-optimized trades and tax-loss harvests.
            </div>
          ) : (
            <div className="mt-4 overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 text-[11px] uppercase tracking-wider text-slate-400">
                    <th className="pb-2 pr-3 font-semibold">Action</th>
                    <th className="pb-2 pr-3 font-semibold">Ticker</th>
                    <th className="pb-2 pr-3 font-semibold text-right">Qty</th>
                    <th className="pb-2 pr-3 font-semibold text-right">Est. Price</th>
                    <th className="pb-2 font-semibold">Fiduciary Rationale</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {trades.map((trade, idx) => (
                    <tr key={`${trade.ticker}-${trade.action}-${idx}`}>
                      <td className="py-2.5 pr-3">
                        <span
                          className={`inline-block rounded px-2 py-0.5 text-[11px] font-semibold ${
                            trade.action === "SELL"
                              ? "bg-rose-50 text-rose-700 border border-rose-200"
                              : "bg-emerald-50 text-emerald-700 border border-emerald-200"
                          }`}
                        >
                          {trade.action}
                        </span>
                      </td>
                      <td className="py-2.5 pr-3 font-mono font-semibold text-slate-900">
                        {trade.ticker}
                      </td>
                      <td className="py-2.5 pr-3 font-mono text-right text-slate-700">
                        {Number(trade.qty).toLocaleString(undefined, {
                          maximumFractionDigits: 4,
                        })}
                      </td>
                      <td className="py-2.5 pr-3 font-mono text-right text-slate-700">
                        ${Number(trade.estimated_price).toFixed(2)}
                      </td>
                      <td className="py-2.5 text-slate-600">{trade.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* Smart Tax-Loss Harvesting Summary */}
        <div className="mt-5 pt-4 border-t border-slate-200">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-800 mb-3">
            <Receipt className="h-3.5 w-3.5 text-slate-500" />
            Smart Tax-Loss Harvesting & Tax Alpha Summary
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
              <p className="text-[11px] text-slate-500">Realized Gains</p>
              <p className="text-sm font-mono font-semibold text-slate-900 mt-0.5">
                ${Number(tax.realized_gains || 0).toLocaleString(undefined, { minimumFractionDigits: 2 })}
              </p>
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
              <p className="text-[11px] text-slate-500">Harvested Losses</p>
              <p className="text-sm font-mono font-semibold text-slate-900 mt-0.5">
                ${Number(tax.harvested_losses || 0).toLocaleString(undefined, { minimumFractionDigits: 2 })}
              </p>
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
              <p className="text-[11px] text-slate-500">Net Tax Impact</p>
              <p className="text-sm font-mono font-semibold text-slate-900 mt-0.5">
                ${Number(tax.net_tax_impact || 0).toLocaleString(undefined, { minimumFractionDigits: 2 })}
              </p>
            </div>
            <div className="rounded-lg border border-emerald-200 bg-emerald-50/70 p-3">
              <p className="text-[11px] text-emerald-700 font-medium">Est. Tax Saved</p>
              <p className="text-sm font-mono font-semibold text-emerald-900 mt-0.5">
                ${Number(tax.estimated_tax_saved || 0).toLocaleString(undefined, { minimumFractionDigits: 2 })}
              </p>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
