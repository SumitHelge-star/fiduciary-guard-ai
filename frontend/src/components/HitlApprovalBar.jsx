import React from "react";
import { Check, ShieldAlert, X } from "lucide-react";

export default function HitlApprovalBar({
  sessionStatus,
  complianceVerdict,
  threadId,
  onDecision,
  submitting,
}) {
  if (!sessionStatus) return null;

  const hasHardViolations =
    Boolean(complianceVerdict) &&
    (!complianceVerdict.passed || (complianceVerdict.hard_violations || []).length > 0);

  if (sessionStatus === "APPROVED" || sessionStatus === "REJECTED") {
    const approved = sessionStatus === "APPROVED";
    return (
      <section
        className={`rounded-xl border p-4 flex items-center justify-between ${
          approved
            ? "border-emerald-200 bg-emerald-50 text-emerald-900"
            : "border-rose-200 bg-rose-50 text-rose-900"
        }`}
      >
        <div className="flex items-center gap-2.5 text-xs">
          {approved ? (
            <Check className="h-4 w-4 text-emerald-700" />
          ) : (
            <X className="h-4 w-4 text-rose-700" />
          )}
          <span>
            <strong>HITL Decision Recorded: {sessionStatus}</strong> · Thread{" "}
            <span className="font-mono">{threadId}</span>
          </span>
        </div>
        <span className="text-[11px] font-mono uppercase tracking-wider">
          Logged to Immutable Ledger
        </span>
      </section>
    );
  }

  if (sessionStatus !== "PENDING_APPROVAL") return null;

  return (
    <section className="rounded-xl border-2 border-slate-900 bg-white p-4 shadow-sm">
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <span className="inline-block h-2 w-2 rounded-full bg-amber-500" />
            <h3 className="text-sm font-semibold text-slate-900">
              Human-in-the-Loop Governance Gate — Pending Advisor Sign-Off
            </h3>
          </div>
          <p className="text-xs text-slate-600 mt-1">
            Execution is paused prior to <span className="font-mono">finalize_execution</span>{" "}
            (Thread <span className="font-mono">{threadId}</span>). Review trades, stress tests,
            and compliance status before authorizing.
          </p>
          {hasHardViolations ? (
            <p className="mt-2 inline-flex items-center gap-1.5 rounded border border-rose-200 bg-rose-50 px-2.5 py-1 text-xs font-medium text-rose-800">
              <ShieldAlert className="h-3.5 w-3.5" />
              Approval locked: resolve Layer-1 hard compliance violations (e.g., PEP EDD) first.
            </p>
          ) : null}
        </div>

        <div className="flex items-center gap-2.5 shrink-0">
          <button
            type="button"
            onClick={() => onDecision("REJECTED")}
            disabled={submitting}
            className="inline-flex items-center gap-1.5 rounded-lg border border-rose-300 bg-white px-4 py-2 text-xs font-semibold text-rose-700 hover:bg-rose-50 disabled:opacity-50 transition-colors"
          >
            <X className="h-3.5 w-3.5" />
            Reject Trades
          </button>

          <button
            type="button"
            onClick={() => onDecision("APPROVED")}
            disabled={submitting || hasHardViolations}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-700 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-800 disabled:bg-slate-300 disabled:text-slate-500 disabled:cursor-not-allowed transition-colors"
          >
            <Check className="h-3.5 w-3.5" />
            1-Click Approve & Execute
          </button>
        </div>
      </div>
    </section>
  );
}
