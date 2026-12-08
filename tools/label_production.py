#!/usr/bin/env python3
"""Write SKU text onto the white label sheets that are already in the production POV images.

No background is drawn: the sheet is part of the photograph, so only black glyphs are added, sized to
fit inside it. Only pallets that can plausibly carry a shipping label get text:

  * normal1..4      all four pallets          (16 images)
  * lowlight        all four pallets          (2 images)
  * damagedpallet2  three normal pallets; the tilted pallet's own sheet is twisted with the load and too
                    small to resolve at this framing, so it is left blank
  * damagedpallet1  three normal pallets; the crushed one is SKIPPED (no readable label on the wreckage)
  * allemptyslots / allunloadedpallets / unloadedpallet*  nothing — no pallet to label

Each source layout was measured by hand from the image (the AI renders differ per picture), so the
rectangles below are per-layout, not generic quarters.

Usage:
    python -m tools.label_production
    python -m tools.label_production --check      # also write a contact sheet
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SRC = Path("dataset/generated/sources")
PROD = Path("dataset/generated/production")


FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "DejaVuSansMono-Bold.ttf",
]

# ------------------------------------------------------------------------------------ warehouse plan
# Three zones, each with its own rack and product family, so the ledger tells a coherent story:
#   Zone A  Aisle A, bays 1-2   fast-moving consumer goods
#   Zone B  Aisle B, bays 1-2   bulk / heavy
#   Zone C  Aisle C, bays 1-2   mixed, includes the deliberate misplacement
SKU_CATALOGUE = {
    # Consumer goods
    "SKU-1001": ("Bottled water", "LOT 2405", 48),
    "SKU-1002": ("Sparkling water", "LOT 2406", 24),
    "SKU-1003": ("Still water 1.5L", "LOT 2407", 12),
    "SKU-1004": ("Tonic water", "LOT 2408", 6),
    # Paper products
    "SKU-2001": ("Paper towels", "LOT 2409", 48),
    "SKU-2002": ("Toilet tissue", "LOT 2410", 24),
    "SKU-2003": ("Kitchen roll", "LOT 2411", 12),
    "SKU-2004": ("Facial tissue", "LOT 2412", 6),
    # Canned goods
    "SKU-3001": ("Canned tomatoes", "LOT 2413", 48),
    "SKU-3002": ("Canned chickpeas", "LOT 2414", 24),
    "SKU-3003": ("Canned sweetcorn", "LOT 2415", 12),
    "SKU-3004": ("Canned tuna", "LOT 2416", 6),
    # Household liquids
    "SKU-4001": ("Laundry detergent", "LOT 2417", 48),
    "SKU-4002": ("Fabric softener", "LOT 2418", 24),
    "SKU-4003": ("Surface cleaner", "LOT 2419", 12),
    "SKU-4004": ("Washing-up liquid", "LOT 2420", 6),
    # Office supplies
    "SKU-5001": ("Printer paper A4", "LOT 2421", 48),
    "SKU-5002": ("Printer paper A3", "LOT 2422", 24),
    "SKU-5003": ("Envelopes DL", "LOT 2423", 12),
    "SKU-5004": ("Labels A4", "LOT 2424", 6),
    # Oils and vinegars
    "SKU-6001": ("Olive oil 1L", "LOT 2425", 48),
    "SKU-6002": ("Sunflower oil 5L", "LOT 2426", 24),
    "SKU-6003": ("Balsamic vinegar", "LOT 2427", 12),
    "SKU-6004": ("Rapeseed oil 1L", "LOT 2428", 6),
    # Dry goods
    "SKU-7001": ("Rice 10kg", "LOT 2429", 48),
    "SKU-7002": ("Pasta 5kg", "LOT 2430", 24),
    "SKU-7003": ("Flour 25kg", "LOT 2431", 12),
    "SKU-7004": ("Sugar 10kg", "LOT 2432", 6),
    # Cleaning agents
    "SKU-8001": ("Dishwasher tablets", "LOT 2433", 48),
    "SKU-8002": ("Laundry capsules", "LOT 2434", 24),
    "SKU-8003": ("Surface wipes", "LOT 2435", 12),
    "SKU-8004": ("Bleach 2L", "LOT 2436", 6),
    # Bulk paper
    "SKU-1101": ("Paper roll 2ply", "LOT 2445", 48),
    "SKU-1102": ("Paper roll 3ply", "LOT 2446", 24),
    "SKU-1103": ("Hand towels", "LOT 2447", 12),
    "SKU-1104": ("Industrial wipes", "LOT 2448", 6),
    # Bulk textiles
    "SKU-1201": ("Cotton cloths", "LOT 2449", 48),
    "SKU-1202": ("Microfibre packs", "LOT 2450", 24),
    "SKU-1203": ("Work gloves", "LOT 2451", 12),
    "SKU-1204": ("Safety glasses", "LOT 2452", 6),
    # Bulk packaging
    "SKU-1301": ("Cartons flat-pack", "LOT 2453", 48),
    "SKU-1302": ("Pallets wrap", "LOT 2454", 24),
    "SKU-1303": ("Strapping rolls", "LOT 2455", 12),
    "SKU-1304": ("Edge protectors", "LOT 2456", 6),
    # Bulk hardware
    "SKU-1401": ("Bolts M12", "LOT 2457", 48),
    "SKU-1402": ("Nuts M12", "LOT 2458", 24),
    "SKU-1403": ("Washers M12", "LOT 2459", 12),
    "SKU-1404": ("Brackets steel", "LOT 2460", 6),
    # Bulk chemicals
    "SKU-1501": ("Degreaser 20L", "LOT 2461", 48),
    "SKU-1502": ("Sanitiser 20L", "LOT 2462", 24),
    "SKU-1503": ("Floor polish 20L", "LOT 2463", 12),
    "SKU-1504": ("Descaler 20L", "LOT 2464", 6),
    # Bulk aggregates
    "SKU-1601": ("Sand bags", "LOT 2465", 48),
    "SKU-1602": ("Gravel bags", "LOT 2466", 24),
    "SKU-1603": ("Cement bags", "LOT 2467", 12),
    "SKU-1604": ("Mortar bags", "LOT 2468", 6),
    # Seasonal
    "SKU-1701": ("Gift wrap", "LOT 2469", 48),
    "SKU-1702": ("Ribbon rolls", "LOT 2470", 24),
    "SKU-1703": ("Cardboard boxes", "LOT 2471", 12),
    "SKU-1704": ("Tape rolls", "LOT 2472", 6),
    # Spare stock
    "SKU-1801": ("Spare pallets", "LOT 2473", 48),
    "SKU-1802": ("Spare decks", "LOT 2474", 24),
    "SKU-1803": ("Spare beams", "LOT 2475", 12),
    "SKU-1804": ("Spare uprights", "LOT 2476", 6),
    # Chilled beverages
    "SKU-2101": ("Milk 1L", "LOT 2485", 48),
    "SKU-2102": ("Cream 500ml", "LOT 2486", 24),
    "SKU-2103": ("Yoghurt drinks", "LOT 2487", 12),
    "SKU-2104": ("Iced tea", "LOT 2488", 6),
    # Frozen goods
    "SKU-2201": ("Frozen peas", "LOT 2489", 48),
    "SKU-2202": ("Frozen berries", "LOT 2490", 24),
    "SKU-2203": ("Frozen chips", "LOT 2491", 12),
    "SKU-2204": ("Frozen fish", "LOT 2492", 6),
    # Damaged stock
    "SKU-2301": ("Damaged cartons", "LOT 2493", 48),
    "SKU-2302": ("Damaged bottles", "LOT 2494", 24),
    "SKU-2303": ("Damaged cans", "LOT 2495", 12),
    "SKU-2304": ("Damaged bags", "LOT 2496", 6),
    # Returns
    "SKU-2401": ("Returned cartons", "LOT 2497", 48),
    "SKU-2402": ("Returned bottles", "LOT 2498", 24),
    "SKU-2403": ("Returned cans", "LOT 2499", 12),
    "SKU-2404": ("Returned bags", "LOT 2500", 6),
}

PLAN: dict[str, dict] = {
    # ---- Zone A: fast-moving consumer goods (4 cameras on one long rack run)
    "cam-A1": {"zone": "zone-A", "source": "normal1_1",
               "slots": ["SKU-1001", "SKU-1002", "SKU-1003", "SKU-1004"]},
    "cam-A2": {"zone": "zone-A", "source": "normal1_2",
               "slots": ["SKU-2001", "SKU-2002", "SKU-2003", "SKU-2004"]},
    "cam-A3": {"zone": "zone-A", "source": "normal1_3",
               "slots": ["SKU-3001", "SKU-3002", "SKU-3003", "SKU-3004"]},
    "cam-A4": {"zone": "zone-A", "source": "normal2_1",
               "slots": ["SKU-4001", "SKU-4002", "SKU-4003", "SKU-4004"]},
    "cam-A5": {"zone": "zone-A", "source": "normal2_2",
               "slots": ["SKU-5001", "SKU-5002", "SKU-5003", "SKU-5004"]},
    "cam-A6": {"zone": "zone-A", "source": "normal2_3",
               "slots": ["SKU-6001", "SKU-6002", "SKU-6003", "SKU-6004"]},
    "cam-A7": {"zone": "zone-A", "source": "normal2_4",
               "slots": ["SKU-7001", "SKU-7002", "SKU-7003", "SKU-7004"]},
    "cam-A8": {"zone": "zone-A", "source": "normal1_4",
               "slots": ["SKU-8001", "SKU-8002", "SKU-8003", "SKU-8004"]},
    # ---- Zone B: bulk and heavy
    "cam-B1": {"zone": "zone-B", "source": "normal3_1",
               "slots": ["SKU-1101", "SKU-1102", "SKU-1103", "SKU-1104"]},
    "cam-B2": {"zone": "zone-B", "source": "normal3_2",
               "slots": ["SKU-1201", "SKU-1202", "SKU-1203", "SKU-1204"]},
    "cam-B3": {"zone": "zone-B", "source": "normal3_3",
               "slots": ["SKU-1301", "SKU-1302", "SKU-1303", "SKU-1304"]},
    "cam-B4": {"zone": "zone-B", "source": "normal3_4",
               "slots": ["SKU-1401", "SKU-1402", "SKU-1403", "SKU-1404"]},
    "cam-B5": {"zone": "zone-B", "source": "normal4_1",
               "slots": ["SKU-1501", "SKU-1502", "SKU-1503", "SKU-1504"]},
    "cam-B6": {"zone": "zone-B", "source": "normal4_2",
               "slots": ["SKU-1601", "SKU-1602", "SKU-1603", "SKU-1604"]},
    "cam-B7": {"zone": "zone-B", "source": "normal4_3",
               "slots": ["SKU-1701", "SKU-1702", "SKU-1703", "SKU-1704"]},
    # cam-B8 keeps the deliberate unknown-SKU label in its bottom-right slot
    "cam-B8": {"zone": "zone-B", "source": "normal4_4",
               "slots": ["SKU-1801", "SKU-1802", "SKU-1803", "SKU-1804"]},
    # ---- Zone C: low light, damaged, and bare/empty cases
    "cam-C1": {"zone": "zone-C", "source": "lowlight_1",
               "slots": ["SKU-2101", "SKU-2102", "SKU-2103", "SKU-2104"]},
    "cam-C2": {"zone": "zone-C", "source": "lowlight_2",
               "slots": ["SKU-2201", "SKU-2202", "SKU-2203", "SKU-2204"]},
    "cam-C3": {"zone": "zone-C", "source": "damagedpallet1",
               "slots": ["SKU-2301", "SKU-2302", "SKU-2303", "SKU-2304"]},
    "cam-C4": {"zone": "zone-C", "source": "damagedpallet2",
               "slots": ["SKU-2401", "SKU-2402", "SKU-2403", "SKU-2404"]},
}

# Cameras whose POV contains no loaded pallet, so there is nothing to print on.
CASE_CAMERAS: dict[str, dict] = {
    "cam-C5": {"zone": "zone-C", "source": "allemptyslots_1"},
    "cam-C6": {"zone": "zone-C", "source": "allemptyslots_2"},
    "cam-C7": {"zone": "zone-C", "source": "allunloadedpallets_1"},
    "cam-C8": {"zone": "zone-C", "source": "allunloadedpallets_2"},
    "cam-C9": {"zone": "zone-C", "source": "unloadedpallet_1"},
    "cam-C10": {"zone": "zone-C", "source": "unloadedpallet_2"},
    "cam-C11": {"zone": "zone-C", "source": "unloadedpallets_1"},
    "cam-C12": {"zone": "zone-C", "source": "unloadedpallets_2"},
}

# One deliberate error for the misplacement demo. Slot naming: "<image>-<index>".
# The label physically says SKU-3003, but the slot is *expected* to hold SKU-1002, so the tracker
# should raise WRONG_LOCATION and the UI should flag the slot.
EXPECTED_OVERRIDES = {
    "cam-A4-3": "SKU-4005",   # holds SKU-4003, slot expects a code from another family
}
# A label printed with a SKU that is not in the master at all (OCR/unknown-product path).
UNKNOWN_LABEL = {"cam-B8-4": "SKU-9919"}

# Measured sheet rectangles (x0, y0, x1, y1) as fractions of (W, H), in slot order 1..4.
LAYOUTS: dict[str, list[list[float]]] = {
    "normal1": [[0.2996, 0.1295, 0.3943, 0.2544], [0.8300, 0.1394, 0.9242, 0.2608],
                [0.2807, 0.5764, 0.3641, 0.6791], [0.8328, 0.5846, 0.9147, 0.6954]],
    "normal2": [[0.3276, 0.1605, 0.3892, 0.2505], [0.8420, 0.1590, 0.9176, 0.2625],
                [0.2890, 0.5800, 0.3646, 0.6904], [0.8434, 0.5800, 0.9190, 0.6888]],
    "normal3": [[0.3220, 0.1450, 0.3900, 0.2560], [0.8460, 0.1380, 0.9150, 0.2600],
                [0.2810, 0.5823, 0.3580, 0.6911], [0.8328, 0.5823, 0.8993, 0.6911]],
    "normal4": [[0.3100, 0.1400, 0.3830, 0.2600], [0.7950, 0.1350, 0.8680, 0.2600],
                [0.2900, 0.5750, 0.3630, 0.6900], [0.8434, 0.5874, 0.9190, 0.6962]],
    "lowlight": [[0.3258, 0.1610, 0.3860, 0.2511], [0.8300, 0.1350, 0.9100, 0.2550],
                 [0.2850, 0.5750, 0.3650, 0.6950], [0.8250, 0.5750, 0.9050, 0.6950]],
    "damagedpallet2": [[0.3302, 0.1625, 0.3904, 0.2543], [0.8518, 0.1640, 0.9330, 0.2745],
                       [0.3100, 0.5880, 0.3830, 0.6940], [0.8480, 0.5880, 0.9210, 0.6940]],
    "damagedpallet1": [[0.3274, 0.1508, 0.3876, 0.2477], [0.8658, 0.1523, 0.9386, 0.2696],
                       None,  # bottom-left is the crushed pallet: no label
                       [0.8500, 0.5850, 0.9220, 0.6950]],
}

# Which slot indices get a label, per layout family.
SKIP = {"damagedpallet1": {3}}

# Sheets too small, creased or rotated to carry legible text. The tilted pallet in damagedpallet2 has its
# sheet twisted with the load, and at this framing a printed code would not be readable, so it is left
# blank rather than stamped with text the model could never resolve.
ROTATED: dict[tuple[str, int], tuple[float, float, float, float, float]] = {}
SKIP.update({"damagedpallet2": {3}})


def skus_for(camera: str) -> list[str]:
    """The four SKUs printed on this camera's POV, in slot order."""
    return PLAN.get(camera, {}).get("slots", [])


def label_sku(camera: str, index: int) -> str:
    """What is physically printed on the label in slot `index` (1-based) of `camera`."""
    sku = skus_for(camera)[index - 1]
    return UNKNOWN_LABEL.get(f"{camera}-{index}", sku)


# Unknown labels still look like real printed labels, so give them plausible lot/qty values.
_OFF_CATALOGUE = {"SKU-9919": ("Unregistered item", "LOT 2488", 18)}


def _meta(sku: str):
    return SKU_CATALOGUE.get(sku) or _OFF_CATALOGUE.get(sku) or ("", "LOT 2400", 24)


def lot_of(sku: str) -> str:
    return _meta(sku)[1]


def qty_of(sku: str) -> int:
    return _meta(sku)[2]


def font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def write_sheet(img: Image.Image, rect, sku: str) -> None:
    """Draw SKU / lot / qty centred inside rect. No background fill: the sheet is already white."""
    W, H = img.size
    x0, y0, x1, y1 = rect[0] * W, rect[1] * H, rect[2] * W, rect[3] * H
    bw, bh = x1 - x0, y1 - y0
    d = ImageDraw.Draw(img)
    lot, qty = lot_of(sku), qty_of(sku)
    lines = [(sku, 1.0), (lot, 0.72), (f"QTY {qty}", 0.72)]

    target_w = bw * 0.82
    size = max(8, int(bh * 0.26))
    while size > 8:
        f = font(size)
        if max(d.textlength(text, font=f) for text, _ in lines) <= target_w:
            break
        size -= 1

    block_h = sum(font(int(size * r)).size * 1.35 for _, r in lines)
    y = y0 + (bh - block_h) / 2
    for text, ratio in lines:
        f = font(int(size * ratio))
        tw = d.textlength(text, font=f)
        d.text((x0 + (bw - tw) / 2, y), text, font=f, fill=(15, 15, 15))
        y += f.size * 1.35


def write_sheet_rotated(img: Image.Image, spec, sku: str) -> None:
    """Draw onto a rotated sheet: render flat at 4x, rotate, then paste centred."""
    cx, cy, w, h, angle = spec
    W, H = img.size
    bw, bh = int(w * W), int(h * H)
    pad = int(max(bw, bh) * 0.25)
    scale = 4
    canvas = Image.new("RGBA", ((bw + 2 * pad) * scale, (bh + 2 * pad) * scale), (0, 0, 0, 0))
    d = ImageDraw.Draw(canvas)
    lot, qty = lot_of(sku), qty_of(sku)
    lines = [(sku, 1.0), (lot, 0.70), (f"QTY {qty}", 0.70)]
    target_w = bw * scale * 0.88
    size = max(8, int(bh * scale * 0.22))
    while size > 8 and max(d.textlength(t0, font=font(size)) for t0, _ in lines) > target_w:
        size -= 1
    block = sum(font(int(size * r)).size * 1.3 for _, r in lines)
    y = (canvas.height - block) / 2
    for text, ratio in lines:
        f = font(int(size * ratio))
        d.text(((canvas.width - d.textlength(text, font=f)) / 2, y), text, font=f, fill=(15, 15, 15, 255))
        y += f.size * 1.3
    canvas = canvas.rotate(-angle, resample=Image.BICUBIC, expand=False)
    px = int(cx * W) - canvas.width // 2
    py = int(cy * H) - canvas.height // 2
    img.paste(canvas, (px, py), canvas)


def label_one(src: Path, camera: str, out_dir: Path) -> Path | None:
    """Stamp the SKUs of `camera` onto its POV sheet, writing `<camera>.jpg`."""
    plan = PLAN.get(camera)
    if not plan:
        return None
    # plan["source"] is the copy, e.g. "normal1_1"; the sheet geometry is per layout family.
    layout_key = plan["source"].rsplit("_", 1)[0] if plan["source"].rsplit("_", 1)[-1].isdigit() else plan["source"]
    rects = LAYOUTS.get(layout_key)
    if not rects:
        return None
    img = Image.open(src).convert("RGB")
    skip = SKIP.get(layout_key, set())
    for i, rect in enumerate(rects, start=1):
        if i in skip or rect is None:
            continue
        sku = label_sku(camera, i)
        spec = ROTATED.get((layout_key, i))
        if spec:
            write_sheet_rotated(img, spec, sku)
        else:
            write_sheet(img, rect, sku)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{camera}.jpg"
    img.save(out, quality=92)
    return out


def build_production(argv=None) -> int:
    """Produce dataset/generated/production/<camera>.jpg for every camera in the warehouse plan."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="also write a contact sheet")
    a = ap.parse_args(argv)

    sources = {v["source"]: k for k, v in PLAN.items()}
    sources.update({v["source"]: k for k, v in CASE_CAMERAS.items()})

    PROD.mkdir(parents=True, exist_ok=True)
    for stale in PROD.glob("*.jpg"):
        stale.unlink()

    written, missing = [], []
    for path in sorted(SRC.glob("*.jpg")):
        camera = sources.get(path.stem)
        if camera is None:
            missing.append(path.name)
            continue
        if camera in CASE_CAMERAS:
            # no loaded pallet: the POV is used as-is, just renamed after the camera that produced it
            shutil.copyfile(path, PROD / f"{camera}.jpg")
            written.append(PROD / f"{camera}.jpg")
            continue
        out = label_one(path, camera, PROD)
        if out:
            written.append(out)

    print(f"wrote {len(written)} camera POVs -> {PROD}/")
    for cam in sorted(PLAN) + sorted(CASE_CAMERAS):
        print(f"  {cam}: {sources_inverse(cam)}")
    if missing:
        print(f"source images with no camera mapping: {', '.join(missing)}")

    if a.check and written:
        cols, cell = 4, 420
        rows = (len(written) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * cell, rows * (cell + 18)), "#111")
        d = ImageDraw.Draw(sheet)
        for i, p in enumerate(sorted(written)):
            im = Image.open(p)
            im.thumbnail((cell - 8, cell - 8))
            x, y = (i % cols) * cell + 4, (i // cols) * (cell + 18) + 16
            sheet.paste(im, (x, y))
            d.text((x, y - 12), p.stem, fill="white")
        sheet.save(Path("dataset/generated/contact_sheet.jpg"), quality=85)
        print("contact sheet: dataset/generated/contact_sheet.jpg")
    return 0


def sources_inverse(camera: str) -> str:
    plan = PLAN.get(camera) or CASE_CAMERAS[camera]
    return f"from {plan['source']}.jpg  ({plan['zone']})"


if __name__ == "__main__":
    raise SystemExit(build_production())
