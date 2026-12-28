from pathlib import Path
from unittest.mock import MagicMock

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.db import Database
from app.cloud_scraper import CloudScraper
from app.mqtt_client import RobotState


@pytest_asyncio.fixture
async def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        robot_ip="192.168.0.8",
        db_path=str(tmp_path / "test.db"),
        data_dir=str(tmp_path),
    )


@pytest_asyncio.fixture
async def test_db(test_settings) -> Database:
    db = Database(test_settings.db_path)
    await db.init()
    yield db
    await db.close()


@pytest_asyncio.fixture
async def app_client(test_settings):
    """Create a test client with DB initialized manually (bypassing lifespan)."""
    from app.main import create_app

    app = create_app(test_settings)

    # Manually init DB + scraper since lifespan won't fire for all fixture setups
    db = Database(test_settings.db_path)
    await db.init()
    app.state.db = db
    app.state.settings = test_settings
    app.state.scraper = CloudScraper(db)
    app.state.mqtt = MagicMock(connected=True, state=RobotState(
        status="charging", phase="charge", battery=100, bin_full=False, name="Robby",
    ))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac

    await db.close()
