#!/usr/bin/env python3
"""Provision the production warehouse from dataset/generated/production/.

One image = one camera = one 2x2 rack = four slots. The plan in ``tools/label_production.py`` decides
which SKU sits in which slot and which slot is expected to hold what, so the database always agrees with
the pixels.

    python -m tools.provision_production                  # create/replace everything
    python -m tools.provision_production --keep-state     # keep existing slot state, only fix master data
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image

from waresight.config import env
from waresight.db import InventoryDB
from waresight.migrations import apply_migrations
from tools.label_production import (CASE_CAMERAS, EXPECTED_OVERRIDES, PLAN, SKU_CATALOGUE,
                                    label_sku)

IMAGES = Path("dataset/generated/production")

# Slot rectangles measured from the rack geometry of the production images.
ROIS = {
    1: (0.03, 0.15, 0.47, 0.52),
    2: (0.525, 0.15, 0.975, 0.52),
    3: (0.03, 0.52, 0.47, 0.97),
    4: (0.525, 0.52, 0.975, 0.97),
}

ZONE_NAMES = {
    "zone-A": ("Aisle A", "Fast-moving consumer goods"),
    "zone-B": ("Aisle B", "Bulk and heavy goods"),
    "zone-C": ("Aisle C", "Mixed goods, damaged and low-light cases"),
}

# Images with no loaded pallet and no label sheet: they exercise the empty / bare-pallet paths and are
# assigned explicitly so the zone breakdown in the UI reads correctly.

SKIP_TABLES = ("review_resolutions", "events", "observations", "slot_state", "jobs", "frames")


def wipe_layout(db: InventoryDB) -> None:
    """Remove all zones/cameras/slots so a re-provision cannot leave stale rows behind."""
    db.conn.execute("PRAGMA foreign_keys=OFF")
    for table in ("slot_state", "observations", "events", "review_resolutions", "frames",
                  "slots", "cameras", "zones"):
        db.conn.execute(f"DELETE FROM {table}")
    db.conn.execute("PRAGMA foreign_keys=ON")
    db.commit()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=None)
    ap.add_argument("--keep-state", action="store_true",
                    help="keep slot state; only refresh zones/cameras/slots and the SKU master")
    a = ap.parse_args(argv)

    db_path = a.db or env("WARESIGHT_DB", "waresight.db")
    db = InventoryDB(db_path)
    apply_migrations(db)

    images = sorted(IMAGES.glob("*.jpg"))
    if not images:
        print(f"No images in {IMAGES}", file=sys.stderr)
        return 2

    if not a.keep_state:
        wipe_layout(db)

    # ---- SKU master ----------------------------------------------------------------------
    for sku, (name, _lot, _qty) in SKU_CATALOGUE.items():
        db.upsert_sku(sku, name)
    db.commit()

    # ---- zones ---------------------------------------------------------------------------
    for zone_id, (name, description) in ZONE_NAMES.items():
        if db.get_zone(zone_id):
            db.update_zone(zone_id, name=name, description=description, grid_rows=2, grid_cols=2)
        else:
            db.add_zone(zone_id, name, description, 2, 2)

    # ---- cameras and slots ---------------------------------------------------------------
    created = 0
    for path in images:
        camera = path.stem          # the file IS the camera: cam-A1.jpg -> camera cam-A1
        if camera in PLAN:
            zone_id = PLAN[camera]["zone"]
            printed = [label_sku(camera, i) for i in range(1, 5)]
            expected = [EXPECTED_OVERRIDES.get(f"{camera}-{i}", printed[i - 1]) for i in range(1, 5)]
        elif camera in CASE_CAMERAS:
            zone_id = CASE_CAMERAS[camera]["zone"]
            printed, expected = [None] * 4, [None] * 4
        else:
            print(f"  skipping {path.name}: not in the camera plan")
            continue

        width, height = Image.open(path).size
        description = f"{width}x{height} POV"
        if db.get_camera(camera):
            db.update_camera(camera_id=camera, zone_id=zone_id, description=description,
                             source_type="upload")
        else:
            db.add_camera(camera, zone_id.split("-")[1], description)
            db.update_camera(camera_id=camera, zone_id=zone_id, source_type="upload")

        for i, roi in ROIS.items():
            db.add_slot(f"{camera}-{i}", camera, zone_id.split("-")[1], i, 1, roi=roi,
                        expected_sku=expected[i - 1])
            db.conn.execute("UPDATE slots SET grid_row=?, grid_col=? WHERE slot_id=?",
                            ((0 if i <= 2 else 1), (0 if i in (1, 3) else 1), f"{camera}-{i}"))
    db.commit()

    zones = db.conn.execute("SELECT COUNT(*) FROM zones").fetchone()[0]
    cameras = db.conn.execute("SELECT COUNT(*) FROM cameras").fetchone()[0]
    slots = db.conn.execute("SELECT COUNT(*) FROM slots").fetchone()[0]
    skus = db.sku_count()
    print(f"provisioned {db_path}: {zones} zones, {cameras} cameras, {slots} slots, {skus} SKUs")
    for zone_id in sorted(ZONE_NAMES):
        n = db.conn.execute(
            "SELECT COUNT(*) FROM slots s JOIN cameras c USING(camera_id) WHERE c.zone_id=?",
            (zone_id,)).fetchone()[0]
        cams = db.conn.execute("SELECT COUNT(*) FROM cameras WHERE zone_id=?", (zone_id,)).fetchone()[0]
        print(f"  {zone_id}: {cams} cameras, {n} slots")
    misplaced = db.conn.execute(
        """SELECT slot_id, sku, expected_sku FROM slot_state sm JOIN slots s USING(slot_id)
           WHERE sm.sku IS NOT NULL AND s.expected_sku IS NOT NULL AND sm.sku <> s.expected_sku""").fetchall()
    if misplaced:
        print(f"  current misplacements: {[tuple(r) for r in misplaced]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
