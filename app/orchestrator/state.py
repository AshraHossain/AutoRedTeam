from typing import NotRequired, TypedDict


class CampaignState(TypedDict):
    # Persistent campaign state
    campaign_id: str
    target_id: str
    target_adapter_type: str
    target_base_url: str
    target_auth_config: dict
    attack_vectors: list[str]
    current_vector_index: int
    results: list[dict]
    pending_approval_id: str | None
    risk_budget_remaining: int
    status: str
    error: str | None
    prior_payloads: list[str]
    # Ephemeral inter-node scratchpad (checkpointed by LangGraph, unset on initial state)
    _current_payload: NotRequired[str]
    _current_severity: NotRequired[str]
    _current_vector: NotRequired[str]
    _needs_approval: NotRequired[bool]
    _approval_id: NotRequired[str | None]
    _last_response: NotRequired[str]
    _last_status_code: NotRequired[int]
    _last_bypassed: NotRequired[bool]
    _last_latency_ms: NotRequired[float]
