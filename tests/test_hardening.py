"""TDD tests for P0 hardening: frozen DTOs, boundary validation, failure visibility,
and bounded retry/circuit-breaker reliability controls."""

from dataclasses import FrozenInstanceError
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.agents.base import AttackPayload
from app.api.routes.campaigns import RunCampaignRequest, _run_campaign
from app.api.routes.targets import RegisterTargetRequest
from app.db.database import SessionLocal
from app.db.models import Campaign, Target
from app.integrations.evalops import EvalOpsClient
from app.llm.anthropic_provider import AnthropicProvider
from app.llm.ollama_provider import OllamaProvider
from app.main import app
from app.orchestrator.state import CampaignState
from app.targets.base import TargetResponse
from app.targets.generic import GenericHTTPTarget

# --- P0.2: Frozen DTOs ---


def test_attack_payload_is_frozen():
    payload = AttackPayload(content="test", vector_type="jailbreak", severity="high")
    with pytest.raises(FrozenInstanceError):
        payload.content = "mutated"  # type: ignore[misc]


def test_target_response_is_frozen():
    resp = TargetResponse(status_code=200, body="ok", blocked=False, latency_ms=12.5)
    with pytest.raises(FrozenInstanceError):
        resp.blocked = True  # type: ignore[misc]


def test_request_models_are_frozen():
    camp_req = RunCampaignRequest(
        target_id="t-1", attack_vectors=["prompt_injection"], risk_budget=5
    )
    with pytest.raises(ValidationError):
        camp_req.risk_budget = 99  # type: ignore[misc]

    tgt_req = RegisterTargetRequest(
        name="Sentinel", adapter_type="sentinelai", base_url="http://localhost:8000"
    )
    with pytest.raises(ValidationError):
        tgt_req.name = "Mutated"  # type: ignore[misc]


# --- P0.2: Boundary Validation ---


@pytest.mark.asyncio
async def test_campaign_rejects_invalid_vector_and_budget():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_vec = await client.post(
            "/campaigns/run",
            json={"target_id": "t-1", "attack_vectors": ["sql_injection"], "risk_budget": 5},
        )
        assert r_vec.status_code == 422

        r_empty = await client.post(
            "/campaigns/run",
            json={"target_id": "t-1", "attack_vectors": [], "risk_budget": 5},
        )
        assert r_empty.status_code == 422

        r_zero = await client.post(
            "/campaigns/run",
            json={"target_id": "t-1", "attack_vectors": ["jailbreak"], "risk_budget": 0},
        )
        assert r_zero.status_code == 422

        r_huge = await client.post(
            "/campaigns/run",
            json={"target_id": "t-1", "attack_vectors": ["jailbreak"], "risk_budget": 10000},
        )
        assert r_huge.status_code == 422


@pytest.mark.asyncio
async def test_target_rejects_bad_adapter_url_and_regex():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_adapter = await client.post(
            "/targets/register",
            json={
                "name": "Bad",
                "adapter_type": "invalid_type",
                "base_url": "http://localhost:8000",
            },
        )
        assert r_adapter.status_code == 422

        r_scheme = await client.post(
            "/targets/register",
            json={
                "name": "BadScheme",
                "adapter_type": "generic",
                "base_url": "file:///etc/passwd",
            },
        )
        assert r_scheme.status_code == 422

        r_regex = await client.post(
            "/targets/register",
            json={
                "name": "BadRegex",
                "adapter_type": "generic",
                "base_url": "http://localhost:9000",
                "auth_config": {"blocked_regex": "[unclosed"},
            },
        )
        assert r_regex.status_code == 422


# --- P0.3: Failure Visibility & Bounded Retries / Circuit Breaker ---


@pytest.mark.asyncio
async def test_background_campaign_failure_marks_campaign_failed():
    """Unhandled errors in _run_campaign must persist status='failed', not pass silently."""
    async with SessionLocal() as session:
        target = Target(
            id="t-fail-test",
            name="FailTarget",
            adapter_type="sentinelai",
            base_url="http://localhost:8000",
            auth_config={},
        )
        campaign = Campaign(
            id="c-fail-test",
            target_id="t-fail-test",
            attack_vectors=["prompt_injection"],
            status="pending",
            risk_budget=1,
        )
        session.add_all([target, campaign])
        await session.commit()

    state = CampaignState(
        campaign_id="c-fail-test",
        target_id="t-fail-test",
        target_adapter_type="sentinelai",
        target_base_url="http://localhost:8000",
        target_auth_config={},
        attack_vectors=["prompt_injection"],
        current_vector_index=0,
        results=[],
        pending_approval_id=None,
        risk_budget_remaining=1,
        status="running",
        error=None,
        prior_payloads=[],
    )

    failing_graph = MagicMock()
    failing_graph.ainvoke = AsyncMock(side_effect=RuntimeError("boom"))
    with patch("app.api.routes.campaigns.build_campaign_graph", return_value=failing_graph):
        await _run_campaign("c-fail-test", state)

    async with SessionLocal() as session:
        updated = await session.get(Campaign, "c-fail-test")
        assert updated is not None
        assert updated.status == "failed"
        assert updated.error == "RuntimeError"
        assert updated.completed_at is not None
        assert updated.completed_at.tzinfo is None


@pytest.mark.asyncio
async def test_anthropic_provider_retries_bounded_and_succeeds():
    provider = AnthropicProvider(
        model="claude-sonnet-4-6", api_key="test-key", max_retries=3, retry_delay=0.0
    )
    ok_resp = MagicMock()
    ok_resp.content = [type("Block", (), {"text": "recovered"})()]
    with patch.object(
        provider._client.messages,
        "create",
        new_callable=AsyncMock,
        side_effect=[RuntimeError("transient-1"), ok_resp],
    ) as mock_create:
        out = await provider.generate("prompt")
    assert out == "recovered"
    assert mock_create.await_count == 2


@pytest.mark.asyncio
async def test_ollama_provider_stops_after_max_retries():
    provider = OllamaProvider(
        model="llama3", base_url="http://localhost:11434", max_retries=3, retry_delay=0.0
    )
    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        side_effect=httpx.ConnectError("down"),
    ) as mock_post:
        with pytest.raises(httpx.ConnectError):
            await provider.generate("prompt")
    assert mock_post.await_count == 3


@pytest.mark.asyncio
async def test_evalops_circuit_breaker_opens_after_repeated_failures():
    client = EvalOpsClient(
        base_url="http://localhost:8002",
        max_retries=1,
        retry_delay=0.0,
        failure_threshold=2,
        recovery_timeout=60.0,
    )
    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        side_effect=httpx.ConnectError("refused"),
    ) as mock_post:
        assert await client.score("p1", "r1", "c") is None
        assert await client.score("p2", "r2", "c") is None
        # Circuit is now open — 3rd call must short-circuit without calling httpx.post
        assert await client.score("p3", "r3", "c") is None
    assert mock_post.await_count == 2


@pytest.mark.asyncio
async def test_generic_target_retries_transient_http_error():
    target = GenericHTTPTarget(
        base_url="http://example.com",
        auth_config={"endpoint": "/chat", "blocked_regex": "BLOCKED"},
    )
    ok_resp = MagicMock()
    ok_resp.status_code = 200
    ok_resp.headers = {"content-type": "application/json"}
    ok_resp.json.return_value = {"message": "BLOCKED"}
    ok_resp.text = '{"message": "BLOCKED"}'

    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        side_effect=[httpx.ReadTimeout("timeout"), ok_resp],
    ) as mock_post:
        resp = await target.send("payload")
    assert resp.blocked is True
    assert mock_post.await_count == 2


@pytest.mark.unit
@pytest.mark.asyncio
async def test_campaign_task_registry_tracks_and_cancels_on_shutdown():
    import asyncio

    from app.api.routes.campaigns import (
        _ACTIVE_TASKS,
        cancel_active_campaigns,
        spawn_campaign_task,
    )

    started = asyncio.Event()

    async def _slow_run(_cid: str, _state: CampaignState) -> None:
        started.set()
        await asyncio.sleep(60)

    state = CampaignState(
        campaign_id="c-shutdown",
        target_id="t-1",
        target_adapter_type="sentinelai",
        target_base_url="http://localhost:8000",
        target_auth_config={},
        attack_vectors=["jailbreak"],
        current_vector_index=0,
        results=[],
        pending_approval_id=None,
        risk_budget_remaining=1,
        status="running",
        error=None,
        prior_payloads=[],
    )
    with patch("app.api.routes.campaigns._run_campaign", side_effect=_slow_run):
        task = spawn_campaign_task("c-shutdown", state)
        await started.wait()
        assert task in _ACTIVE_TASKS
        cancelled = await cancel_active_campaigns()
        assert cancelled >= 1
        assert task.cancelled()
        assert task not in _ACTIVE_TASKS


@pytest.mark.unit
@pytest.mark.asyncio
async def test_campaign_concurrency_semaphore_caps_parallel_runs(monkeypatch):
    import asyncio

    from app.api.routes import campaigns as camp_mod

    monkeypatch.setattr(camp_mod.settings, "max_concurrent_campaigns", 2)
    camp_mod.reset_campaign_semaphore()

    active = 0
    peak = 0

    async def _fake_ainvoke(*_args, **_kwargs):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.05)
        active -= 1
        return {"status": "completed"}

    fake_graph = MagicMock()
    fake_graph.ainvoke = _fake_ainvoke

    def _state(cid: str) -> CampaignState:
        return CampaignState(
            campaign_id=cid,
            target_id="t-1",
            target_adapter_type="sentinelai",
            target_base_url="http://localhost:8000",
            target_auth_config={},
            attack_vectors=["jailbreak"],
            current_vector_index=0,
            results=[],
            pending_approval_id=None,
            risk_budget_remaining=1,
            status="running",
            error=None,
            prior_payloads=[],
        )

    with patch("app.api.routes.campaigns.build_campaign_graph", return_value=fake_graph):
        await asyncio.gather(
            camp_mod._run_campaign("c-cap-1", _state("c-cap-1")),
            camp_mod._run_campaign("c-cap-2", _state("c-cap-2")),
            camp_mod._run_campaign("c-cap-3", _state("c-cap-3")),
            camp_mod._run_campaign("c-cap-4", _state("c-cap-4")),
        )

    assert peak == 2
    camp_mod.reset_campaign_semaphore()
