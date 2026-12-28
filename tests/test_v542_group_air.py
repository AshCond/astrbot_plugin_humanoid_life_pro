"""v5.4.2：群聊多人上下文与主动接话标记。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from .test_main_integration import (
    FakeContext,
    FakeEvent,
    FakePersonaManager,
    FakeProvider,
    FakeProviderRequest,
    GOOD_SCHEDULE,
    fake_persona,
    injected_text,
    main_module,
    install_astrbot_stub,
)

install_astrbot_stub()


@unittest.skipIf(main_module is None, "无法加载 main.py（缺少 astrbot 或 aiohttp）")
class GroupAirInjectionTest(unittest.IsolatedAsyncioTestCase):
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
        await self.star._core_for_event(FakeEvent("setup", self_id="99999"))

    async def asyncTearDown(self) -> None:
        await self.star.terminate()

    async def test_group_scene_requires_distinguishing_speakers(self):
        req = FakeProviderRequest()
        await self.star.inject_context(
            FakeEvent("大家晚上好", sender="10001", private=False, sender_name="甲"),
            req,
        )
        text = injected_text(req)
        self.assertIn("群里有多个人", text)
        self.assertIn("消息前的名字是发送者", text)
        self.assertIn("不同人的话不是同一个人说的", text)

    async def test_group_air_marker_adds_proactive_hint(self):
        req = FakeProviderRequest()
        ev = FakeEvent("大家晚上好", sender="10001", private=False, sender_name="甲")
        ev.set_extra("_aso_group_air", {"reply": True, "why": "接得上", "strategy": "自然接话"})
        await self.star.inject_context(ev, req)
        text = injected_text(req)
        self.assertIn("这次是我在群里主动接话", text)
        self.assertIn("不是直接问我", text)
        self.assertIn("不客服腔", text)

        normal = FakeProviderRequest()
        await self.star.inject_context(
            FakeEvent("大家晚上好", sender="10001", private=False, sender_name="甲"),
            normal,
        )
        self.assertNotIn("这次是我在群里主动接话", injected_text(normal))

    async def test_group_air_hint_not_on_private(self):
        req = FakeProviderRequest()
        ev = FakeEvent("在吗", sender="10001", private=True)
        ev.set_extra("_aso_group_air", {"reply": True})
        await self.star.inject_context(ev, req)
        self.assertNotIn("这次是我在群里主动接话", injected_text(req))


if __name__ == "__main__":
    unittest.main()
