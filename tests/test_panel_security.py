"""导出打码 / 停用注销 / 按键名改配置的回归测试（4.3.14）。

三条都是外部评审指出的：
①导出把 weather_api_key 原样带出去了，导出文件一旦转发等于泄露 key；
②停用插件（不是重载）后宿主 registered_web_apis 里仍留着我们的路由，
指向已经 terminate 的实例；③面板把 117 项标成 invisible 之后，原生配置页
只剩 46 项，而 4.27.5~4.29 没有插件页面——那 117 项必须还能用聊天指令改。
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from humanoid.panel_api import PanelApi
from humanoid.panel_pages import MASK_TEXT, PanelPages, _is_secret_key, _mask_secrets

from .test_main_integration import main_module


class SecretMaskTest(unittest.TestCase):
    def test_secret_key_detected(self):
        for key in ("weather_api_key", "some_token", "API_SECRET", "db_password", "session_cookie"):
            self.assertTrue(_is_secret_key(key), key)
        for key in ("weather_enabled", "mood_decay_hours", "schedule_provider_name", "preset_role_ids"):
            self.assertFalse(_is_secret_key(key), key)

    def test_mask_keeps_normal_items_and_key_names(self):
        raw = {
            "weather_api_key": "2b40-real-key",
            "weather_enabled": True,
            "mood_decay_hours": 0.1,
            "empty_key": "",
        }
        masked, keys = _mask_secrets(raw)
        self.assertEqual(masked["weather_api_key"], MASK_TEXT)
        self.assertNotIn("2b40-real-key", str(masked))
        self.assertEqual(masked["weather_enabled"], True)
        self.assertEqual(masked["mood_decay_hours"], 0.1)
        # 空值不算泄露；导出还要能看出这一项存在
        self.assertEqual(masked["empty_key"], "")
        self.assertEqual(keys, ["weather_api_key"])
        # 原配置对象不能被改动
        self.assertEqual(raw["weather_api_key"], "2b40-real-key")


class _Api:
    plugin_name = "astrbot_plugin_humanoid_life_pro"

    def __init__(self, raw):
        self._plugin = SimpleNamespace(_config_box=SimpleNamespace(raw=raw))

    def _plugin_version(self):
        return "test"

    def _core(self, role_id):
        return SimpleNamespace(char_name=lambda: "霜", snapshot=lambda *a, **k: {"role_id": role_id})

    def _role_ids(self):
        return ["10001"]

    def _resolve_role(self, payload):
        return ("10001", "")


class ExportMaskTest(unittest.TestCase):
    def test_export_settings_are_masked_and_declared(self):
        api = _Api({"weather_api_key": "2b40-real-key", "weather_enabled": True})
        pages = PanelPages(api, lambda data, **kw: data, lambda msg, **kw: {"error": msg})
        bundle = pages.export_payload("10001")
        self.assertEqual(bundle["settings"]["weather_api_key"], MASK_TEXT)
        self.assertEqual(bundle["settings"]["weather_enabled"], True)
        self.assertEqual(bundle["meta"]["masked_keys"], ["weather_api_key"])
        self.assertNotIn("2b40-real-key", str(bundle))


class UnregisterTest(unittest.TestCase):
    def _api(self):
        api = PanelApi.__new__(PanelApi)
        api._pages = None
        # plugin_name 属性直接读 self._plugin.name，替身必须给这一层
        api._plugin = SimpleNamespace(name="astrbot_plugin_humanoid_life_pro")
        return api

    def test_only_own_entries_are_removed(self):
        api = self._api()
        other = self._api()
        other_handler = lambda **kw: None
        apis = [
            (f"{api.plugin_name}/panel/state", api.unregister, ["GET"], "mine"),
            ("other_plugin/boot", other_handler, ["GET"], "not mine"),
            # 重载后新实例注册的同名路由：旧实例的 terminate 不能删掉它
            (f"{api.plugin_name}/panel/state", other.unregister, ["GET"], "new instance"),
        ]
        removed = api.unregister(SimpleNamespace(registered_web_apis=apis))
        self.assertEqual(removed, 1)
        self.assertEqual(len(apis), 2)
        self.assertEqual(apis[0][0], "other_plugin/boot")
        self.assertIs(apis[1][1].__self__, other)

    def test_missing_registry_is_silent(self):
        api = self._api()
        self.assertEqual(api.unregister(SimpleNamespace()), 0)
        self.assertEqual(api.unregister(None), 0)


@unittest.skipIf(main_module is None, "main.py 依赖 AstrBot，当前环境装不起来")
class RawSettingKeyTest(unittest.TestCase):
    def _star(self, raw):
        from humanoid.config import HumanoidConfig  # noqa: F401  （确认字段表可用）

        return SimpleNamespace(_config_box=SimpleNamespace(raw=raw))

    def test_raw_key_resolves(self):
        star = self._star({"weather_api_key": "x"})
        self.assertEqual(
            main_module.HumanoidCore._resolve_raw_setting_key(star, "weather_api_key"),
            "weather_api_key",
        )

    def test_dataclass_field_resolves_without_raw_entry(self):
        star = self._star({})
        self.assertEqual(
            main_module.HumanoidCore._resolve_raw_setting_key(star, "mood_decay_hours"),
            "mood_decay_hours",
        )

    def test_unknown_key_stays_unknown(self):
        star = self._star({"weather_api_key": "x"})
        self.assertIsNone(main_module.HumanoidCore._resolve_raw_setting_key(star, "no_such_key"))


if __name__ == "__main__":
    unittest.main()
