"""v5.2.2：把还在回喂旧间隔的所有提示词来源都关掉。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from humanoid import prompt_blocks as pb
from humanoid.experience import KIND_ACTUAL, ExperienceStore
from humanoid.style_learning import StyleStore
from humanoid.text_utils import (
    has_stale_gap_mention,
    neutralize_stale_gap_mentions,
)

T0 = 1_700_000_000.0


class _Cfg:
    style_learning_enabled = True
    style_max_inject = 5
    reply_echo_enabled = True
    prompt_blocks_enabled = True


class _Core:
    def __init__(self, store) -> None:
        self.config = _Cfg()
        self.experience_store = store
        self._log = SimpleNamespace(debug=lambda *a, **k: None)

    def char_name(self) -> str:
        return "娜莉灵"

    def now_epoch(self) -> float:
        return T0 + 100


class GapPredicateTest(unittest.TestCase):
    def test_only_absence_context_is_stale(self):
        self.assertTrue(has_stale_gap_mention("你这一走就是四个钟头"))
        self.assertTrue(has_stale_gap_mention("出去了四个钟头，倒先问起我冷不冷"))
        self.assertFalse(has_stale_gap_mention("昨晚只睡了四个钟头"))
        self.assertFalse(has_stale_gap_mention("他等了我二十分钟"))

        self.assertEqual(
            neutralize_stale_gap_mentions("你这一走就是四个钟头"),
            "你这一走就是很久",
        )
        self.assertEqual(
            neutralize_stale_gap_mentions("昨晚只睡了四个钟头"),
            "昨晚只睡了四个钟头",
        )
        self.assertEqual(
            neutralize_stale_gap_mentions("那四个小时的事糊弄过去"),
            "那很久的事糊弄过去",
        )


class StyleSourceTest(unittest.TestCase):
    def test_stale_replies_are_purged_and_not_echoed_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            legacy = Path(tmp) / "style_role-1.json"
            legacy.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "items": [],
                        "replies": {
                            "u1": [
                                {"text": "你这一走就是四个钟头", "ts": 1},
                                {"text": "我在呢", "ts": 2},
                            ],
                            "u2": [
                                {"text": "昨晚只睡了四个钟头", "ts": 3},
                            ],
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            store = StyleStore(tmp, "role-1", config_provider=lambda: _Cfg())
            path = store.path
            self.assertNotEqual(path, legacy, "role-1 的旧文件应迁移到带哈希的新路径")
            block1 = store.inject_block("u1")
            self.assertNotIn("我在呢", block1, "上一轮回复原文不该再注入")
            self.assertIn("别原样重复", block1)
            self.assertNotIn("四个钟头", block1)
            block2 = store.inject_block("u2")
            self.assertNotIn("只睡了四个钟头", block2, "过期间隔回复同样只提醒、不复述")
            self.assertIn("别原样重复", block2)

            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(
                [r["text"] for r in saved["replies"]["u1"]],
                ["我在呢"],
            )
            self.assertEqual(
                [r["text"] for r in saved["replies"]["u2"]],
                ["昨晚只睡了四个钟头"],
            )

            store.note_reply("u3", "你这一走就是四个钟头")
            self.assertEqual(store.inject_block("u3"), "")


class ExperienceSourceTest(unittest.TestCase):
    def test_episode_block_skips_stale_gap_experience(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ExperienceStore(tmp, "role-1")
            store.add(
                KIND_ACTUAL,
                "他：我回来了／她：你这一走就是四个钟头",
                who="u1",
                when=T0,
            )
            store.add(
                KIND_ACTUAL,
                "她：我在厨房煮了面",
                who="u1",
                when=T0 + 1,
            )
            store.add(
                KIND_ACTUAL,
                "下午出门买了菜",
                who="u1",
                when=T0 + 2,
            )
            core = _Core(store)
            block = pb.episode_block(core, "u1")
            self.assertIn("下午出门买了菜", block)
            self.assertNotIn("我在厨房煮了面", block,
                             "她自己的回复原话不进「最近经历的」")
            self.assertNotIn("四个钟头", block)

            store.add(
                KIND_ACTUAL,
                "他：在吗／她：我一回来就看见你了",
                who="u1",
                when=T0 + 2,
            )
            block2 = pb.episode_block(core, "u1")
            self.assertNotIn("四个钟头", block2)


if __name__ == "__main__":
    unittest.main()
