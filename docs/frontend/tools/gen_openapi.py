#!/usr/bin/env python3
"""Generate ../openapi.yaml for the WareSight API v1 (the contract the frontend is built against).
Edit this file, rerun, and the spec stays consistent:  python gen_openapi.py && openapi-spec-validator ../openapi.yaml
"""
import yaml, pathlib

S = {}   # components.schemas
def ref(n): return {"$ref": f"#/components/schemas/{n}"}
def obj(props, required=None, extra=False, desc=None):
    d = {"type": "object", "properties": props, "additionalProperties": extra}
    if required is None: required = [k for k, v in props.items() if not v.get("x-optional")]
    if required: d["required"] = required          # OAS 3.0 forbids an empty required list
    for v in props.values(): v.pop("x-optional", None)
    if desc: d["description"] = desc
    return d
def opt(s): s = dict(s); s["x-optional"] = True; return s
def s_(**k): return {"type": "string", **k}
def i_(**k): return {"type": "integer", **k}
def n_(**k): return {"type": "number", **k}
def b_(**k): return {"type": "boolean", **k}
def arr(item, **k): return {"type": "array", "items": item, **k}
def enum(*v): return {"type": "string", "enum": list(v)}
def nullable(s):
    if "$ref" in s: return {"allOf": [s], "nullable": True}      # siblings of $ref are ignored in OAS 3.0
    s = dict(s); s["nullable"] = True; return s
TS = s_(format="date-time", description="ISO 8601, UTC")
def page(item): return obj({"items": arr(item), "next_cursor": nullable(s_(description="opaque; pass back as ?cursor="))})

# ------------------------------------------------------------------ enums
S["LoadState"] = enum("loaded", "partial", "empty_pallet")
S["DamageFlag"] = enum("crushed_box", "torn_wrap", "tilted_load", "broken_pallet", "wet", "other")
S["EventType"] = enum("BASELINE", "PALLET_PLACED", "PALLET_REMOVED", "SKU_CHANGED", "LOAD_STATE_CHANGED", "DAMAGE_FLAGGED",
                      "WRONG_LOCATION", "NEEDS_REVIEW", "READ_FAILED", "REVIEW_RESOLVED", "MANUAL_OVERRIDE")
S["Severity"] = enum("info", "warn", "critical")
S["ObservationStatus"] = enum("unchanged", "pending", "committed", "review")
S["SlotStatus"] = enum("unknown", "occupied", "empty")
S["Role"] = enum("viewer", "operator", "reviewer", "admin")
S["PermissionLevel"] = enum("L0", "L1", "L2")
S["RolloutMode"] = enum("shadow", "assisted", "trusted")
S["JobStatus"] = enum("queued", "running", "done", "failed", "cancelled")
S["HealthStatus"] = enum("up", "down", "unknown")

# ------------------------------------------------------------------ core domain
S["Problem"] = obj({"type": s_(), "title": s_(), "status": i_(), "detail": s_(), "code": s_(description="stable machine code, e.g. slot_not_found"),
                    "errors": opt(arr(obj({"field": s_(), "message": s_()})))}, desc="RFC 9457 problem+json")
S["Roi"] = obj({k: n_(minimum=0, maximum=1) for k in ("x0", "y0", "x1", "y1")}, desc="Normalised crop region inside the camera frame")
S["SlotPending"] = obj({"occupied": b_(), "load_state": nullable(ref("LoadState")), "sku": nullable(s_()), "damage": arr(ref("DamageFlag"))})
S["SlotState"] = obj({
    "status": ref("SlotStatus"), "load_state": nullable(ref("LoadState")), "sku": nullable(s_()), "sku_name": nullable(s_()),
    "label_text": nullable(s_(description="UNTRUSTED text read from an image. Render as plain text only.")),
    "damage": arr(ref("DamageFlag")), "updated_at": nullable(TS),
    "pending": nullable(ref("SlotPending")), "pending_streak": i_(), "commit_streak_required": i_()})
S["SlotFlags"] = obj({"stale": b_(), "wrong_location": b_(), "damaged": b_(), "needs_review": b_()})
S["ObservationRef"] = obj({"obs_id": i_(), "ts": TS, "status": ref("ObservationStatus"), "confidence": n_(), "image_url": nullable(s_())})
S["Slot"] = obj({
    "slot_id": s_(), "zone_id": nullable(s_()), "camera_id": s_(), "aisle": s_(), "bay": i_(), "level": i_(),
    "grid_row": nullable(i_()), "grid_col": nullable(i_()), "roi": ref("Roi"), "expected_sku": nullable(s_()), "capacity": i_(),
    "state": ref("SlotState"), "flags": ref("SlotFlags"), "last_observation": nullable(ref("ObservationRef"))})
S["ZoneCounts"] = obj({k: i_() for k in ("total", "occupied", "empty", "unknown", "damaged", "needs_review", "wrong_location", "stale")})
S["Zone"] = obj({"zone_id": s_(), "name": s_(), "description": s_(), "grid_rows": i_(), "grid_cols": i_(), "camera_ids": arr(s_()),
                 "counts": ref("ZoneCounts"), "last_frame_at": nullable(TS), "latest_frame_url": nullable(s_())})
S["Camera"] = obj({"camera_id": s_(), "zone_id": nullable(s_()), "aisle": s_(), "description": s_(),
                   "source_type": enum("upload", "http_poll", "rtsp"), "source_url": nullable(s_()), "poll_interval_s": nullable(i_()),
                   "latest_frame_url": nullable(s_()), "last_frame_at": nullable(TS), "slot_count": i_(), "rois_etag": s_()})
S["ZoneDetail"] = obj({"zone": ref("Zone"), "cameras": arr(ref("Camera")), "slots": arr(ref("Slot"))})
S["PalletReading"] = obj({"load_state": ref("LoadState"), "label_text": nullable(s_()), "sku": nullable(s_()), "stack_layers": nullable(i_()),
                          "damage": arr(ref("DamageFlag")), "legible": b_(), "confidence": n_(minimum=0, maximum=1)})
S["SceneReading"] = obj({"pallet_count": i_(), "pallets": arr(ref("PalletReading")), "scene_confidence": n_(), "notes": nullable(s_())})
S["ReviewResolution"] = obj({"obs_id": i_(), "decision": enum("accept", "reject", "edit"), "edits": nullable(ref("SlotEdit")), "note": nullable(s_()),
                             "resolved_by": s_(), "resolved_at": TS})
S["Observation"] = obj({
    "obs_id": i_(), "slot_id": s_(), "ts": TS, "status": ref("ObservationStatus"), "confidence": n_(), "review_reason": nullable(s_()),
    "reading": ref("SceneReading"), "image_url": nullable(s_()), "frame_id": nullable(i_()), "latency_s": nullable(n_()),
    "attempts": nullable(i_()), "model": nullable(s_()), "simulated": b_(), "job_id": nullable(s_()), "resolution": nullable(ref("ReviewResolution"))})
S["Event"] = obj({"event_id": i_(), "ts": TS, "slot_id": s_(), "zone_id": nullable(s_()), "type": ref("EventType"), "severity": ref("Severity"),
                  "detail": {"type": "object", "additionalProperties": True}, "obs_id": nullable(i_()), "simulated": b_()})
S["SlotEdit"] = obj({"occupied": b_(), "load_state": nullable(ref("LoadState")), "sku": nullable(s_()), "label_text": nullable(s_()),
                     "damage": arr(ref("DamageFlag"))})
S["ReviewItem"] = obj({"obs_id": i_(), "slot_id": s_(), "zone_id": nullable(s_()), "ts": TS, "reason": s_(), "confidence": n_(),
                       "reading": ref("SceneReading"), "image_url": nullable(s_()), "current_state": ref("SlotState"),
                       "expected_sku": nullable(s_()), "simulated": b_()})
S["ResolveRequest"] = obj({"decision": enum("accept", "reject", "edit"), "edits": opt(ref("SlotEdit")), "note": opt(s_(maxLength=500))})
S["Sku"] = obj({"sku": s_(), "name": s_(), "pallets_on_hand": i_(), "locations": i_()})
S["SkuLocations"] = obj({"sku": ref("Sku"), "slots": arr(ref("Slot"))})
S["Summary"] = obj({
    "total_slots": i_(), "occupied": i_(), "empty": i_(), "not_yet_observed": i_(), "occupied_with_damage": i_(),
    "observations_in_review_queue": i_(), "open_review_items": i_(), "wrong_location_slots": i_(), "stale_slots": i_(),
    "events_last_24h": i_(), "read_failures_24h": i_(), "last_frame_at": nullable(TS), "rollout_mode": ref("RolloutMode"), "mock_mode": b_(),
    "per_aisle": arr(obj({"aisle": s_(), "slots": i_(), "occupied": i_(), "not_yet_observed": i_()})),
    "per_zone": arr(obj({"zone_id": s_(), "name": s_(), "counts": ref("ZoneCounts")}))})
S["TimeSeries"] = obj({"metric": enum("occupied_slots", "events", "review_items", "read_failures", "read_latency_p50", "read_latency_p95", "parse_retries"),
                       "bucket": enum("5m", "1h", "1d"), "unit": s_(), "points": arr(obj({"t": TS, "value": n_()}))})
S["SlotOutcome"] = obj({"slot_id": s_(), "read_ok": b_(), "latency_s": n_(), "status": nullable(ref("ObservationStatus")),
                        "events": arr(ref("EventType")), "obs_id": nullable(i_()), "error": nullable(s_())})
S["Job"] = obj({"job_id": s_(), "kind": enum("ingest_frame", "reread_slot", "reread_zone", "demo_scenario"), "camera_id": nullable(s_()),
                "status": ref("JobStatus"), "created_at": TS, "finished_at": nullable(TS), "progress": obj({"done": i_(), "total": i_()}),
                "outcomes": arr(ref("SlotOutcome")), "frame_id": nullable(i_())})
S["ModelEndpointStatus"] = obj({
    "role": enum("vision", "agent"), "base_url": s_(), "model": s_(), "status": ref("HealthStatus"), "latency_ms": nullable(i_()),
    "served_models": arr(s_()), "extra_body": {"type": "object", "additionalProperties": True}, "max_tokens": i_(),
    "thinking": enum("off", "on", "unknown"), "last_checked_at": nullable(TS), "error": nullable(s_())})
S["Settings"] = obj({
    "rollout_mode": ref("RolloutMode"), "commit_streak": i_(minimum=1, maximum=10), "min_confidence": n_(minimum=0, maximum=1),
    "parallel_reads": i_(minimum=1, maximum=16), "max_image_side": i_(), "temperature": n_(), "stale_after_s": i_(),
    "frame_retention_days": i_(), "timezone": s_(), "slack_webhook_configured": b_()})
S["Reference"] = obj({"type": enum("slot", "sku", "event", "zone"), "id": s_(), "label": opt(s_())})
S["ToolCallRecord"] = obj({"call_id": s_(), "name": s_(), "arguments": {"type": "object", "additionalProperties": True}, "level": ref("PermissionLevel"),
                           "status": enum("ok", "error", "pending_approval", "denied"), "duration_ms": nullable(i_()), "result_preview": nullable(s_())})
S["Message"] = obj({"msg_id": i_(), "role": enum("user", "assistant"), "content": s_(), "references": arr(ref("Reference")),
                    "tool_calls": arr(ref("ToolCallRecord")), "usage": nullable(obj({"prompt_tokens": i_(), "completion_tokens": i_()})), "created_at": TS})
S["Conversation"] = obj({"conv_id": s_(), "title": s_(), "created_at": TS, "updated_at": TS, "message_count": i_()})
S["ConversationDetail"] = obj({"conversation": ref("Conversation"), "messages": arr(ref("Message"))})
S["ChatRequest"] = obj({"content": s_(minLength=1, maxLength=4000),
                        "context": opt(obj({"page": opt(s_()), "slot_id": opt(s_()), "zone_id": opt(s_()), "sku": opt(s_())}, required=[]))})
S["Approval"] = obj({"approval_id": s_(), "action": s_(), "args": {"type": "object", "additionalProperties": True}, "level": enum("L1", "L2"),
                     "summary": s_(), "status": enum("pending", "approved", "denied", "expired"), "created_at": TS})
S["AlertRule"] = obj({"rule_id": s_(), "name": s_(), "enabled": b_(),
                      "match": obj({"event_types": arr(ref("EventType")), "severities": arr(ref("Severity")), "zone_ids": arr(s_()), "skus": arr(s_())}, required=[]),
                      "channels": arr(enum("in_app", "slack")), "cooldown_s": i_()})
S["AlertDelivery"] = obj({"delivery_id": i_(), "rule_id": nullable(s_()), "event_id": nullable(i_()), "channel": s_(),
                          "status": enum("sent", "suppressed_shadow", "suppressed_cooldown", "failed"), "detail": nullable(s_()), "ts": TS})
S["Notification"] = obj({"notif_id": i_(), "event_id": nullable(i_()), "title": s_(), "body": s_(), "severity": ref("Severity"), "created_at": TS,
                         "read_at": nullable(TS), "link": nullable(s_(description="in-app route, e.g. /slots/A-02-1"))})
S["AuditEntry"] = obj({"slot_id": s_(), "ledger": ref("SlotEdit"), "truth": nullable(ref("SlotEdit")), "match": nullable(b_()),
                       "checked_by": nullable(s_()), "checked_at": nullable(TS)})
S["Audit"] = obj({"audit_id": s_(), "name": s_(), "created_at": TS, "sample_size": i_(), "status": enum("open", "closed"),
                  "checked": i_(), "matches": i_(), "entries": opt(arr(ref("AuditEntry")))})
S["KpiReport"] = obj({
    "ledger_accuracy": obj({"current": nullable(n_()), "audits": i_(), "series": arr(obj({"t": TS, "value": n_(), "audit_id": s_()}))}),
    "time_to_locate": obj({"chat_median_s": nullable(n_()), "manual_median_s": nullable(n_()), "n_chat": i_(), "n_manual": i_()}),
    "review_queue_rate": obj({"value": nullable(n_()), "window_days": i_()}),
    "alert_rejection_rate": obj({"value": nullable(n_()), "note": s_()}),
    "mis_slotted_found": i_(), "damage_flagged": i_(), "baseline_note": s_()})
S["EvalSummary"] = obj({
    "n": i_(), "parse_failures": i_(), "exact_match": n_(), "within_1": n_(), "mae": n_(), "mean_signed_error": nullable(n_()),
    "presence_precision": n_(), "presence_recall": n_(), "presence_f1": n_(), "median_latency_s": n_(),
    "baselines": obj({"always_0_exact": n_(), "majority_class": i_(), "majority_exact": n_(), "guess_from_prior_exact": n_()}),
    "by_kind": {"type": "object", "additionalProperties": obj({"n": i_(), "exact_match": n_()})},
    "confusion_gt_pred": {"type": "object", "additionalProperties": i_(), "description": "keys like '2->3' or '1->None'"},
    "exact_match_ci95": arr(n_(), minItems=2, maxItems=2), "request_errors": opt(i_())})
S["EvalRunListItem"] = obj({"name": s_(), "model": s_(), "split": s_(), "n": i_(), "exact_match": n_(), "mae": n_(), "created_at": TS,
                            "synthetic_fixture": opt(b_())})
S["EvalRun"] = obj({"name": s_(), "model": s_(), "split": s_(), "extra_body": {"type": "object", "additionalProperties": True},
                    "summary": ref("EvalSummary")})
S["EvalFailure"] = obj({"id": s_(), "gt": i_(), "pred": nullable(i_()), "kind": s_(), "raw": s_(), "image_url": nullable(s_())})
S["EvalCompare"] = obj({"n_paired": i_(), "A": s_(), "B": s_(), "exact_A": n_(), "exact_B": n_(), "only_B_right": i_(), "only_A_right": i_(),
                        "mcnemar_exact_p": n_(), "mae_improvement_B_over_A": n_(), "mae_improvement_ci95": arr(n_(), minItems=2, maxItems=2)})
S["DatasetInfo"] = obj({"name": s_(), "built_at": nullable(TS), "recipe_sha256": nullable(s_()), "card_markdown": nullable(s_()),
                        "splits": arr(obj({"split": s_(), "crops": i_(), "positive": i_(), "confuser": i_(), "background": i_()})),
                        "qa_sheet_urls": arr(s_())})
S["AnnotationSet"] = obj({"set_id": s_(), "name": s_(), "created_at": TS, "items": i_(), "annotated": i_()})
S["AnnotationItem"] = obj({"item_id": s_(), "set_id": s_(), "image_url": s_(), "pallet_count": nullable(i_()),
                           "pallets": arr(obj({"load_state": ref("LoadState"), "label_text": nullable(s_()), "sku": nullable(s_()),
                                               "damage": arr(ref("DamageFlag")), "legible": b_()})),
                           "notes": nullable(s_()), "annotator": nullable(s_()), "updated_at": TS})
S["User"] = obj({"user_id": s_(), "username": s_(), "role": ref("Role"), "disabled": b_(), "created_at": TS})
S["Me"] = obj({"user_id": s_(), "username": s_(), "role": ref("Role"), "csrf_token": s_(), "auth_mode": enum("off", "local")})
S["ApiKey"] = obj({"key_id": s_(), "name": s_(), "role": ref("Role"), "created_at": TS, "last_used_at": nullable(TS), "revoked_at": nullable(TS),
                   "secret": opt(s_(description="returned once, at creation only"))})
S["AuditLogEntry"] = obj({"id": i_(), "ts": TS, "actor": s_(), "action": s_(), "target": nullable(s_()), "detail": {"type": "object", "additionalProperties": True}})
S["DemoScenario"] = obj({"scenario_id": s_(), "title": s_(), "description": s_(), "steps": arr(s_()), "simulated": b_()})
S["Meta"] = obj({"version": s_(), "mock_mode": b_(), "rollout_mode": ref("RolloutMode"), "auth_mode": enum("off", "local"), "timezone": s_(),
                 "features": {"type": "object", "additionalProperties": b_()},
                 "limits": obj({"max_upload_mb": i_(), "chat_max_chars": i_()})})
S["HealthReport"] = obj({"status": enum("ok", "degraded", "down"), "version": s_(), "db_ok": b_(), "mock_mode": b_()})

# ------------------------------------------------------------------ paths
paths = {}
SEC = [{"cookieAuth": []}, {"bearerAuth": []}]
def P(name, where="query", schema=None, req=False, desc=None):
    d = {"name": name, "in": where, "required": req or where == "path", "schema": schema or s_()}
    if desc: d["description"] = desc
    return d
LIMIT = P("limit", schema=i_(minimum=1, maximum=200, default=50)); CURSOR = P("cursor", desc="opaque cursor from next_cursor")
def op(method, path, oid, tag, summary, role="viewer", level=None, resp=None, status=200, body=None, params=(), multipart=None,
       content="application/json", public=False, desc=None, sse=False, errors=("401", "403", "404")):
    params = list(params)
    have = {(p_["name"], p_["in"]) for p_ in params}
    for seg in path.split("/"):
        if seg.startswith("{") and (seg.strip("{}"), "path") not in have: params.append(P(seg.strip("{}"), "path"))
    o = {"operationId": oid, "tags": [tag], "summary": summary}
    if desc: o["description"] = desc
    o["x-required-role"] = role
    if level: o["x-permission-level"] = level
    if params: o["parameters"] = params
    if not public: o["security"] = SEC
    else: o["security"] = []
    if body: o["requestBody"] = {"required": True, "content": {"application/json": {"schema": body}}}
    if multipart: o["requestBody"] = {"required": True, "content": {"multipart/form-data": {"schema": multipart}}}
    r = {}
    if status == 204: r["204"] = {"description": "No content"}
    elif sse: r[str(status)] = {"description": "Server-sent events stream", "content": {"text/event-stream": {"schema": {"type": "string"}}}}
    elif content.startswith("image"): r[str(status)] = {"description": "Image", "content": {content: {"schema": {"type": "string", "format": "binary"}}}}
    elif content == "text/csv": r[str(status)] = {"description": "CSV", "content": {content: {"schema": {"type": "string"}}}}
    else: r[str(status)] = {"description": "OK" if status == 200 else "Accepted" if status == 202 else "Created",
                            "content": {content: {"schema": resp or {"type": "object"}}}}
    for e in errors:
        r[e] = {"$ref": f"#/components/responses/E{e}"}
    r["default"] = {"$ref": "#/components/responses/Error"}
    o["responses"] = r
    paths.setdefault(path, {})[method] = o

# --- system, auth
op("get", "/health", "getHealth", "system", "Liveness and database check", public=True, resp=ref("HealthReport"), errors=())
op("get", "/meta", "getMeta", "system", "App version, mode flags, feature flags, limits", resp=ref("Meta"), errors=("401",))
op("get", "/system/models", "listModelEndpoints", "system", "Status of the vision and agent model servers", resp=arr(ref("ModelEndpointStatus")), errors=("401",))
op("post", "/system/models/{role}/test", "testModelEndpoint", "system", "Send one test request to a model server", role="admin", resp=ref("ModelEndpointStatus"),
   params=[P("role", "path", enum("vision", "agent"))])
op("get", "/system/settings", "getSettings", "system", "Runtime settings", resp=ref("Settings"), errors=("401",))
op("put", "/system/settings", "updateSettings", "system", "Change runtime settings (audit-logged)", role="admin", level="L2", body=ref("Settings"), resp=ref("Settings"))
op("get", "/system/env", "getEnvSnapshot", "system", "Hardware and software snapshot (output of eval/collect_env.py as JSON)", role="admin",
   resp={"type": "object", "additionalProperties": True})
op("post", "/auth/login", "login", "auth", "Create a session (cookie) and return the CSRF token", public=True, resp=ref("Me"),
   body=obj({"username": s_(), "password": s_()}), errors=("401",))
op("post", "/auth/logout", "logout", "auth", "End the session", status=204, errors=("401",))
op("get", "/auth/me", "getMe", "auth", "Current user, role and CSRF token", resp=ref("Me"), errors=("401",))
op("get", "/users", "listUsers", "auth", "List users", role="admin", resp=arr(ref("User")))
op("post", "/users", "createUser", "auth", "Create a user", role="admin", status=201, resp=ref("User"),
   body=obj({"username": s_(), "password": s_(minLength=8), "role": ref("Role")}))
op("patch", "/users/{user_id}", "updateUser", "auth", "Change role, disable, or reset password", role="admin", resp=ref("User"),
   body=obj({"role": opt(ref("Role")), "disabled": opt(b_()), "password": opt(s_(minLength=8))}, required=[]))
op("get", "/api-keys", "listApiKeys", "auth", "List API keys (secrets never returned)", role="admin", resp=arr(ref("ApiKey")))
op("post", "/api-keys", "createApiKey", "auth", "Create an API key; the secret is shown once", role="admin", status=201, resp=ref("ApiKey"),
   body=obj({"name": s_(), "role": ref("Role")}))
op("delete", "/api-keys/{key_id}", "revokeApiKey", "auth", "Revoke an API key", role="admin", status=204)
op("get", "/audit-log", "listAuditLog", "auth", "Who changed what", role="admin", resp=page(ref("AuditLogEntry")), params=[LIMIT, CURSOR])

# --- overview
op("get", "/summary", "getSummary", "overview", "Warehouse totals, per-aisle and per-zone counts", resp=ref("Summary"), errors=("401",))
op("get", "/timeseries", "getTimeSeries", "overview", "Time series for charts", resp=ref("TimeSeries"), errors=("401",),
   params=[P("metric", schema=S["TimeSeries"]["properties"]["metric"], req=True), P("bucket", schema=enum("5m", "1h", "1d")),
           P("from", schema=TS), P("to", schema=TS), P("zone_id")])

# --- zones, cameras, slots
op("get", "/zones", "listZones", "zones", "All zones with live counts", resp=arr(ref("Zone")), errors=("401",))
op("post", "/zones", "createZone", "zones", "Create a zone (also creates its empty slot grid when cameras are assigned)", role="admin", level="L2",
   status=201, resp=ref("Zone"), body=obj({"zone_id": s_(), "name": s_(), "description": opt(s_()), "grid_rows": i_(minimum=1, maximum=6),
                                          "grid_cols": i_(minimum=1, maximum=6)}))
op("get", "/zones/{zone_id}", "getZone", "zones", "Zone with cameras and every slot's state", resp=ref("ZoneDetail"))
op("put", "/zones/{zone_id}", "updateZone", "zones", "Rename or change grid size", role="admin", level="L2", resp=ref("Zone"),
   body=obj({"name": opt(s_()), "description": opt(s_()), "grid_rows": opt(i_()), "grid_cols": opt(i_())}, required=[]))
op("delete", "/zones/{zone_id}", "deleteZone", "zones", "Delete an empty zone", role="admin", level="L2", status=204)
op("post", "/zones/{zone_id}/reread", "rereadZone", "zones", "Re-read every slot from each camera's latest stored frame", role="operator", level="L1",
   status=202, resp=ref("Job"), params=[P("Idempotency-Key", "header")], desc="Rate limited. 429 with Retry-After when exceeded.", errors=("401", "403", "404", "429"))
op("get", "/cameras", "listCameras", "cameras", "All cameras", resp=arr(ref("Camera")), errors=("401",))
op("get", "/cameras/{camera_id}", "getCamera", "cameras", "One camera with its slots' regions", resp=obj({"camera": ref("Camera"), "slots": arr(ref("Slot"))}))
op("put", "/cameras/{camera_id}", "updateCamera", "cameras", "Change zone, source or poll interval", role="admin", level="L2", resp=ref("Camera"),
   body=obj({"zone_id": opt(nullable(s_())), "description": opt(s_()), "source_type": opt(enum("upload", "http_poll", "rtsp")),
             "source_url": opt(nullable(s_())), "poll_interval_s": opt(nullable(i_()))}, required=[]))
op("get", "/cameras/{camera_id}/frame", "getLatestFrame", "cameras", "Latest stored frame (JPEG). Supports ?w= to resize", content="image/jpeg",
   params=[P("w", schema=i_(minimum=64, maximum=2048))])
op("put", "/cameras/{camera_id}/rois", "replaceCameraRois", "cameras", "Replace all slot regions of a camera (calibration editor)", role="admin", level="L2",
   resp=obj({"slots": arr(ref("Slot")), "rois_etag": s_()}), params=[P("If-Match", "header", s_(), True, "rois_etag from GET; 412 if stale")],
   body=obj({"slots": arr(obj({"slot_id": s_(), "roi": ref("Roi"), "grid_row": opt(i_()), "grid_col": opt(i_()), "aisle": opt(s_()),
                               "bay": opt(i_()), "level": opt(i_()), "expected_sku": opt(nullable(s_()))}, required=["slot_id", "roi"]))}),
   errors=("401", "403", "404", "412", "422"))
op("post", "/cameras/{camera_id}/frames", "uploadFrame", "cameras", "Upload one frame and run the pipeline (async)", role="operator", level="L1",
   status=202, resp=ref("Job"), multipart=obj({"file": {"type": "string", "format": "binary"}, "simulated": opt(b_())}),
   params=[P("Idempotency-Key", "header")], errors=("401", "403", "404", "413", "415", "429"))
op("get", "/slots", "listSlots", "slots", "Filterable slot list", resp=page(ref("Slot")), errors=("401",),
   params=[LIMIT, CURSOR, P("zone_id"), P("aisle"), P("status", schema=ref("SlotStatus")), P("sku"), P("flag", schema=enum("stale", "wrong_location", "damaged", "needs_review")),
           P("q", desc="matches slot_id, sku, label text")])
op("get", "/slots/{slot_id}", "getSlot", "slots", "One slot", resp=ref("Slot"))
op("patch", "/slots/{slot_id}", "updateSlot", "slots", "Change expected SKU or capacity", role="reviewer", level="L2", resp=ref("Slot"),
   body=obj({"expected_sku": opt(nullable(s_())), "capacity": opt(i_(minimum=1))}, required=[]))
op("get", "/slots/{slot_id}/observations", "listSlotObservations", "slots", "Observation history, newest first", resp=page(ref("Observation")), params=[LIMIT, CURSOR,
   P("status", schema=ref("ObservationStatus"))])
op("get", "/slots/{slot_id}/events", "listSlotEvents", "slots", "Event history, newest first", resp=page(ref("Event")), params=[LIMIT, CURSOR])
op("post", "/slots/{slot_id}/reread", "rereadSlot", "slots", "Re-read this slot from its camera's latest frame", role="operator", level="L1", status=202,
   resp=ref("Job"), params=[P("Idempotency-Key", "header")], errors=("401", "403", "404", "429"))
op("post", "/slots/{slot_id}/override", "overrideSlot", "slots", "Manually set committed state (reason required, audit-logged)", role="reviewer", level="L2",
   resp=ref("Slot"), body=obj({"state": ref("SlotEdit"), "reason": s_(minLength=3, maxLength=500)}))
op("get", "/observations/{obs_id}", "getObservation", "slots", "One observation with its parsed reading", resp=ref("Observation"))
op("get", "/observations/{obs_id}/image", "getObservationImage", "slots", "Stored crop (JPEG). Supports ?w=", content="image/jpeg", params=[P("w", schema=i_(minimum=64, maximum=2048))])
op("get", "/frames/{frame_id}/image", "getFrameImage", "slots", "Stored full frame (JPEG). Supports ?w=", content="image/jpeg", params=[P("w", schema=i_(minimum=64, maximum=2048))])

# --- events, review
op("get", "/events", "listEvents", "events", "Event log, newest first", resp=page(ref("Event")), errors=("401",),
   params=[LIMIT, CURSOR, P("type", schema=ref("EventType")), P("severity", schema=ref("Severity")), P("zone_id"), P("slot_id"), P("sku"),
           P("from", schema=TS), P("to", schema=TS), P("simulated", schema=b_())])
op("get", "/events/export", "exportEvents", "events", "CSV export of the filtered log", content="text/csv", errors=("401",),
   params=[P("type"), P("severity"), P("zone_id"), P("from", schema=TS), P("to", schema=TS)])
op("get", "/events/{event_id}", "getEvent", "events", "One event", resp=ref("Event"))
op("get", "/review", "listReview", "review", "Open review items, newest first", resp=page(ref("ReviewItem")), errors=("401",),
   params=[LIMIT, CURSOR, P("zone_id"), P("reason_contains")])
op("get", "/review/{obs_id}", "getReviewItem", "review", "One review item", resp=ref("ReviewItem"))
op("post", "/review/{obs_id}/resolve", "resolveReviewItem", "review", "Accept, reject, or edit-and-accept (never optimistic in the UI)", role="reviewer", level="L2",
   resp=ref("ReviewResolution"), body=ref("ResolveRequest"), params=[P("Idempotency-Key", "header")], errors=("401", "403", "404", "409", "422"))
op("post", "/review/bulk-resolve", "bulkResolveReview", "review", "Resolve several items with one decision", role="reviewer", level="L2",
   resp=obj({"resolved": arr(i_()), "failed": arr(obj({"obs_id": i_(), "error": s_()}))}),
   body=obj({"obs_ids": arr(i_(), minItems=1, maxItems=100), "decision": enum("accept", "reject"), "note": opt(s_())}))

# --- skus
op("get", "/skus", "listSkus", "skus", "SKU master with pallets on hand", resp=page(ref("Sku")), params=[LIMIT, CURSOR, P("q")], errors=("401",))
op("post", "/skus", "createSku", "skus", "Add a SKU", role="reviewer", level="L2", status=201, resp=ref("Sku"), body=obj({"sku": s_(), "name": s_()}))
op("put", "/skus/{sku}", "updateSku", "skus", "Rename a SKU", role="reviewer", level="L2", resp=ref("Sku"), body=obj({"name": s_()}))
op("delete", "/skus/{sku}", "deleteSku", "skus", "Delete an unused SKU", role="admin", level="L2", status=204, errors=("401", "403", "404", "409"))
op("get", "/skus/{sku}/locations", "getSkuLocations", "skus", "Where this SKU currently sits (the find_sku tool, as an endpoint)", resp=ref("SkuLocations"))
op("post", "/skus/import", "importSkus", "skus", "Bulk import from CSV (columns: sku,name)", role="reviewer", level="L2",
   resp=obj({"created": i_(), "updated": i_(), "errors": arr(obj({"row": i_(), "message": s_()}))}),
   multipart=obj({"file": {"type": "string", "format": "binary"}, "dry_run": opt(b_())}), errors=("401", "403", "413", "415", "422"))

# --- jobs, stream
op("get", "/jobs", "listJobs", "jobs", "Recent jobs", resp=page(ref("Job")), params=[LIMIT, CURSOR, P("status", schema=ref("JobStatus"))], errors=("401",))
op("get", "/jobs/{job_id}", "getJob", "jobs", "Job with per-slot outcomes", resp=ref("Job"))
op("post", "/jobs/{job_id}/cancel", "cancelJob", "jobs", "Cancel a queued or running job", role="operator", level="L1", resp=ref("Job"))
op("get", "/stream", "streamEvents", "stream", "Live updates (Server-Sent Events)", sse=True, errors=("401",),
   params=[P("topics", desc="comma list: slots,events,review,jobs,health,notifications,config. Default all"),
           P("Last-Event-ID", "header", desc="resume after reconnect")],
   desc="Event names and payloads are documented in FRONTEND_SPEC.md section 9. A comment line ': ping' is sent every 15 s.")

# --- chat
op("get", "/chat/conversations", "listConversations", "chat", "Conversation list, newest first", resp=page(ref("Conversation")), params=[LIMIT, CURSOR], errors=("401",))
op("post", "/chat/conversations", "createConversation", "chat", "Start a conversation", status=201, resp=ref("Conversation"), body=obj({"title": opt(s_())}, required=[]))
op("get", "/chat/conversations/{conv_id}", "getConversation", "chat", "Conversation with messages and tool-call records", resp=ref("ConversationDetail"))
op("patch", "/chat/conversations/{conv_id}", "renameConversation", "chat", "Rename", resp=ref("Conversation"), body=obj({"title": s_()}))
op("delete", "/chat/conversations/{conv_id}", "deleteConversation", "chat", "Delete", status=204)
op("post", "/chat/conversations/{conv_id}/messages", "sendMessage", "chat", "Send a message; the answer streams back as SSE", sse=True, body=ref("ChatRequest"),
   errors=("401", "404", "409", "422", "429", "503"), desc="Events: message.start, tool.call, tool.result, approval.request, token, message.end, error. See FRONTEND_SPEC.md section 8.")
op("post", "/chat/conversations/{conv_id}/stop", "stopGeneration", "chat", "Abort the running generation", status=204)
op("post", "/chat/approvals/{approval_id}/decision", "decideApproval", "chat", "Approve or deny an agent-proposed action", role="operator", level="L1",
   resp=ref("Approval"), body=obj({"decision": enum("approve", "deny")}), errors=("401", "403", "404", "409"))
op("get", "/chat/suggestions", "getChatSuggestions", "chat", "Suggested prompts for the current page context", resp=arr(s_()),
   params=[P("page"), P("slot_id"), P("zone_id")], errors=("401",))

# --- alerts
op("get", "/alert-rules", "listAlertRules", "alerts", "Alert rules", resp=arr(ref("AlertRule")), errors=("401",))
op("post", "/alert-rules", "createAlertRule", "alerts", "Create a rule", role="admin", level="L2", status=201, resp=ref("AlertRule"),
   body=obj({"name": s_(), "enabled": b_(), "match": S["AlertRule"]["properties"]["match"], "channels": S["AlertRule"]["properties"]["channels"], "cooldown_s": i_()}))
op("put", "/alert-rules/{rule_id}", "updateAlertRule", "alerts", "Update a rule", role="admin", level="L2", resp=ref("AlertRule"), body=ref("AlertRule"))
op("delete", "/alert-rules/{rule_id}", "deleteAlertRule", "alerts", "Delete a rule", role="admin", level="L2", status=204)
op("post", "/integrations/slack/test", "testSlack", "alerts", "Send a test message to the configured Slack webhook", role="admin", resp=obj({"ok": b_(), "detail": s_()}))
op("put", "/integrations/slack", "setSlackWebhook", "alerts", "Set or clear the Slack webhook URL (write-only)", role="admin", level="L2", status=204,
   body=obj({"webhook_url": nullable(s_(format="uri"))}))
op("get", "/alert-deliveries", "listAlertDeliveries", "alerts", "Delivery log including suppressed ones", resp=page(ref("AlertDelivery")), params=[LIMIT, CURSOR], role="operator")
op("get", "/notifications", "listNotifications", "alerts", "In-app notifications", resp=page(ref("Notification")), params=[LIMIT, CURSOR, P("unread", schema=b_())], errors=("401",))
op("post", "/notifications/read", "markNotificationsRead", "alerts", "Mark some or all as read", status=204,
   body=obj({"notif_ids": opt(arr(i_())), "all": opt(b_())}, required=[]))

# --- audit and KPIs
op("get", "/audits", "listAudits", "audit", "Ledger audits", resp=page(ref("Audit")), params=[LIMIT, CURSOR], errors=("401",))
op("post", "/audits", "createAudit", "audit", "Draw a random sample of slots and snapshot the ledger", role="operator", status=201, resp=ref("Audit"),
   body=obj({"name": s_(), "sample_size": i_(minimum=1, maximum=200), "zone_id": opt(s_())}, required=["name", "sample_size"]))
op("get", "/audits/{audit_id}", "getAudit", "audit", "Audit with entries", resp=ref("Audit"))
op("put", "/audits/{audit_id}/entries/{slot_id}", "recordAuditEntry", "audit", "Record what is physically on the shelf", role="operator", resp=ref("AuditEntry"),
   body=obj({"truth": ref("SlotEdit")}))
op("post", "/audits/{audit_id}/close", "closeAudit", "audit", "Close an audit and compute accuracy", role="operator", resp=ref("Audit"))
op("get", "/kpis", "getKpis", "audit", "Pilot KPIs from report section 3.7", resp=ref("KpiReport"), errors=("401",), params=[P("from", schema=TS), P("to", schema=TS)])
op("post", "/locate-trials", "recordLocateTrial", "audit", "Record how long finding a SKU took (chat or manual)", role="operator", status=201,
   resp=obj({"trial_id": i_()}), body=obj({"sku": opt(s_()), "method": enum("chat", "manual"), "seconds": n_(minimum=0)}, required=["method", "seconds"]))

# --- evaluation and datasets
op("get", "/eval/runs", "listEvalRuns", "evaluation", "Result files written by eval/eval_crops.py", resp=arr(ref("EvalRunListItem")), errors=("401",))
op("get", "/eval/runs/{name}", "getEvalRun", "evaluation", "Summary of one run", resp=ref("EvalRun"))
op("get", "/eval/runs/{name}/failures", "listEvalFailures", "evaluation", "Wrong or unparseable rows with their crop", resp=arr(ref("EvalFailure")),
   params=[LIMIT, P("kind")])
op("get", "/eval/compare", "compareEvalRuns", "evaluation", "Paired comparison of two runs (McNemar, MAE improvement CI)", resp=ref("EvalCompare"),
   params=[P("a", req=True), P("b", req=True)], errors=("401", "404", "422"))
op("get", "/datasets", "listDatasets", "evaluation", "Rendered dataset folders (data_out) with cards", resp=arr(ref("DatasetInfo")), errors=("401",))
op("get", "/datasets/{name}/images/{path}", "getDatasetImage", "evaluation", "A crop or QA contact sheet from a dataset folder", content="image/jpeg",
   params=[P("w", schema=i_(minimum=64, maximum=2048))])

# --- annotation
op("get", "/annotation/sets", "listAnnotationSets", "annotation", "Hand-labelled evaluation sets", resp=arr(ref("AnnotationSet")), errors=("401",))
op("post", "/annotation/sets", "createAnnotationSet", "annotation", "Create a set", role="operator", status=201, resp=ref("AnnotationSet"), body=obj({"name": s_()}))
op("get", "/annotation/sets/{set_id}/items", "listAnnotationItems", "annotation", "Items in a set", resp=page(ref("AnnotationItem")), params=[LIMIT, CURSOR, P("annotated", schema=b_())])
op("post", "/annotation/sets/{set_id}/items", "addAnnotationItem", "annotation", "Add an image (upload) or reuse a stored observation", role="operator", status=201,
   resp=ref("AnnotationItem"), multipart=obj({"file": opt({"type": "string", "format": "binary"}), "obs_id": opt(i_())}, required=[]))
op("put", "/annotation/items/{item_id}", "saveAnnotationItem", "annotation", "Save labels for an item", role="operator", resp=ref("AnnotationItem"),
   body=obj({"pallet_count": i_(minimum=0), "pallets": S["AnnotationItem"]["properties"]["pallets"], "notes": opt(s_())}, required=["pallet_count", "pallets"]))
op("delete", "/annotation/items/{item_id}", "deleteAnnotationItem", "annotation", "Remove an item", role="operator", status=204)
op("get", "/annotation/sets/{set_id}/export", "exportAnnotationSet", "annotation", "Download labels as JSONL", content="application/x-ndjson",
   params=[P("format", schema=enum("counts", "full"), desc="counts = eval_crops.py row format; full = per-pallet fields")])

# --- demo
op("get", "/demo/scenarios", "listDemoScenarios", "demo", "Scripted scenarios (mock mode only)", resp=arr(ref("DemoScenario")), errors=("401", "404"))
op("post", "/demo/scenarios/{scenario_id}/run", "runDemoScenario", "demo", "Run a scripted scenario through the real tracker with simulated readings",
   role="operator", level="L1", status=202, resp=ref("Job"), errors=("401", "403", "404", "409"))
op("post", "/demo/reset", "resetDemo", "demo", "Clear simulated data and re-seed", role="admin", level="L2", status=204, errors=("401", "403", "409"))

doc = {
    "openapi": "3.0.3",
    "info": {"title": "WareSight API", "version": "1.0.0",
             "description": "Contract between the WareSight backend and the web frontend. JSON is snake_case. Times are ISO 8601 UTC. "
                            "List endpoints use cursor pagination. Errors are RFC 9457 problem+json. "
                            "x-required-role gives the minimum role. x-permission-level is the agent permission level of the action (L0 read, L1 side effect, L2 write)."},
    "servers": [{"url": "/api/v1"}],
    "tags": [{"name": t} for t in ["system", "auth", "overview", "zones", "cameras", "slots", "events", "review", "skus", "jobs", "stream", "chat",
                                   "alerts", "audit", "evaluation", "annotation", "demo"]],
    "paths": dict(sorted(paths.items())),
    "components": {
        "securitySchemes": {"cookieAuth": {"type": "apiKey", "in": "cookie", "name": "ws_session",
                                           "description": "httpOnly, SameSite=Lax. State-changing requests also need header X-CSRF-Token"},
                            "bearerAuth": {"type": "http", "scheme": "bearer", "description": "API key, for scripts and cameras"}},
        "schemas": S,
        "responses": {
            "Error": {"description": "Problem", "content": {"application/problem+json": {"schema": ref("Problem")}}},
            **{c: {"description": d, "content": {"application/problem+json": {"schema": ref("Problem")}}} for c, d in
               [("401", "Not signed in"), ("403", "Role too low"), ("404", "Not found"), ("409", "Conflict with current state"),
                ("412", "Precondition failed (If-Match)"), ("413", "Upload too large"), ("415", "Unsupported media type"),
                ("422", "Validation error"), ("429", "Rate limited; see Retry-After"), ("503", "Model server unavailable")]},
        }}}
# fix response keys: components.responses keys must be E401 etc.
doc["components"]["responses"] = {("E" + k if k.isdigit() else k): v for k, v in doc["components"]["responses"].items()}
out = pathlib.Path(__file__).resolve().parent.parent / "openapi.yaml"
out.write_text(yaml.safe_dump(doc, sort_keys=False, width=140, allow_unicode=True))
n_ops = sum(len(v) for v in paths.values())
print(f"wrote {out.name}: {len(paths)} paths, {n_ops} operations, {len(S)} schemas")
