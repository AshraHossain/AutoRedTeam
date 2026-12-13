import re
import uuid
from typing import Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import get_db
from app.db.models import Target

router = APIRouter()

AdapterType = Literal["sentinelai", "nexusai", "generic"]
MAX_REGEX_LENGTH = 256


class RegisterTargetRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1, max_length=120)
    adapter_type: AdapterType
    base_url: str = Field(min_length=1, max_length=512)
    auth_config: dict = Field(default_factory=dict)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        parsed = urlparse(value.strip())
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("base_url must be a valid http:// or https:// URL with a host")
        return value.strip()

    @field_validator("auth_config")
    @classmethod
    def _validate_auth_config(cls, value: dict) -> dict:
        pattern = value.get("blocked_regex")
        if pattern is not None:
            if not isinstance(pattern, str) or len(pattern) > MAX_REGEX_LENGTH:
                raise ValueError(f"blocked_regex must be a string <= {MAX_REGEX_LENGTH} chars")
            if pattern:
                try:
                    re.compile(pattern)
                except re.error as exc:
                    raise ValueError(f"Invalid blocked_regex: {exc}") from exc
        return value


@router.get("")
async def list_targets(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Target).order_by(Target.created_at))
    return [
        {"id": t.id, "name": t.name, "adapter_type": t.adapter_type, "base_url": t.base_url}
        for t in result.scalars().all()
    ]


@router.post("/register", status_code=201)
async def register_target(body: RegisterTargetRequest, db: AsyncSession = Depends(get_db)):
    target = Target(
        id=str(uuid.uuid4()),
        name=body.name,
        adapter_type=body.adapter_type,
        base_url=body.base_url,
        auth_config=body.auth_config,
    )
    db.add(target)
    await db.commit()
    return {"id": target.id, "name": target.name, "adapter_type": target.adapter_type}
