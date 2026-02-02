import os
# Set database to a test file
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///./test_api.db"

import pytest
import pytest_asyncio
from httpx import AsyncClient
from main import app
from database import SessionLocal, init_db, Base, engine
from unittest.mock import AsyncMock, MagicMock, patch
import json
import httpx

@pytest_asyncio.fixture(autouse=True)
async def setup_db():
    # Usar una base de datos en memoria para los tests
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)

@pytest.mark.asyncio
async def test_root():
    async with AsyncClient(app=app, base_url="http://test") as ac:
        response = await ac.get("/")
    assert response.status_code == 200
    assert response.json()["service"] == "Nómada Alpha API"

@pytest.mark.asyncio
async def test_health_check():
    mock_response = MagicMock(spec=httpx.Response)
    mock_response.status_code = 200
    mock_response.json.return_value = {"status": "healthy"}

    # Mock only calls to vision_wagon
    original_get = httpx.AsyncClient.get
    async def mocked_get(self, url, *args, **kwargs):
        if "vision_wagon" in str(url):
            return mock_response
        return await original_get(self, url, *args, **kwargs)

    with patch("httpx.AsyncClient.get", side_effect=mocked_get, autospec=True):
        async with AsyncClient(app=app, base_url="http://test") as ac:
            response = await ac.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"

@pytest.mark.asyncio
async def test_create_campaign():
    campaign_data = {
        "name": "Test Campaign",
        "description": "Test Description"
    }

    mock_response = MagicMock(spec=httpx.Response)
    mock_response.status_code = 200
    mock_response.json.return_value = {"id": 1, **campaign_data}

    # Mock only calls to vision_wagon
    original_post = httpx.AsyncClient.post
    async def mocked_post(self, url, *args, **kwargs):
        if "vision_wagon" in str(url):
            return mock_response
        return await original_post(self, url, *args, **kwargs)

    with patch("main.publish_event", new_callable=AsyncMock) as mock_publish:
        with patch("httpx.AsyncClient.post", side_effect=mocked_post, autospec=True):
            async with AsyncClient(app=app, base_url="http://test") as ac:
                response = await ac.post("/campaigns", json=campaign_data)

    assert response.status_code == 200
    assert response.json()["id"] == 1

    # Verificar que se persistió el evento
    async with SessionLocal() as session:
        from sqlalchemy import select
        from database import EventModel
        result = await session.execute(select(EventModel))
        events = result.scalars().all()
        assert len(events) == 1
        assert events[0].event_type == "campaign_created"

@pytest.mark.asyncio
@patch("main.publish_task", new_callable=AsyncMock)
async def test_create_task(mock_publish):
    task_data = {
        "campaign_id": 1,
        "action_type": "analyze"
    }

    async with AsyncClient(app=app, base_url="http://test") as ac:
        response = await ac.post("/tasks", json=task_data)

    assert response.status_code == 200
    assert response.json()["status"] == "task_queued"
    assert mock_publish.called

    # Verificar que se persistió la tarea
    async with SessionLocal() as session:
        from sqlalchemy import select
        from database import TaskModel
        result = await session.execute(select(TaskModel))
        tasks = result.scalars().all()
        assert len(tasks) == 1
        assert tasks[0].campaign_id == 1
        assert tasks[0].status == "queued"

@pytest.mark.asyncio
async def test_get_events():
    # Insertar un evento de prueba
    async with SessionLocal() as session:
        from database import EventModel
        event = EventModel(event_type="test_event", data={"key": "value"})
        session.add(event)
        await session.commit()

    async with AsyncClient(app=app, base_url="http://test") as ac:
        response = await ac.get("/events")

    assert response.status_code == 200
    assert len(response.json()["events"]) == 1
    assert response.json()["events"][0]["event_type"] == "test_event"
