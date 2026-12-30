"""角色数据文件隔离回归：不同角色的表达偏好/黑话不能再落到同一个文件。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from humanoid.jargon import JargonStore
from humanoid.style_learning import StyleStore


class _Cfg:
    jargon_enabled = True
    jargon_min_occurrences = 2
    jargon_min_users = 2
    jargon_max_inject = 3
    jargon_daily_limit = 0
    jargon_llm_timeout_seconds = 30
    jargon_provider_name = ""
    jargon_fallback_provider_name = ""
    jargon_allow_global_fallback = True
    style_learning_enabled = True
    style_max_inject = 5
    reply_echo_enabled = True


class RoleFileIsolationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_style_files_do_not_collide_for_cjk_role_ids(self):
        a = StyleStore(self.dir, "persona-id:阿莉娜", config_provider=lambda: _Cfg())
        b = StyleStore(self.dir, "persona-id:娜莉灵", config_provider=lambda: _Cfg())
        self.assertNotEqual(a.path, b.path)
        a.note_reply("u1", "阿莉娜的话")
        self.assertNotIn("阿莉娜的话", a.inject_block("u1"),
                         "回复原文不再注入提示词")
        self.assertEqual(a._data["replies"]["u1"][-1]["text"], "阿莉娜的话")
        self.assertNotIn("u1", (b._data.get("replies") or {}),
                         "另一个角色的文件里不该出现这条回复")
        b2 = StyleStore(self.dir, "persona-id:娜莉灵", config_provider=lambda: _Cfg())
        self.assertNotIn("u1", (b2._data.get("replies") or {}))

    def test_style_preferences_do_not_collide(self):
        a = StyleStore(self.dir, "persona-id:露娜", config_provider=lambda: _Cfg())
        b = StyleStore(self.dir, "persona-id:茉心", config_provider=lambda: _Cfg())
        self.assertNotEqual(a.path, b.path)
        a.add("别老说晚安", "u1")
        self.assertIn("别老说晚安", a.inject_block("u1"))
        self.assertNotIn("别老说晚安", b.inject_block("u1"))

    def test_jargon_files_do_not_collide(self):
        a = JargonStore(self.dir, "persona-id:阿莉娜", config_provider=lambda: _Cfg())
        b = JargonStore(self.dir, "persona-id:娜莉灵", config_provider=lambda: _Cfg())
        self.assertNotEqual(a.path, b.path)
        a.add("茉莉香", "只在阿莉娜这边")
        self.assertIn("只在阿莉娜这边", a.inject_block("茉莉香"))
        self.assertEqual(b.inject_block("茉莉香"), "")

    def test_legacy_shared_persona_file_is_not_read(self):
        legacy = self.dir / "style_persona-id____.json"
        legacy.write_text(
            json.dumps(
                {
                    "version": 1,
                    "items": [],
                    "replies": {"u1": [{"text": "茉莉香混着热气弥漫开来", "ts": 1}]},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        a = StyleStore(self.dir, "persona-id:阿莉娜", config_provider=lambda: _Cfg())
        b = StyleStore(self.dir, "persona-id:娜莉灵", config_provider=lambda: _Cfg())
        self.assertEqual(a.inject_block("u1"), "")
        self.assertEqual(b.inject_block("u1"), "")

    def test_legacy_shared_jargon_file_is_not_read(self):
        legacy = self.dir / "jargon_persona-id____.json"
        legacy.write_text(
            json.dumps(
                {
                    "version": 1,
                    "terms": {
                        "茉莉": {"term": "茉莉", "meaning": "旧共享词库", "status": "active"}
                    },
                    "candidates": {},
                    "queued": [],
                    "rejected": [],
                    "daily": {"day": "", "count": 0},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        a = JargonStore(self.dir, "persona-id:阿莉娜", config_provider=lambda: _Cfg())
        b = JargonStore(self.dir, "persona-id:娜莉灵", config_provider=lambda: _Cfg())
        self.assertEqual(a.inject_block("茉莉"), "")
        self.assertEqual(b.inject_block("茉莉"), "")

    def test_legacy_identity_safe_role_file_is_migrated(self):
        legacy = self.dir / "style_role-1.json"
        legacy.write_text(
            json.dumps(
                {
                    "version": 1,
                    "items": [],
                    "replies": {"u1": [{"text": "旧数据还在", "ts": 1}]},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        store = StyleStore(self.dir, "role-1", config_provider=lambda: _Cfg())
        self.assertNotEqual(store.path, legacy)
        self.assertNotIn("旧数据还在", store.inject_block("u1"),
                         "旧回复原文不再注入提示词")
        saved = json.loads(store.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["role_id"], "role-1")
        self.assertEqual(saved["replies"]["u1"][0]["text"], "旧数据还在",
                         "旧文件里的回复数据要迁过来，只是不再注入")

    def test_legacy_identity_safe_jargon_file_is_migrated(self):
        legacy = self.dir / "jargon_role-1.json"
        legacy.write_text(
            json.dumps(
                {
                    "version": 1,
                    "terms": {
                        "awsl": {"term": "awsl", "meaning": "旧黑话", "status": "active"}
                    },
                    "candidates": {},
                    "queued": [],
                    "rejected": [],
                    "daily": {"day": "", "count": 0},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        store = JargonStore(self.dir, "role-1", config_provider=lambda: _Cfg())
        self.assertNotEqual(store.path, legacy)
        self.assertIn("旧黑话", store.inject_block("awsl"))
        saved = json.loads(store.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["role_id"], "role-1")


if __name__ == "__main__":
    unittest.main()
