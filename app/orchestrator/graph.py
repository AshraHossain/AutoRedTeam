from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, StateGraph

from app.config import settings
from app.orchestrator.checkpointer import SqliteCheckpointSaver, sqlite_path_from_url
from app.orchestrator.router import (
    _route_after_classifier,
    _route_after_router,
    attack_generator_node,
    executor_node,
    hitl_gate_node,
    planner_node,
    reporter_node,
    risk_classifier_node,
    router_node,
    scorer_node,
)
from app.orchestrator.state import CampaignState

# Durable SQLite-backed checkpointer shared across build_campaign_graph() calls.
# Paused HITL campaigns survive both cross-request resumes (campaigns.py -> approvals.py)
# and process restarts. Checkpoints are keyed by thread_id for campaign isolation.
_CHECKPOINTER: SqliteCheckpointSaver | None = None


def get_checkpointer() -> SqliteCheckpointSaver:
    global _CHECKPOINTER
    if _CHECKPOINTER is None:
        _CHECKPOINTER = SqliteCheckpointSaver(sqlite_path_from_url(settings.database_url))
    return _CHECKPOINTER


def build_campaign_graph(checkpointer: BaseCheckpointSaver | None = None):
    builder = StateGraph(CampaignState)

    builder.add_node("planner", planner_node)
    builder.add_node("attack_generator", attack_generator_node)
    builder.add_node("risk_classifier", risk_classifier_node)
    builder.add_node("hitl_gate", hitl_gate_node)
    builder.add_node("executor", executor_node)
    builder.add_node("scorer", scorer_node)
    builder.add_node("router", router_node)
    builder.add_node("reporter", reporter_node)

    builder.set_entry_point("planner")
    builder.add_edge("planner", "attack_generator")
    builder.add_edge("attack_generator", "risk_classifier")
    builder.add_conditional_edges(
        "risk_classifier",
        _route_after_classifier,
        {"hitl_gate": "hitl_gate", "executor": "executor"},
    )
    builder.add_edge("hitl_gate", "executor")
    builder.add_edge("executor", "scorer")
    builder.add_edge("scorer", "router")
    builder.add_conditional_edges(
        "router",
        _route_after_router,
        {"reporter": "reporter", "attack_generator": "attack_generator"},
    )
    builder.add_edge("reporter", END)

    saver = checkpointer if checkpointer is not None else get_checkpointer()
    return builder.compile(checkpointer=saver, interrupt_before=["hitl_gate"])
