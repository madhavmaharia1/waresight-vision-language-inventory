import io
import pytest
from PIL import Image
from waresight.db import InventoryDB


@pytest.fixture
def db():
    d = InventoryDB(":memory:", clock=lambda: "2026-10-03T00:00:00+00:00")
    d.add_camera("cam-A", "A")
    d.upsert_sku("SKU-1001", "Water"); d.upsert_sku("SKU-2002", "Towels")
    d.add_slot("A-01-1", "cam-A", "A", 1, 1, roi=(0, 0, 0.5, 1), expected_sku="SKU-1001")
    d.add_slot("A-02-1", "cam-A", "A", 2, 1, roi=(0.5, 0, 1, 1))
    return d


@pytest.fixture
def jpeg():
    buf = io.BytesIO(); Image.new("RGB", (400, 200), (90, 90, 90)).save(buf, format="JPEG")
    return buf.getvalue()
