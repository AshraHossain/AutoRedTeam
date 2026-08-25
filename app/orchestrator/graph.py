from contextlib import asynccontextmanager

import aiosqlite
from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.config import settings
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


# Campaign checkpoints persist to a SQLite file (settings.checkpoint_db_path) via
# LangGraph's AsyncSqliteSaver. The campaign is fired in campaigns.py and later
# resumed in approvals.py — two separate build_campaign_graph() calls, possibly
# across a service restart. Because the checkpoint lives on disk (not in process
# memory), a HITL-paused campaign survives a restart: the resume reads the last
# checkpoint from the file. Checkpoints are keyed by thread_id, so concurrent
# campaigns stay isolated.
#
# AsyncSqliteSaver binds to the running event loop and owns an aiosqlite
# connection, so it can't be a module-level singleton. Production handlers open
# one per operation via checkpoint_saver() (which closes it on exit). Callers
# that don't need cross-restart durability (tests, one-shot runs) get a leak-free
# in-memory MemorySaver by default — no open file handle, no lock contention.


@asynccontextmanager
async def checkpoint_saver():
    """Yield a durable checkpointer bound to the checkpoint file, closing it on exit.

    Use in request/task handlers so each campaign fire or resume opens and closes
    its own connection — no leaked aiosqlite connections across a long-running
    server. The durable state is the file, shared across all connections, so a
    HITL-paused campaign resumes even after a service restart.
    """
    conn = await aiosqlite.connect(settings.checkpoint_db_path)
    try:
        saver = AsyncSqliteSaver(conn)
        await saver.setup()
        yield saver
    finally:
        await conn.close()


async def build_campaign_graph(checkpointer=None):
    """Compile the campaign graph.

    Pass a `checkpointer` (e.g. from `checkpoint_saver()`) for durable, restart-safe
    persistence. Omit it and an in-memory MemorySaver is used — leak-free and fine
    when cross-restart durability isn't needed.
    """
    if checkpointer is None:
        checkpointer = MemorySaver()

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

    return builder.compile(checkpointer=checkpointer, interrupt_before=["hitl_gate"])
