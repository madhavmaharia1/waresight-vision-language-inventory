#!/usr/bin/env python3
"""Check every fixture against the response schema in ../openapi.yaml. Run after changing either one."""
import json, sys, yaml
from pathlib import Path
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parent.parent
DOC = yaml.safe_load((ROOT / "openapi.yaml").read_text())

def conv(n):
    if isinstance(n, list): return [conv(x) for x in n]
    if not isinstance(n, dict): return n
    if "$ref" in n:
        return conv(DOC["components"]["schemas"][n["$ref"].split("/")[-1]])
    n = {k: conv(v) for k, v in n.items() if k not in ("nullable", "x-optional")}
    if n.get("nullable") is None and False: pass
    return n
def conv_top(n):
    nullable = isinstance(n, dict) and n.get("nullable")
    c = conv(n)
    return {"anyOf": [c, {"type": "null"}]} if nullable else c
def conv(n, _c=conv):  # re-define with nullable support
    if isinstance(n, list): return [conv(x) for x in n]
    if not isinstance(n, dict): return n
    if "$ref" in n: return conv(DOC["components"]["schemas"][n["$ref"].split("/")[-1]])
    nullable = n.get("nullable")
    m = {k: conv(v) for k, v in n.items() if k not in ("nullable", "x-optional")}
    return {"anyOf": [m, {"type": "null"}]} if nullable else m

def resp_schema(oid):
    for p, ops in DOC["paths"].items():
        for m, o in ops.items():
            if o["operationId"] == oid:
                ok = next(c for c in o["responses"] if c in ("200", "201", "202"))
                return o["responses"][ok]["content"]["application/json"]["schema"]
    raise KeyError(oid)

MAP = {"zones.json": "listZones", "cameras.json": "listCameras", "slots_page1.json": "listSlots", "slots_page2.json": "listSlots",
       "slot_A-03-1.json": "getSlot", "slot_A-03-1_observations.json": "listSlotObservations", "slot_A-03-1_events.json": "listSlotEvents",
       "events_page1.json": "listEvents", "events_page2.json": "listEvents", "event_detail.json": "getEvent", "review.json": "listReview",
       "observation_detail.json": "getObservation", "skus.json": "listSkus", "sku_locations_SKU-1001.json": "getSkuLocations", "summary.json": "getSummary",
       "meta.json": "getMeta", "health.json": "getHealth", "models_status.json": "listModelEndpoints", "settings.json": "getSettings", "me_admin.json": "getMe",
       "users.json": "listUsers", "job_running.json": "getJob", "job_done.json": "getJob", "chat_conversations.json": "listConversations",
       "chat_conversation_1.json": "getConversation", "chat_suggestions.json": "getChatSuggestions", "alert_rules.json": "listAlertRules",
       "notifications.json": "listNotifications", "alert_deliveries.json": "listAlertDeliveries", "audits.json": "listAudits", "audit_detail.json": "getAudit",
       "kpis.json": "getKpis", "eval_runs.json": "listEvalRuns", "eval_run_tuned_val.json": "getEvalRun", "eval_compare.json": "compareEvalRuns",
       "eval_failures.json": "listEvalFailures", "datasets.json": "listDatasets", "annotation_sets.json": "listAnnotationSets",
       "annotation_items.json": "listAnnotationItems", "demo_scenarios.json": "listDemoScenarios", "audit_log.json": "listAuditLog"}
for z in ("zone-A", "zone-B", "zone-C"): MAP[f"zone_{z}.json"] = "getZone"
for m in ("occupied_slots", "events", "read_latency_p50", "review_items"): MAP[f"timeseries_{m}.json"] = "getTimeSeries"
bad = 0
for name, oid in sorted(MAP.items()):
    data = json.loads((ROOT / "fixtures" / name).read_text())
    errs = sorted(Draft202012Validator(conv(resp_schema(oid))).iter_errors(data), key=lambda e: list(e.path))
    if errs:
        bad += 1; e = errs[0]; print(f"FAIL {name} ({oid}): {'/'.join(map(str, e.path))}: {e.message[:140]}")
data = json.loads((ROOT / "fixtures" / "problem_example.json").read_text())
if list(Draft202012Validator(conv(DOC["components"]["schemas"]["Problem"])).iter_errors(data)): bad += 1; print("FAIL problem_example.json")
# SSE: every block must have a known event name and JSON data
KNOWN = {"message.start", "tool.call", "tool.result", "approval.request", "token", "message.end", "error", "slot.updated", "event.created", "review.created",
         "review.resolved", "job.progress", "job.completed", "health.changed", "notification.created", "config.changed"}
for f in (ROOT / "fixtures").glob("*.sse"):
    for blk in f.read_text().strip().split("\n\n"):
        lines = dict(l.split(": ", 1) for l in blk.strip().split("\n") if ": " in l)
        assert lines["event"] in KNOWN, (f.name, lines["event"]); json.loads(lines["data"])
print(f"checked {len(MAP) + 1} json fixtures and {len(list((ROOT/'fixtures').glob('*.sse')))} sse files: {'ALL OK' if not bad else str(bad) + ' FAILED'}")
sys.exit(1 if bad else 0)
