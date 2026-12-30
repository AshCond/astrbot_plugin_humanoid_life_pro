"""v5.4.5：预算硬上限、困意触发不刷屏、预算耗尽后不再反复尝试。

线上形态（2026-12-30）：
* 17:45–17:54 露娜 9 分钟连续生成了 8 次——困意越线后模型排的仍是醒着的段，
  `_due` 每个 30 秒 tick 都再次触发，直到把当天 300 次额度烧光；
* 300/300 之后插件仍每 30 秒尝试一次，每 5 分钟刷一条「今日预算已用完，本次跳过」；
* 旧保留额让日程在总预算用完后还能继续调用，总用量可以越过 budget。
"""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from humanoid.config import HumanoidConfig
from humanoid.llm import (
    CallGate,
    GATE_EXEMPT_PURPOSES,
    GateVerdict,
    LLMGateway,
    ProviderResolver,
    PURPOSE_MOOD,
    PURPOSE_PSYCHE,
    PURPOSE_ROLE_MATERIALS,
    PURPOSE_SCHEDULE,
    PURPOSE_SELF,
)
from humanoid.persona import Persona
from humanoid.services.schedule import ScheduleService

from .fakes import (
    FakeClock,
    FakeContext,
    FakeProvider,
    FrozenClock,
    RecordingLogger,
    ScopeStore,
)
from .test_schedule import seg_reply

TZ = ZoneInfo("Asia/Shanghai")
MOMENT = datetime(2026, 8, 22, 9, 0, tzinfo=TZ)
TODAY = "2026-08-22"


async def _persona():
    return Persona(name="她", prompt="她过着普通的日常生活。", source="test")


def _build(**overrides):
    conf = HumanoidConfig.from_raw(
        {
            "timezone_city": "北京",
            "schedule_provider_name": "p",
            "schedule_free_planning": True,
            "schedule_min_interval_minutes": 0,
            "schedule_max_interval_minutes": 0,
            "llm_idle_silence_minutes": 0,
            "llm_daily_call_budget": 0,
            **overrides,
        }
    )
    log = RecordingLogger()
    wall = FakeClock(MOMENT.timestamp())
    mono = FakeClock(1000.0)
    gate = CallGate(lambda: conf, log, wall_clock=wall, monotonic=mono)
    provider = FakeProvider(
        "p",
        reply=seg_reply(event="在窗边看书", minutes=60, location="家里"),
    )
    ctx = FakeContext(chat_providers=[provider])
    resolver = ProviderResolver(ctx, log)
    gateway = LLMGateway(resolver, lambda: conf, log, mono, gate=gate)
    store = ScopeStore(Path(tempfile.mkdtemp()) / "state.json")
    store.load(TODAY, conf.cycle_length)
    clock = FrozenClock(MOMENT)
    body = {"sleep_pressure": 90.0}
    service = ScheduleService(
        store.scope,
        lambda: conf,
        clock,
        logger=log,
        monotonic=mono,
        body_provider=lambda: body,
        persona_provider=_persona,
    )
    service.set_resolver_gateway(resolver, gateway)
    return service, store, clock, provider, gate, wall, mono, body, log


def _advance(clock, wall, mono, seconds):
    clock.advance(seconds=seconds)
    wall.advance(seconds)
    mono.advance(seconds)


class PressureStormTest(unittest.IsolatedAsyncioTestCase):
    async def test_pressure_triggers_once_per_active_segment(self):
        service, _store, clock, provider, _gate, wall, mono, _body, _log = _build()
        self.assertTrue(await service.ensure_fresh())
        self.assertEqual(provider.calls, 1)
        active = service.active_segment()
        self.assertIsNotNone(active)
        # 模型排的是醒着的段，困意仍在 90：不能再每 30 秒触发一轮。
        self.assertFalse(service.refresh_due(), "这一段已经因困意处理过，不该再次触发")
        self.assertFalse(await service.ensure_fresh())
        self.assertEqual(provider.calls, 1)
        _advance(clock, wall, mono, 15 * 60)
        self.assertFalse(service.refresh_due(), "同一段内仍不该重复触发")
        self.assertEqual(provider.calls, 1)
        # 这一段自然结束后才允许下一次决定；决定完仍然只触发一次。
        _advance(clock, wall, mono, 46 * 60)
        self.assertTrue(service.refresh_due())
        self.assertTrue(await service.ensure_fresh())
        self.assertEqual(provider.calls, 2)
        for _ in range(10):
            _advance(clock, wall, mono, 30)
            self.assertFalse(service.refresh_due())
            self.assertFalse(await service.ensure_fresh())
        self.assertEqual(provider.calls, 2, "困意没消也不能在段内反复生成")


class BudgetBackoffTest(unittest.IsolatedAsyncioTestCase):
    async def test_budget_exhausted_does_not_consume_interruption(self):
        service, _store, clock, provider, _gate, wall, mono, body, _log = _build(
            llm_daily_call_budget=1,
        )
        body["sleep_pressure"] = 0.0
        self.assertTrue(await service.ensure_fresh())
        self.assertEqual(provider.calls, 1)
        _advance(clock, wall, mono, 5 * 60)
        service.note_interruption()
        original = service._interrupt_at
        self.assertGreater(original, 0.0)
        self.assertFalse(service.refresh_due(), "预算用完时不该因来访再触发")
        self.assertEqual(service._interrupt_at, original,
                         "预算挡回不能把来访标记吞掉")

    async def test_psyche_and_self_have_own_purposes_not_schedule(self):
        self.assertIn(PURPOSE_PSYCHE, GATE_EXEMPT_PURPOSES)
        self.assertIn(PURPOSE_SELF, GATE_EXEMPT_PURPOSES)
        self.assertIn(PURPOSE_ROLE_MATERIALS, GATE_EXEMPT_PURPOSES)
        service, _store, _clock, _provider, gate, _wall, _mono, _body, _log = _build(
            llm_daily_call_budget=4,
        )
        for _ in range(3):
            gate.consume(PURPOSE_MOOD)
        self.assertFalse(gate.check(PURPOSE_PSYCHE, budget_only=True).allowed,
                         "心理记录不能越过程序保留额")
        self.assertFalse(gate.check(PURPOSE_SELF, budget_only=True).allowed,
                         "自我反思不能越过程序保留额")
        self.assertTrue(gate.check(PURPOSE_SCHEDULE, budget_only=True).allowed,
                        "保留额仍然留给日程")
        gate.consume(PURPOSE_SCHEDULE)
        self.assertFalse(gate.check(PURPOSE_SCHEDULE, budget_only=True).allowed,
                         "总预算仍是硬上限")

    async def test_budget_exhausted_stops_schedule_until_next_day(self):
        service, _store, clock, provider, gate, wall, mono, _body, log = _build(
            llm_daily_call_budget=1,
        )
        self.assertTrue(await service.ensure_fresh())
        self.assertEqual(provider.calls, 1)
        self.assertEqual(gate.used_today, 1)

        # 当前段结束：额度已用完，不能真的调模型，但本地兜底段仍要把时间线接上。
        _advance(clock, wall, mono, 61 * 60)
        self.assertTrue(await service.ensure_fresh())
        self.assertEqual(provider.calls, 1, "300/300 之后不许再调模型")
        self.assertGreater(service.retry_after, 0.0, "预算耗尽应退避到次日零点")
        budget_logs = [
            line for line in log.text("info").splitlines()
            if "今日预算已用完" in line and "本次跳过" in line
        ]
        self.assertEqual(len(budget_logs), 1, "预算拦截每个角色每天只记一次")

        for _ in range(20):
            _advance(clock, wall, mono, 30)
            await service.ensure_fresh()
        self.assertEqual(provider.calls, 1, "同一天内不该反复重试")
        budget_logs = [
            line for line in log.text("info").splitlines()
            if "今日预算已用完" in line and "本次跳过" in line
        ]
        self.assertEqual(len(budget_logs), 1, "日志也不该每 5 分钟刷一条")

        # 跨到次日：额度重置，退避到期，日程重新可以调模型。
        _advance(clock, wall, mono, 24 * 60 * 60)
        self.assertEqual(gate.used_today, 0)
        self.assertTrue(await service.ensure_fresh())
        self.assertEqual(provider.calls, 2, "次日零点后应恢复模型生成")

    async def test_budget_block_keeps_pending_event_for_later(self):
        service, _store, clock, provider, gate, wall, mono, _body, _log = _build(
            llm_daily_call_budget=1,
        )
        self.assertTrue(await service.ensure_fresh())
        self.assertEqual(gate.used_today, 1)
        _advance(clock, wall, mono, 61 * 60)
        service._event_phrase = "刚有人夸了她"
        service._event_at = mono()
        await service.ensure_fresh()
        self.assertEqual(provider.calls, 1)
        self.assertEqual(service._event_phrase, "刚有人夸了她",
                         "被预算挡回时不能把待处理事件吃掉")


class BudgetLogOncePerDayTest(unittest.TestCase):
    def test_budget_logs_once_per_role_per_day(self):
        conf = HumanoidConfig.from_raw({"llm_daily_call_budget": 300})
        log = RecordingLogger()
        wall = FakeClock(MOMENT.timestamp())
        mono = FakeClock(1000.0)
        gate = CallGate(lambda: conf, log, wall_clock=wall, monotonic=mono)
        verdict = GateVerdict(False, "budget", "今日 300/300 次已用完")
        for _ in range(50):
            gate.log_block(PURPOSE_SCHEDULE, verdict, "角色A")
            wall.advance(60)
            mono.advance(60)
        infos = [line for line in log.text("info").splitlines() if "已用完" in line]
        self.assertEqual(len(infos), 1)
        # 同一天的另一个角色、另一个用途各自记一次。
        gate.log_block(PURPOSE_SCHEDULE, verdict, "角色B")
        gate.log_block(PURPOSE_MOOD, verdict, "角色A")
        infos = [line for line in log.text("info").splitlines() if "已用完" in line]
        self.assertEqual(len(infos), 3)
        # 跨天之后可以再记一次。
        wall.advance(86400)
        mono.advance(86400)
        gate.log_block(PURPOSE_SCHEDULE, verdict, "角色A")
        infos = [line for line in log.text("info").splitlines() if "已用完" in line]
        self.assertEqual(len(infos), 4)


class ResetClockTest(unittest.TestCase):
    def test_seconds_until_reset_is_next_local_midnight(self):
        conf = HumanoidConfig.from_raw({"timezone_city": "北京"})
        late = datetime(2026, 8, 22, 23, 0, tzinfo=TZ).timestamp()
        gate = CallGate(
            lambda: conf,
            wall_clock=FakeClock(late),
            monotonic=FakeClock(0.0),
        )
        self.assertAlmostEqual(gate.seconds_until_reset(), 3600.0, delta=2.0)


if __name__ == "__main__":
    unittest.main()
