"""关系页与两个新自由台动作的回归测试（4.3.15）。

关系页读的是角色作用域里已经存在的用户条目，不通过 `mood.profile()` 建档——
面板看一眼不该写盘。这里锁住：只读不建、按好感排序、昵称与钉死值取自既有接口、
清事件打到行为服务、天气刷新真的 await 异步接口、缺角色时不虚表。
"""

from __future__ import annotations

import asyncio
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

from humanoid.panel_api import FREE_ACTIONS, FREE_HANDLERS, PanelApi
from humanoid.panel_pages import PanelPages

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "views" / "panel" / "index.html"


class _Scope:
    def __init__(self, users):
        self.users = dict(users)
        self.touched = []

    def all_user_ids(self):
        return list(self.users)

    def peek_user_ids(self):
        return list(self.users)

    def user_state(self, user_id):
        # 4.3.16：读路径改走 peek_user。面板里再调 user_state 就等于允许写盘
        # （坏条目会被就地重写并 mark_dirty），所以这里直接判失败。
        raise AssertionError("relations_payload 不应该调用 user_state")

    def peek_user(self, user_id, key, default=None):
        self.touched.append(user_id)
        entry = self.users.get(user_id)
        if isinstance(entry, dict):
            return entry.get(key, default)
        return default


def _pages(core=None):
    api = PanelApi(object(), None, ROOT)
    api._who = lambda: "tester"  # 测试里没有请求上下文
    api._core = lambda rid: core
    return PanelPages(api, lambda data=None, **kwargs: data, lambda msg, **kwargs: {"error": msg})


def _core(users, nicknames=None, pins=None):
    mood = SimpleNamespace(nickname=lambda uid: (nicknames or {}).get(uid, ""))
    cfg = SimpleNamespace(affection_override_for=lambda uid: (pins or {}).get(uid))
    return SimpleNamespace(_scope=_Scope(users), mood=mood, config=cfg)


class RelationsPayloadTest(unittest.TestCase):
    def test_rows_sort_by_affection_and_keep_unknown(self):
        core = _core(
            {
                "u-low": {"mood": {"affection": 12.0, "libido": 3.0, "aggression": 1.0, "turn_count": 4}},
                "u-high": {"mood": {"affection": 88.0, "libido": 5.0, "aggression": 2.0, "turn_count": 20}},
                "u-none": {},
            },
            nicknames={"u-high": "阿岚"},
            pins={"u-low": 12.0},
        )
        out = _pages(core).relations_payload("r1")
        self.assertTrue(out["available"])
        self.assertEqual([row["user_id"] for row in out["rows"]], ["u-high", "u-low", "u-none"])
        self.assertEqual(out["rows"][0]["nickname"], "阿岚")
        self.assertEqual(out["rows"][1]["pinned"], 12.0)
        self.assertFalse(out["rows"][2]["has_record"])
        self.assertIsNone(out["rows"][2]["affection"])
        self.assertEqual(out["count"], 3)
        self.assertEqual(out["pinned_count"], 1)

    def test_missing_core_is_not_faked(self):
        out = _pages(None).relations_payload("r1")
        self.assertFalse(out["available"])
        self.assertEqual(out["rows"], [])
        self.assertIn("没有活着的实例", out["reason"])

    def test_read_does_not_call_profile(self):
        # mood 上没有 profile 方法：如果实现去调它，这里会 AttributeError。
        core = _core({"u1": {"mood": {"affection": 40.0}}})
        core.mood = SimpleNamespace(nickname=lambda uid: "")
        out = _pages(core).relations_payload("r1")
        self.assertEqual(out["rows"][0]["affection"], 40.0)


class NewFreeActionTest(unittest.TestCase):
    def test_actions_registered(self):
        self.assertIn("clear_events", FREE_ACTIONS)
        self.assertIn("weather_refresh", FREE_ACTIONS)
        for action in ("clear_events", "weather_refresh"):
            self.assertTrue(callable(getattr(PanelApi, FREE_HANDLERS[action], None)), action)

    def test_clear_events_reaches_behavior_service(self):
        calls = []

        class _Behavior:
            def clear_user_events(self, user_id):
                calls.append(user_id)

        api = PanelApi(object(), None, ROOT)
        out = api._free_clear_events(SimpleNamespace(behavior=_Behavior()), {"user_id": "u9"})
        self.assertTrue(out["cleared"])
        self.assertEqual(calls, ["u9"])

    def test_clear_events_needs_user(self):
        api = PanelApi(object(), None, ROOT)
        out = api._free_clear_events(SimpleNamespace(behavior=None), {})
        self.assertIn("error", out)

    def test_weather_refresh_awaits(self):
        forced = []

        class _Weather:
            async def refresh_async(self, force=False):
                forced.append(force)
                return True

            def snapshot(self):
                return {"text": "晴 20°C"}

            def status(self):
                return {"stale": False}

        api = PanelApi(object(), None, ROOT)
        out = asyncio.run(api._free_weather_refresh(SimpleNamespace(weather=_Weather()), {}))
        self.assertTrue(out["fetched"])
        self.assertEqual(out["text"], "晴 20°C")
        self.assertEqual(forced, [True])

    def test_weather_refresh_reports_failure(self):
        class _Weather:
            async def refresh_async(self, force=False):
                raise RuntimeError("boom")

        api = PanelApi(object(), None, ROOT)
        out = asyncio.run(api._free_weather_refresh(SimpleNamespace(weather=_Weather()), {}))
        self.assertIn("boom", out["error"])

    def test_h_free_awaits_coroutine_handlers(self):
        ran = {"value": False}

        async def _handler(core, payload):
            ran["value"] = True
            return {"action": "weather_refresh", "fetched": True}

        api = PanelApi(object(), None, ROOT)
        api._who = lambda: "tester"
        api._core = lambda rid: SimpleNamespace(_scope=None)
        api._resolve_role = lambda payload: ("r1", "")
        api._audit = SimpleNamespace(note=lambda *args, **kwargs: None)
        api._free_weather_refresh = _handler

        async def _body():
            return {"action": "weather_refresh", "role_id": "r1"}

        api._json_body = _body
        asyncio.run(api.h_free())
        self.assertTrue(ran["value"])


class PanelPageWiringTest(unittest.TestCase):
    def setUp(self):
        self.html = PAGE.read_text(encoding="utf-8")

    def test_relations_tab_wired(self):
        self.assertIn('data-tab="relations"', self.html)
        self.assertIn('data-page="relations"', self.html)
        self.assertIn("relations: \"关系\"", self.html)
        self.assertIn("renderRelations", self.html)
        self.assertIn('if (state.page === "relations") return renderRelations(true);', self.html)

    def test_day_track_and_weather_button(self):
        self.assertIn("function dayTrack(", self.html)
        self.assertIn('id="btnWeather"', self.html)
        self.assertIn('data-act="weather"', self.html)
        self.assertIn('card("完整一天（00:00–24:00）",', self.html)

    def test_relation_actions_exist_in_page(self):
        self.assertIn('data-act="rel_aff"', self.html)
        self.assertIn('data-act="rel_clear"', self.html)


if __name__ == "__main__":
    unittest.main()
