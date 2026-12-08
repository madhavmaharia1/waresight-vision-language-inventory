from pathlib import Path

from waresight.db import InventoryDB

MIG = Path(__file__).resolve().parent.parent / "docs" / "frontend" / "migrations" / "001_frontend_support.sql"


def migrated():
    db = InventoryDB(":memory:")
    db.conn.executescript(MIG.read_text())
    return db


def test_add_camera_and_slot_work_on_a_migrated_schema():
    db = migrated()
    db.conn.execute("INSERT INTO zones VALUES ('z1','Zone 1','',2,3,'2026-11-01T00:00:00Z')")
    db.add_camera("cam-1", "A", "first")
    db.conn.execute("UPDATE cameras SET zone_id='z1' WHERE camera_id='cam-1'")
    db.add_slot("A-01-1", "cam-1", "A", 1, 1)
    db.conn.execute("UPDATE slots SET grid_row=1, grid_col=0 WHERE slot_id='A-01-1'")
    db.conn.commit()
    db.add_camera("cam-1", "A", "renamed")                       # re-adding must not wipe the zone
    db.add_slot("A-01-1", "cam-1", "A", 1, 1, expected_sku=None)  # nor the grid position
    assert db.conn.execute("SELECT zone_id, description FROM cameras").fetchone()[:] == ("z1", "renamed")
    assert db.conn.execute("SELECT grid_row, grid_col FROM slots").fetchone()[:] == (1, 0)


def test_existing_queries_still_work_after_migration():
    db = migrated()
    db.add_camera("c", "A")
    db.add_slot("A-01-1", "c", "A", 1, 1)
    assert db.summary()["total_slots"] == 1 and db.list_slots()[0]["slot_id"] == "A-01-1"
