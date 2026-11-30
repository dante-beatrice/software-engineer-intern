"""Securities account identity verification: ASGI entry point.

Importable as `app.main:app` from `q1_api/`. `create_app` accepts injected
settings and clients so tests can run against temporary storage and fakes.
"""
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException

from .config import Settings
from .db import Database
from .repository import Repository
from .routers import batches, cases
from .services.ocr import OcrClient
from .services.onboarding import OnboardingClient
from .services.worker import BatchOcrProcessor


def create_app(
    settings: Settings | None = None,
    ocr_client=None,
    onboarding_client=None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    database = Database(settings.database_path)
    database.init_schema()
    repository = Repository(database)

    # One shared HTTP client for both integrations; tests inject fakes and no
    # client is created at all.
    http_client = None
    if ocr_client is None or onboarding_client is None:
        http_client = httpx.AsyncClient()
    ocr = ocr_client or OcrClient(settings, http_client)
    onboarding = onboarding_client or OnboardingClient(settings, http_client)
    processor = BatchOcrProcessor(repository, ocr, settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        if http_client is not None:
            await http_client.aclose()

    app = FastAPI(
        title="Securities Account Identity Verification",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.database = database
    app.state.repository = repository
    app.state.ocr_processor = processor
    app.state.onboarding_client = onboarding

    @app.get("/api/health")
    def health():
        """Liveness: the process is up; external services are not checked."""
        return {"status": "ok"}

    @app.get("/api/ready")
    def ready():
        """Readiness: ready only while the database is reachable."""
        try:
            database.check()
        except Exception:
            raise HTTPException(status_code=503, detail="database not reachable")
        return {"status": "ready", "database": "ok"}

    app.include_router(batches.router)
    app.include_router(cases.router)
    return app


app = create_app()
