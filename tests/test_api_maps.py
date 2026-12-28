import pytest


@pytest.mark.asyncio
async def test_list_maps(app_client):
    db = app_client._transport.app.state.db
    await db.upsert_map("pmap1", "BLID1", "upmapv1", b"\x89PNG_fake", {"width": 100, "height": 100})
    resp = await app_client.get("/api/maps")
    assert resp.status_code == 200
    assert len(resp.json()) == 1


@pytest.mark.asyncio
async def test_get_map(app_client):
    db = app_client._transport.app.state.db
    await db.upsert_map("pmap1", "BLID1", "upmapv1", b"\x89PNG_fake", {"width": 100})
    resp = await app_client.get("/api/maps/pmap1")
    assert resp.status_code == 200
    assert resp.json()["pmap_id"] == "pmap1"


@pytest.mark.asyncio
async def test_get_map_image(app_client):
    db = app_client._transport.app.state.db
    await db.upsert_map("pmap1", "BLID1", "upmapv1", b"\x89PNG_fake", {"width": 100})
    resp = await app_client.get("/api/maps/pmap1/image")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
