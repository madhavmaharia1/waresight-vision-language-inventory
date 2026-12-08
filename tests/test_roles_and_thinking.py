import json
import threading
from types import SimpleNamespace as NS

from waresight.agent import ChatAgent
from waresight.config import DEFAULT_EXTRA_BODY, Settings
from waresight.pallet_reader import PalletReader, extract_json
from waresight.pipeline import process_frame
from waresight.tracker import SlotTracker
from .fakes import Scripted, reading


def test_shared_defaults_apply_to_both_roles():
    s = Settings.from_env({"WARESIGHT_BASE_URL": "http://x/v1", "WARESIGHT_MODEL": "m"})
    assert s.vision.base_url == s.agent.base_url == "http://x/v1"
    assert s.vision.extra_body == DEFAULT_EXTRA_BODY


def test_roles_can_point_at_different_servers():
    s = Settings.from_env({
        "WARESIGHT_VISION_BASE_URL": "http://gpu1:8001/v1", "WARESIGHT_VISION_MODEL": "flash",
        "WARESIGHT_AGENT_BASE_URL": "http://gpu2:8002/v1", "WARESIGHT_AGENT_MODEL": "q27b",
        "WARESIGHT_AGENT_EXTRA_BODY": "{}", "WARESIGHT_VISION_MAX_TOKENS": "6000"})
    assert (s.vision.model, s.agent.model) == ("flash", "q27b")
    assert s.agent.extra_body == {} and s.vision.max_tokens == 6000
    assert s.model == "flash"


def test_extra_body_and_max_tokens_reach_the_server(jpeg):
    c = Scripted(reading())
    PalletReader(c, "m", extra_body={"chat_template_kwargs": {"enable_thinking": False}}, max_tokens=777).read(jpeg)
    assert c.calls[0]["extra_body"]["chat_template_kwargs"]["enable_thinking"] is False
    assert c.calls[0]["max_tokens"] == 777


def test_think_blocks_are_stripped_before_parsing(jpeg):
    out = "<think>let me count... 2 pallets? no, 1</think>\n" + json.dumps(reading())
    assert PalletReader(Scripted(out), "m").read(jpeg).ok
    assert extract_json("<think>{not this}</think>{\"a\":1}") == '{"a":1}'


def test_empty_content_is_diagnosed_not_crashed(jpeg):
    r = PalletReader(Scripted("", "", ""), "m", max_attempts=3).read(jpeg)
    assert not r.ok and "thinking" in r.error


def test_agent_passes_extra_body_and_strips_think(db):
    c = Scripted("<think>hmm</think>All good.")
    a = ChatAgent(c, "m", db, extra_body={"x": 1}, max_tokens=99)
    assert a.ask("status?") == "All good."
    assert c.calls[0]["extra_body"] == {"x": 1} and c.calls[0]["max_tokens"] == 99


class ThreadSafeFake:
    def __init__(self):
        self.lock, self.threads = threading.Lock(), set()
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kw):
        with self.lock:
            self.threads.add(threading.get_ident())
        return NS(choices=[NS(message=NS(content=json.dumps(reading(sku="SKU-2002")), tool_calls=None))])


def test_parallel_reads_give_same_state_as_sequential(db, jpeg):
    fake = ThreadSafeFake()
    out = process_frame(db, PalletReader(fake, "m"), SlotTracker(db), "cam-A", jpeg, max_workers=2)
    assert [o.slot_id for o in out] == ["A-01-1", "A-02-1"] and all(o.read_ok for o in out)
    assert db.get_state("A-02-1")["sku"] == "SKU-2002"
