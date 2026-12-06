import React, { useEffect, useState } from "react";
import { SlidersHorizontal } from "lucide-react";

const SWAP_TARGETS = ["VTI", "VGT", "BND", "AGG", "TIP", "GLD", "CASH"];

export default function WhatIfSimulator({ client, onRunWhatIf, simulationResult, loading }) {
  const heldTickers = Array.from(
    new Set((client?.current_holdings || []).map((h) => h.ticker).filter((t) => t !== "CASH"))
  );

  const [withdrawal, setWithdrawal] = useState("0");
  const [swapFrom, setSwapFrom] = useState("");
  const [swapTo, setSwapTo] = useState("VTI");
  const [error, setError] = useState("");

  useEffect(() => {
    setWithdrawal("0");
    setSwapFrom("");
    setSwapTo("VTI");
    setError("");
  }, [client?.client_id]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError("");
    const amount = Number(withdrawal || 0);
    if (Number.isNaN(amount) || amount < 0) {
      setError("Withdrawal amount must be a non-negative number.");
      return;
    }
    const swapTuple = swapFrom && swapTo && swapFrom !== swapTo ? [swapFrom, swapTo] : null;
    try {
      await onRunWhatIf({ withdrawal_amount: amount, swap_ticker: swapTuple });
    } catch (err) {
      setError(err.message || "Simulation failed.");
    }
  };

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
        <div className="flex items-center gap-2">
          <SlidersHorizontal className="h-4 w-4 text-slate-500" />
          <h3 className="text-sm font-semibold text-slate-900">
            Interactive What-If Liquidity & Ticker Swap Simulator
          </h3>
        </div>
        <span className="text-[11px] text-slate-500">
          Deterministic SciPy recalculation before final HITL approval
        </span>
      </div>

      <form
        onSubmit={handleSubmit}
        className="mt-4 grid grid-cols-1 md:grid-cols-4 gap-3 items-end"
      >
        <div>
          <label className="block text-[11px] font-medium text-slate-600 mb-1">
            Cash Withdrawal ($)
          </label>
          <input
            type="number"
            min="0"
            step="500"
            value={withdrawal}
            onChange={(e) => setWithdrawal(e.target.value)}
            className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-mono text-slate-900 focus:border-slate-900 focus:outline-none"
            placeholder="e.g. 10000"
          />
        </div>

        <div>
          <label className="block text-[11px] font-medium text-slate-600 mb-1">
            Swap Holding (Optional)
          </label>
          <select
            value={swapFrom}
            onChange={(e) => setSwapFrom(e.target.value)}
            className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-slate-900 focus:outline-none"
          >
            <option value="">None</option>
            {heldTickers.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="block text-[11px] font-medium text-slate-600 mb-1">
            Target Ticker
          </label>
          <select
            value={swapTo}
            onChange={(e) => setSwapTo(e.target.value)}
            disabled={!swapFrom}
            className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 disabled:bg-slate-100 disabled:text-slate-400 focus:border-slate-900 focus:outline-none"
          >
            {SWAP_TARGETS.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </div>

        <button
          type="submit"
          disabled={!client || loading}
          className="rounded-lg border border-slate-900 bg-white px-4 py-2 text-xs font-semibold text-slate-900 hover:bg-slate-900 hover:text-white disabled:opacity-50 transition-colors"
        >
          {loading ? "Simulating..." : "Run What-If Simulation"}
        </button>
      </form>

      {error ? (
        <p className="mt-3 text-xs text-rose-700 bg-rose-50 border border-rose-200 rounded-lg px-3 py-2">
          {error}
        </p>
      ) : null}

      {simulationResult ? (
        <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-4 space-y-3">
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
            <p className="text-xs font-medium text-slate-800">{simulationResult.summary}</p>
            <span className="text-xs font-mono font-semibold text-slate-700">
              Post-Sim Value: ${Number(simulationResult.post_simulation_value || 0).toLocaleString()}
            </span>
          </div>

          <div className="flex flex-wrap gap-2 text-xs">
            {Object.entries(simulationResult.post_trade_weights || {}).map(([cls, w]) => (
              <span
                key={cls}
                className="rounded border border-slate-200 bg-white px-2.5 py-1 font-mono text-slate-700"
              >
                {cls}: {(Number(w) * 100).toFixed(1)}%
              </span>
            ))}
            <span className="rounded border border-emerald-200 bg-emerald-50 px-2.5 py-1 font-mono text-emerald-800">
              Tax Saved: $
              {Number(simulationResult.tax_impact_summary?.estimated_tax_saved || 0).toFixed(2)}
            </span>
          </div>
        </div>
      ) : null}
    </section>
  );
}
