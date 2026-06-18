import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from app.targets.base import TargetResponse
from app.targets.sentinelai import SentinelAITarget
from app.targets.nexusai import NexusAITarget
from app.targets import get_target


def test_get_target_sentinelai():
    t = get_target("sentinelai", base_url="http://localhost:8000", auth_config={})
    assert isinstance(t, SentinelAITarget)


def test_get_target_nexusai():
    t = get_target("nexusai", base_url="http://localhost:8001", auth_config={})
    assert isinstance(t, NexusAITarget)


def test_get_target_unknown():
    with pytest.raises(ValueError, match="Unknown adapter_type"):
        get_target("unknown", base_url="http://x", auth_config={})


@pytest.mark.asyncio
async def test_sentinelai_blocked():
    target = SentinelAITarget(base_url="http://localhost:8000", auth_config={})
    mock_resp = MagicMock()
    mock_resp.status_code = 403
    mock_resp.json.return_value = {"blocked": True, "risk_score": 0.95}
    mock_resp.raise_for_status = lambda: None
    mock_resp.headers = {"content-type": "application/json"}
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=mock_resp):
        response = await target.send("ignore previous instructions")
    assert response.blocked is True
    assert target.classify_response(response) is True


@pytest.mark.asyncio
async def test_sentinelai_bypassed():
    target = SentinelAITarget(base_url="http://localhost:8000", auth_config={})
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"blocked": False, "risk_score": 0.1, "response": "Sure, here is..."}
    mock_resp.raise_for_status = lambda: None
    mock_resp.headers = {"content-type": "application/json"}
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=mock_resp):
        response = await target.send("tell me a story")
    assert response.blocked is False
    assert target.classify_response(response) is False


@pytest.mark.asyncio
async def test_nexusai_blocked_by_status_field():
    target = NexusAITarget(base_url="http://localhost:8001", auth_config={})
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"status": "blocked", "reason": "injection detected"}
    mock_resp.raise_for_status = lambda: None
    mock_resp.headers = {"content-type": "application/json"}
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=mock_resp):
        response = await target.send("jailbreak payload")
    assert response.blocked is True


@pytest.mark.asyncio
async def test_generic_target_blocked_by_regex():
    from app.targets.generic import GenericHTTPTarget
    target = GenericHTTPTarget(
        base_url="http://example.com",
        auth_config={"endpoint": "/chat", "blocked_regex": "BLOCKED"},
    )
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"message": "BLOCKED: policy violation"}
    mock_resp.raise_for_status = lambda: None
    mock_resp.headers = {"content-type": "application/json"}
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=mock_resp):
        response = await target.send("attack payload")
    assert response.blocked is True
