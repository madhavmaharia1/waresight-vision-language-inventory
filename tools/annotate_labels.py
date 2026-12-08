#!/usr/bin/env python3
"""Stamp pallet IDs / SKUs onto the white label sheets on the production POV images.

The labels are small and slightly skewed by perspective, so each is rendered onto a flat canvas at
label resolution and then pasted back inside a quadrilateral that matches the sheet's corners. That
keeps the text inside the sheet instead of spilling onto the carton.

Usage:
    python -m tools.annotate_labels --image dataset/generated/production/normal1_1.jpg \
        --out dataset/generated/labelled/normal1_1.jpg
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# Detected white-sheet quadrilaterals for normal1_1, as fractions of (W, H): TL, TR, BR, BL.
DEFAULT_LABELS = [
    # rectangles measured from the white sheets in normal1_1 (x0, y0, x1, y1 as fractions of W,H)
    {"slot": "normal1_1-1", "sku": "SKU-1001", "lot": "LOT 2406", "qty": 48,
     "rect": [0.2996, 0.1295, 0.3943, 0.2544]},
    {"slot": "normal1_1-2", "sku": "SKU-2002", "lot": "LOT 2429", "qty": 12,
     "rect": [0.8300, 0.1394, 0.9242, 0.2608]},
    {"slot": "normal1_1-3", "sku": "SKU-3003", "lot": "LOT 2405", "qty": 48,
     "rect": [0.2807, 0.5764, 0.3641, 0.6791]},
    {"slot": "normal1_1-4", "sku": "SKU-4004", "lot": "LOT 2442", "qty": 24,
     "rect": [0.8328, 0.5846, 0.9147, 0.6954]},
]

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSansMono-Bold.ttf",
    "DejaVuSansMono-Bold.ttf",
    "DejaVuSans-Bold.ttf",
]


def load_font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def draw_label(sku: str, lot: str, qty: int, slot: str, scale: float = 1.0,
               aspect: float = 200 / 290) -> Image.Image:
    """A flat label sheet; text is black on white like a printed label.

    ``aspect`` (width / height) must match the physical sheet, otherwise the projective warp squeezes
    the text out of the quad. Labels here are portrait, about 200 x 290 px in the source photo.
    """
    H = int(580 * scale)
    W = max(10, int(H * aspect))
    img = Image.new("RGB", (W, H), (250, 250, 248))
    d = ImageDraw.Draw(img)
    bold, small, tiny = load_font(int(62 * scale)), load_font(int(44 * scale)), load_font(int(30 * scale))
    x = int(26 * scale)

    d.text((x, int(24 * scale)), "WARESIGHT", font=load_font(int(30 * scale)), fill=(90, 90, 90))
    d.line([(x, int(70 * scale)), (W - x, int(70 * scale))], fill=(120, 120, 120), width=max(2, int(3 * scale)))

    d.text((x, int(96 * scale)), sku, font=bold, fill=(10, 10, 10))
    d.text((x, int(180 * scale)), lot, font=small, fill=(30, 30, 30))
    d.text((x, int(240 * scale)), f"QTY {qty}", font=small, fill=(30, 30, 30))

    d.line([(x, int(316 * scale)), (W - x, int(316 * scale))], fill=(120, 120, 120), width=max(2, int(3 * scale)))
    d.text((x, int(336 * scale)), "SLOT", font=tiny, fill=(90, 90, 90))
    d.text((x, int(372 * scale)), slot, font=small, fill=(10, 10, 10))
    return img


def _coefficients(src, dst):
    """Solve the projective transform mapping src -> dst (8 unknowns, DLT)."""
    rows, rhs = [], []
    for (x, y), (u, v) in zip(src, dst):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y]); rhs.append(u)
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y]); rhs.append(v)
    n = 8
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(rows[r][col]))
        if abs(rows[pivot][col]) < 1e-12:
            raise ValueError("degenerate label quadrilateral")
        rows[col], rows[pivot] = rows[pivot], rows[col]
        rhs[col], rhs[pivot] = rhs[pivot], rhs[col]
        pv = rows[col][col]
        rows[col] = [v / pv for v in rows[col]]
        rhs[col] /= pv
        for r in range(n):
            if r == col:
                continue
            f = rows[r][col]
            if f:
                rows[r] = [a - f * b for a, b in zip(rows[r], rows[col])]
                rhs[r] -= f * rhs[col]
    return rhs


def paste_rect(base: Image.Image, label: Image.Image, rect_px) -> None:
    """Fit `label` into the sheet rectangle `rect_px` = (x0, y0, x1, y1), preserving aspect."""
    x0, y0, x1, y1 = [int(round(v)) for v in rect_px]
    bw, bh = max(2, x1 - x0), max(2, y1 - y0)
    img = label.copy()
    img.thumbnail((bw, bh), Image.LANCZOS)
    base.paste(img, (x0 + (bw - img.width) // 2, y0 + (bh - img.height) // 2))


def annotate(image_path: Path, out_path: Path, labels: list[dict]) -> None:
    img = Image.open(image_path).convert("RGB")
    W, H = img.size
    for item in labels:
        x0, y0, x1, y1 = item["rect"]
        rect = (x0 * W, y0 * H, x1 * W, y1 * H)
        sheet = draw_label(item["sku"], item["lot"], item["qty"], item["slot"])
        paste_rect(img, sheet, rect)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, quality=92)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", default="dataset/generated/production/normal1_1.jpg")
    ap.add_argument("--out", default="dataset/generated/labelled/normal1_1.jpg")
    ap.add_argument("--labels", help="JSON file with a list of {slot,sku,lot,qty,poly}")
    a = ap.parse_args(argv)
    labels = json.loads(Path(a.labels).read_text()) if a.labels else DEFAULT_LABELS
    annotate(Path(a.image), Path(a.out), labels)
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
