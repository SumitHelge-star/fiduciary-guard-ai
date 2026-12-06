import React from "react";
import { AlertTriangle, ShieldAlert, ShieldCheck, UserCheck } from "lucide-react";

const URGENCY_STYLES = {
  HIGH: "bg-rose-50 text-rose-700 border-rose-200",
  MEDIUM: "bg-amber-50 text-amber-700 border-amber-200",
  LOW: "bg-emerald-50 text-emerald-700 border-emerald-200",
};

export default function ClientSidebar({ clients, selectedClientId, onSelectClient, loading }) {
  return (
    <aside className="w-full lg:w-80 shrink-0 border-b lg:border-b-0 lg:border-r border-slate-200 bg-white">
      <div className="px-5 py-4 border-b border-slate-200">
        <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
          Client Mandates
        </p>
        <h2 className="text-sm font-semibold text-slate-900 mt-0.5">
          Proactive Sentinel Monitor
        </h2>
      </div>

      <div className="p-3 space-y-2.5">
        {loading && clients.length === 0 ? (
          <div className="p-4 text-xs text-slate-500">Loading client mandates...</div>
        ) : null}

        {clients.map((client) => {
          const isSelected = client.client_id === selectedClientId;
          const alert = client.drift_alert || {};
          const urgency = alert.urgency || "LOW";
          const kyc = client.kyc_profile || {};
          const risk = client.risk_profile || {};
          const eqWeight = alert.current_weights?.Equity ?? 0;

          return (
            <button
              key={client.client_id}
              type="button"
              onClick={() => onSelectClient(client.client_id)}
              className={`w-full text-left rounded-lg border p-3.5 transition-colors ${
                isSelected
                  ? "border-slate-900 bg-slate-50 shadow-sm"
                  : "border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50/60"
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold text-slate-900">
                      {client.name}
                    </span>
                  </div>
                  <p className="text-xs font-mono text-slate-500 mt-0.5">
                    {client.client_id}
                  </p>
                </div>

                <span
                  className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] font-semibold ${
                    URGENCY_STYLES[urgency] || URGENCY_STYLES.LOW
                  }`}
                >
                  {urgency === "HIGH" ? (
                    <AlertTriangle className="h-3 w-3" />
                  ) : (
                    <ShieldCheck className="h-3 w-3" />
                  )}
                  {urgency}
                </span>
              </div>

              <div className="mt-3 flex flex-wrap items-center gap-1.5">
                <span className="inline-flex items-center rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                  {risk.category} ({risk.score}/10)
                </span>

                <span
                  className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-medium ${
                    kyc.is_pep && !kyc.edd_verified
                      ? "bg-rose-50 text-rose-700 border border-rose-200"
                      : kyc.kyc_risk_tier === "High"
                      ? "bg-amber-50 text-amber-700 border border-amber-200"
                      : "bg-slate-100 text-slate-600"
                  }`}
                >
                  {kyc.is_pep ? (
                    <>
                      <ShieldAlert className="h-3 w-3" />
                      {kyc.edd_verified ? "PEP Verified" : "PEP · EDD Required"}
                    </>
                  ) : (
                    <>
                      <UserCheck className="h-3 w-3" />
                      {kyc.kyc_risk_tier} KYC
                    </>
                  )}
                </span>
              </div>

              <div className="mt-3 pt-2.5 border-t border-slate-100 flex items-center justify-between text-xs text-slate-600">
                <span>
                  Equity:{" "}
                  <strong className="font-mono text-slate-900">
                    {(eqWeight * 100).toFixed(1)}%
                  </strong>{" "}
                  / {(Number(risk.max_equity || 0) * 100).toFixed(0)}% cap
                </span>
                <span className="font-mono text-slate-500">
                  ${(alert.total_portfolio_value || 0).toLocaleString()}
                </span>
              </div>
            </button>
          );
        })}
      </div>
    </aside>
  );
}
