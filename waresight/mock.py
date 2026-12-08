"""Offline stand-in for the OpenAI-compatible server, so the whole pipeline can be demoed and
tested on a laptop without a GPU.

!! Output here is SIMULATED. It is NOT a model result and must never be reported as one. !!
It exists to prove the plumbing (crop -> read -> validate -> debounce -> events -> chat tools).
"""
from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace as NS


def _resp(content=None, tool_calls=None):
    return NS(choices=[NS(message=NS(content=content, tool_calls=tool_calls))])


class MockOpenAI:
    def __init__(self, skus: list[str] | None = None):
        self.skus = skus or ["SKU-1001", "SKU-2002", "SKU-3003"]
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kw):
        msgs = kw["messages"]
        if kw.get("tools"):
            return self._chat(msgs)
        return self._vision(msgs)

    def _vision(self, msgs):
        url = next(p["image_url"]["url"] for m in msgs if isinstance(m["content"], list)
                   for p in m["content"] if p.get("type") == "image_url")
        h = int(hashlib.sha256(url.encode()).hexdigest(), 16)
        occupied = h % 5 != 0
        pallets = []
        if occupied:
            pallets.append({"load_state": "loaded", "label_text": f"MOCK {self.skus[h % len(self.skus)]}",
                            "sku": self.skus[h % len(self.skus)], "stack_layers": 3 + h % 3,
                            "damage": [], "legible": True, "confidence": 0.9})
        return _resp(json.dumps({"pallet_count": len(pallets), "pallets": pallets,
                                 "scene_confidence": 0.9, "notes": "SIMULATED mock output"}))

    def _chat(self, msgs):
        last_tool = next((m for m in reversed(msgs) if m["role"] == "tool"), None)
        if last_tool is None:
            call = NS(id="call_1", function=NS(name="inventory_summary", arguments="{}"))
            return _resp("", [call])
        s = json.loads(last_tool["content"])
        return _resp(f"[mock] {s.get('occupied')} of {s.get('total_slots')} slots are occupied, "
                     f"{s.get('empty')} empty, {s.get('not_yet_observed')} not yet observed.")
