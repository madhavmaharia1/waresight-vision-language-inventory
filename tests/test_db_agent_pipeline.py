import sqlite3
import pytest
from waresight.agent import ChatAgent
from waresight.db import InventoryDB
from waresight.pallet_reader import PalletReader
from waresight.pipeline import process_frame, crop_roi
from waresight.schemas import SceneReading
from waresight.tracker import SlotTracker
from .fakes import Scripted, reading


def test_foreign_key_enforced(db):
    with pytest.raises(sqlite3.IntegrityError):
        db.add_slot("X-1", "no-such-camera", "X", 1, 1)


def test_capacity_check_constraint(db):
    with pytest.raises(sqlite3.IntegrityError):
        db.add_slot("X-1", "cam-A", "A", 9, 1, capacity=0)


def test_summary_and_find_sku(db):
    t = SlotTracker(db)
    t.ingest("A-02-1", SceneReading.model_validate(reading(sku="SKU-2002")))
    s = db.summary()
    assert s["total_slots"] == 2 and s["occupied"] == 1 and s["not_yet_observed"] == 1
    assert [r["slot_id"] for r in db.find_sku("sku-2002")] == ["A-02-1"]


def test_agent_runs_tool_then_answers(db):
    client = Scripted({"tool_calls": [("inventory_summary", {})]}, "1 slot occupied.")
    a = ChatAgent(client, "m", db)
    assert a.ask("how full are we?") == "1 slot occupied."
    tool_msgs = [m for m in a.history if m["role"] == "tool"]
    assert len(tool_msgs) == 1 and "total_slots" in tool_msgs[0]["content"]


def test_agent_unknown_tool_and_bad_args_do_not_crash(db):
    client = Scripted({"tool_calls": [("drop_all_tables", {}), ("get_slot", {"wrong": 1})]}, "ok")
    a = ChatAgent(client, "m", db)
    assert a.ask("x") == "ok"
    tool_out = " ".join(m["content"] for m in a.history if m["role"] == "tool")
    assert "unknown tool" in tool_out and "error" in tool_out


def test_agent_has_no_write_tools():
    from waresight.agent import TOOLS
    names = {t["function"]["name"] for t in TOOLS}
    assert not any(n.startswith(("add_", "set_", "write_", "delete_", "update_")) for n in names)


def test_agent_step_limit(db):
    loop = [{"tool_calls": [("inventory_summary", {})]}] * 3
    a = ChatAgent(Scripted(*loop), "m", db, max_steps=3)
    assert "limit" in a.ask("x")


def test_crop_roi_dimensions(jpeg):
    import io
    from PIL import Image
    assert Image.open(io.BytesIO(crop_roi(jpeg, (0, 0, 0.5, 1)))).size == (200, 200)


def test_process_frame_reads_each_slot_and_survives_a_failed_read(db, jpeg):
    client = Scripted(reading(sku="SKU-2002"), "garbage", "garbage", "garbage")
    out = process_frame(db, PalletReader(client, "m"), SlotTracker(db), "cam-A", jpeg)
    assert [o.read_ok for o in out] == [True, False]
    assert db.recent_events(type_="READ_FAILED")


def test_find_damaged_returns_only_flagged_occupied_slots(db):
    t = SlotTracker(db)
    t.ingest("A-01-1", SceneReading.model_validate(reading(sku="SKU-1001", damage=["crushed_box"])))
    hit = db.find_damaged()
    assert [s["slot_id"] for s in hit] == ["A-01-1"]
    assert hit[0]["damage"] == ["crushed_box"]
    assert db.find_damaged(flag="crushed_box") and not db.find_damaged(flag="torn_wrap")


def test_agent_offers_find_damaged_and_can_use_it(db):
    """Damage is an ordinary observation, so the agent must have a direct way to retrieve it.
    Regression: questions about damage used to fall through to recent_events and answer 'I do not know'."""
    t = SlotTracker(db)
    t.ingest("A-01-1", SceneReading.model_validate(reading(sku="SKU-1001", damage=["crushed_box"])))
    from waresight.agent import TOOLS
    assert "find_damaged" in {x["function"]["name"] for x in TOOLS}

    client = Scripted({"tool_calls": [("find_damaged", {})]}, "A-01-1 has a crushed box.")
    a = ChatAgent(client, "m", db)
    assert a.ask("which aisles have damaged pallets?") == "A-01-1 has a crushed box."
    tool_msg = [m for m in a.history if m["role"] == "tool"][0]
    assert "crushed_box" in tool_msg["content"]


def test_find_unlabelled_is_not_find_damaged(db):
    """Regression: 'which pallets have no SKU' was answered from find_damaged, so it returned only the
    damaged unlabelled slots and missed every undamaged one. Labelling and damage are independent."""
    t = SlotTracker(db)
    t.ingest("A-01-1", SceneReading.model_validate(reading(sku=None, label=None)))          # unlabelled
    t.ingest("A-02-1", SceneReading.model_validate(reading(sku="SKU-1001", damage=["crushed_box"])))
    unlabelled = db.find_unlabelled()
    assert [s["slot_id"] for s in unlabelled] == ["A-01-1"]
    # the damaged slot is labelled, so it must not appear in the unlabelled list
    assert [s["slot_id"] for s in db.find_damaged()] == ["A-02-1"]


def test_agent_offers_find_unlabelled(db):
    from waresight.agent import TOOLS
    names = {x["function"]["name"] for x in TOOLS}
    assert {"find_unlabelled", "find_damaged"} <= names


def test_bare_pallets_are_not_missing_skus(db):
    """An empty pallet has no cartons, so no label. Only loaded pallets can be 'missing a SKU'."""
    t = SlotTracker(db)
    t.ingest("A-01-1", SceneReading.model_validate(reading(sku=None, label=None, load="loaded")))
    t.ingest("A-02-1", SceneReading.model_validate(reading(sku=None, label=None, load="empty_pallet")))
    everything = db.find_unlabelled()
    assert {s["slot_id"] for s in everything} == {"A-01-1", "A-02-1"}
    loaded = db.find_unlabelled(load_state="loaded")
    assert [s["slot_id"] for s in loaded] == ["A-01-1"]
    assert all(s["load_state"] == "empty_pallet" for s in db.find_unlabelled(load_state="empty_pallet"))
