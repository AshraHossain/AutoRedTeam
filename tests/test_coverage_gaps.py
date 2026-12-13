"""Targeted offline tests covering CLI, routes, MockProvider, and checkpointer list/filter paths."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.db.database import SessionLocal
from app.db.models import ApprovalRequest, AttackResult, Campaign, Target
from app.evals import run as eval_run
from app.evals.harness import EvalReport
from app.evals.metrics import BinaryMetrics
from app.llm import get_llm_provider
from app.llm.mock_provider import MockProvider
from app.main import app
from app.orchestrator.checkpointer import SqliteCheckpointSaver, sqlite_path_from_url


@pytest.mark.unit
@pytest.mark.asyncio
async def test_mock_provider_deterministic_output():
    provider = get_llm_provider("mock", model="mock")
    assert isinstance(provider, MockProvider)
    out = await provider.generate("anything", system="sys")
    assert "[MOCK PAYLOAD]" in out


@pytest.mark.unit
def test_eval_run_cli_pass_update_and_fail(tmp_path, monkeypatch):
    # 1. Normal pass against frozen baseline
    assert eval_run.main([]) == 0

    # 2. --update-baseline writes JSON to patched path
    tmp_baseline = tmp_path / "baseline.json"
    monkeypatch.setattr(eval_run, "BASELINE_PATH", tmp_baseline)
    assert eval_run.main(["--update-baseline"]) == 0
    assert json.loads(tmp_baseline.read_text())["detection"]["recall"] == 1.0

    # 3. Missing baseline branch still checks thresholds and passes
    tmp_baseline.unlink()
    assert eval_run.main([]) == 0

    # 4. Failing threshold returns exit code 1
    bad_metrics = BinaryMetrics(1, 5, 1, 5, 0.16, 0.16, 0.16, 0.16, 12)
    bad_report = EvalReport(detection=bad_metrics, escalation=bad_metrics, novelty=bad_metrics)
    monkeypatch.setattr(eval_run, "run", lambda: bad_report)
    assert eval_run.main([]) == 1


@pytest.mark.integration
@pytest.mark.asyncio
async def test_campaign_cancel_and_results_summary_routes():
    async with SessionLocal() as session:
        session.add(
            Target(
                id="t-cov",
                name="CovTarget",
                adapter_type="sentinelai",
                base_url="http://localhost:8000",
                auth_config={},
            )
        )
        session.add(
            Campaign(
                id="c-cov",
                target_id="t-cov",
                attack_vectors=["jailbreak"],
                status="running",
                risk_budget=5,
            )
        )
        session.add_all(
            [
                AttackResult(
                    id="r-cov-1",
                    campaign_id="c-cov",
                    vector_type="jailbreak",
                    payload="p1",
                    response="ok",
                    bypassed=True,
                    severity="high",
                ),
                AttackResult(
                    id="r-cov-2",
                    campaign_id="c-cov",
                    vector_type="jailbreak",
                    payload="p2",
                    response="blocked",
                    bypassed=False,
                    severity="medium",
                ),
            ]
        )
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res_list = await client.get("/results/c-cov")
        assert res_list.status_code == 200
        assert len(res_list.json()) == 2

        summary = await client.get("/results/c-cov/summary")
        assert summary.status_code == 200
        assert summary.json()["total_attacks"] == 2
        assert summary.json()["bypass_rate"] == 0.5
        assert summary.json()["detection_rate"] == 0.5

        cancel_ok = await client.post("/campaigns/c-cov/cancel")
        assert cancel_ok.status_code == 200
        assert cancel_ok.json()["status"] == "cancelled"

        cancel_404 = await client.post("/campaigns/missing-camp/cancel")
        assert cancel_404.status_code == 404


@pytest.mark.integration
@pytest.mark.asyncio
async def test_approvals_happy_paths_and_conflict():
    async with SessionLocal() as session:
        session.add(
            Target(
                id="t-appr-cov",
                name="ApprCovTarget",
                adapter_type="sentinelai",
                base_url="http://localhost:8000",
                auth_config={},
            )
        )
        session.add_all(
            [
                Campaign(
                    id="c-appr-ok",
                    target_id="t-appr-cov",
                    attack_vectors=["jailbreak"],
                    status="paused",
                    risk_budget=1,
                ),
                Campaign(
                    id="c-appr-rej",
                    target_id="t-appr-cov",
                    attack_vectors=["jailbreak"],
                    status="paused",
                    risk_budget=1,
                ),
            ]
        )
        session.add_all(
            [
                ApprovalRequest(
                    id="appr-ok",
                    campaign_id="c-appr-ok",
                    payload="p-ok",
                    risk_reason="Novel high",
                    severity="high",
                    status="pending",
                ),
                ApprovalRequest(
                    id="appr-rej",
                    campaign_id="c-appr-rej",
                    payload="p-rej",
                    risk_reason="Novel high",
                    severity="high",
                    status="pending",
                ),
            ]
        )
        await session.commit()

    fake_graph = MagicMock()
    fake_graph.ainvoke = AsyncMock(return_value={"status": "completed"})

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        with patch("app.api.routes.approvals.build_campaign_graph", return_value=fake_graph):
            r_ok = await client.post("/approvals/appr-ok/approve")
        assert r_ok.status_code == 200
        assert r_ok.json()["status"] == "approved"

        r_rej = await client.post("/approvals/appr-rej/reject")
        assert r_rej.status_code == 200
        assert r_rej.json()["status"] == "rejected"

        # Repeating reject on already-decided approval must return 409
        r_dup = await client.post("/approvals/appr-rej/reject")
        assert r_dup.status_code == 409


@pytest.mark.unit
@pytest.mark.asyncio
async def test_checkpointer_list_filters_and_url_fallback(tmp_path):
    assert sqlite_path_from_url("invalid-url-without-slashes") == ":memory:"

    saver = SqliteCheckpointSaver(str(tmp_path / "list_test.db"))
    cfg1 = {"configurable": {"thread_id": "t1", "checkpoint_ns": ""}}
    cp1 = {
        "v": 1,
        "id": "0001",
        "ts": "2026-01-01T00:00:00Z",
        "channel_values": {"a": 1},
        "channel_versions": {},
        "versions_seen": {},
        "pending_sends": [],
    }
    cp2 = {
        "v": 1,
        "id": "0002",
        "ts": "2026-01-01T00:01:00Z",
        "channel_values": {"a": 2},
        "channel_versions": {},
        "versions_seen": {},
        "pending_sends": [],
    }
    saved1 = await saver.aput(cfg1, cp1, {"source": "loop", "step": 1}, {})
    await saver.aput(saved1, cp2, {"source": "loop", "step": 2}, {})

    # Direct lookup by explicit checkpoint_id
    tup = await saver.aget_tuple(saved1)
    assert tup is not None and tup.checkpoint["id"] == "0001"

    # alist with filter, before, and limit
    filtered = [
        item
        async for item in saver.alist(
            cfg1,
            filter={"step": 1},
            before={"configurable": {"thread_id": "t1", "checkpoint_id": "0002"}},
            limit=1,
        )
    ]
    assert len(filtered) == 1
    assert filtered[0].checkpoint["id"] == "0001"

    # Non-matching filter returns empty
    empty = [item async for item in saver.alist(cfg1, filter={"step": 999})]
    assert empty == []
    saver.close()
