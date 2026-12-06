import React, { useCallback, useEffect, useRef, useState } from "react";
import { Shield } from "lucide-react";
import {
  connectSessionStream,
  fetchAuditLogs,
  fetchClients,
  fetchHealth,
  runWhatIf,
  startSession,
  submitDecision,
} from "./api/client";
import AllocationAndTrades from "./components/AllocationAndTrades";
import BriefAndAuditPanel from "./components/BriefAndAuditPanel";
import ClientSidebar from "./components/ClientSidebar";
import ComplianceAndStress from "./components/ComplianceAndStress";
import HitlApprovalBar from "./components/HitlApprovalBar";
import PipelineTracker from "./components/PipelineTracker";
import WhatIfSimulator from "./components/WhatIfSimulator";

export default function App() {
  const [clients, setClients] = useState([]);
  const [selectedClientId, setSelectedClientId] = useState(null);
  const [loadingClients, setLoadingClients] = useState(true);
  const [apiError, setApiError] = useState("");
  const [llmMode, setLlmMode] = useState(null);

  // Live session & pipeline state
  const [isRunning, setIsRunning] = useState(false);
  const [completedStages, setCompletedStages] = useState([]);
  const [currentStage, setCurrentStage] = useState(null);
  const [retryCount, setRetryCount] = useState(0);
  const [threadId, setThreadId] = useState(null);
  const [sessionStatus, setSessionStatus] = useState(null);
  const [sessionData, setSessionData] = useState(null);

  // HITL decision & narrator outputs
  const [submittingDecision, setSubmittingDecision] = useState(false);
  const [decisionResult, setDecisionResult] = useState(null);

  // What-If & Audit logs
  const [whatIfLoading, setWhatIfLoading] = useState(false);
  const [whatIfResult, setWhatIfResult] = useState(null);
  const [auditLogs, setAuditLogs] = useState([]);

  const wsRef = useRef(null);

  const loadAudit = useCallback(async (clientId) => {
    if (!clientId) return;
    try {
      const res = await fetchAuditLogs(clientId);
      setAuditLogs(res.logs || []);
    } catch {
      setAuditLogs([]);
    }
  }, []);

  useEffect(() => {
    let active = true;
    (async () => {
      setLoadingClients(true);
      try {
        const [health, list] = await Promise.all([
          fetchHealth().catch(() => null),
          fetchClients(),
        ]);
        if (!active) return;
        if (health && health.llm_mode) {
          setLlmMode(health.llm_mode);
        }
        setClients(list);
        if (list.length > 0) {
          setSelectedClientId(list[0].client_id);
        }
      } catch (err) {
        if (active) setApiError(err.message || "Unable to reach FiduciaryGuard API.");
      } finally {
        if (active) setLoadingClients(false);
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (selectedClientId) {
      loadAudit(selectedClientId);
    }
  }, [selectedClientId, loadAudit]);

  useEffect(() => {
    return () => {
      if (wsRef.current) {
        wsRef.current.close();
      }
    };
  }, []);

  const selectedClient = clients.find((c) => c.client_id === selectedClientId) || null;

  const resetSessionState = () => {
    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
    setIsRunning(false);
    setCompletedStages([]);
    setCurrentStage(null);
    setRetryCount(0);
    setThreadId(null);
    setSessionStatus(null);
    setSessionData(null);
    setDecisionResult(null);
    setWhatIfResult(null);
    setApiError("");
  };

  const handleSelectClient = (clientId) => {
    if (clientId === selectedClientId) return;
    resetSessionState();
    setSelectedClientId(clientId);
  };

  const handleRunReview = async () => {
    if (!selectedClientId) return;
    resetSessionState();
    setIsRunning(true);
    setCurrentStage("sentinel");

    let receivedPaused = false;
    const stagesSeen = new Set();

    const ws = connectSessionStream(
      selectedClientId,
      (event) => {
        if (event.stage === "error") {
          setApiError(event.detail || "Pipeline error");
          setIsRunning(false);
          return;
        }
        if (typeof event.retry_count === "number") {
          setRetryCount(event.retry_count);
        }
        if (event.stage === "paused_for_hitl") {
          receivedPaused = true;
          stagesSeen.add("paused_for_hitl");
          setCompletedStages(Array.from(stagesSeen));
          setCurrentStage(null);
          setThreadId(event.thread_id);
          setSessionStatus(event.status);
          setSessionData(event);
          setIsRunning(false);
          loadAudit(selectedClientId);
        } else if (event.stage) {
          stagesSeen.add(event.stage);
          setCompletedStages(Array.from(stagesSeen));
          setCurrentStage(event.stage);
        }
      },
      async () => {
        if (!receivedPaused) {
          try {
            const fallback = await startSession(selectedClientId);
            setCompletedStages([
              "sentinel",
              "profiler",
              "optimizer",
              "compliance_critic",
              "stress_tester",
              "paused_for_hitl",
            ]);
            setThreadId(fallback.thread_id);
            setSessionStatus(fallback.status);
            setSessionData(fallback);
            await loadAudit(selectedClientId);
          } catch (err) {
            setApiError(err.message || "Failed to start advisory session.");
          } finally {
            setIsRunning(false);
            setCurrentStage(null);
          }
        }
      },
      () => {
        if (!receivedPaused) {
          setIsRunning(false);
        }
      }
    );

    wsRef.current = ws;
  };

  const handleDecision = async (decision) => {
    if (!threadId) return;
    setSubmittingDecision(true);
    setApiError("");
    try {
      const res = await submitDecision(threadId, decision);
      setSessionStatus(res.advisor_approval);
      setDecisionResult(res);
      await loadAudit(selectedClientId);
    } catch (err) {
      setApiError(err.message || "Failed to record advisor decision.");
    } finally {
      setSubmittingDecision(false);
    }
  };

  const handleWhatIf = async (payload) => {
    if (!selectedClientId) return;
    setWhatIfLoading(true);
    try {
      const res = await runWhatIf(selectedClientId, payload);
      setWhatIfResult(res);
    } finally {
      setWhatIfLoading(false);
    }
  };

  const currentWeights =
    sessionData?.current_weights || selectedClient?.drift_alert?.current_weights || {};

  return (
    <div className="min-h-screen flex flex-col bg-slate-50 text-slate-900">
      {/* Top Institutional Header */}
      <header className="border-b border-slate-200 bg-white px-6 py-3.5 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="h-8 w-8 rounded-lg bg-slate-900 text-white flex items-center justify-center">
            <Shield className="h-4 w-4" />
          </div>
          <div>
            <h1 className="text-sm font-semibold tracking-tight text-slate-900">
              FiduciaryGuard AI
            </h1>
            <p className="text-[11px] text-slate-500">
              Governed Multi-Agent Wealth Advisory & Deterministic Rebalancer
            </p>
          </div>
        </div>

        <div className="flex items-center gap-3 text-xs text-slate-500">
          {llmMode === "mock" ? (
            <span className="rounded-md border border-amber-300 bg-amber-50 px-2.5 py-1 font-mono text-[11px] font-semibold text-amber-800">
              MOCK LLM MODE (Deterministic Offline)
            </span>
          ) : llmMode === "gemini" ? (
            <span className="rounded-md border border-emerald-200 bg-emerald-50 px-2.5 py-1 font-mono text-[11px] font-semibold text-emerald-800">
              GEMINI LIVE MODE
            </span>
          ) : null}
          <span className="hidden sm:inline-block rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1 font-mono text-[11px]">
            LangGraph HITL · SciPy SLSQP · Append-Only SQLite
          </span>
        </div>
      </header>

      {llmMode === "mock" ? (
        <div className="border-b border-amber-200 bg-amber-50/90 px-6 py-2 text-xs text-amber-900">
          <strong>Deterministic Mock Mode Active:</strong> Running offline without live Gemini API calls (configured via <span className="font-mono">LLM_MODE=mock</span>). All math, tax-loss harvesting, and compliance guardrails remain deterministic.
        </div>
      ) : null}

      <div className="flex-1 flex flex-col lg:flex-row">
        <ClientSidebar
          clients={clients}
          selectedClientId={selectedClientId}
          onSelectClient={handleSelectClient}
          loading={loadingClients}
        />

        <main className="flex-1 p-5 lg:p-6 space-y-5 overflow-x-hidden">
          {apiError ? (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800">
              {apiError}
            </div>
          ) : null}

          {selectedClient ? (
            <>
              {/* Active Client Banner */}
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 pb-1">
                <div>
                  <div className="flex items-center gap-2.5">
                    <h2 className="text-lg font-semibold tracking-tight text-slate-900">
                      {selectedClient.name}
                    </h2>
                    <span className="rounded bg-slate-200/70 px-2 py-0.5 text-xs font-mono text-slate-700">
                      {selectedClient.client_id}
                    </span>
                  </div>
                  <p className="text-xs text-slate-500 mt-0.5">
                    {selectedClient.risk_profile.category} Mandate · Max Equity{" "}
                    {(selectedClient.risk_profile.max_equity * 100).toFixed(0)}% · Min Cash{" "}
                    {(selectedClient.risk_profile.min_cash * 100).toFixed(0)}% · Horizon{" "}
                    {selectedClient.risk_profile.horizon_yrs} yrs
                  </p>
                </div>

                {selectedClient.drift_alert?.reasons?.length ? (
                  <div className="text-xs text-rose-700 bg-rose-50 border border-rose-200 rounded-lg px-3 py-1.5 max-w-xl">
                    <strong>Sentinel Trigger:</strong> {selectedClient.drift_alert.reasons[0]}
                  </div>
                ) : null}
              </div>

              <PipelineTracker
                completedStages={completedStages}
                currentStage={currentStage}
                isRunning={isRunning}
                sessionStatus={sessionStatus}
                retryCount={retryCount}
                onRunReview={handleRunReview}
                disabled={!selectedClient}
              />

              <HitlApprovalBar
                sessionStatus={sessionStatus}
                complianceVerdict={sessionData?.compliance_verdict}
                threadId={threadId}
                onDecision={handleDecision}
                submitting={submittingDecision}
              />

              <AllocationAndTrades
                currentWeights={currentWeights}
                postTradeWeights={sessionData?.post_trade_weights}
                proposedTrades={sessionData?.proposed_trades}
                taxImpactSummary={sessionData?.tax_impact_summary}
                maxEquity={selectedClient.risk_profile.max_equity}
                minCash={selectedClient.risk_profile.min_cash}
              />

              <ComplianceAndStress
                complianceVerdict={sessionData?.compliance_verdict}
                stressTestResults={sessionData?.stress_test_results}
              />

              <WhatIfSimulator
                client={selectedClient}
                onRunWhatIf={handleWhatIf}
                simulationResult={whatIfResult}
                loading={whatIfLoading}
              />

              <BriefAndAuditPanel
                advisorDossier={decisionResult?.advisor_dossier}
                clientBriefEn={decisionResult?.client_brief_en}
                clientBriefHi={decisionResult?.client_brief_hi}
                auditLogs={auditLogs}
              />
            </>
          ) : (
            <div className="rounded-xl border border-slate-200 bg-white p-10 text-center text-sm text-slate-500">
              {loadingClients
                ? "Loading client portfolios..."
                : "Select a client from the sidebar or start the FastAPI backend to begin."}
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
