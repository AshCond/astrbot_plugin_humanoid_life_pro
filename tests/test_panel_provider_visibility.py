"""模型类配置项必须留在原生配置页，并且在面板里是下拉框。

2026-12-10 的问题：4.3.12 把 117 项标成 invisible 时，三个 select_provider
（schedule_provider_name / schedule_fallback_provider_name / mood_provider_name）
一起被藏了。原生配置页因此没有模型下拉框，只能在面板里手打 provider id，
打错不报错、静默回落到默认模型。
"""

from __future__ import annotations

import asyncio
import json
import logging
import unittest
from pathlib import Path
from types import SimpleNamespace

from humanoid.panel_api import PanelApi, load_schema

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = load_schema(ROOT)
PAGE = (ROOT / "views" / "panel" / "index.html").read_text(encoding="utf-8")

PROVIDER_KEYS = (
    "schedule_provider_name",
    "schedule_fallback_provider_name",
    "mood_provider_name",
)


class SchemaVisibilityTest(unittest.TestCase):

    def test_provider_keys_stay_visible(self):
        for key in PROVIDER_KEYS:
            self.assertIn(key, SCHEMA)
            self.assertFalse(SCHEMA[key].get("invisible"), key)

    def test_provider_keys_are_special_select(self):
        for key in PROVIDER_KEYS:
            self.assertEqual(SCHEMA[key].get("_special"), "select_provider", key)

    def test_switches_and_text_stay_visible(self):
        hidden = [
            key for key, meta in SCHEMA.items()
            if isinstance(meta, dict) and meta.get("invisible") and meta.get("type") in ("bool", "string", "list")
        ]
        self.assertEqual(hidden, [])

    def test_only_numeric_tuning_is_hidden(self):
        hidden = [
            key for key, meta in SCHEMA.items()
            if isinstance(meta, dict) and meta.get("invisible")
        ]
        self.assertTrue(hidden)
        for key in hidden:
            self.assertIn(SCHEMA[key].get("type"), ("int", "float"), key)

    def test_schema_still_complete(self):
        self.assertEqual(len([k for k, v in SCHEMA.items() if isinstance(v, dict)]), 202)


class _Provider:
    def __init__(self, pid, kind):
        self.provider_config = {"id": pid, "type": kind}


class _Ctx:
    def get_all_providers(self):
        return [_Provider("openai/gpt-6-sol", "openai_chat_completion"), _Provider("", "bad")]


class PanelProviderTest(unittest.TestCase):

    def _api(self, providers=None):
        raw = {"schedule_provider_name": "openai/gpt-6-sol"}
        plugin = SimpleNamespace(
            _config_box=SimpleNamespace(raw=raw),
            context=_Ctx() if providers is None else providers,
        )
        return PanelApi(plugin, logging.getLogger("test"), ROOT)

    def test_bootstrap_lists_providers(self):
        api = self._api()
        out = asyncio.run(api.h_bootstrap())
        ids = [p["id"] for p in out["data"]["providers"]]
        self.assertEqual(ids, ["openai/gpt-6-sol"])

    def test_bootstrap_survives_missing_context(self):
        api = self._api(SimpleNamespace())
        out = asyncio.run(api.h_bootstrap())
        self.assertEqual(out["data"]["providers"], [])

    def test_settings_marks_special(self):
        api = self._api()
        out = asyncio.run(api.h_settings())
        items = {it["key"]: it for g in out["data"]["groups"] for it in g["items"]}
        for key in PROVIDER_KEYS:
            self.assertEqual(items[key]["special"], "select_provider", key)
            self.assertFalse(items[key]["invisible"], key)


class PageProviderControlTest(unittest.TestCase):

    def test_page_renders_select_for_provider(self):
        self.assertIn('select_provider', PAGE)
        self.assertIn('_provider_name', PAGE)
        self.assertIn('（用默认模型）', PAGE)
        self.assertIn('（配置里没有这个模型）', PAGE)


if __name__ == "__main__":
    unittest.main()