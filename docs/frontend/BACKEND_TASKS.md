# Backend tasks needed to serve the frontend

The frontend can be built entirely from `fixtures/`. These tasks make the real API exist. Each task lists the pages that depend on it.
Reference implementation of every response shape: `tools/make_fixtures.py` (serializers) and `fixtures/` (validated against `openapi.yaml`).

| ID | Task | Detail | Needed by | Pri |
|---|---|---|---|---|
| T0 | Schema safety (**done**) | `db.py` `add_camera` and `add_slot` now insert with explicit columns and upsert, so they work after the migration and never wipe `zone_id`, `grid_row`, `grid_col`. Tests in `tests/test_db_migration.py` | all | P0 |
| T1 | API skeleton | FastAPI app in `waresight/api/` (`main.py`, `deps.py`, `routers/`, `serializers.py`, `problems.py`, `sse.py`). Prefix `/api/v1`. Apply `migrations/001_frontend_support.sql` at startup and record `app_meta.schema_version`. RFC 9457 error handler. Cursor pagination helper (opaque base64 of the last id). `Idempotency-Key` store. Add the missing repository methods: `list_cameras`, `list_skus`, `list_observations(slot_id, status, cursor)`, `get_observation`, `list_events(filters, cursor)` | everything | P0 |
| T2 | Media | Save each frame and crop under `WARESIGHT_MEDIA_DIR`; fill `observations.frame_id, crop_path, latency_s, attempts, model, simulated`. Image endpoints with `?w=` resize, `ETag`, `Cache-Control: private, max-age=300` | zone view, drawer, review, events | P0 |
| T3 | Jobs and ingest | `POST /cameras/{id}/frames`: validate type with Pillow (not the filename) and size, store the frame, run `pipeline.process_frame` in a worker pool. Add a progress callback and return obs ids from `process_frame`. Emit `job.progress`, `job.completed`, `slot.updated`, `event.created`, `review.created`. Token-bucket rate limit for L1 actions per user | ingest, zone view | P0 |
| T4 | Review and overrides | One transaction per resolution. **accept**: apply the observation's reading as committed state through the tracker's diff path, bypassing the debounce (add `SlotTracker.force_commit(slot_id, signature, obs_id, actor)`), then write `REVIEW_RESOLVED`. **reject**: only the resolution row and `REVIEW_RESOLVED`. **edit**: apply the `SlotEdit` as committed state, write `MANUAL_OVERRIDE` and `REVIEW_RESOLVED`. 409 if already resolved. Write `audit_log`. Publish `review.resolved` and `slot.updated`. Same logic for `POST /slots/{id}/override` with a required reason | review, drawer | P0 |
| T5 | Agent streaming | `ChatAgent.ask_stream()` generator yielding the events in `FRONTEND_PLAN_SVELTEKIT.md` section 8. Persist conversations, messages, tool calls. Inject page context as a system line. Extract references (slot ids, SKUs) from tool results. Tool registry with levels: L0 runs; L1 and L2 create an `approvals` row, emit `approval.request` and wait for `decideApproval`. Add the L1 tool `request_fresh_reading(slot_id)`. Stop flag. Strip `<think>`. Model down: `error` event with code `model_unavailable`. Tests with the scripted fake client | chat | P0 |
| T6 | SSE hub | In-process pub/sub with monotonic event ids, a ring buffer of the last 500 for `Last-Event-ID` resume, topic filter, `: ping` every 15 s. Publish from tracker, jobs, review, settings and alerts | all live updates | P0 |
| T7 | Auth and roles | Local users (argon2 or bcrypt), session cookie, CSRF check on unsafe methods, role dependency using `x-required-role`, API keys (hashed), login rate limit, `WARESIGHT_AUTH=off` treats every request as admin | login, gating, settings | P0 |
| T8 | Summary and time series | Extend `db.summary()` to the `Summary` schema (per-zone counts, stale, wrong-location, 24 h counters). `timeseries` from observations and events bucketed by `5m|1h|1d` | overview | P0 |
| T9 | Zones, cameras, ROI | CRUD with validation. `rois_etag` is a hash of the slot ROI rows; `PUT /cameras/{id}/rois` requires `If-Match` and returns 412 on mismatch | zone view, calibration | P1 |
| T10 | System and models | Health check of each model server (`GET /models`, 3 s timeout, every 30 s, publish `health.changed`). Runtime settings (apply `commit_streak` and `min_confidence` immediately). `/system/env` from `eval/collect_env.py` as JSON | models page | P1 |
| T11 | Alerts | Engine subscribed to new events: match rules, cooldown, channels `in_app` (notifications) and `slack` (POST to the webhook). In `shadow` rollout mode record `suppressed_shadow`. Webhook stored write-only | alerts | P1 |
| T12 | Audit and KPIs | Seeded random sample of slots, ledger snapshot, accuracy on close, KPI aggregation including locate trials | audit | P1 |
| T13 | Evaluation readers | Read `WARESIGHT_RESULTS_DIR/*.json` written by `eval/eval_crops.py`; compare with `eval.eval_crops.compare`; failures join the crop path under `WARESIGHT_DATA_DIR`. Resolve paths and refuse anything outside those directories | evaluation | P1 |
| T14 | Annotation | Sets and items, image upload, JSONL export (`counts` is the row format `eval_crops.py` reads) | annotate | P1 |
| T15 | Demo scenarios | Mock mode only. Scripted readings through the real tracker, flagged `simulated`; `demo/reset` | demo | P1 |

## P0 endpoint subset (enough for the demo)
`getHealth, getMeta, login, logout, getMe, getSummary, getTimeSeries, listZones, getZone, listCameras, getLatestFrame, uploadFrame, getJob, listJobs, listSlots, getSlot, listSlotObservations, listSlotEvents, getObservationImage, listEvents, listReview, resolveReviewItem, listSkus, getSkuLocations, streamEvents, listConversations, createConversation, getConversation, sendMessage, stopGeneration, decideApproval, listModelEndpoints`.

## Acceptance for the backend
1. **Contract:** every response validates against `openapi.yaml` (reuse `tools/validate_fixtures.py` logic against live responses).
2. **Security:** role matrix test per endpoint, CSRF missing returns 403, path traversal on image and dataset routes is refused, upload of a non-image renamed `.jpg` is rejected, oversized upload returns 413, SQL always parameterised, label text never interpolated into prompts as instructions.
3. **Concurrency:** two reviewers resolving one item gives one 200 and one 409.
4. **Existing behaviour:** all 55 current tests keep passing; the debounce and review-gate rules in `tracker.py` are unchanged for the camera path.
