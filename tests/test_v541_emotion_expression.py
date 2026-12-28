"""v5.4.1：情绪三层表达、语气倾向与关系面板派生指标。"""

from __future__ import annotations

import re
import unittest

from humanoid.mind.emotions import EmotionRuntime, tone_hint
from humanoid.role_scope import RoleScope
from humanoid.services import relationships as rel


def _scope():
    return RoleScope({"roles": {}}, "role-1", mark_dirty=lambda: None)


class EmotionLayersTest(unittest.TestCase):
    def test_three_layers_and_tone_hint(self):
        scope = _scope()
        emo = EmotionRuntime(scope)
        t0 = 1_000_000.0
        emo.feel("u", "愤怒", 0.8, now=t0)
        emo.feel("u", "失落", 0.4, now=t0)
        emo.feel("u", "焦虑", 0.2, now=t0)

        layers = emo.layers("u", t0)
        self.assertEqual(layers["dominant"]["word"], "愤怒")
        self.assertEqual(layers["mixed"]["word"], "失落")
        self.assertEqual(layers["slight"]["word"], "焦虑")

        line = emo.summary("u", t0, consume=False)
        self.assertIn("愤怒", line)
        self.assertIn("夹杂失落", line)
        self.assertIn("微带焦虑", line)
        self.assertIn("语气倾向：冲、句子短", line)
        self.assertIsNone(re.search(r"\d+\.\d+|%", line), line)

    def test_secondary_below_threshold_is_not_mixed(self):
        scope = _scope()
        emo = EmotionRuntime(scope)
        t0 = 1_000_000.0
        emo.feel("u", "愤怒", 0.8, now=t0)
        emo.feel("u", "失落", 0.2, now=t0)

        layers = emo.layers("u", t0)
        self.assertIsNone(layers["mixed"])
        self.assertIsNone(layers["slight"])
        line = emo.summary("u", t0, consume=False)
        self.assertIn("愤怒", line)
        self.assertNotIn("夹杂", line)
        self.assertNotIn("微带", line)

    def test_tone_hint_by_family(self):
        self.assertEqual(tone_hint("害羞"), "羞怯、含糊")
        self.assertEqual(tone_hint("愤怒"), "冲、句子短")
        self.assertEqual(tone_hint("不存在"), "")

        scope = _scope()
        emo = EmotionRuntime(scope)
        emo.feel("u", "害羞", 0.5, now=1_000_000.0)
        line = emo.summary("u", 1_000_000.0, consume=False)
        self.assertIn("语气倾向：羞怯、含糊", line)


class RelationshipDerivedMetricsTest(unittest.TestCase):
    def test_positive_ratio_and_trend(self):
        scope = _scope()
        rel.note_message(scope, "u1", "谢谢你，好开心", now=100.0)
        data = rel.panel_payload(scope, "u1", now=100.0)
        self.assertEqual(data["affect"]["positive"], 1)
        self.assertEqual(data["affect"]["interactions"], 1)
        self.assertEqual(data["derived"]["positive_ratio"], 100.0)
        self.assertEqual(data["derived"]["interaction_frequency"], "频繁")
        self.assertEqual(data["derived"]["relationship_trend"], "")

        affinity = data["affect"]["affinity"]
        scope.set_user("u1", "mood", {"affection": 100.0})
        self.assertEqual(
            rel.panel_payload(scope, "u1", now=100.0)["derived"]["relationship_trend"],
            "好感领先",
        )
        scope.set_user("u1", "mood", {"affection": 0.0})
        self.assertEqual(
            rel.panel_payload(scope, "u1", now=100.0)["derived"]["relationship_trend"],
            "亲近值领先",
        )
        scope.set_user("u1", "mood", {"affection": affinity})
        self.assertEqual(
            rel.panel_payload(scope, "u1", now=100.0)["derived"]["relationship_trend"],
            "平衡",
        )

    def test_positive_ratio_counts_repair_signals(self):
        scope = _scope()
        rel.note_message(scope, "u1", "谢谢你，好开心", now=100.0)
        rel.note_message(scope, "u1", "滚，烦死了", now=200.0)
        data = rel.panel_payload(scope, "u1", now=200.0)
        self.assertEqual(data["affect"]["interactions"], 2)
        self.assertEqual(data["affect"]["positive"], 1)
        self.assertEqual(data["derived"]["positive_ratio"], 50.0)

        rel.note_message(scope, "u1", "对不起", now=300.0)
        data = rel.panel_payload(scope, "u1", now=300.0)
        self.assertEqual(data["affect"]["interactions"], 3)
        self.assertEqual(data["affect"]["positive"], 2)
        self.assertEqual(data["derived"]["positive_ratio"], 66.7)

    def test_interaction_frequency_thresholds(self):
        scope = _scope()
        rel.note_message(scope, "u1", "谢谢你", now=100.0)
        cases = (
            (100.0, "频繁"),
            (100.0 + 2 * 86400.0, "经常"),
            (100.0 + 5 * 86400.0, "偶尔"),
            (100.0 + 10 * 86400.0, "稀少"),
        )
        for now, expected in cases:
            with self.subTest(now=now):
                data = rel.panel_payload(scope, "u1", now=now)
                self.assertEqual(data["derived"]["interaction_frequency"], expected)

    def test_old_affect_record_has_no_positive_ratio(self):
        scope = _scope()
        scope.set_user(
            "u1",
            "relationship",
            {"affect": {"score": 0.1, "affinity": 1.0, "interactions": 2, "updated_at": 100.0}},
        )
        data = rel.panel_payload(scope, "u1", now=100.0)
        self.assertIsNone(data["affect"]["positive"])
        self.assertIsNone(data["derived"]["positive_ratio"])
        self.assertEqual(data["derived"]["interaction_frequency"], "频繁")
        self.assertIsNone(scope.peek_user("u1", "mood", None))


class _FakeEnergy:
    def __init__(self, value):
        self.energy = value


class _FakeScope:
    def get_self(self, key, default=None):
        return default


class _FakeConfig:
    ccb = False

    def cycle_phase_index(self, day):
        return 4


class _FakeClock:
    def today_str(self):
        return "2026-12-28"


class _FakeMood:
    def __init__(self, record):
        self._record = record

    def profile(self, user_id):
        return self._record


class _FakeCore:
    def __init__(self, record, energy, now):
        self.mood = _FakeMood(record)
        self.energy = _FakeEnergy(energy)
        self._scope = _FakeScope()
        self.config = _FakeConfig()
        self.clock = _FakeClock()
        self.role_id = "bot1"
        self._now = now

    def now_epoch(self):
        return self._now


def _emotion_record(affection=100.0, libido=40.0, aggression=0.0, last=None, now=1_000_000.0):
    return {
        "affection": affection,
        "base_affection": affection,
        "libido": libido,
        "base_libido": libido,
        "aggression": aggression,
        "base_aggression": aggression,
        "last_interaction": last if last is not None else now - 60.0,
        "first_met": 0.0,
    }


class HighAffectionEmotionRangeTest(unittest.TestCase):
    def test_mood_tag_at_full_affection_is_not_forced_happy(self):
        from humanoid.data.mood_map import generate_mood_tag

        seed = ("bot1", "2026-12-28")
        self.assertIn("撒娇", generate_mood_tag(100.0, 40.0, 0.0, 60.0, seed=seed))
        self.assertIn("无聊", generate_mood_tag(100.0, 0.0, 0.0, 60.0, seed=seed))
        self.assertIn("厌烦", generate_mood_tag(100.0, 0.0, 45.0, 60.0, seed=seed))

    def test_extra_moods_do_not_depend_on_affection_gain(self):
        from humanoid.emotion import EmotionLayer

        now = 1_000_000.0
        cozy = _emotion_record(libido=40.0, last=now - 60.0, now=now)
        texts = [text for _score, text in EmotionLayer(_FakeCore(cozy, 60.0, now))._extra_moods(cozy, 0)]
        self.assertTrue(any("撒个娇" in text for text in texts), texts)

        bored = _emotion_record(libido=0.0, aggression=0.0, last=now - 60.0, now=now)
        texts = [text for _score, text in EmotionLayer(_FakeCore(bored, 60.0, now))._extra_moods(bored, 0)]
        self.assertTrue(any("有点无聊" in text for text in texts), texts)

        tired = _emotion_record(libido=40.0, last=now - 60.0, now=now)
        texts = [text for _score, text in EmotionLayer(_FakeCore(tired, 20.0, now))._extra_moods(tired, 0)]
        self.assertTrue(any("有点厌烦" in text for text in texts), texts)


class ReadOnlyEmotionExposureTest(unittest.TestCase):
    def test_peek_summary_does_not_consume_or_write(self):
        scope = _scope()
        emo = EmotionRuntime(scope)
        t0 = 1_000_000.0
        emo.feel("u", "愤怒", 0.8, now=t0)
        before = scope.peek_user("u", "mind_emotion", None)
        line = emo.peek_summary("u", t0)
        after = scope.peek_user("u", "mind_emotion", None)
        self.assertIn("愤怒", line)
        self.assertEqual(before, after)
        self.assertEqual(emo.peek_summary("u", t0), line)

    def test_mind_runtime_and_facade_expose_emotion(self):
        from types import SimpleNamespace

        from humanoid.api import CoreFacade
        from humanoid.mind.runtime import MindRuntime

        scope = _scope()
        t0 = 1_000_000.0
        core = SimpleNamespace(
            _scope=scope,
            now_epoch=lambda: t0,
            config=SimpleNamespace(mind_runtime_enabled=True),
        )
        mind = MindRuntime(core)
        mind.emotions.feel("u", "愤怒", 0.8, now=t0)
        core.mind = mind

        state = mind.emotion_state("u", t0)
        self.assertTrue(state["available"])
        self.assertEqual(state["dominant"]["word"], "愤怒")
        self.assertEqual(state["tone"], "冲、句子短")
        self.assertIn("语气倾向：冲、句子短", state["summary"])

        facade = CoreFacade.__new__(CoreFacade)
        facade._log = None
        via_api = facade._emotion(core, "u")
        self.assertEqual(via_api["dominant"]["word"], "愤怒")


if __name__ == "__main__":
    unittest.main()
