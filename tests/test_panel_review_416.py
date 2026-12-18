"""4.3.16 的四条回归：导出打码只认字符串、冻结回执指对开关、
关系页只读不写盘、发布包不带开发脚本。

四条都是外部评审在 4.3.15 交付后指出的，前两条会直接误导用户，
后两条分别涉及「看一眼就改数据」和「包里混进开发物」。
"""

from __future__ import annotations

import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace

from humanoid.panel_api import PanelApi
from humanoid.panel_pages import MASK_TEXT, PanelPages, _mask_secrets
from humanoid.role_scope import RoleScope


class _PagesApi:
    plugin_name = "astrbot_plugin_humanoid_life_pro"

    def __init__(self, raw=None, core=None):
        self._plugin = SimpleNamespace(_config_box=SimpleNamespace(raw=raw or {}))
        self._core_obj = core

    def _plugin_version(self):
        return "test"

    def _core(self, role_id):
        return self._core_obj

    def _role_ids(self):
        return ["10001"]

    def _resolve_role(self, payload):
        return ("10001", "")


def _pages(raw=None, core=None):
    return PanelPages(_PagesApi(raw, core), lambda data, **kw: data, lambda msg, **kw: {"message": msg})


class MaskTypeTest(unittest.TestCase):
    def test_int_keys_with_token_in_name_are_not_masked(self):
        raw = {"inject_token_budget": 3500, "max_tokens": 800, "weather_api_key": "real-key"}
        masked, keys = _mask_secrets(raw)
        self.assertEqual(masked["inject_token_budget"], 3500)
        self.assertIsInstance(masked["inject_token_budget"], int)
        self.assertEqual(masked["max_tokens"], 800)
        self.assertEqual(masked["weather_api_key"], MASK_TEXT)
        self.assertEqual(keys, ["weather_api_key"])

    def test_bool_and_blank_strings_survive(self):
        raw = {"use_token_cache": True, "api_key_blank": "   ", "cookie_off": False}
        masked, keys = _mask_secrets(raw)
        self.assertIs(masked["use_token_cache"], True)
        self.assertEqual(masked["api_key_blank"], "   ")
        self.assertIs(masked["cookie_off"], False)
        self.assertEqual(keys, [])

    def test_export_keeps_int_value_and_type(self):
        core = SimpleNamespace(char_name=lambda: "霜", snapshot=lambda *a, **k: {"role_id": "10001"})
        bundle = _pages({"inject_token_budget": 3500, "weather_api_key": "real-key"}, core).export_payload("10001")
        self.assertEqual(bundle["settings"]["inject_token_budget"], 3500)
        self.assertEqual(bundle["settings"]["weather_api_key"], MASK_TEXT)
        self.assertEqual(bundle["meta"]["masked_keys"], ["weather_api_key"])


class FreezeMessageTest(unittest.TestCase):
    def _api(self):
        api = PanelApi.__new__(PanelApi)
        scope = SimpleNamespace(get_self=lambda key, default=None: False)
        api._core = lambda role_id: SimpleNamespace(_scope=scope, config=None)
        api._resolve_role = lambda payload: ("10001", "")

        async def _body():
            return {"action": "energy", "role_id": "10001"}

        api._json_body = _body
        return api

    def test_frozen_message_points_at_the_write_switch(self):
        result = asyncio.run(self._api().h_free())
        message = str(result.get("message") or "")
        self.assertIn("写入总闸", message)
        self.assertIn("自由台", message)
        self.assertNotIn("设置 页", message)
        self.assertEqual(result.get("code"), "frozen")


class RelationsReadOnlyTest(unittest.TestCase):
    def _core(self, data, dirty):
        scope = RoleScope(data, "10001", lambda: dirty.append(1))
        return SimpleNamespace(_scope=scope, mood=None, config=None)

    def test_corrupt_entry_is_not_rewritten_and_nothing_is_marked_dirty(self):
        data = {"roles": {"10001": {"self": {}, "users": {"u1": 42, "u2": {"mood": {"affection": 60.0, "turn_count": 3}}}}}}
        dirty = []
        payload = _pages(core=self._core(data, dirty)).relations_payload("10001")
        self.assertTrue(payload["available"])
        # 坏条目原样留着：面板只是列一下，不替状态机修数据
        self.assertEqual(data["roles"]["10001"]["users"]["u1"], 42)
        self.assertEqual(dirty, [])
        rows = {row["user_id"]: row for row in payload["rows"]}
        self.assertFalse(rows["u1"]["has_record"])
        self.assertEqual(rows["u2"]["affection"], 60.0)
        self.assertEqual(rows["u2"]["turns"], 3)

    def test_user_state_would_have_rewritten_the_same_entry(self):
        # 反证：同一份数据走 user_state 会就地重写并标脏——所以在面板里必须用 peek_user
        data = {"roles": {"10001": {"self": {}, "users": {"u1": 42}}}}
        dirty = []
        scope = RoleScope(data, "10001", lambda: dirty.append(1))
        scope.user_state("u1")
        self.assertEqual(data["roles"]["10001"]["users"]["u1"], {})
        self.assertTrue(dirty)


class PackagingTest(unittest.TestCase):
    def test_repo_has_no_dev_patch_scripts(self):
        repo = Path(__file__).resolve().parents[1]
        leftovers = sorted(p.name for p in (repo / "scripts").glob("*.py")) if (repo / "scripts").is_dir() else []
        self.assertEqual(leftovers, [])

    def test_pack_script_excludes_scripts_dir(self):
        pack = Path(__file__).resolve().parents[3] / "misc" / "_dev" / "pack_hc.py"
        if not pack.is_file():
            self.skipTest("打包脚本不在预期位置（从发布包内运行该测试时正常）")
        text = pack.read_text(encoding="utf-8")
        self.assertIn('"scripts"', text)


if __name__ == "__main__":
    unittest.main()