from fastapi import APIRouter
from prometheus_client import Counter, generate_latest, CONTENT_TYPE_LATEST
from starlette.responses import Response

router = APIRouter()

_request_counter = Counter("autoredteam_requests_total", "Total HTTP requests")


@router.get("/health")
async def health():
    return {"status": "ok", "service": "autoredteam"}


@router.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
