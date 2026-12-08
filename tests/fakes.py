import json
from types import SimpleNamespace as NS


def reading(count=1, sku="SKU-1001", conf=0.9, load="loaded", damage=None, scene=0.9, label=None, n_listed=None):
    pallets = [dict(load_state=load, label_text=label if label is not None else (f"LBL {sku}" if sku else None),
                    sku=sku, stack_layers=3, damage=damage or [], legible=sku is not None, confidence=conf)
               for _ in range(count if n_listed is None else n_listed)]
    return dict(pallet_count=count, pallets=pallets, scene_confidence=scene, notes=None)


class Scripted:
    """Fake OpenAI client that returns queued message contents / tool calls in order."""
    def __init__(self, *items):
        self.items, self.calls = list(items), []
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, dict) and "tool_calls" in item:
            calls = [NS(id=f"c{i}", function=NS(name=n, arguments=json.dumps(a))) for i, (n, a) in enumerate(item["tool_calls"])]
            return NS(choices=[NS(message=NS(content="", tool_calls=calls))])
        content = item if isinstance(item, str) else json.dumps(item)
        return NS(choices=[NS(message=NS(content=content, tool_calls=None))])
