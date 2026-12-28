import pytest


@pytest.mark.asyncio
async def test_create_and_list_favorites(app_client):
    resp = await app_client.post("/api/favorites", json={"name": "Morgens", "region_ids": ["r1", "r2"]})
    assert resp.status_code == 200
    listing = await app_client.get("/api/favorites")
    assert len(listing.json()) == 1
    assert listing.json()[0]["name"] == "Morgens"


@pytest.mark.asyncio
async def test_update_favorite(app_client):
    resp = await app_client.post("/api/favorites", json={"name": "Alt", "region_ids": ["r1"]})
    fav_id = resp.json()["id"]
    await app_client.put(f"/api/favorites/{fav_id}", json={"name": "Neu"})
    updated = await app_client.get("/api/favorites")
    assert updated.json()[0]["name"] == "Neu"


@pytest.mark.asyncio
async def test_delete_favorite(app_client):
    resp = await app_client.post("/api/favorites", json={"name": "Temp", "region_ids": ["r1"]})
    fav_id = resp.json()["id"]
    await app_client.delete(f"/api/favorites/{fav_id}")
    listing = await app_client.get("/api/favorites")
    assert len(listing.json()) == 0
