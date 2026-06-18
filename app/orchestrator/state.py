from typing import TypedDict


class CampaignState(TypedDict):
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
    # Ephemeral keys passed between nodes (not persisted to DB):
    # _current_payload, _current_severity, _current_vector, _needs_approval,
    # _approval_id, _last_response, _last_status_code, _last_bypassed, _last_latency_ms
