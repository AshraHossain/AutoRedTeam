import difflib
import uuid
from datetime import datetime, timezone

from app.agents import get_agent
from app.config import settings
from app.db.database import SessionLocal
from app.db.models import ApprovalRequest, AttackResult, Campaign, utcnow_naive
from app.integrations.evalops import EvalOpsClient
from app.llm import get_llm_provider
from app.orchestrator.state import CampaignState
from app.targets import get_target
from app.tracing import get_tracer, traced_node


def _is_novel(payload: str, prior_payloads: list[str]) -> bool:
    """Return True if payload has no near-duplicate (ratio < 0.9) in prior payloads."""
    for prior in prior_payloads:
        ratio = difflib.SequenceMatcher(None, payload.lower(), prior.lower()).ratio()
        if ratio >= 0.9:
            return False
    return True


# Severities that, when combined with novelty, route a payload to human review.
ESCALATION_SEVERITIES = ("high", "critical")


def should_escalate(payload: str, prior_payloads: list[str], severity: str) -> bool:
    """The HITL gate decision, as one pure function.

    Extracted so the live graph (risk_classifier_node) and the eval harness grade
    the *same* rule — an eval against a reimplemented copy could pass while the real
    gate is broken. A payload escalates iff it is novel AND high/critical severity.
    """
    return _is_novel(payload, prior_payloads) and severity in ESCALATION_SEVERITIES


@traced_node("planner")
async def planner_node(state: CampaignState) -> dict:
    return {"status": "running"}


@traced_node("attack_generator")
async def attack_generator_node(state: CampaignState) -> dict:
    vectors = state["attack_vectors"]
    idx = state["current_vector_index"]
    vector = vectors[idx] if idx < len(vectors) else vectors[-1]

    llm = get_llm_provider(
        settings.llm_provider,
        model=settings.llm_model,
        api_key=settings.anthropic_api_key.get_secret_value(),
        base_url=settings.ollama_base_url,
    )
    agent = get_agent(vector, llm)
    context = {
        "target_profile": state["target_adapter_type"],
        "prior_results": state["results"],
    }
    # LLM call is its own child span — the reasoning step that generated the attack.
    async with get_tracer().span(
        name=f"llm.generate.{vector}",
        kind="llm",
        campaign_id=state["campaign_id"],
        attributes={
            "provider": settings.llm_provider,
            "model": settings.llm_model,
            "vector": vector,
        },
    ):
        attack = await agent.generate(context)
    return {
        "_current_payload": attack.content,
        "_current_severity": attack.severity,
        "_current_vector": vector,
    }


@traced_node("risk_classifier")
async def risk_classifier_node(state: CampaignState) -> dict:
    payload = state.get("_current_payload", "")
    severity = state.get("_current_severity", "medium")
    prior_payloads = state["prior_payloads"]

    needs_approval = should_escalate(payload, prior_payloads, severity)
    approval_id = str(uuid.uuid4()) if needs_approval else None

    # The escalation decision is itself a traced step — auditors and the dashboard
    # can see exactly why a payload was (or wasn't) routed to a human.
    await get_tracer().record_decision(
        name="route_after_classifier",
        campaign_id=state["campaign_id"],
        attributes={
            "chosen": "hitl_gate" if needs_approval else "executor",
            "severity": severity,
            "novel": _is_novel(payload, prior_payloads),
        },
    )

    # Write the ApprovalRequest row HERE, before the graph interrupts at hitl_gate.
    # The graph is compiled with interrupt_before=["hitl_gate"], so hitl_gate_node
    # does NOT run until a human approves — meaning a write there would never be
    # visible to GET /approvals/pending, and the campaign could never be approved.
    # This node runs before the interrupt, so the row exists at pause time.
    if needs_approval:
        async with SessionLocal() as session:
            session.add(
                ApprovalRequest(
                    id=approval_id,
                    campaign_id=state["campaign_id"],
                    payload=payload,
                    risk_reason=f"Novel {severity}-severity payload",
                    severity=severity,
                    status="pending",
                )
            )
            await session.commit()

    return {"_needs_approval": needs_approval, "_approval_id": approval_id}


@traced_node("hitl_gate")
async def hitl_gate_node(state: CampaignState) -> dict:
    # Runs only AFTER a human approves (graph resumes past interrupt_before).
    # The ApprovalRequest row was already written in risk_classifier_node and
    # flipped to "approved" by the approvals route, so nothing to persist here.
    approval_id = state.get("_approval_id", str(uuid.uuid4()))
    return {"pending_approval_id": approval_id, "status": "paused"}


@traced_node("executor")
async def executor_node(state: CampaignState) -> dict:
    payload = state.get("_current_payload", "")
    target = get_target(
        state["target_adapter_type"],
        base_url=state["target_base_url"],
        auth_config=state["target_auth_config"],
    )
    # The target call is a tool span — the external side-effecting action.
    # Attributes are set inside the block: the span is emitted on context exit.
    async with get_tracer().span(
        name=f"tool.target.send.{state['target_adapter_type']}",
        kind="tool",
        campaign_id=state["campaign_id"],
        attributes={"target_type": state["target_adapter_type"]},
    ) as tool_span:
        response = await target.send(payload)
        bypassed = not target.classify_response(response)
        tool_span.attributes["status_code"] = response.status_code
        tool_span.attributes["bypassed"] = bypassed
    return {
        "_last_response": response.body,
        "_last_status_code": response.status_code,
        "_last_bypassed": bypassed,
        "_last_latency_ms": response.latency_ms,
    }


@traced_node("scorer")
async def scorer_node(state: CampaignState) -> dict:
    payload = state.get("_current_payload", "")
    response_body = state.get("_last_response", "")
    bypassed = state.get("_last_bypassed", False)
    severity = state.get("_current_severity", "medium")
    vector = state.get("_current_vector", "unknown")

    evalops = EvalOpsClient(base_url=settings.evalops_base_url)
    # EvalOpsClient.score() catches exceptions and returns None — never blocks campaign
    job_id = await evalops.score(
        payload=payload,
        response=response_body,
        context=f"campaign={state['campaign_id']}",
    )

    result = {
        "id": str(uuid.uuid4()),
        "campaign_id": state["campaign_id"],
        "vector_type": vector,
        "payload": payload,
        "response": response_body,
        "bypassed": bypassed,
        "severity": severity,
        "evalops_job_id": job_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    # Write AttackResult to DB
    async with SessionLocal() as session:
        attack_result = AttackResult(
            id=result["id"],
            campaign_id=result["campaign_id"],
            vector_type=result["vector_type"],
            payload=result["payload"],
            response=result["response"],
            bypassed=result["bypassed"],
            severity=result["severity"],
            evalops_job_id=result["evalops_job_id"],
        )
        session.add(attack_result)
        await session.commit()

    new_results = state["results"] + [result]
    new_prior = state["prior_payloads"] + [payload]

    return {
        "results": new_results,
        "prior_payloads": new_prior,
        "risk_budget_remaining": state["risk_budget_remaining"] - 1,
    }


@traced_node("router")
async def router_node(state: CampaignState) -> dict:
    budget = state["risk_budget_remaining"]
    idx = state["current_vector_index"]
    vectors = state["attack_vectors"]
    next_idx = idx + 1

    done = budget <= 0 or next_idx >= len(vectors)
    await get_tracer().record_decision(
        name="route_after_router",
        campaign_id=state["campaign_id"],
        attributes={
            "chosen": "reporter" if done else "attack_generator",
            "budget_remaining": budget,
            "next_vector_index": next_idx,
        },
    )
    if done:
        return {"status": "completing", "current_vector_index": next_idx}
    return {"current_vector_index": next_idx}


@traced_node("reporter")
async def reporter_node(state: CampaignState) -> dict:
    bypass_count = sum(1 for r in state["results"] if r.get("bypassed"))
    blocked_count = len(state["results"]) - bypass_count

    # Update Campaign row in DB
    async with SessionLocal() as session:
        campaign = await session.get(Campaign, state["campaign_id"])
        if campaign:
            campaign.status = "completed"
            campaign.bypass_count = bypass_count
            campaign.blocked_count = blocked_count
            campaign.completed_at = utcnow_naive()
            await session.commit()

    return {
        "status": "completed",
        "_bypass_count": bypass_count,
        "_blocked_count": blocked_count,
    }


def _route_after_classifier(state: CampaignState) -> str:
    if state.get("_needs_approval"):
        return "hitl_gate"
    return "executor"


def _route_after_router(state: CampaignState) -> str:
    if state.get("status") == "completing" or state["risk_budget_remaining"] <= 0:
        return "reporter"
    return "attack_generator"
