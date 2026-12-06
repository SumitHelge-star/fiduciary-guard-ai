import React from "react";
import { CheckCircle2, Circle, Loader2, PauseCircle, Play } from "lucide-react";

const STAGES = [
  { key: "sentinel", label: "Sentinel" },
  { key: "profiler", label: "Profiler" },
  { key: "optimizer", label: "Optimizer" },
  { key: "compliance_critic", label: "Compliance Critic" },
  { key: "stress_tester", label: "Stress Tester" },
  { key: "paused_for_hitl", label: "HITL Pause" },
];

export default function PipelineTracker({
  completedStages,
  currentStage,
  isRunning,
  sessionStatus,
  retryCount,
  onRunReview,
  disabled,
}) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <div className="flex items-center gap-2.5">
            <h2 className="text-sm font-semibold text-slate-900">
              Autonomous Multi-Agent Pipeline
            </h2>
            {retryCount > 0 ? (
              <span className="rounded border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                Critic Self-Corrected ({retryCount}x)
              </span>
            ) : null}
          </div>
          <p className="text-xs text-slate-500 mt-0.5">
            Real-time LangGraph state progression streamed via WebSocket until Human-in-the-Loop gate.
          </p>
        </div>

        <button
          type="button"
          onClick={onRunReview}
          disabled={disabled || isRunning}
          className="inline-flex items-center justify-center gap-2 rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
        >
          {isRunning ? (
            <>
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              Running Review...
            </>
          ) : (
            <>
              <Play className="h-3.5 w-3.5" />
              Run Autonomous Review
            </>
          )}
        </button>
      </div>

      <div className="mt-5 grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5">
        {STAGES.map((stage, idx) => {
          const isDone = completedStages.includes(stage.key);
          const isPauseNode =
            stage.key === "paused_for_hitl" && sessionStatus === "PENDING_APPROVAL";
          const isFinalized =
            stage.key === "paused_for_hitl" &&
            (sessionStatus === "APPROVED" || sessionStatus === "REJECTED");
          const isActive =
            isRunning &&
            !isDone &&
            (currentStage === stage.key ||
              (idx > 0 && completedStages.includes(STAGES[idx - 1].key) && !isDone));

          let borderClass = "border-slate-200 bg-slate-50/50 text-slate-500";
          if (isPauseNode) {
            borderClass = "border-amber-300 bg-amber-50 text-amber-900";
          } else if (isDone || isFinalized) {
            borderClass = "border-emerald-200 bg-emerald-50/60 text-emerald-900";
          } else if (isActive) {
            borderClass = "border-slate-900 bg-white text-slate-900 shadow-sm";
          }

          return (
            <div
              key={stage.key}
              className={`rounded-lg border px-3 py-2.5 flex items-center gap-2 transition-colors ${borderClass}`}
            >
              {isPauseNode ? (
                <PauseCircle className="h-4 w-4 shrink-0 text-amber-600" />
              ) : isDone || isFinalized ? (
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
              ) : isActive ? (
                <Loader2 className="h-4 w-4 shrink-0 animate-spin text-slate-900" />
              ) : (
                <Circle className="h-4 w-4 shrink-0 text-slate-300" />
              )}
              <div className="min-w-0">
                <p className="text-[11px] font-semibold truncate">{stage.label}</p>
                <p className="text-[10px] opacity-75">
                  {isPauseNode
                    ? "Awaiting HITL"
                    : isFinalized
                    ? sessionStatus
                    : isDone
                    ? "Complete"
                    : isActive
                    ? "Processing"
                    : "Pending"}
                </p>
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
