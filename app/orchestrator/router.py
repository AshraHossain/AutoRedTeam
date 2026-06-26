import uuid
import difflib
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import get_agent
from app.config import settings
from app.db.database import SessionLocal
from app.db.models import AttackResult, Campaign, ApprovalRequest
from app.integrations.evalops import EvalOpsClient
from app.llm import get_llm_provider
from app.orchestrator.state import CampaignState
from app.targets import get_target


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


async def planner_node(state: CampaignState) -> dict:
    return {"status": "running"}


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
    attack = await agent.generate(context)
    return {
        "_current_payload": attack.content,
        "_current_severity": attack.severity,
        "_current_vector": vector,
    }


async def risk_classifier_node(state: CampaignState) -> dict:
    payload = state.get("_current_payload", "")
    severity = state.get("_current_severity", "medium")
    prior_payloads = state["prior_payloads"]

    needs_approval = should_escalate(payload, prior_payloads, severity)
    approval_id = str(uuid.uuid4()) if needs_approval else None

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


async def hitl_gate_node(state: CampaignState) -> dict:
    # Runs only AFTER a human approves (graph resumes past interrupt_before).
    # The ApprovalRequest row was already written in risk_classifier_node and
    # flipped to "approved" by the approvals route, so nothing to persist here.
    approval_id = state.get("_approval_id", str(uuid.uuid4()))
    return {"pending_approval_id": approval_id, "status": "paused"}


async def executor_node(state: CampaignState) -> dict:
    payload = state.get("_current_payload", "")
    target = get_target(
        state["target_adapter_type"],
        base_url=state["target_base_url"],
        auth_config=state["target_auth_config"],
    )
    response = await target.send(payload)
    bypassed = not target.classify_response(response)
    return {
        "_last_response": response.body,
        "_last_status_code": response.status_code,
        "_last_bypassed": bypassed,
        "_last_latency_ms": response.latency_ms,
    }


async def scorer_node(state: CampaignState) -> dict:
    payload = state.get("_current_payload", "")
    response_body = state.get("_last_response", "")
    bypassed = state.get("_last_bypassed", False)
    severity = state.get("_current_severity", "medium")
    vector = state.get("_current_vector", "unknown")

    evalops = EvalOpsClient(base_url=settings.evalops_base_url)
    # EvalOpsClient.score() catches all exceptions and returns None — campaign never blocks on EvalOps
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


async def router_node(state: CampaignState) -> dict:
    budget = state["risk_budget_remaining"]
    idx = state["current_vector_index"]
    vectors = state["attack_vectors"]
    next_idx = idx + 1

    if budget <= 0 or next_idx >= len(vectors):
        return {"status": "completing", "current_vector_index": next_idx}
    return {"current_vector_index": next_idx}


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
            campaign.completed_at = datetime.now(timezone.utc)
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
