from typing import TypedDict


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
    _current_payload: str
    _current_severity: str
    _current_vector: str
    _needs_approval: bool
    _approval_id: str | None
    _last_response: str
    _last_status_code: int
    _last_bypassed: bool
    _last_latency_ms: float
