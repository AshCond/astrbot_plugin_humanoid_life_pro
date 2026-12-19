"""v5.2.1：四个钟头复读与报错文案污染的回归测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from humanoid.experience import ExperienceStore, KIND_ACTUAL
from humanoid.mind.runtime import MindRuntime, _GAP_QUESTION
from humanoid.psyche import (
    Concern,
    ECHO_BOOST_LIMIT,
    Entry,
    MAX_ACTIVE_CONCERNS,
    PsycheState,
    PsycheStore,
    worth_recording,
)
from humanoid.text_utils import (
    contains_gap_duration,
    is_error_reply,
    is_unusable_reply,
    neutralize_gap_durations,
)


class _Cfg:
    mind_runtime_enabled = True


class _Scope:
    def __init__(self) -> None:
        self.users: dict = {}

    def peek_user(self, uid, key, default=None):
        return (self.users.get(uid) or {}).get(key, default)

    def set_user(self, uid, key, value):
        self.users.setdefault(uid, {})[key] = value


class _Core:
    def __init__(self) -> None:
        self.config = _Cfg()
        self._scope = _Scope()

    def now_epoch(self) -> float:
        return 1_000_000.0


class TextUtilsTest(unittest.TestCase):
    def test_error_reply_predicate(self):
        self.assertTrue(is_error_reply("全局联系错误，稍后或等待"))
        self.assertTrue(is_unusable_reply("(Model response will be rendered here)"))
        self.assertFalse(is_error_reply("我今天有点累"))
        self.assertFalse(is_error_reply(""))

    def test_gap_durations_are_neutralized(self):
        self.assertEqual(neutralize_gap_durations("他一走就是四个钟头"), "他一走就是很久")
        self.assertEqual(neutralize_gap_durations("他隔了4小时才回来"), "他很久才回来")
        self.assertEqual(neutralize_gap_durations("他一天没回我"), "他很久没回我")
        self.assertEqual(neutralize_gap_durations(neutralize_gap_durations("四个小时")), "很久")
        self.assertTrue(contains_gap_duration("消失了三个钟头"))
        self.assertFalse(contains_gap_duration("他昨天来过了"))


class PsycheRegressionTest(unittest.TestCase):
    def test_same_theme_concerns_merge_without_losing_key(self):
        now = 1_000_000.0
        st = PsycheState("u1")
        st.add_concern(Concern(
            key="whereabouts_4h",
            text="他一走就是四个钟头，也没说去哪",
            ts=now, significance=0.9, triggers=["四个钟头"],
        ))
        st.add_concern(Concern(
            key="unexplained_absence",
            text="他消失了四个多小时，不知道去哪了",
            ts=now + 10, significance=0.7, triggers=["消失"],
        ))
        self.assertEqual(list(st.concerns), ["whereabouts_4h"])
        merged = st.concerns["whereabouts_4h"]
        self.assertEqual(merged.significance, 0.9)
        self.assertNotIn("四个", merged.text)
        self.assertIn("消失", merged.triggers)

    def test_active_concern_cap_evicts_lowest_significance(self):
        st = PsycheState("u1")
        words = (
            "苹果", "香蕉", "月亮", "河流", "山岳", "风铃",
            "蜡烛", "云朵", "沙发", "茶杯", "铅笔",
        )
        for i, word in enumerate(words[:MAX_ACTIVE_CONCERNS + 3]):
            st.add_concern(Concern(
                key=f"k{i}",
                text=word,
                significance=0.2 + i * 0.05,
            ))
        live = [c for c in st.concerns.values() if not c.resolved]
        self.assertEqual(len(live), MAX_ACTIVE_CONCERNS)
        self.assertTrue(st.concerns["k0"].resolved)
        self.assertFalse(st.concerns[f"k{MAX_ACTIVE_CONCERNS + 2}"].resolved)

    def test_echo_boost_is_limited(self):
        now = 1_000_000.0
        st = PsycheState("u1")
        st.add_concern(Concern(key="k", text="那件事", significance=0.5))
        for i in range(6):
            st.note_echo("k", now=now + i * 3600)
        expected = 0.5 + 0.15 * ECHO_BOOST_LIMIT
        self.assertAlmostEqual(st.concerns["k"].significance, min(1.0, expected))
        self.assertEqual(st.concerns["k"].echo_boost_count, ECHO_BOOST_LIMIT)

    def test_just_echoed_concern_is_suppressed_even_at_night(self):
        now = 1_000_000.0
        st = PsycheState("u1")
        st.add_concern(Concern(
            key="k", text="他走了很久没交代", ts=now - 10 * 3600,
            significance=0.95, triggers=["没交代"],
        ))
        st.note_echo("k", now=now)
        self.assertEqual(st.ruminating(local_hour=23, now=now + 3600), [])
        self.assertEqual(st.ruminating(local_hour=23, text="没交代", now=now + 3600), [])

    def test_injection_neutralizes_stale_duration(self):
        now = 1_000_000.0
        st = PsycheState("u1")
        st.add_concern(Concern(
            key="k", text="他一走就是四个钟头，也没说去哪", ts=now - 10 * 3600,
            significance=0.9, triggers=["哪"],
        ))
        lines = st.injection_lines(local_hour=13, text="去哪", now=now)
        self.assertTrue(lines)
        self.assertNotIn("钟头", lines[0])
        self.assertIn("很久", lines[0])

    def test_blocked_keys_are_not_injected(self):
        now = 1_000_000.0
        st = PsycheState("u1")
        st.add_concern(Concern(
            key="k", text="他走了很久没交代", ts=now - 10 * 3600,
            significance=0.9, triggers=["没交代"],
        ))
        self.assertEqual(
            st.injection_lines(local_hour=13, text="没交代", now=now,
                               blocked_keys={"k"}),
            [],
        )

    def test_polluted_entries_and_concerns_are_dropped_on_load(self):
        self.assertIsNone(Entry.from_dict({"text": "全局联系错误，稍后或等待"}))
        self.assertIsNone(Concern.from_dict({
            "key": "k", "text": "全局联系错误，稍后或等待",
        }))
        self.assertFalse(worth_recording("我回来了", "全局联系错误，稍后或等待"))

    def test_polluted_journal_line_is_dropped_on_reload(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PsycheStore(Path(tmp), "bot1")
            payload = json.dumps({
                "text": "全局联系错误，稍后或等待",
                "role_id": "bot1", "user_id": "u1",
            }, ensure_ascii=False)
            store._journal_path().write_text(payload + "\n", encoding="utf-8")
            reloaded = PsycheStore(Path(tmp), "bot1")
            self.assertEqual(reloaded.journal, [])


class MindRegressionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.core = _Core()
        self.mind = MindRuntime(self.core)
        self.t0 = 1_000_000.0

    def test_gap_question_matches_the_missed_phrasings(self):
        self.assertTrue(_GAP_QUESTION.search("出去了四个钟头，倒先问起我冷不冷"))
        self.assertTrue(_GAP_QUESTION.search("那四个小时的事糊弄过去"))

    def test_repeat_guard_checks_three_recent_topics(self):
        self.mind.events.record_topic(
            "u", "你出去了四个钟头，倒先问起我冷不冷", self.t0,
        )
        self.mind.events.record_topic("u", "今天天气不错", self.t0 + 10)
        self.mind.events.record_topic("u", "晚上吃什么", self.t0 + 20)
        self.assertTrue(self.mind.gap_repeat_guard("u", self.t0 + 30))

    def test_return_gap_event_carries_gap_text(self):
        self.mind.observe_inbound("u", "我回来了", self.t0, gap_seconds=14749)
        rows = self.core._scope.users["u"]["mind_events"]
        gap_rows = [r for r in rows if r.get("topic") == "return_gap"]
        self.assertEqual(len(gap_rows), 1)
        self.assertEqual(gap_rows[0]["payload"]["gap_text"], "4小时")
        self.assertIn("4小时", gap_rows[0]["text"])

    def test_error_text_is_not_recorded_as_topic(self):
        self.mind.events.record_topic("u", "全局联系错误，稍后或等待", self.t0)
        self.assertEqual(self.mind.events.recent_topics("u", self.t0 + 1), [])
        self.core._scope.users["u"] = {
            "mind_topics": [
                {"text": "全局联系错误，稍后或等待", "ts": self.t0},
                {"text": "正常话题", "ts": self.t0 + 1},
            ],
        }
        rows = self.mind.events.recent_topics("u", self.t0 + 2)
        self.assertEqual([r["text"] for r in rows], ["正常话题"])


class ExperienceRegressionTest(unittest.TestCase):
    def test_error_experience_is_not_written_or_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ExperienceStore(Path(tmp), "bot1")
            self.assertIsNone(store.add(
                KIND_ACTUAL, "他：我回来了／她：全局联系错误，稍后或等待",
            ))
            self.assertEqual(store.count(), 0)
            polluted = {
                "id": "x", "at": 1.0, "kind": KIND_ACTUAL,
                "what": "她：全局联系错误，稍后或等待", "detail": "",
            }
            store.path = str(Path(tmp) / "experience.polluted.jsonl")
            Path(store.path).write_text(
                json.dumps(polluted, ensure_ascii=False) + "\n", encoding="utf-8",
            )
            self.assertEqual(store.read(limit=5), [])


if __name__ == "__main__":
    unittest.main()
