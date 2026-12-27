"""面板上的场内卡片与认主提示（v4.4.0）。

这两块都是**前端按设置数据自己算出来的**，后端不多给字段。好处是不用维护
一份和 schema 平行的状态；代价是它只活在一段 JS 里，删掉或改坏不会报错——
所以用断言钉住三个关键事实：卡片从 intimate_ 前缀筛项、名单空时会出提示、
提示里指向的键名和 schema 里的真实键名一致。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGE = (ROOT / "views" / "panel" / "index.html").read_text(encoding="utf-8")
SCHEMA = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8-sig"))


class IntimateCard(unittest.TestCase):
    def test_card_filters_by_prefix(self):
        self.assertIn('indexOf("intimate_") === 0', PAGE)

    def test_card_is_rendered_before_the_groups(self):
        # head + intimateCard + masterNotice + body —— 卡片必须在分组之前
        self.assertIn("page.innerHTML = head + intimateCard + masterNotice", PAGE)

    def test_card_reuses_the_row_renderer(self):
        # 复用 rowHtml 才意味着卡片里的项真的能改；只画文本就成了只读展示。
        self.assertIn("intimateItems.map(rowHtml).join", PAGE)

    def test_every_schema_intimate_key_is_covered(self):
        keys = [k for k in SCHEMA if k.startswith("intimate_")]
        self.assertEqual(
            sorted(keys),
            sorted([
                "intimate_enabled",
                "intimate_pace",
                "intimate_pace_instant",
                "intimate_persona_guard",
                "intimate_traits_enabled",
                "intimate_traits_spec",
            ]),
        )


class MasterNotice(unittest.TestCase):
    def test_notice_points_at_the_real_key(self):
        self.assertIn('byKey["master_qq"]', PAGE)
        self.assertIn("master_qq", SCHEMA)

    def test_notice_needs_both_switch_on_and_empty_list(self):
        self.assertIn('masterEnabled && !masterList.length', PAGE)

    def test_notice_handles_a_comma_separated_string(self):
        # 用户手改配置文件时可能是字符串而不是数组，提示不该因此消失
        self.assertIn("String(masterRaw).split", PAGE)


if __name__ == "__main__":
    unittest.main()
