import pytest


@pytest.mark.asyncio
async def test_list_missions(app_client):
    db = app_client._transport.app.state.db
    await db.upsert_robot("BLID1", "Robby", "j7+", "192.168.0.8", "pass")
    await db.add_mission("m1", "BLID1", "2026-12-28T10:00:00", ["room1"])
    await db.update_mission("m1", ended_at="2026-12-28T10:30:00", area_sqft=500.0, duration_min=30, result="completed")
    resp = await app_client.get("/api/missions")
    assert resp.status_code == 200
    assert len(resp.json()) == 1
    assert resp.json()[0]["result"] == "completed"
