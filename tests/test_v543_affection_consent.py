"""v5.4.3：低好感态度与意愿下限回归。"""

from __future__ import annotations

import unittest

from humanoid.emotion import EmotionLayer
from humanoid.prompt_builder import PromptBuilder
from humanoid.self_model import LOW_AFFECTION_CUTOFF, Consent, PrivateLife
from tests.test_v5_contract_fixes import _Base


class LowAffectionAttitudeTest(_Base):
    def test_affection_five_is_disgust_not_neutral(self):
        core = self.core()
        core.mood.set_affection("42", 5.0)
        profile = core.mood.profile("42")
        score, text = EmotionLayer(core)._attitude(profile, "42", 0)
        self.assertGreaterEqual(score, 0.7)
        self.assertTrue("厌恶" in text or "烦" in text, text)

    def test_low_affection_beats_mind_positive_emotion(self):
        core = self.core()
        core.mood.set_affection("42", 5.0)
        core.mind.emotions.feel("42", "欣喜", 0.8, cause="TA来了", now=core.now_epoch())
        line = core.prompt_builder._emotion_line("42", {}, {}, is_group=False)
        self.assertIn("厌恶", line)
        self.assertNotIn("欣喜", line)

    def test_config_zero_blocks_low_affection_but_keeps_deep_user(self):
        from dataclasses import replace
        from types import SimpleNamespace
        core = self.core()
        base_cfg = core.config
        core._config_provider = lambda: replace(base_cfg, ccb_self_model_floor=0.0)
        core.self_store = SimpleNamespace(
            model=lambda: SimpleNamespace(private_life=PrivateLife())
        )
        core.mood.set_affection("42", 5.0)
        refused = core.self_consent("42", libido=48.0, base_libido=34.0, arousal=90.0)
        self.assertIsNotNone(refused)
        self.assertFalse(refused.allowed)

        core.mood.set_affection("42", 92.0)
        allowed = core.self_consent("42", libido=48.0, base_libido=34.0, arousal=90.0)
        self.assertIsNotNone(allowed)
        self.assertTrue(allowed.allowed)


class ConsentFloorTest(unittest.TestCase):
    def test_low_affection_blocks_even_when_body_hot(self):
        life = PrivateLife()
        for floor in (0.30, 0.0):
            consent = life.allows(
                "u1", libido=48.0, base_libido=34.0, arousal=90.0,
                affection=LOW_AFFECTION_CUTOFF - 15.0, floor=floor, now=1_000_000.0,
            )
            self.assertFalse(consent.allowed, floor)
            self.assertIn("没亲近", consent.reason)

    def test_high_affection_hot_still_allowed(self):
        consent = PrivateLife().allows(
            "u1", libido=48.0, base_libido=34.0, arousal=90.0,
            affection=92.0, floor=0.30, now=1_000_000.0,
        )
        self.assertTrue(consent.allowed)

    def test_refusal_line_says_she_does_not_want_to_be_touched(self):
        pb = PromptBuilder.__new__(PromptBuilder)
        text = pb._self_side_presence(
            Consent(False, 0, "她跟这个人还没亲近起来，不想被这样碰",
                    0.0, "neutral", 0.0, 0, False),
            libido=34.0, base_libido=34.0,
        )
        self.assertIn("没有那个心思", text)
        self.assertIn("不想被这样碰", text)


if __name__ == "__main__":
    unittest.main()
