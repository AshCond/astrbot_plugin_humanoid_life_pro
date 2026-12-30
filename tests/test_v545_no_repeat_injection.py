"""v5.4.5：不再把上一轮对话/回复原文回喂进提示词。

线上形态（2026-12-30）：娜莉灵每次回复都在复述上一轮自己的句子。查会话记录发现
用户消息里被注入的「〔我最近经历的〕」块直接带着「他：…／她：…」整轮原话，
「你最近说过」块也把上一轮回复原文列给模型；模型照着这些句子复述。
现在：
* 不再把「他：…／她：…」整轮原话写进经历流水；
* 「最近经历的」读取时过滤旧版留下的整轮原话条目；
* 「回复避重」只提醒别复读，不再列出上一轮回复原文。
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from humanoid import prompt_blocks as pb
from humanoid.core_instance import HumanoidCoreInstance
from humanoid.experience import KIND_ACTUAL, ExperienceStore
from humanoid.style_learning import StyleStore

from .fakes import RecordingLogger

T0 = 1_700_000_000.0


class _Config:
    prompt_blocks_enabled = True
    style_learning_enabled = True
    reply_echo_enabled = True


class NoRepeatInjectionTest(unittest.TestCase):
    def test_self_note_turn_does_not_store_raw_chat_transcript(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ExperienceStore(tmp, "role-1")

            class _Core:
                experience_store = store
                self_writer = None
                _log = RecordingLogger()

                def _self_model_on(self):
                    return True

            HumanoidCoreInstance.self_note_turn(
                _Core(),
                "u1",
                user_text="我今天回来了，外面有点冷",
                her_reply="今天把书桌整理了一遍",
            )
            rows = store.read(limit=20, who="u1", include_private=True)
            self.assertTrue(rows)
            self.assertFalse(
                any(str(r.get("what") or "").startswith("他：") for r in rows),
                "整轮对话原话不该再写进经历流水",
            )
            self.assertFalse(any("／她：" in str(r.get("what") or "") for r in rows))
            self.assertTrue(any("书桌" in str(r.get("what") or "") for r in rows),
                            "只关于她自己的那句话仍要留下")

    def test_episode_block_skips_legacy_chat_transcript(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ExperienceStore(tmp, "role-1")
            store.add(
                KIND_ACTUAL,
                "他：我回来了／她：回来啦，快过来让我抱抱",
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
            core = SimpleNamespace(config=_Config(), experience_store=store)
            block = pb.episode_block(core, "u1")
            self.assertNotIn("回来啦，快过来让我抱抱", block,
                             "旧版留下的整轮原话不能被注入")
            self.assertNotIn("我回来了", block)
            self.assertNotIn("我在厨房煮了面", block,
                             "她自己的回复原话也不能再进「最近经历的」")
            self.assertIn("下午出门买了菜", block,
                          "真正发生过的事件仍可进「最近经历的」")

    def test_style_echo_does_not_quote_previous_reply(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StyleStore(
                Path(tmp), "role-1", config_provider=lambda: _Config()
            )
            store.note_reply("u1", "回来啦，快过来让我抱抱")
            block = store.inject_block("u1")
            self.assertNotIn("回来啦，快过来让我抱抱", block,
                             "上一轮回复原文不该再被列进提示词")
            self.assertIn("别原样重复", block)
            self.assertIn("换一种说法", block)


if __name__ == "__main__":
    unittest.main()
