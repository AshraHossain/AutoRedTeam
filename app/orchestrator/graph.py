from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver

from app.orchestrator.state import CampaignState
from app.orchestrator.router import (
    planner_node,
    attack_generator_node,
    risk_classifier_node,
    hitl_gate_node,
    executor_node,
    scorer_node,
    router_node,
    reporter_node,
    _route_after_classifier,
    _route_after_router,
)


# Single process-wide checkpointer. The campaign is fired in campaigns.py and
# later resumed in approvals.py — two separate build_campaign_graph() calls.
# If each built its own MemorySaver, the resume (ainvoke(None)) would find no
# checkpoint for the thread_id and raise EmptyInputError. Sharing one saver
# keeps the paused HITL state reachable across requests within the process.
# (Checkpoints are keyed by thread_id, so concurrent campaigns stay isolated.)
_CHECKPOINTER = MemorySaver()


def build_campaign_graph():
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

    return builder.compile(checkpointer=_CHECKPOINTER, interrupt_before=["hitl_gate"])
