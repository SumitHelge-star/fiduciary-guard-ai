"""FiduciaryGuard AI agent nodes and LLM client package."""

from backend.agents.critic import run_compliance_critic_node
from backend.agents.llm_client import LLMClient
from backend.agents.narrator import generate_advisor_dossier, generate_client_briefs
from backend.agents.profiler import run_profiler_node
from backend.agents.sentinel import evaluate_drift_and_news, run_sentinel_node
from backend.agents.simulator import run_crash_stress_test, run_what_if_simulation

__all__ = [
    "LLMClient",
    "evaluate_drift_and_news",
    "generate_advisor_dossier",
    "generate_client_briefs",
    "run_compliance_critic_node",
    "run_crash_stress_test",
    "run_profiler_node",
    "run_sentinel_node",
    "run_what_if_simulation",
]
