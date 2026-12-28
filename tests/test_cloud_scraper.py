import pytest
from app.cloud_scraper import CloudScraper, CloudImportResult


def test_import_result_model():
    result = CloudImportResult(
        robot_blid="BLID123",
        robot_name="Robby",
        mqtt_password="secret",
        maps=[{"pmap_id": "p1", "rooms": [{"region_id": "r1", "name": "Küche"}]}],
        favorites=[{"id": "f1", "name": "Morgens", "region_ids": ["r1"]}],
    )
    assert result.robot_blid == "BLID123"
    assert len(result.maps) == 1


@pytest.mark.asyncio
async def test_save_import_to_db(test_settings):
    from app.db import Database
    db = Database(test_settings.db_path)
    await db.init()

    scraper = CloudScraper(db)
    result = CloudImportResult(
        robot_blid="BLID123",
        robot_name="Robby",
        robot_model="j7+",
        robot_ip="192.168.0.8",
        mqtt_password="localpass",
        firmware="sapphire+24.29.3",
        maps=[{
            "pmap_id": "pmap1",
            "user_pmapv_id": "upmapv1",
            "bitmap": b"\x89PNG_fake",
            "metadata": {"width": 500, "height": 500},
            "rooms": [
                {"region_id": "r1", "name": "Küche", "type": "rid", "polygon": [[0,0],[100,0],[100,100],[0,100]]},
                {"region_id": "r2", "name": "Bad", "type": "rid", "polygon": [[100,0],[200,0],[200,100],[100,100]]},
            ],
        }],
        favorites=[{"id": "f1", "name": "Morgens", "region_ids": ["r1", "r2"]}],
    )
    await scraper.save_to_db(result)

    robot = await db.get_robot("BLID123")
    assert robot["name"] == "Robby"
    rooms = await db.list_rooms("pmap1")
    assert len(rooms) == 2
    favs = await db.list_favorites()
    assert len(favs) == 1
    await db.close()
