import pytest


@pytest.mark.asyncio
async def test_get_robot_status(app_client):
    resp = await app_client.get("/api/robot")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "charging"
    assert data["battery"] == 100
    assert data["name"] == "Robby"


@pytest.mark.asyncio
async def test_send_command(app_client):
    resp = await app_client.post("/api/robot/command", json={"command": "start"})
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_send_clean_rooms(app_client):
    db = app_client._transport.app.state.db
    await db.upsert_robot("BLID1", "Robby", "j7+", "192.168.0.8", "pass")
    await db.upsert_map("pmap1", "BLID1", "upmapv1")
    resp = await app_client.post("/api/robot/clean", json={"region_ids": ["room1", "room2"]})
    assert resp.status_code == 200
