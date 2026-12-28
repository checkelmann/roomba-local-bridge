import pytest


async def _seed_rooms(client):
    db = client._transport.app.state.db
    await db.upsert_map("pmap1", "BLID1")
    await db.upsert_room("room1", "pmap1", "Küche", "rid", [[0, 0], [100, 0], [100, 100], [0, 100]])
    await db.upsert_room("room2", "pmap1", "Wohnzimmer", "rid", [[100, 0], [200, 0], [200, 100], [100, 100]])


@pytest.mark.asyncio
async def test_list_rooms(app_client):
    await _seed_rooms(app_client)
    resp = await app_client.get("/api/rooms")
    assert resp.status_code == 200
    assert len(resp.json()) == 2


@pytest.mark.asyncio
async def test_rename_room(app_client):
    await _seed_rooms(app_client)
    resp = await app_client.put("/api/rooms/room1", json={"name": "Kitchen"})
    assert resp.status_code == 200
    resp2 = await app_client.get("/api/rooms")
    names = [r["name"] for r in resp2.json()]
    assert "Kitchen" in names


@pytest.mark.asyncio
async def test_merge_rooms(app_client):
    await _seed_rooms(app_client)
    resp = await app_client.post("/api/rooms/merge", json={"region_ids": ["room1", "room2"], "new_name": "Wohnküche"})
    assert resp.status_code == 200
    rooms = (await app_client.get("/api/rooms")).json()
    assert len(rooms) == 1
    assert rooms[0]["name"] == "Wohnküche"
