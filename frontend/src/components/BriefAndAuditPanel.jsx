import React, { useState } from "react";
import { FileText, History, Languages } from "lucide-react";

export default function BriefAndAuditPanel({
  advisorDossier,
  clientBriefEn,
  clientBriefHi,
  auditLogs,
}) {
  const [lang, setLang] = useState("en");

  const activeBrief = lang === "hi" ? clientBriefHi : clientBriefEn;

  return (
    <div className="grid grid-cols-1 xl:grid-cols-12 gap-5">
      {/* Advisor Dossier & Bilingual Client Brief */}
      <section className="xl:col-span-6 rounded-xl border border-slate-200 bg-white p-5 space-y-5">
        <div>
          <div className="flex items-center gap-2">
            <FileText className="h-4 w-4 text-slate-500" />
            <h3 className="text-sm font-semibold text-slate-900">
              Advisor Technical Dossier
            </h3>
          </div>
          {advisorDossier ? (
            <pre className="mt-3 whitespace-pre-wrap rounded-lg border border-slate-200 bg-slate-50 p-3.5 text-xs font-mono leading-relaxed text-slate-800 max-h-64 overflow-y-auto">
              {advisorDossier}
            </pre>
          ) : (
            <div className="mt-3 rounded-lg border border-dashed border-slate-200 p-5 text-center text-xs text-slate-500">
              Approve or reject the pending HITL session to generate the execution dossier.
            </div>
          )}
        </div>

        <div className="pt-4 border-t border-slate-200">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Languages className="h-4 w-4 text-slate-500" />
              <h3 className="text-sm font-semibold text-slate-900">
                1-Minute Client Narrative Brief
              </h3>
            </div>

            <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setLang("en")}
                className={`rounded-md px-2.5 py-1 font-medium transition-colors ${
                  lang === "en"
                    ? "bg-white text-slate-900 shadow-sm"
                    : "text-slate-500 hover:text-slate-800"
                }`}
              >
                English
              </button>
              <button
                type="button"
                onClick={() => setLang("hi")}
                className={`rounded-md px-2.5 py-1 font-medium transition-colors ${
                  lang === "hi"
                    ? "bg-white text-slate-900 shadow-sm"
                    : "text-slate-500 hover:text-slate-800"
                }`}
              >
                हिन्दी (Hindi)
              </button>
            </div>
          </div>

          {activeBrief ? (
            <div className="mt-3 whitespace-pre-line rounded-lg border border-slate-200 bg-slate-50/70 p-4 text-xs leading-relaxed text-slate-800">
              {activeBrief}
            </div>
          ) : (
            <div className="mt-3 rounded-lg border border-dashed border-slate-200 p-5 text-center text-xs text-slate-500">
              Bilingual client briefs (English & Hindi) are generated upon advisor approval.
            </div>
          )}
        </div>
      </section>

      {/* Immutable Compliance Audit Trail */}
      <section className="xl:col-span-6 rounded-xl border border-slate-200 bg-white p-5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <History className="h-4 w-4 text-slate-500" />
            <h3 className="text-sm font-semibold text-slate-900">
              Immutable SQLite Compliance Audit Trail
            </h3>
          </div>
          <span className="text-[11px] font-mono text-slate-500">
            {auditLogs?.length || 0} events (append-only)
          </span>
        </div>

        {!auditLogs || auditLogs.length === 0 ? (
          <div className="mt-4 rounded-lg border border-dashed border-slate-200 p-6 text-center text-xs text-slate-500">
            No audit events logged for this client yet. Run an Autonomous Review to record events.
          </div>
        ) : (
          <div className="mt-4 space-y-2 max-h-[28rem] overflow-y-auto pr-1">
            {auditLogs.map((entry) => (
              <div
                key={entry.id}
                className="rounded-lg border border-slate-200 bg-slate-50/60 p-3 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-[11px] text-slate-400">
                      #{entry.id}
                    </span>
                    <span className="font-semibold text-slate-900">
                      {entry.node_name}
                    </span>
                    <span className="font-mono text-[11px] text-slate-600">
                      {entry.action}
                    </span>
                  </div>
                  <span
                    className={`rounded px-2 py-0.5 text-[10px] font-semibold ${
                      entry.status === "PASS" ||
                      entry.status === "APPROVED" ||
                      entry.status === "SUCCESS"
                        ? "bg-emerald-50 text-emerald-700 border border-emerald-200"
                        : entry.status === "FAIL" || entry.status === "REJECTED"
                        ? "bg-rose-50 text-rose-700 border border-rose-200"
                        : "bg-amber-50 text-amber-800 border border-amber-200"
                    }`}
                  >
                    {entry.status}
                  </span>
                </div>
                <p className="mt-1 font-mono text-[10px] text-slate-400">
                  {entry.timestamp}
                </p>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
