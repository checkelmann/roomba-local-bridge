import pytest
from app.db import Database


@pytest.mark.asyncio
async def test_init_creates_tables(test_settings):
    db = Database(test_settings.db_path)
    await db.init()
    tables = await db.fetch_all("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
    table_names = [row["name"] for row in tables]
    assert "robots" in table_names
    assert "maps" in table_names
    assert "rooms" in table_names
    assert "favorites" in table_names
    assert "missions" in table_names
    assert "settings" in table_names
    await db.close()


@pytest.mark.asyncio
async def test_upsert_robot(test_settings):
    db = Database(test_settings.db_path)
    await db.init()
    await db.upsert_robot(
        blid="TESTBLID123",
        name="Robby",
        model="j7+",
        ip="192.168.0.8",
        mqtt_password="secret",
        firmware="sapphire+24.29.3",
    )
    robot = await db.get_robot("TESTBLID123")
    assert robot["name"] == "Robby"
    assert robot["ip"] == "192.168.0.8"
    await db.close()


@pytest.mark.asyncio
async def test_upsert_room_and_list(test_settings):
    db = Database(test_settings.db_path)
    await db.init()
    await db.upsert_room(
        region_id="room1",
        map_id="pmap1",
        name="Küche",
        room_type="rid",
        polygon=[[0, 0], [100, 0], [100, 100], [0, 100]],
    )
    rooms = await db.list_rooms("pmap1")
    assert len(rooms) == 1
    assert rooms[0]["name"] == "Küche"
    await db.close()


@pytest.mark.asyncio
async def test_crud_favorites(test_settings):
    db = Database(test_settings.db_path)
    await db.init()
    fav_id = await db.create_favorite("Morgens", ["room1", "room2"])
    favs = await db.list_favorites()
    assert len(favs) == 1
    assert favs[0]["name"] == "Morgens"
    await db.update_favorite(fav_id, name="Abends")
    updated = await db.get_favorite(fav_id)
    assert updated["name"] == "Abends"
    await db.delete_favorite(fav_id)
    assert len(await db.list_favorites()) == 0
    await db.close()
