import pytest
from waresight.schemas import SceneReading
from waresight.tracker import SlotTracker
from .fakes import reading


def R(**kw):
    return SceneReading.model_validate(reading(**kw))


def empty():
    return SceneReading.model_validate(dict(pallet_count=0, pallets=[], scene_confidence=0.9, notes=None))


def test_first_sighting_is_baseline_without_change_events(db):
    t = SlotTracker(db)
    res = t.ingest("A-02-1", R(sku="SKU-2002"))
    assert res.status == "committed" and res.events == ["BASELINE"]


def test_single_bad_frame_does_not_remove_pallet(db):
    t = SlotTracker(db, commit_streak=2)
    t.ingest("A-02-1", R(sku="SKU-2002"))
    r = t.ingest("A-02-1", empty())
    assert r.status == "pending"
    assert db.get_state("A-02-1")["occupied"] == 1
    r = t.ingest("A-02-1", R(sku="SKU-2002"))     # back to normal, pending cleared
    assert r.status == "unchanged" and db.get_state("A-02-1")["pending_json"] is None
    assert not db.recent_events(type_="PALLET_REMOVED")


def test_two_consecutive_empty_frames_commit_removal(db):
    t = SlotTracker(db, commit_streak=2)
    t.ingest("A-02-1", R(sku="SKU-2002"))
    t.ingest("A-02-1", empty())
    r = t.ingest("A-02-1", empty())
    assert r.status == "committed" and r.events == ["PALLET_REMOVED"]
    assert db.get_state("A-02-1")["occupied"] == 0


def test_placed_event_after_empty_baseline(db):
    t = SlotTracker(db); t.ingest("A-02-1", empty())
    t.ingest("A-02-1", R(sku="SKU-2002")); r = t.ingest("A-02-1", R(sku="SKU-2002"))
    assert r.events == ["PALLET_PLACED"]


def test_illegible_label_keeps_known_sku(db):
    t = SlotTracker(db); t.ingest("A-02-1", R(sku="SKU-2002"))
    r = t.ingest("A-02-1", R(sku=None, label=None))
    assert r.status == "unchanged" and db.get_state("A-02-1")["sku"] == "SKU-2002"


def test_sku_change_event(db):
    t = SlotTracker(db); t.ingest("A-02-1", R(sku="SKU-2002"))
    t.ingest("A-02-1", R(sku="SKU-1001")); r = t.ingest("A-02-1", R(sku="SKU-1001"))
    assert "SKU_CHANGED" in r.events


def test_damage_event_only_for_new_flags(db):
    t = SlotTracker(db); t.ingest("A-02-1", R(sku="SKU-2002"))
    t.ingest("A-02-1", R(sku="SKU-2002", damage=["torn_wrap"]))
    r = t.ingest("A-02-1", R(sku="SKU-2002", damage=["torn_wrap"]))
    assert r.events == ["DAMAGE_FLAGGED"]


def test_wrong_location_against_expected_sku(db):
    t = SlotTracker(db); t.ingest("A-01-1", empty())
    t.ingest("A-01-1", R(sku="SKU-2002")); r = t.ingest("A-01-1", R(sku="SKU-2002"))
    assert "WRONG_LOCATION" in r.events


def test_wrong_location_on_baseline(db):
    assert "WRONG_LOCATION" in SlotTracker(db).ingest("A-01-1", R(sku="SKU-2002")).events


def test_low_confidence_goes_to_review_and_changes_nothing(db):
    t = SlotTracker(db); t.ingest("A-02-1", R(sku="SKU-2002"))
    r = t.ingest("A-02-1", R(sku="SKU-1001", conf=0.2))
    assert r.status == "review" and db.get_state("A-02-1")["sku"] == "SKU-2002"
    assert len(db.review_queue()) == 1


def test_unknown_sku_goes_to_review(db):
    assert SlotTracker(db).ingest("A-02-1", R(sku="SKU-9999")).status == "review"


def test_overcapacity_goes_to_review(db):
    assert SlotTracker(db).ingest("A-02-1", R(count=2)).status == "review"


def test_count_mismatch_goes_to_review(db):
    assert SlotTracker(db).ingest("A-02-1", R(count=2, n_listed=1)).status == "review"


def test_unknown_slot_raises(db):
    import pytest
    with pytest.raises(KeyError):
        SlotTracker(db).ingest("Z-99-9", empty())


def test_damage_on_first_sighting_is_evented(db):
    """A slot first seen already damaged must still raise DAMAGE_FLAGGED (state, not just a diff)."""
    from waresight.schemas import SceneReading
    from waresight.tracker import SlotTracker
    from .fakes import reading

    tracker = SlotTracker(db, commit_streak=2, min_confidence=0.5)
    first = SceneReading.model_validate(reading(damage=["torn_wrap"]))
    res = tracker.ingest("A-01-1", first)
    assert "BASELINE" in res.events and "DAMAGE_FLAGGED" in res.events
    types = {r[0] for r in db.conn.execute("SELECT type FROM events WHERE slot_id='A-01-1'")}
    assert "DAMAGE_FLAGGED" in types


@pytest.fixture
def mdb(db):
    """The test db with the frontend migration applied: review_resolutions and sighting columns exist."""
    from waresight.migrations import apply_migrations
    apply_migrations(db)
    return db


def test_repeated_sighting_of_same_problem_is_one_review_item(mdb):
    """A camera re-reads every slot every cycle. An unknown SKU seen five times is one thing to fix,
    not five queue items. Regression: the review gate ran before dedup and opened a row per frame."""
    db, t = mdb, SlotTracker(mdb)
    ids = []
    for _ in range(5):
        r = t.ingest("A-02-1", SceneReading.model_validate(reading(sku="SKU-9999")))
        assert r.status == "review"
        ids.append(r.obs_id)
    assert len(set(ids)) == 1, f"expected one open item, got {ids}"
    queue = db.review_queue()
    assert len(queue) == 1 and queue[0]["sightings"] == 5


def test_a_different_problem_still_opens_its_own_item(mdb):
    db, t = mdb, SlotTracker(mdb)
    t.ingest("A-02-1", SceneReading.model_validate(reading(sku="SKU-9999")))
    t.ingest("A-02-1", SceneReading.model_validate(reading(conf=0.1)))
    reasons = {q["review_reason"] for q in db.review_queue()}
    assert len(reasons) == 2


def test_resolving_a_review_reopens_when_the_problem_returns(mdb):
    db, t = mdb, SlotTracker(mdb)
    first = t.ingest("A-02-1", SceneReading.model_validate(reading(sku="SKU-9999")))
    db.add_review_resolution(first.obs_id, "reject", None, "bad label", "tester")
    db.commit()
    again = t.ingest("A-02-1", SceneReading.model_validate(reading(sku="SKU-9999")))
    assert again.obs_id != first.obs_id
    assert [q["obs_id"] for q in db.review_queue()] == [again.obs_id]
