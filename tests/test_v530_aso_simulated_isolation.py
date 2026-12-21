"""v5.3.0：ASO 模拟触发不进入 Core 的真实用户记账；关系门面扩展。

模拟用户消息是社交层为了触发主动发言而注入的处境说明，不是对方真说的话。
这里钉住三件事：
1. on_message 完全跳过模拟事件（时间、关系、情绪、消息计数都不动）；
2. inject_context 仍注入 ASO 表达块，但请求侧的「用户说了什么」按空文本处理；
3. 模拟轮次她的话只在 after_message_sent 确认真实发送成功后记账。
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from .test_main_integration import (
    FakeEvent,
    FakeProviderRequest,
    FakeProvider,
    GOOD_SCHEDULE,
    PKG_NAME,
    main_module,
    injected_text,
    install_astrbot_stub,
    FakeContext,
    FakePersonaManager,
    fake_persona,
)

install_astrbot_stub()


@unittest.skipIf(main_module is None, "无法加载 main.py（缺少 astrbot 或 aiohttp）")
class SimulatedInboundIsolationTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.provider = FakeProvider("p1", reply=GOOD_SCHEDULE)
        self.ctx = FakeContext(
            chat_providers=[self.provider],
            persona_manager=FakePersonaManager(default=fake_persona("Alice", "Default persona")),
        )
        self.raw = {
            "timezone_city": "北京",
            "schedule_provider_name": "p1",
            "admin_qq": ["10001"],
            "state_flush_interval_seconds": 1,
        }
        main_module.get_astrbot_data_path = lambda: str(self.tmp)
        self.star = main_module.HumanoidCore(self.ctx, self.raw)
        await self.star.initialize()
        self.core = await self.star._core_for_event(FakeEvent("setup", self_id="99999"))

    async def asyncTearDown(self) -> None:
        await self.star.terminate()

    @staticmethod
    def _sim_event(text: str = "【角色自己的起念背景】想问问 TA 到家没有") -> FakeEvent:
        ev = FakeEvent(text, sender="10001")
        ev.set_extra("_aso_simulated", True)
        ev.set_extra(
            "_aso_sim_meta",
            {"summary": "想问问 TA 到家没有", "kind": "care"},
        )
        return ev

    async def test_simulated_on_message_does_not_touch_real_user_ledger(self):
        real = FakeEvent("你好呀", sender="10001")
        await self.star.on_message(real)
        await asyncio.sleep(0.02)
        uid = "10001"
        before_profile = dict(self.core.mood.profile(uid) or {})
        before_rel = json.dumps(
            self.core._scope.peek_user(uid, "relationship", None), ensure_ascii=False, sort_keys=True
        )
        before_last = self.core._scope.peek_user(uid, "last_interaction", None)

        await self.star.on_message(self._sim_event("这是一大段模拟触发背景，不是用户说的"))
        await asyncio.sleep(0.02)

        after_profile = dict(self.core.mood.profile(uid) or {})
        self.assertEqual(after_profile.get("turn_count"), before_profile.get("turn_count"))
        self.assertEqual(
            json.dumps(
                self.core._scope.peek_user(uid, "relationship", None), ensure_ascii=False, sort_keys=True
            ),
            before_rel,
            "模拟触发不能改 Core 的关系账（affect/affinity/turns）",
        )
        self.assertEqual(self.core._scope.peek_user(uid, "last_interaction", None), before_last)
        self.assertEqual(
            int(after_profile.get("daily_msg_count", 0) or 0),
            int(before_profile.get("daily_msg_count", 0) or 0),
        )

    async def test_real_on_message_still_touches_ledger(self):
        uid = "10001"
        before = int((self.core.mood.profile(uid) or {}).get("turn_count", 0) or 0)
        await self.star.on_message(FakeEvent("真的一句话", sender="10001"))
        await asyncio.sleep(0.02)
        after = int((self.core.mood.profile(uid) or {}).get("turn_count", 0) or 0)
        self.assertGreater(after, before, "真实用户消息必须照常记账")

    async def test_simulated_inject_context_keeps_expression_but_empties_user_text(self):
        ev = self._sim_event("【起念背景】用户说明天上午十点要去开会")
        req = FakeProviderRequest()
        calls = {}
        orig_build = self.core.build_injection

        def capture_build(uid, **kwargs):
            calls["build_text"] = kwargs.get("text")
            return orig_build(uid, **kwargs)

        self.core.build_injection = capture_build
        self.core.schedule.note_today_plans = lambda text: calls.setdefault("plans", []).append(text)
        self.core.psyche_injection = lambda uid, text="": calls.setdefault("psyche_text", []).append(text) or ""
        await self.star.inject_context(ev, req)

        text = injected_text(req)
        self.assertIn("本轮主动表达参考", text)
        self.assertIn("想问问 TA 到家没有", text)
        self.assertEqual(calls.get("build_text"), "", "模拟正文不能作为用户发言传给 build_injection")
        self.assertEqual(calls.get("psyche_text"), [""], "请求侧心理解析不能读取模拟正文")
        self.assertFalse(calls.get("plans"), "模拟正文不能触发日程抽取等文本副作用")

    async def test_real_inject_context_still_parses_user_text(self):
        ev = FakeEvent("明天上午十点开会", sender="10001")
        req = FakeProviderRequest()
        calls = {}
        self.core.build_injection = lambda uid, **kw: calls.setdefault("build_text", kw.get("text")) or ""
        self.core.schedule.note_today_plans = lambda text: calls.setdefault("plans", []).append(text)
        await self.star.inject_context(ev, req)
        self.assertEqual(calls.get("build_text"), "明天上午十点开会")
        self.assertEqual(calls.get("plans"), ["明天上午十点开会"])

    async def test_simulated_reply_not_recorded_before_send_then_recorded_on_success(self):
        uid = "10001"
        ev = self._sim_event("模拟触发")
        ev.set_extra("_hcore_turn_id", "turn-sim-1")
        result = type("R", (), {"get_plain_text": lambda self: "我到家啦"})()
        ev.get_result = lambda: result

        calls = []
        self.core.note_her_words = lambda *a, **k: calls.append(("words", a, k))
        self.core.mood.note_spoke = lambda *a, **k: calls.append(("spoke", a, k))
        self.core.mood.readable = lambda *a, **k: True
        self.core.psyche_note_turn = lambda *a, **k: calls.append(("psyche", a, k))
        self.core.self_note_turn = lambda *a, **k: calls.append(("self", a, k))
        self.core.mind.observe_outbound = lambda *a, **k: calls.append(("mind", a, k))
        self.core.mind.release_turn = lambda *a, **k: None

        await self.star.note_her_reply(ev, type("Resp", (), {"text": "我到家啦", "result_content_type": type("CT", (), {"name": "LLM_RESULT"})(), "get_plain_text": lambda self: "我到家啦"})())
        self.assertFalse([c for c in calls if c[0] in ("words", "spoke", "psyche", "self")],
                         "发送前不能把生成结果当成她说过的话")

        ev._has_send_oper = False
        await self.star.note_mind_sent(ev)
        self.assertFalse([c for c in calls if c[0] in ("words", "spoke")],
                         "发送未确认时不能记账")

        ev._has_send_oper = True
        await self.star.note_mind_sent(ev)
        self.assertEqual([c[0] for c in calls if c[0] in ("words", "spoke", "mind")],
                         ["mind", "words", "spoke"])
        words_call = [c for c in calls if c[0] == "words"][0]
        self.assertEqual(words_call[2].get("is_group"), False)


@unittest.skipIf(main_module is None, "无法加载 main.py（缺少 astrbot 或 aiohttp）")
class RelationshipFacadeTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.provider = FakeProvider("p1", reply=GOOD_SCHEDULE)
        self.ctx = FakeContext(
            chat_providers=[self.provider],
            persona_manager=FakePersonaManager(default=fake_persona("Alice", "Default persona")),
        )
        self.raw = {
            "timezone_city": "北京",
            "schedule_provider_name": "p1",
            "admin_qq": ["10001"],
            "state_flush_interval_seconds": 1,
        }
        main_module.get_astrbot_data_path = lambda: str(self.tmp)
        self.star = main_module.HumanoidCore(self.ctx, self.raw)
        await self.star.initialize()
        self.core = await self.star._core_for_event(FakeEvent("setup", self_id="99999"))
        await self.star.on_message(FakeEvent("今天有点开心", sender="10001"))
        await asyncio.sleep(0.02)

    async def asyncTearDown(self) -> None:
        await self.star.terminate()

    async def test_brief_exposes_relationship_with_long_term_and_affect(self):
        api_mod = sys.modules.get(PKG_NAME + ".humanoid.api")
        if api_mod is None:
            self.skipTest("api 模块尚未加载")
        facade = api_mod.CoreFacade(self.star.role_manager)
        self.assertIn("relationship", facade.capabilities())
        brief = facade.brief(self.core.role_id, "10001", task="proactive") or {}
        rel = brief.get("relationship") or {}
        self.assertEqual(rel.get("schema_version"), 1)
        self.assertEqual(rel.get("source"), "facade")
        lt = rel.get("long_term") or {}
        self.assertTrue(lt.get("available"), f"真实聊过后应有长期关系阶段: {rel}")
        self.assertGreaterEqual(int(lt.get("stage_id", 0)), 0)
        self.assertTrue(str(lt.get("stage_name") or lt.get("stage_phrase") or ""))
        af = rel.get("affect") or {}
        self.assertTrue(af.get("available"), f"真实聊过后应有短期关系情绪: {rel}")
        self.assertIn("stage", af)
        self.assertIn("label", af)
        self.assertIn("updated_at", af)
        self.assertIn("last_signal", af)

    async def test_brief_relationship_unavailable_for_unknown_user(self):
        api_mod = sys.modules.get(PKG_NAME + ".humanoid.api")
        if api_mod is None:
            self.skipTest("api 模块尚未加载")
        facade = api_mod.CoreFacade(self.star.role_manager)
        brief = facade.brief(self.core.role_id, "99999999", task="proactive") or {}
        rel = brief.get("relationship") or {}
        lt = rel.get("long_term") or {}
        self.assertFalse(lt.get("available"), "没有档案时不能把默认关系值说成事实")


if __name__ == "__main__":
    unittest.main()
