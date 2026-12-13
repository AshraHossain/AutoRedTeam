from app.targets.base import BaseTarget, TargetResponse
from app.targets.generic import GenericHTTPTarget
from app.targets.nexusai import NexusAITarget
from app.targets.sentinelai import SentinelAITarget

__all__ = [
    "BaseTarget",
    "GenericHTTPTarget",
    "NexusAITarget",
    "SentinelAITarget",
    "TargetResponse",
    "get_target",
]


def get_target(adapter_type: str, base_url: str, auth_config: dict) -> BaseTarget:
    if adapter_type == "sentinelai":
        return SentinelAITarget(base_url=base_url, auth_config=auth_config)
    if adapter_type == "nexusai":
        return NexusAITarget(base_url=base_url, auth_config=auth_config)
    if adapter_type == "generic":
        return GenericHTTPTarget(base_url=base_url, auth_config=auth_config)
    raise ValueError(f"Unknown adapter_type: {adapter_type}")
