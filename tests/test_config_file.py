"""Configuration layering: config.yaml, .env, environment, and per-role sampling."""
from __future__ import annotations

import textwrap

from waresight import config as cfg
from waresight.config import Settings


def _write(tmp_path, body: str):
    path = tmp_path / "config.yaml"
    path.write_text(textwrap.dedent(body))
    return path


def _reload(monkeypatch, tmp_path, body: str):
    path = _write(tmp_path, body)
    monkeypatch.setenv("WARESIGHT_CONFIG", str(path))
    monkeypatch.setattr(cfg, "_CONFIG", None)


def test_vision_and_agent_have_independent_temperature(monkeypatch, tmp_path):
    _reload(monkeypatch, tmp_path, """
        vision:
          base_url: http://vision:8080/v1
          model: reader
          temperature: 0.0
        agent:
          base_url: http://agent:8080/v1
          model: talker
          temperature: 1.0
    """)
    s = Settings.from_env({})
    assert s.vision.temperature == 0.0
    assert s.agent.temperature == 1.0
    assert s.vision.base_url == "http://vision:8080/v1"
    assert s.agent.model == "talker"


def test_environment_overrides_the_file_for_one_role(monkeypatch, tmp_path):
    _reload(monkeypatch, tmp_path, """
        vision: {temperature: 0.0, model: reader}
        agent:  {temperature: 1.0, model: talker}
    """)
    s = Settings.from_env({"WARESIGHT_VISION_TEMPERATURE": "0.3"})
    assert s.vision.temperature == 0.3
    assert s.agent.temperature == 1.0     # untouched by the vision override


def test_shared_environment_variable_applies_to_both_roles(monkeypatch, tmp_path):
    _reload(monkeypatch, tmp_path, """
        defaults: {base_url: http://from-file/v1}
        vision: {}
        agent: {}
    """)
    s = Settings.from_env({"WARESIGHT_BASE_URL": "http://from-env/v1"})
    assert s.vision.base_url == "http://from-env/v1"
    assert s.agent.base_url == "http://from-env/v1"


def test_defaults_section_is_inherited(monkeypatch, tmp_path):
    _reload(monkeypatch, tmp_path, """
        defaults: {model: shared-model, max_tokens: 900}
        vision: {temperature: 0.0}
        agent:  {temperature: 1.0}
    """)
    s = Settings.from_env({})
    assert s.vision.model == "shared-model"
    assert s.agent.max_tokens == 900


def test_missing_file_falls_back_to_defaults(monkeypatch, tmp_path):
    monkeypatch.setenv("WARESIGHT_CONFIG", str(tmp_path / "nope.yaml"))
    monkeypatch.setattr(cfg, "_CONFIG", None)
    s = Settings.from_env({})
    assert s.vision.temperature == 0.0
    assert s.agent.temperature == 1.0


def test_thinking_flag_follows_config(monkeypatch, tmp_path):
    _reload(monkeypatch, tmp_path, """
        vision: {enable_thinking: true}
        agent:  {enable_thinking: false}
    """)
    s = Settings.from_env({})
    assert s.vision.extra_body["chat_template_kwargs"]["enable_thinking"] is True
    assert s.agent.extra_body["chat_template_kwargs"]["enable_thinking"] is False


def test_sampling_helper_only_exposes_supported_keys():
    from waresight.config import Endpoint
    ep = Endpoint(base_url="x", api_key="k", model="m", temperature=0.7, top_p=0.9)
    assert ep.sampling() == {"temperature": 0.7, "top_p": 0.9}
