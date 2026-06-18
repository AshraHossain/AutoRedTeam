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

    checkpointer = MemorySaver()
    return builder.compile(checkpointer=checkpointer, interrupt_before=["hitl_gate"])
