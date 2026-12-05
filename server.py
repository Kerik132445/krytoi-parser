from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse

from app.api.routes_legacy import router as legacy_router
from app.api.routes_v2 import router as v2_router
from app.core.config import STATIC_DIR
from app.core.database import Base, engine
from app.core.logging import setup_logging
from app.discovery.runner import recover_stuck_jobs
from app.scheduler.manager import start_scheduler, stop_scheduler

logger = setup_logging()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(bind=engine, checkfirst=True)
    recovered = recover_stuck_jobs()
    if recovered:
        logger.warning("Recovered %d interrupted search jobs on startup", recovered)
    start_scheduler()
    try:
        yield
    finally:
        stop_scheduler()


app = FastAPI(title="Lead Generation Platform & CRM", lifespan=lifespan)
app.include_router(legacy_router)
app.include_router(v2_router)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")
