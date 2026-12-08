"""Background ingest jobs and live publication."""
from __future__ import annotations

import threading

from ..db import InventoryDB
from ..pallet_reader import PalletReader
from ..pipeline import process_frame
from ..tracker import SlotTracker
from .deps import open_db, runtime_settings
from .serializers import Serializer

_MOCK_SKUS = ["SKU-1001", "SKU-2002", "SKU-3003", "SKU-4004",
              "SKU-5005", "SKU-6006", "SKU-7007", "SKU-8008"]


def slot_outcome_json(outcome) -> dict:
    result = outcome.result
    return {
        "slot_id": outcome.slot_id,
        "read_ok": outcome.read_ok,
        "latency_s": round(outcome.latency_s, 2) if outcome.latency_s is not None else 0.0,
        "status": result.status if result else None,
        "events": list(result.events) if result else [],
        "obs_id": result.obs_id if result else None,
        "error": outcome.error,
    }


def get_reader(state) -> PalletReader:
    if getattr(state, "reader", None) is not None:
        return state.reader
    if getattr(state, "mock_mode", False):
        from ..mock import MockOpenAI
        client = MockOpenAI(_MOCK_SKUS)
    else:
        from ..config import make_client
        client = make_client(state.settings.vision)
    ep = state.settings.vision
    return PalletReader(client, ep.model, ep.temperature,
                        state.settings.max_image_side, extra_body=ep.extra_body,
                        max_tokens=ep.max_tokens)


def get_agent_client(state):
    if getattr(state, "agent_client", None) is not None:
        return state.agent_client
    if getattr(state, "mock_mode", False):
        from ..mock import MockOpenAI
        return MockOpenAI(_MOCK_SKUS)
    from ..config import make_client
    return make_client(state.settings.agent)


def run_frame_job(app, job_id: str, camera_id: str, frame: bytes, frame_rel: str,
                  frame_id: int, simulated: bool) -> None:
    state = app.state
    db: InventoryDB = open_db(app)
    owns_db = state.db_path != ":memory:"
    try:
        settings = runtime_settings(db, state.settings)
        settings["mock_mode"] = state.mock_mode
        tracker = SlotTracker(db, settings["commit_streak"], settings["min_confidence"])
        reader = get_reader(state)
        total = len(db.slots_for_camera(camera_id))
        outcomes: list[dict] = []
        ser = Serializer(db, settings)

        db.update_job(job_id, status="running", summary={
            "progress": {"done": 0, "total": total}, "outcomes": [], "frame_id": frame_id})
        state.hub.publish("job.progress", {"job_id": job_id, "done": 0, "total": total,
                                           "outcome": None})

        def on_outcome(outcome):
            outcomes.append(slot_outcome_json(outcome))
            progress = {"done": len(outcomes), "total": total}
            db.update_job(job_id, summary={"progress": progress, "outcomes": outcomes,
                                           "frame_id": frame_id})
            state.hub.publish("job.progress", {
                "job_id": job_id, "done": len(outcomes), "total": total,
                "outcome": outcomes[-1]})
            slot = ser.slot(outcome.slot_id)
            if slot:
                state.hub.publish("slot.updated", {"slot": slot})
            result = outcome.result
            if result and result.obs_id:
                for event in db.list_events(slot_id=outcome.slot_id, limit=30):
                    if event.get("obs_id") == result.obs_id:
                        state.hub.publish("event.created", {"event": ser.event(event)})
                if result.status == "review":
                    obs = db.get_observation(result.obs_id)
                    # Repeat sightings fold into the open item; only announce one the UI has not seen yet.
                    if obs and (obs.get("review_sightings") or 1) <= 1:
                        state.hub.publish("review.created", {"item": ser.review(obs)})

        process_frame(
            db, reader, tracker, camera_id, frame, frame_rel, settings["parallel_reads"],
            on_outcome=on_outcome, media_dir=state.media_dir, frame_id=frame_id,
            job_id=job_id, model=state.settings.vision.model, simulated=simulated)
        db.update_job(job_id, status="done", finished=True, summary={
            "progress": {"done": len(outcomes), "total": total},
            "outcomes": outcomes, "frame_id": frame_id})
        job = db.get_job(job_id)
        if job:
            state.hub.publish("job.completed", {"job": ser.job(job)})
    except Exception as exc:  # never let a worker die silently
        try:
            db.update_job(job_id, status="failed", finished=True,
                          summary={"error": f"{type(exc).__name__}: {exc}"})
            job = db.get_job(job_id)
            if job:
                state.hub.publish("job.completed", {"job": Serializer(db, {"mock_mode": state.mock_mode}).job(job)})
        except Exception:
            pass
    finally:
        if owns_db:
            db.close()


def start_frame_job(app, job_id: str, camera_id: str, frame: bytes, frame_rel: str,
                    frame_id: int, simulated: bool) -> None:
    thread = threading.Thread(
        target=run_frame_job,
        args=(app, job_id, camera_id, frame, frame_rel, frame_id, simulated),
        name=f"ingest-{job_id}", daemon=True)
    thread.start()
