import uuid
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import get_db
from app.db.models import Target

router = APIRouter()


class RegisterTargetRequest(BaseModel):
    name: str
    adapter_type: str
    base_url: str
    auth_config: dict = {}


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
