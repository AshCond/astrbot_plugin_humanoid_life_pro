"""v3.1.32 / v5.4.5：日程保留额从总额度里划出，总预算仍是硬上限。

线上形态（2026-12-30）：300/300 用完之后插件还在反复尝试日程生成，日志每 5 分钟
刷一条「今日预算已用完」。旧实现把保留额写成了「总预算用完后日程还能继续调用」，
总调用量可以越过 budget 一直涨到 budget + reserve；现在改成：
* 其他用途用到 budget - reserve 就停，剩下的留给日程；
* 任何用途都不许越过 budget；
* 预算耗尽后调用方应停止重试，等次日零点恢复。
"""
from __future__ import annotations

import unittest

from humanoid.llm import (
    PURPOSE_MOOD,
    PURPOSE_SCHEDULE,
    SCHEDULE_RESERVE_MIN,
    SCHEDULE_RESERVE_SHARE,
    CallGate,
)

from .fakes import FakeClock
from .test_llm import cfg

BUDGET = 40


class BudgetReserveTest(unittest.TestCase):
    def build(self, budget=BUDGET):
        conf = cfg(
            llm_daily_call_budget=budget,
            # 只测预算这一条：空闲静默与最小间隔都关掉，别让它们先挡。
            llm_idle_silence_minutes=0,
            schedule_min_interval_minutes=0,
            schedule_max_interval_minutes=0,
        )
        wall = FakeClock(0.0)
        mono = FakeClock(0.0)
        return CallGate(lambda: conf, wall_clock=wall, monotonic=mono)

    def _spend(self, gate, purpose, times):
        for _ in range(times):
            gate.consume(purpose)

    def test_reserve_is_protected_before_total_is_gone(self):
        gate = self.build()
        reserve = gate._schedule_reserve(BUDGET)
        self._spend(gate, PURPOSE_MOOD, BUDGET - reserve)
        self.assertTrue(gate.check(PURPOSE_SCHEDULE).allowed)
        verdict = gate.check(PURPOSE_MOOD)
        self.assertFalse(verdict.allowed, "情绪分析不许用日程的保留额")
        self.assertEqual(verdict.reason, "reserve")
        self.assertIn("预留给日程", verdict.detail)

    def test_schedule_cannot_exceed_the_total_budget(self):
        gate = self.build()
        self._spend(gate, PURPOSE_SCHEDULE, BUDGET)
        verdict = gate.check(PURPOSE_SCHEDULE)
        self.assertFalse(verdict.allowed, "300/300 之后日程也必须停")
        self.assertEqual(verdict.reason, "budget")
        self.assertIn("已用完", verdict.detail)

    def test_nothing_can_run_after_total_budget_is_gone(self):
        gate = self.build()
        self._spend(gate, PURPOSE_MOOD, BUDGET)
        self.assertFalse(gate.check(PURPOSE_SCHEDULE).allowed)
        self.assertFalse(gate.check(PURPOSE_MOOD).allowed)
        self.assertFalse(gate.check(PURPOSE_SCHEDULE, budget_only=True).allowed)

    def test_mood_does_not_eat_the_reserve(self):
        gate = self.build()
        self._spend(gate, PURPOSE_MOOD, BUDGET)
        verdict = gate.check(PURPOSE_MOOD)
        self.assertFalse(verdict.allowed, "情绪分析不许用日程的保留额")

    def test_under_budget_nothing_changes(self):
        gate = self.build()
        self.assertTrue(gate.check(PURPOSE_SCHEDULE).allowed)
        self.assertTrue(gate.check(PURPOSE_MOOD).allowed)

    def test_tiny_budget_keeps_one_call_for_other_purposes(self):
        gate = self.build(budget=1)
        self.assertEqual(gate._schedule_reserve(1), 0, "预算只有 1 次时不能全锁给日程")
        self.assertTrue(gate.check(PURPOSE_MOOD).allowed)
        self.assertTrue(gate.check(PURPOSE_SCHEDULE).allowed)
        gate.consume(PURPOSE_MOOD)
        self.assertFalse(gate.check(PURPOSE_SCHEDULE).allowed)

    def test_reserve_math(self):
        gate = self.build()
        self.assertEqual(
            gate._schedule_reserve(BUDGET),
            min(BUDGET, max(SCHEDULE_RESERVE_MIN, int(BUDGET * SCHEDULE_RESERVE_SHARE))),
        )
        self.assertEqual(gate._schedule_reserve(0), 0, "不限量时没有保留额这回事")

    def test_snapshot_exposes_the_reserve(self):
        gate = self.build()
        snap = gate.snapshot()
        self.assertGreater(snap["schedule_reserve"], 0)
        self.assertEqual(snap["schedule_reserve"], gate._schedule_reserve(snap["budget"]))


if __name__ == "__main__":
    unittest.main()
