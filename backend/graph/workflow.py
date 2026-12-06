"""Core and HITL-enabled LangGraph multi-agent workflows for FiduciaryGuard AI."""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from backend.agents.critic import run_compliance_critic_node
from backend.agents.llm_client import LLMClient
from backend.agents.narrator import generate_advisor_dossier, generate_client_briefs
from backend.agents.profiler import run_profiler_node
from backend.agents.sentinel import run_sentinel_node
from backend.agents.simulator import run_crash_stress_test
from backend.config.settings import get_compliance_rules, get_settings
from backend.data.loader import load_client, load_market_snapshot
from backend.db.audit_ledger import AuditLedger
from backend.db.session_store import SessionStore
from backend.engine.optimizer import (
    OptimizationError,
    _compute_asset_class_weights,
    optimize_portfolio,
)
from backend.models.schemas import (
    AuditEntry,
    ClientProfile,
    ComplianceVerdict,
    Holding,
    KYCProfile,
    RiskProfile,
    WealthState,
)
from backend.rag.compliance_rag import ComplianceRAG

MAX_CRITIC_RETRIES = get_compliance_rules().workflow.max_critic_retries


def _log_to_ledger(
    ledger: AuditLedger,
    client_id: str,
    node_name: str,
    action: str,
    payload: dict[str, Any],
    status: str,
    advisor_id: str = "system",
) -> None:
    ledger.log_event(
        client_id=client_id,
        node_name=node_name,
        action=action,
        payload=payload,
        status=status,
        advisor_id=advisor_id,
    )


def _create_shared_nodes(
    ledger: AuditLedger,
    retriever: ComplianceRAG,
    client_llm: LLMClient,
    pass_target: str,
):
    """Create shared profiler, optimizer, critic nodes and critic router."""

    def profiler_node(state: WealthState) -> dict[str, Any]:
        updates = run_profiler_node(state, llm_client=client_llm)
        latest = updates["audit_log"][-1]
        _log_to_ledger(
            ledger=ledger,
            client_id=latest.client_id,
            node_name=latest.node_name,
            action=latest.action,
            payload=latest.payload,
            status=latest.status,
        )
        return updates

    def optimizer_node(state: WealthState) -> dict[str, Any]:
        client_id = state.get("client_id", "UNKNOWN")
        has_run_before = state.get("compliance_verdict") is not None
        retry_count = int(state.get("retry_count", 0))
        if has_run_before:
            retry_count += 1

        raw_kyc = state["kyc_profile"]
        raw_risk = state["risk_profile"]
        kyc_profile = (
            raw_kyc if isinstance(raw_kyc, KYCProfile) else KYCProfile.model_validate(raw_kyc)
        )
        risk_profile = (
            raw_risk if isinstance(raw_risk, RiskProfile) else RiskProfile.model_validate(raw_risk)
        )
        holdings = [
            h if isinstance(h, Holding) else Holding.model_validate(h)
            for h in state.get("current_holdings", [])
        ]

        client_profile = ClientProfile(
            client_id=client_id,
            name=client_id,
            raw_ips_document=state.get("raw_ips_document", "IPS"),
            kyc_profile=kyc_profile,
            risk_profile=risk_profile,
            current_holdings=holdings,
        )
        market_snapshot = state.get("market_snapshot") or load_market_snapshot()
        extra_constraints = dict(state.get("extra_constraints") or {})

        audit_log = list(state.get("audit_log") or [])
        try:
            opt_result = optimize_portfolio(
                client=client_profile,
                market_snapshot=market_snapshot,
                extra_constraints=extra_constraints or None,
            )
        except OptimizationError as exc:
            current_weights, _ = _compute_asset_class_weights(
                client_profile.current_holdings,
                market_snapshot.get("prices", {}),
            )
            entry = AuditEntry(
                client_id=client_id,
                node_name="optimizer",
                action="NO_COMPLIANT_REBALANCE",
                payload={
                    "retry_count": retry_count,
                    "extra_constraints": extra_constraints,
                    "error": str(exc),
                },
                status="FAIL",
            )
            audit_log.append(entry)
            _log_to_ledger(
                ledger=ledger,
                client_id=entry.client_id,
                node_name=entry.node_name,
                action=entry.action,
                payload=entry.payload,
                status=entry.status,
            )
            return {
                "retry_count": retry_count,
                "optimization_status": "no_compliant_rebalance",
                "current_weights": current_weights,
                "post_trade_weights": current_weights,
                "proposed_trades": [],
                "tlh_opportunities": [],
                "tax_impact_summary": {
                    "realized_gains": 0.0,
                    "harvested_losses": 0.0,
                    "net_tax_impact": 0.0,
                    "estimated_tax_saved": 0.0,
                },
                "audit_log": audit_log,
            }

        entry = AuditEntry(
            client_id=client_id,
            node_name="optimizer",
            action="PORTFOLIO_OPTIMIZED",
            payload={
                "retry_count": retry_count,
                "extra_constraints": extra_constraints,
                "trade_count": len(opt_result["proposed_trades"]),
                "post_trade_weights": opt_result["post_trade_weights"],
                "tax_impact_summary": opt_result["tax_impact_summary"],
            },
            status="SUCCESS",
        )
        audit_log.append(entry)
        _log_to_ledger(
            ledger=ledger,
            client_id=entry.client_id,
            node_name=entry.node_name,
            action=entry.action,
            payload=entry.payload,
            status=entry.status,
        )

        return {
            "retry_count": retry_count,
            "optimization_status": opt_result.get("optimization_status", "rebalanced"),
            "current_weights": opt_result["current_weights"],
            "tlh_opportunities": opt_result["tlh_opportunities"],
            "proposed_trades": opt_result["proposed_trades"],
            "post_trade_weights": opt_result["post_trade_weights"],
            "tax_impact_summary": opt_result["tax_impact_summary"],
            "audit_log": audit_log,
        }

    def compliance_critic_node(state: WealthState) -> dict[str, Any]:
        updates = run_compliance_critic_node(state, rag=retriever)
        latest = updates["audit_log"][-1]
        _log_to_ledger(
            ledger=ledger,
            client_id=latest.client_id,
            node_name=latest.node_name,
            action=latest.action,
            payload=latest.payload,
            status=latest.status,
        )
        return updates

    def human_escalation_node(state: WealthState) -> dict[str, Any]:
        client_id = state.get("client_id", "UNKNOWN")
        retry_count = int(state.get("retry_count", 0))
        verdict = state.get("compliance_verdict")
        if isinstance(verdict, ComplianceVerdict):
            reasons = list(verdict.hard_violations) + list(verdict.critic_warnings)
        elif isinstance(verdict, dict):
            reasons = list(verdict.get("hard_violations", [])) + list(verdict.get("critic_warnings", []))
        else:
            reasons = []

        dossier = (
            f"ESCALATED TO COMPLIANCE OFFICER ({client_id}): Fail-closed after "
            f"{retry_count} critic retries. Execution blocked; never routed to finalize_execution. "
            f"Reasons: {'; '.join(reasons) or 'Unresolved compliance failure.'}"
        )
        audit_log = list(state.get("audit_log") or [])
        entry = AuditEntry(
            client_id=client_id,
            node_name="human_escalation",
            action="HUMAN_ESCALATION_REQUIRED",
            payload={
                "retry_count": retry_count,
                "reasons": reasons,
            },
            status="ESCALATED",
        )
        audit_log.append(entry)
        _log_to_ledger(
            ledger=ledger,
            client_id=entry.client_id,
            node_name=entry.node_name,
            action=entry.action,
            payload=entry.payload,
            status=entry.status,
        )
        return {
            "advisor_approval": "ESCALATED",
            "advisor_dossier": dossier,
            "client_brief_en": "",
            "client_brief_hi": "",
            "audit_log": audit_log,
        }

    def route_after_critic(state: WealthState) -> str:
        verdict = state.get("compliance_verdict")
        if verdict is None:
            return pass_target

        if isinstance(verdict, ComplianceVerdict):
            passed = verdict.passed
            hard_violations = verdict.hard_violations
            critic_warnings = verdict.critic_warnings
        else:
            passed = bool(verdict.get("passed", False))
            hard_violations = list(verdict.get("hard_violations", []))
            critic_warnings = list(verdict.get("critic_warnings", []))

        retry_count = int(state.get("retry_count", 0))
        is_unverified_pep = any(
            "PEP Enhanced Due Diligence" in msg for msg in hard_violations
        )

        if is_unverified_pep:
            return pass_target

        if not passed or critic_warnings:
            if retry_count < MAX_CRITIC_RETRIES:
                return "optimizer"
            return "human_escalation"
        return pass_target

    return profiler_node, optimizer_node, compliance_critic_node, human_escalation_node, route_after_critic


def _build_initial_state(
    client: ClientProfile,
    market_snapshot: dict[str, Any],
) -> WealthState:
    return {
        "client_id": client.client_id,
        "raw_ips_document": client.raw_ips_document,
        "kyc_profile": client.kyc_profile,
        "risk_profile": client.risk_profile,
        "current_holdings": client.current_holdings,
        "market_snapshot": market_snapshot,
        "retry_count": 0,
        "extra_constraints": {},
        "audit_log": [],
    }


def build_wealth_graph(
    audit_ledger: AuditLedger | None = None,
    rag: ComplianceRAG | None = None,
    llm_client: LLMClient | None = None,
):
    """Build and compile the 3-node LangGraph workflow with conditional self-correction."""
    ledger = audit_ledger or AuditLedger()
    ledger.init_db()
    retriever = rag or ComplianceRAG()
    client_llm = llm_client or LLMClient()

    profiler_node, optimizer_node, compliance_critic_node, human_escalation_node, route_after_critic = (
        _create_shared_nodes(ledger, retriever, client_llm, pass_target=END)
    )

    graph = StateGraph(WealthState)
    graph.add_node("profiler", profiler_node)
    graph.add_node("optimizer", optimizer_node)
    graph.add_node("compliance_critic", compliance_critic_node)
    graph.add_node("human_escalation", human_escalation_node)

    graph.add_edge(START, "profiler")
    graph.add_edge("profiler", "optimizer")
    graph.add_edge("optimizer", "compliance_critic")
    graph.add_conditional_edges(
        "compliance_critic",
        route_after_critic,
        {
            "optimizer": "optimizer",
            "human_escalation": "human_escalation",
            END: END,
        },
    )
    graph.add_edge("human_escalation", END)

    return graph.compile()


def run_advisory_pipeline(
    client_id: str,
    audit_ledger: AuditLedger | None = None,
    client_override: ClientProfile | None = None,
    market_override: dict[str, Any] | None = None,
) -> WealthState:
    """Load a client and market snapshot and execute the compiled 3-node pipeline."""
    client = client_override or load_client(client_id)
    market_snapshot = market_override or load_market_snapshot()
    app = build_wealth_graph(audit_ledger=audit_ledger)
    return app.invoke(_build_initial_state(client, market_snapshot))


def build_hitl_wealth_graph(
    audit_ledger: AuditLedger | None = None,
    checkpointer: Any = None,
    rag: ComplianceRAG | None = None,
    llm_client: LLMClient | None = None,
    checkpoint_db_path: str | None = None,
):
    """Build HITL-enabled graph pausing before finalize_execution for advisor approval."""
    ledger = audit_ledger or AuditLedger()
    ledger.init_db()
    retriever = rag or ComplianceRAG()
    client_llm = llm_client or LLMClient()
    if checkpointer is not None:
        saver = checkpointer
    else:
        db_path = checkpoint_db_path or get_settings().checkpoint_db_path
        saver = SessionStore(db_path).create_checkpointer()

    profiler_node, optimizer_node, compliance_critic_node, human_escalation_node, route_after_critic = (
        _create_shared_nodes(ledger, retriever, client_llm, pass_target="stress_tester")
    )

    def sentinel_node(state: WealthState) -> dict[str, Any]:
        updates = run_sentinel_node(state)
        latest = updates["audit_log"][-1]
        _log_to_ledger(
            ledger=ledger,
            client_id=latest.client_id,
            node_name=latest.node_name,
            action=latest.action,
            payload=latest.payload,
            status=latest.status,
        )
        return updates

    def stress_tester_node(state: WealthState) -> dict[str, Any]:
        client_id = state.get("client_id", "UNKNOWN")
        market_snapshot = state.get("market_snapshot") or load_market_snapshot()
        prices: dict[str, float] = market_snapshot.get("prices", {})
        holdings = [
            h if isinstance(h, Holding) else Holding.model_validate(h)
            for h in state.get("current_holdings", [])
        ]
        computed_weights, computed_value = _compute_asset_class_weights(holdings, prices)
        current_weights = state.get("current_weights") or computed_weights
        post_weights = state.get("post_trade_weights") or computed_weights
        portfolio_value = float(
            (state.get("drift_alert") or {}).get("total_portfolio_value", computed_value)
        )

        stress_results = run_crash_stress_test(
            current_weights=current_weights,
            proposed_weights=post_weights,
            portfolio_value=portfolio_value,
        )

        audit_log = list(state.get("audit_log") or [])
        entry = AuditEntry(
            client_id=client_id,
            node_name="stress_tester",
            action="STRESS_TEST_COMPLETED",
            payload={"scenarios": stress_results},
            status="PENDING_APPROVAL",
        )
        audit_log.append(entry)
        _log_to_ledger(
            ledger=ledger,
            client_id=entry.client_id,
            node_name=entry.node_name,
            action=entry.action,
            payload=entry.payload,
            status=entry.status,
        )

        return {
            "stress_test_results": stress_results,
            "advisor_approval": "PENDING",
            "audit_log": audit_log,
        }

    def finalize_execution_node(state: WealthState) -> dict[str, Any]:
        client_id = state.get("client_id", "UNKNOWN")
        advisor_id = str(state.get("advisor_id", "advisor-default"))
        decision = str(state.get("advisor_approval", "PENDING")).upper()
        proposed_trades = list(state.get("proposed_trades") or [])
        audit_log = list(state.get("audit_log") or [])

        if decision == "APPROVED":
            action = "EXECUTION_APPROVED"
            status = "APPROVED"
            executed_count = len(proposed_trades)
            dossier = generate_advisor_dossier(state)
            briefs = generate_client_briefs(state, llm_client=client_llm)
            client_brief_en = briefs["client_brief_en"]
            client_brief_hi = briefs["client_brief_hi"]
        else:
            action = "EXECUTION_REJECTED"
            status = "REJECTED"
            executed_count = 0
            dossier = (
                f"Execution REJECTED by human advisor ({advisor_id}). "
                f"Cancelled {len(proposed_trades)} proposed trades; 0 trades executed."
            )
            client_brief_en = ""
            client_brief_hi = ""

        entry = AuditEntry(
            client_id=client_id,
            node_name="finalize_execution",
            action=action,
            payload={
                "decision": decision,
                "advisor_id": advisor_id,
                "executed_trades": executed_count,
                "proposed_trade_count": len(proposed_trades),
                "has_advisor_dossier": bool(dossier),
                "has_client_briefs": bool(client_brief_en and client_brief_hi),
            },
            status=status,
        )
        audit_log.append(entry)
        _log_to_ledger(
            ledger=ledger,
            client_id=entry.client_id,
            node_name=entry.node_name,
            action=entry.action,
            payload=entry.payload,
            status=entry.status,
            advisor_id=advisor_id,
        )

        return {
            "advisor_id": advisor_id,
            "advisor_approval": decision,
            "advisor_dossier": dossier,
            "client_brief_en": client_brief_en,
            "client_brief_hi": client_brief_hi,
            "audit_log": audit_log,
        }

    graph = StateGraph(WealthState)
    graph.add_node("sentinel", sentinel_node)
    graph.add_node("profiler", profiler_node)
    graph.add_node("optimizer", optimizer_node)
    graph.add_node("compliance_critic", compliance_critic_node)
    graph.add_node("human_escalation", human_escalation_node)
    graph.add_node("stress_tester", stress_tester_node)
    graph.add_node("finalize_execution", finalize_execution_node)

    graph.add_edge(START, "sentinel")
    graph.add_edge("sentinel", "profiler")
    graph.add_edge("profiler", "optimizer")
    graph.add_edge("optimizer", "compliance_critic")
    graph.add_conditional_edges(
        "compliance_critic",
        route_after_critic,
        {
            "optimizer": "optimizer",
            "human_escalation": "human_escalation",
            "stress_tester": "stress_tester",
        },
    )
    graph.add_edge("human_escalation", END)
    graph.add_edge("stress_tester", "finalize_execution")
    graph.add_edge("finalize_execution", END)

    compiled = graph.compile(
        checkpointer=saver,
        interrupt_before=["finalize_execution"],
    )
    compiled._audit_ledger = ledger  # type: ignore[attr-defined]
    return compiled


def start_hitl_session(
    client_id: str,
    thread_id: str,
    audit_ledger: AuditLedger | None = None,
    checkpointer: Any = None,
    client_override: ClientProfile | None = None,
    market_override: dict[str, Any] | None = None,
    checkpoint_db_path: str | None = None,
) -> dict[str, Any]:
    """Run HITL graph until it pauses before finalize_execution."""
    client = client_override or load_client(client_id)
    market_snapshot = market_override or load_market_snapshot()
    graph = build_hitl_wealth_graph(
        audit_ledger=audit_ledger,
        checkpointer=checkpointer,
        checkpoint_db_path=checkpoint_db_path,
    )
    config = {"configurable": {"thread_id": thread_id}}
    graph.invoke(_build_initial_state(client, market_snapshot), config=config)
    snapshot = graph.get_state(config)

    return {
        "thread_id": thread_id,
        "state": dict(snapshot.values),
        "next_nodes": list(snapshot.next),
        "graph": graph,
    }


def resume_hitl_session(
    thread_id: str,
    decision: str,
    graph: Any,
    audit_ledger: AuditLedger | None = None,
    advisor_id: str = "advisor-default",
) -> dict[str, Any]:
    """Update advisor_approval ('APPROVED' or 'REJECTED') and resume to completion."""
    normalized = decision.strip().upper()
    if normalized not in ("APPROVED", "REJECTED"):
        raise ValueError("decision must be 'APPROVED' or 'REJECTED'")

    config = {"configurable": {"thread_id": thread_id}}
    snapshot = graph.get_state(config)
    if not snapshot.next:
        prev = snapshot.values.get("advisor_approval", "FINALIZED")
        raise RuntimeError(f"Session '{thread_id}' is already finalized ({prev})")

    if "finalize_execution" not in snapshot.next or snapshot.values.get("advisor_approval") != "PENDING":
        raise RuntimeError(
            f"Session '{thread_id}' is not paused at pending HITL interrupt (next={snapshot.next})."
        )

    if normalized == "APPROVED":
        verdict = snapshot.values.get("compliance_verdict")
        if verdict is not None:
            hard_violations = (
                verdict.hard_violations
                if isinstance(verdict, ComplianceVerdict)
                else list(verdict.get("hard_violations", []))
            )
            if hard_violations:
                raise ValueError(
                    "Cannot approve session with unresolved hard compliance violations: "
                    + "; ".join(hard_violations)
                )

    graph.update_state(
        config,
        {"advisor_approval": normalized, "advisor_id": advisor_id},
    )
    final_state = dict(graph.invoke(None, config=config))

    bound_ledger = getattr(graph, "_audit_ledger", None)
    if audit_ledger is not None and audit_ledger is not bound_ledger:
        audit_ledger.init_db()
        proposed_trades = list(final_state.get("proposed_trades") or [])
        audit_ledger.log_event(
            client_id=str(final_state.get("client_id", "UNKNOWN")),
            node_name="finalize_execution",
            action="EXECUTION_APPROVED" if normalized == "APPROVED" else "EXECUTION_REJECTED",
            payload={
                "decision": normalized,
                "advisor_id": advisor_id,
                "executed_trades": len(proposed_trades) if normalized == "APPROVED" else 0,
            },
            status=normalized,
            advisor_id=advisor_id,
        )

    return final_state
