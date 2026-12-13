import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import approvals, campaigns, governance, health, results, targets, traces
from app.db.database import create_tables


@asynccontextmanager
async def lifespan(app: FastAPI):
    await create_tables()
    try:
        yield
    finally:
        await campaigns.cancel_active_campaigns()


app = FastAPI(title="AutoRedTeam", version="1.0.0", lifespan=lifespan)

app.include_router(campaigns.router, prefix="/campaigns", tags=["campaigns"])
app.include_router(approvals.router, prefix="/approvals", tags=["approvals"])
app.include_router(results.router, prefix="/results", tags=["results"])
app.include_router(traces.router, prefix="/traces", tags=["traces"])
app.include_router(governance.router, prefix="/governance", tags=["governance"])
app.include_router(targets.router, prefix="/targets", tags=["targets"])
app.include_router(health.router, tags=["health"])

_static_dir = os.path.join(os.path.dirname(__file__), "dashboard", "static")
if os.path.isdir(_static_dir):
    app.mount("/static", StaticFiles(directory=_static_dir), name="static")

    @app.get("/dashboard", include_in_schema=False)
    async def dashboard():
        return FileResponse(os.path.join(_static_dir, "index.html"))
