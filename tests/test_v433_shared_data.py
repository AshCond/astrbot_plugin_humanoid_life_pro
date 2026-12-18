"""4.3.3：Pro 与市场版共用数据目录 plugin_data/humanoid_core/。

两条边界：旧 Pro 目录里的数据必须能自动接上；目标已经有数据时不能被来历不明的
旧目录盖掉——两版交替安装时，谁后启动都不能赢在「覆盖」上。
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from humanoid.datadir import LEGACY_DATA_SUBDIR, adopt_legacy_data

ROOT = Path(__file__).resolve().parent.parent


class SharedDataDirTest(unittest.TestCase):
    def test_main_uses_the_market_subdir(self) -> None:
        text = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn('DATA_SUBDIR = ("plugin_data", "humanoid_core")', text)
        self.assertNotIn('DATA_SUBDIR = ("plugin_data", "humanoid_pro")', text)

    def test_memory_source_is_shared(self) -> None:
        text = (ROOT / "humanoid" / "memory_link.py").read_text(encoding="utf-8")
        self.assertIn('SOURCE_PLUGIN = "astrbot_plugin_humanoid_life"', text)

    def test_legacy_dir_is_copied_and_kept(self) -> None:
        root = Path(tempfile.mkdtemp())
        legacy = root.joinpath(*LEGACY_DATA_SUBDIR)
        legacy.mkdir(parents=True)
        payload = {"roles": {"b1": {"self": {"energy": 61.0}}}}
        (legacy / "state.json").write_text(json.dumps(payload), encoding="utf-8")
        (legacy / "experience.jsonl").write_text('{"x": 1}\n', encoding="utf-8")
        target = root / "plugin_data" / "humanoid_core"

        copied = adopt_legacy_data(root, target)

        self.assertEqual(copied, 2)
        self.assertEqual(json.loads((target / "state.json").read_text(encoding="utf-8")), payload)
        self.assertTrue((target / "experience.jsonl").exists())
        self.assertTrue((legacy / "state.json").exists(), "旧目录要保留，回退 4.3.2 时还能用")

    def test_existing_target_wins(self) -> None:
        root = Path(tempfile.mkdtemp())
        legacy = root.joinpath(*LEGACY_DATA_SUBDIR)
        legacy.mkdir(parents=True)
        (legacy / "state.json").write_text(json.dumps({"roles": {"b1": {"self": {"energy": 61.0}}}}), encoding="utf-8")
        target = root / "plugin_data" / "humanoid_core"
        target.mkdir(parents=True)
        (target / "state.json").write_text(json.dumps({"roles": {"b1": {"self": {"energy": 70.0}}}}), encoding="utf-8")

        copied = adopt_legacy_data(root, target)

        self.assertEqual(copied, 0)
        self.assertIn("70.0", (target / "state.json").read_text(encoding="utf-8"))

    def test_no_legacy_dir_is_noop(self) -> None:
        root = Path(tempfile.mkdtemp())
        target = root / "plugin_data" / "humanoid_core"

        copied = adopt_legacy_data(root, target)

        self.assertEqual(copied, 0)
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
