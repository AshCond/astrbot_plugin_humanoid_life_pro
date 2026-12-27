"""v5.4.0：亲密场景人格连续性约束 + 物种身体部位适配。

覆盖两类最容易被静默吞掉的问题：
* 连续性约束该出时出、不该出时一个字都不出（开关 / 群聊 / 安全闸 / 名单 / 场景状态）。
* 物种部位：人形、半人马、人鱼、多臂的可用部位不同，体感词不写她身上没有的部位。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from humanoid import body_sense, species
from humanoid.config import HumanoidConfig
from humanoid.services.intimate import continuity

from .test_v2287_ccb_presence import (
    MINOR, _core, _in_scene, _mood, _state,
)

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "_conf_schema.json"


class ContinuityBlockTest(unittest.TestCase):
    def test_active_rules(self):
        text = continuity.build_block(active=True)
        self.assertIn(continuity.MARK, text)
        self.assertIn("亲密的时候我还是我", text)
        self.assertIn("不替对方写反应", text)
        self.assertNotIn("温柔客服", text)

    def test_aftercare_only(self):
        text = continuity.build_block(aftercare=True)
        self.assertIn("余温", text)
        self.assertNotIn("亲密的时候我还是我", text)

    def test_active_and_aftercare(self):
        text = continuity.build_block(active=True, aftercare=True)
        self.assertIn("亲密的时候我还是我", text)
        self.assertIn("释放之后也不谢幕", text)

    def test_neither(self):
        self.assertEqual(continuity.build_block(), "")


class ContinuityWiringTest(unittest.TestCase):
    def _active(self, **kw):
        core = _core(**kw)
        _mood(core)
        _in_scene(core)
        return core

    def test_active_scene_injects(self):
        core = self._active()
        text = core.build_injection("u1")
        self.assertIn(continuity.MARK, text)
        self.assertIn("亲密的时候我还是我", text)

    def test_switch_off(self):
        core = self._active(intimate_persona_guard=False)
        self.assertEqual(core.intimate_continuity_block("u1"), "")
        self.assertNotIn(continuity.MARK, core.build_injection("u1"))

    def test_ccb_off(self):
        core = self._active(ccb_on=False)
        self.assertEqual(core.intimate_continuity_block("u1"), "")

    def test_not_in_scene(self):
        core = _core()
        _mood(core)
        self.assertEqual(core.intimate_continuity_block("u1"), "")

    def test_group_silent(self):
        core = self._active()
        self.assertEqual(core.intimate_continuity_block("u1", is_group=True), "")

    def test_minor_persona_gated(self):
        core = self._active(persona=MINOR)
        self.assertEqual(core.intimate_continuity_block("u1"), "")

    def test_whitelist_denies(self):
        core = self._active(ccb_allowed_users=["999"])
        self.assertEqual(core.intimate_continuity_block("u1"), "")

    def test_aftercare_window(self):
        core = _core()
        _mood(core)
        state = _state(core)
        state["ccb_consent_state"] = 0.0
        state["ccb_aftercare_until"] = core.now_epoch() + 600.0
        text = core.intimate_continuity_block("u1")
        self.assertIn("余温", text)
        self.assertNotIn("亲密的时候我还是我", text)

    def test_config_default_and_schema(self):
        self.assertTrue(HumanoidConfig.from_raw({}).intimate_persona_guard)
        self.assertFalse(
            HumanoidConfig.from_raw({"intimate_persona_guard": False}).intimate_persona_guard
        )
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertIn("intimate_persona_guard", schema)
        self.assertEqual(schema["intimate_persona_guard"]["type"], "bool")
        self.assertIs(schema["intimate_persona_guard"]["default"], True)


class SpeciesPartsTest(unittest.TestCase):
    def test_human(self):
        profile = species.detect("你是小满，24岁。")
        self.assertEqual(species.body_parts(profile), species.HUMAN_PARTS)

    def test_centaur_has_hands(self):
        profile = species.detect("你是小满，24岁的半人马。")
        parts = species.body_parts(profile)
        self.assertIn("hooves", parts)
        self.assertIn("arms", parts)
        self.assertIn("hands", parts)

    def test_mermaid_no_legs(self):
        profile = species.detect("你是小满，24岁的人鱼。")
        parts = species.body_parts(profile)
        self.assertNotIn("legs", parts)
        self.assertIn("tail", parts)

    def test_multi_arm(self):
        profile = species.detect("你是小满，24岁，有四条手臂的少女。")
        parts = species.body_parts(profile)
        self.assertIn("arms", parts)
        self.assertIn("hands", parts)

    def test_unknown_profile_falls_back_to_human(self):
        self.assertEqual(species.body_parts(None), species.HUMAN_PARTS)


class BodySenseSpeciesTest(unittest.TestCase):
    def _sense(self, **kw):
        base = dict(
            now=1000.0, phase=2, stage=2.0, satisfy=50.0, pose=0, site=1,
            depth_cm=10.0, cap_cm=14.0, sensitivity=60.0, energy=70.0,
            rel_stage=2, activity_at=940.0, aftercare_until=0.0,
        )
        base.update(kw)
        return body_sense.Sense(**base)

    def test_human_default_keeps_legs(self):
        self.assertIn("腿", body_sense._angle(self._sense(pose=0)))
        self.assertEqual(
            body_sense._stamina(self._sense(energy=20.0)),
            "腿在抖，有点撑不住",
        )

    def test_no_legs_avoids_leg_words(self):
        sense = self._sense(pose=0, parts=frozenset({"torso", "tail"}))
        self.assertNotIn("腿", body_sense._angle(sense))
        self.assertEqual(
            body_sense._stamina(self._sense(
                energy=20.0, parts=frozenset({"torso", "tail"})
            )),
            "身子有点撑不住",
        )

    def test_no_arms_attachment(self):
        sense = self._sense(rel_stage=2, phase=3, parts=frozenset({"torso", "legs"}))
        self.assertNotIn("抱紧", body_sense._attachment(sense))
        self.assertIn("贴得", body_sense._attachment(sense))

    def test_collect_reads_species_parts_without_writing(self):
        core = _core(persona="你是小满，24岁的人鱼。她说话很短。")
        _mood(core)
        _in_scene(core)
        before = json.dumps(_state(core), ensure_ascii=False, sort_keys=True)
        self_before = json.dumps(
            getattr(core._scope, "self_state", {}), ensure_ascii=False, sort_keys=True
        )
        sense = body_sense.collect(core, "u1")
        self.assertIsNotNone(sense)
        self.assertNotIn("legs", sense.parts)
        self.assertIn("tail", sense.parts)
        after = json.dumps(_state(core), ensure_ascii=False, sort_keys=True)
        self_after = json.dumps(
            getattr(core._scope, "self_state", {}), ensure_ascii=False, sort_keys=True
        )
        self.assertEqual(before, after, "collect() 改了用户状态")
        self.assertEqual(self_before, self_after, "collect() 把物种写进了 self_state")


if __name__ == "__main__":
    unittest.main()
