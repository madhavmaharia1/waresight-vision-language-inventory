from __future__ import annotations

import io
import json
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from waresight.api.main import create_app


def _client(tmp_path, auth_mode="off"):
    app = create_app(db_path=str(tmp_path / "api.db"), media_dir=str(tmp_path / "media"),
                     auth_mode=auth_mode, mock_mode=True, seed=True)
    return TestClient(app)


@pytest.fixture
def client(tmp_path):
    with _client(tmp_path) as c:
        yield c


@pytest.fixture
def local_client(tmp_path):
    with _client(tmp_path, auth_mode="local") as c:
        yield c


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (400, 200), (90, 90, 90)).save(buf, format="JPEG")
    return buf.getvalue()


def _login(client: TestClient, username: str, password: str = "waresight") -> str:
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["csrf_token"]


def test_health_meta_summary(client):
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    meta = client.get("/api/v1/meta").json()
    assert meta["mock_mode"] is True
    assert meta["features"]["chat"] is True

    summary = client.get("/api/v1/summary").json()
    assert summary["total_slots"] == 18
    assert summary["occupied"] + summary["empty"] + summary["not_yet_observed"] == 18


def test_zones_slots_cameras_skus(client):
    zones = client.get("/api/v1/zones").json()
    assert [z["zone_id"] for z in zones] == ["zone-A", "zone-B", "zone-C"]

    slots = client.get("/api/v1/slots?limit=100").json()
    assert len(slots["items"]) == 18
    slot = slots["items"][0]
    assert slot["slot_id"] and "roi" in slot and "state" in slot

    detail = client.get(f"/api/v1/slots/{slot['slot_id']}").json()
    assert detail["slot_id"] == slot["slot_id"]

    cameras = client.get("/api/v1/cameras").json()
    assert len(cameras) == 3
    camera = client.get("/api/v1/cameras/cam-A1").json()
    assert camera["camera"]["slot_count"] == 6
    assert len(camera["slots"]) == 6

    skus = client.get("/api/v1/skus").json()
    assert len(skus["items"]) == 8
    locations = client.get("/api/v1/skus/SKU-1001/locations").json()
    assert locations["sku"]["sku"] == "SKU-1001"
    assert isinstance(locations["slots"], list)


def test_events_and_timeseries(client):
    events = client.get("/api/v1/events?limit=5").json()
    assert len(events["items"]) <= 5
    if events["items"]:
        event = events["items"][0]
        assert event["event_id"] and event["type"] and event["severity"]
        assert client.get(f"/api/v1/events/{event['event_id']}").status_code == 200
        exported = client.get("/api/v1/events/export")
        assert exported.status_code == 200
        assert exported.headers["content-type"].startswith("text/csv")

    series = client.get("/api/v1/timeseries?metric=occupied_slots&bucket=1h").json()
    assert series["metric"] == "occupied_slots"
    assert isinstance(series["points"], list)


def test_review_resolve_then_conflict(client):
    items = client.get("/api/v1/review").json()["items"]
    assert items
    obs_id = items[0]["obs_id"]
    first = client.post(f"/api/v1/review/{obs_id}/resolve", json={"decision": "accept"})
    assert first.status_code == 200, first.text
    assert first.json()["decision"] == "accept"
    second = client.post(f"/api/v1/review/{obs_id}/resolve", json={"decision": "reject"})
    assert second.status_code == 409
    assert second.headers["content-type"].startswith("application/problem+json")


def test_frame_upload_validation_and_job(client):
    bad = client.post("/api/v1/cameras/cam-A1/frames",
                      files={"file": ("bad.jpg", b"not an image", "image/jpeg")})
    assert bad.status_code == 415

    good = client.post("/api/v1/cameras/cam-A1/frames",
                       files={"file": ("frame.jpg", _jpeg(), "image/jpeg")})
    assert good.status_code == 202, good.text
    job_id = good.json()["job_id"]
    for _ in range(40):
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["status"] in {"done", "failed"}:
            break
        time.sleep(0.1)
    assert job["status"] == "done"
    assert len(client.get("/api/v1/cameras/cam-A1/frame").content) > 0


def test_auth_off_is_admin(client):
    me = client.get("/api/v1/auth/me").json()
    assert me["role"] == "admin"
    assert me["auth_mode"] == "off"


def test_auth_roles_and_csrf(local_client):
    assert local_client.get("/api/v1/auth/me").status_code == 401

    viewer_csrf = _login(local_client, "viewer1")
    viewer = local_client.get("/api/v1/auth/me").json()
    assert viewer["role"] == "viewer"

    denied = local_client.post(
        "/api/v1/alert-rules",
        headers={"x-csrf-token": viewer_csrf},
        json={"name": "Nope", "enabled": True,
              "match": {"event_types": ["READ_FAILED"], "severities": [], "zone_ids": [], "skus": []},
              "channels": ["in_app"], "cooldown_s": 300})
    assert denied.status_code == 403

    missing_csrf = local_client.put("/api/v1/system/settings", json={})
    assert missing_csrf.status_code == 403

    local_client.post("/api/v1/auth/logout")
    admin_csrf = _login(local_client, "talha")
    created = local_client.post(
        "/api/v1/alert-rules",
        headers={"x-csrf-token": admin_csrf},
        json={"name": "Read failures", "enabled": True,
              "match": {"event_types": ["READ_FAILED"], "severities": [], "zone_ids": [], "skus": []},
              "channels": ["in_app"], "cooldown_s": 120})
    assert created.status_code == 201, created.text


def test_stream_headers(client):
    with client.stream("GET", "/api/v1/stream?topics=slots,events") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-cache"


def test_chat_stream_has_start_and_end(client):
    created = client.post("/api/v1/chat/conversations", json={"title": "API test"})
    assert created.status_code == 201
    conv_id = created.json()["conv_id"]
    response = client.post(f"/api/v1/chat/conversations/{conv_id}/messages",
                           json={"content": "Where is SKU-1001?"})
    assert response.status_code == 200
    body = response.text
    assert "event: message.start" in body
    assert "event: message.end" in body
    detail = client.get(f"/api/v1/chat/conversations/{conv_id}").json()
    assert len(detail["messages"]) >= 2


def test_p1_audit_annotation_and_alerts(client):
    audit = client.post("/api/v1/audits", json={"name": "Spot check", "sample_size": 3})
    assert audit.status_code == 201, audit.text
    audit_id = audit.json()["audit_id"]
    detail = client.get(f"/api/v1/audits/{audit_id}").json()
    assert len(detail["entries"]) == 3
    entry = detail["entries"][0]
    truth = {"occupied": False, "load_state": None, "sku": None, "label_text": None, "damage": []}
    recorded = client.put(f"/api/v1/audits/{audit_id}/entries/{entry['slot_id']}",
                          json={"truth": truth})
    assert recorded.status_code == 200, recorded.text
    assert recorded.json()["truth"]["occupied"] is False
    assert client.post(f"/api/v1/audits/{audit_id}/close").status_code == 200
    assert client.get("/api/v1/kpis").json()["ledger_accuracy"]["audits"] >= 1

    created_set = client.post("/api/v1/annotation/sets", json={"name": "Labels"})
    assert created_set.status_code == 201
    set_id = created_set.json()["set_id"]
    observation = client.get("/api/v1/review").json()["items"][0]["obs_id"]
    item = client.post(f"/api/v1/annotation/sets/{set_id}/items",
                       data={"obs_id": str(observation)})
    assert item.status_code == 201, item.text
    item_id = item.json()["item_id"]
    saved = client.put(f"/api/v1/annotation/items/{item_id}", json={
        "pallet_count": 1,
        "pallets": [{"load_state": "loaded", "label_text": "SKU-1001", "sku": "SKU-1001",
                     "damage": [], "legible": True}],
        "notes": "clear",
    })
    assert saved.status_code == 200
    export = client.get(f"/api/v1/annotation/sets/{set_id}/export?format=counts")
    assert export.status_code == 200
    assert b"pallet_count" in export.content

    rule = client.post("/api/v1/alert-rules", json={
        "name": "Read failures", "enabled": True,
        "match": {"event_types": ["READ_FAILED"], "severities": [], "zone_ids": [], "skus": []},
        "channels": ["in_app"], "cooldown_s": 60})
    assert rule.status_code == 201
    assert client.delete(f"/api/v1/alert-rules/{rule.json()['rule_id']}").status_code == 204
    assert client.post("/api/v1/notifications/read", json={"all": True}).status_code == 204


def test_demo_endpoints_are_gone(client):
    """The demo section was removed. /demo/reset cleared every table without a WHERE clause and then
    re-seeded a three-camera fixture, which destroyed a real workspace; the endpoint must not come back."""
    assert client.post("/api/v1/demo/reset").status_code == 404
    assert client.post("/api/v1/demo/scenarios/morning-shift/run").status_code == 404
    assert client.get("/api/v1/demo/scenarios").status_code == 404
