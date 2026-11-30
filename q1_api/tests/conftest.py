"""Fixtures for the suite. Fakes replace the two external services."""

import os
import tempfile

# `app.main` builds an application at import time. Point that module-level
# instance at a temp file so collecting tests leaves no data.db in the repo.
os.environ.setdefault(
    "DATABASE_PATH", os.path.join(tempfile.gettempdir(), "gekko-import-app.db")
)

import httpx
import pytest

from app.config import Settings
from app.main import create_app
from helpers import FakeOcrClient, FakeOnboardingClient


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        database_path=str(tmp_path / "app.db"),
        export_dir=str(tmp_path / "exports"),
        backoff_base_seconds=0,  # keep retry tests fast
    )


@pytest.fixture
def app(settings):
    fake_ocr = FakeOcrClient()
    fake_onboarding = FakeOnboardingClient()
    application = create_app(
        settings, ocr_client=fake_ocr, onboarding_client=fake_onboarding
    )
    application.state.fake_ocr = fake_ocr
    application.state.fake_onboarding = fake_onboarding
    return application


@pytest.fixture
async def client(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
