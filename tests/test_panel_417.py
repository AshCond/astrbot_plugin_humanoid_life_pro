"""4.3.17 的回归测试：关系页分页与搜索、审计轮转、设置恢复默认、记忆搜索。

这四条都来自上一轮交付后的缺口：关系页 4503 个用户一次全量（页面会卡）、
panel_audit.jsonl 只追加不轮转、设置页没有恢复默认、记忆页只能一直滚。
"""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import humanoid.panel_api as panel_api
from humanoid.panel_api import PanelApi, PanelAudit, group_of, load_schema
from humanoid.panel_pages import PanelPages
from humanoid.role_scope import RoleScope
from tests.test_panel_relations import _core, _pages

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "views" / "panel" / "index.html"


class _Exp:
    """经历存储返回的一条：面板只读字段，不关心它原本是 dataclass 还是 dict。"""

    def __init__(self, at: str, kind: str, what: str, who: str):
        self._data = {"at": at, "kind": kind, "what": what, "who": who}

    def __getitem__(self, key):
        return self._data[key]

    def get(self, key, default=None):
        return self._data.get(key, default)


def _many(count: int) -> dict:
    """造 count 个用户：好感递增，last_interaction 递减，回合数交错。"""
    users = {}
    for index in range(count):
        users[f"u-{index:04d}"] = {
            "mood": {
                "affection": float(index % 100),
                "libido": 1.0,
                "aggression": 0.5,
                "turn_count": index * 2,
                "last_interaction": 1_700_000_000 - index,
            }
        }
    return users


class RelationsPagingTest(unittest.TestCase):
    def test_page_size_and_has_more(self):
        pages = _pages(_core(_many(120)))
        first = pages.relations_payload("r1")
        self.assertEqual(first["shown"], 50)
        self.assertEqual(first["count"], 120)
        self.assertEqual(first["total_all"], 120)
        self.assertTrue(first["has_more"])
        last = pages.relations_payload("r1", offset=100)
        self.assertEqual(last["shown"], 20)
        self.assertFalse(last["has_more"])
        ids = [row["user_id"] for row in first["rows"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_limit_is_clamped(self):
        pages = _pages(_core(_many(20)))
        self.assertEqual(pages.relations_payload("r1", limit=9999)["limit"], 500)
        self.assertEqual(pages.relations_payload("r1", limit=0)["limit"], 1)
        self.assertEqual(pages.relations_payload("r1", limit="bad")["limit"], 50)

    def test_search_keeps_full_stats(self):
        core = _core(_many(30), nicknames={"u-0003": "阿岚"})
        out = _pages(core).relations_payload("r1", q="阿岚")
        self.assertEqual([row["user_id"] for row in out["rows"]], ["u-0003"])
        self.assertEqual(out["count"], 1)
        # 统计条要看全量：搜到一个人时也得知道这个角色名下总共多少人
        self.assertEqual(out["stats"]["count"], 30)
        self.assertEqual(out["stats"]["with_record"], 30)

    def test_search_by_user_id(self):
        out = _pages(_core(_many(30))).relations_payload("r1", q="u-0007")
        self.assertEqual([row["user_id"] for row in out["rows"]], ["u-0007"])

    def test_sort_modes(self):
        core = _core(_many(5))
        pages = _pages(core)
        recent = pages.relations_payload("r1", sort="recent")
        self.assertEqual(recent["rows"][0]["user_id"], "u-0000")
        turns = pages.relations_payload("r1", sort="turns")
        self.assertEqual(turns["rows"][0]["user_id"], "u-0004")
        bad = pages.relations_payload("r1", sort="nonsense")
        self.assertEqual(bad["sort"], "affection")

    def test_sort_key_is_not_leaked(self):
        out = _pages(_core(_many(3))).relations_payload("r1")
        for row in out["rows"]:
            self.assertNotIn("_ts", row)

    def test_stats_fields(self):
        core = _core({"a": {"mood": {"affection": 10.0}}, "b": {}}, pins={"a": 10.0})
        stats = _pages(core).relations_payload("r1")["stats"]
        self.assertEqual(stats["count"], 2)
        self.assertEqual(stats["with_record"], 1)
        self.assertEqual(stats["without_record"], 1)
        self.assertEqual(stats["pinned_count"], 1)
        self.assertEqual(stats["avg_affection"], 10.0)


class PeekUserIdsTest(unittest.TestCase):
    def test_lists_without_dirty(self):
        calls = []
        scope = RoleScope({"roles": {"r1": {"self": {}, "users": {"u1": {}, "u2": {}}}}}, "r1", lambda: calls.append(1))
        self.assertEqual(sorted(scope.peek_user_ids()), ["u1", "u2"])
        self.assertEqual(calls, [])

    def test_broken_users_returns_empty_without_repair(self):
        calls = []
        data = {"roles": {"r1": {"self": {}, "users": {"u1": {}}}}}
        scope = RoleScope(data, "r1", lambda: calls.append(1))
        # 构造之后把 users 写坏：peek 只读，既不修也不标脏
        data["roles"]["r1"]["users"] = ["not", "a", "dict"]
        self.assertEqual(scope.peek_user_ids(), [])
        self.assertEqual(calls, [])
        self.assertEqual(data["roles"]["r1"]["users"], ["not", "a", "dict"])


class AuditRotationTest(unittest.TestCase):
    def setUp(self):
        self._old = panel_api.AUDIT_MAX_BYTES
        panel_api.AUDIT_MAX_BYTES = 400

    def tearDown(self):
        panel_api.AUDIT_MAX_BYTES = self._old

    def test_rotates_and_keeps_three(self):
        with tempfile.TemporaryDirectory() as tmp:
            audit = PanelAudit(Path(tmp), None)
            for index in range(40):
                audit.note("free:note", {"n": index, "pad": "x" * 40}, "user-" + "z" * 40)
            base = Path(tmp) / panel_api.AUDIT_NAME
            self.assertTrue(base.exists())
            self.assertTrue(base.with_name(base.name + ".1").exists())
            self.assertLess(base.stat().st_size, panel_api.AUDIT_MAX_BYTES * 2)
            names = sorted(p.name for p in Path(tmp).glob(panel_api.AUDIT_NAME + "*"))
            self.assertLessEqual(len(names), panel_api.AUDIT_KEEP + 1)
            self.assertNotIn(panel_api.AUDIT_NAME + ".4", names)

    def test_stats_reports_files_and_times(self):
        with tempfile.TemporaryDirectory() as tmp:
            audit = PanelAudit(Path(tmp), None)
            audit.note("free:mood", {"value": 1}, "u1")
            stats = audit.stats()
            self.assertEqual(stats["max_bytes"], panel_api.AUDIT_MAX_BYTES)
            self.assertEqual(stats["keep"], panel_api.AUDIT_KEEP)
            self.assertEqual(len(stats["files"]), 1)
            self.assertGreater(stats["total_bytes"], 0)
            self.assertTrue(stats["files"][0]["first"])
            self.assertTrue(stats["files"][0]["last"])

    def test_who_is_truncated(self):
        with tempfile.TemporaryDirectory() as tmp:
            audit = PanelAudit(Path(tmp), None)
            entry = audit.note("free:mood", {}, "x" * 200)
            self.assertEqual(len(entry["who"]), panel_api.AUDIT_WHO_MAX)


class SettingsResetTest(unittest.TestCase):
    def _api(self, tmp: Path, applied: list, ok: bool = True):
        def apply_setting(key, value, label=""):
            applied.append((key, value))
            if not ok:
                return {"ok": False, "message": "拒绝", "key": key}
            return {"ok": True, "key": key, "effective": value, "message": "ok"}

        plugin = SimpleNamespace(apply_setting=apply_setting)
        api = PanelApi(plugin, None, tmp)
        api._who = lambda: "tester"
        return api

    def test_single_key_uses_schema_default(self):
        # 默认值的唯一来源是 _conf_schema.json（PanelApi._plugin_dir 固定指向插件根）
        schema = load_schema(ROOT)
        key = "sleep_need_hours" if "sleep_need_hours" in schema else next(iter(schema))
        applied = []
        api = self._api(ROOT, applied)

        async def _body():
            return {"key": key}

        api._json_body = _body
        out = asyncio.run(api.h_settings_reset())
        self.assertEqual(out["status"], "ok")
        self.assertTrue(out["data"]["ok"])
        self.assertEqual(applied, [(key, schema[key].get("default"))])

    def test_unknown_key_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            applied = []
            api = self._api(Path(tmp), applied)

            async def _body():
                return {"key": "no_such_key"}

            api._json_body = _body
            out = asyncio.run(api.h_settings_reset())
            self.assertEqual(out["status"], "error")
            self.assertEqual(applied, [])

    def test_group_resets_every_member(self):
        schema = load_schema(ROOT)
        keys = [key for key in schema if group_of(key) == "night"]
        self.assertGreaterEqual(len(keys), 2)
        applied = []
        api = self._api(ROOT, applied)

        async def _body():
            return {"group": "night"}

        api._json_body = _body
        out = asyncio.run(api.h_settings_reset())
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["data"]["reset"], len(keys))
        self.assertEqual(sorted(key for key, _v in applied), sorted(keys))

    def test_failures_are_listed(self):
        keys = [key for key in load_schema(ROOT) if group_of(key) == "night"]
        with tempfile.TemporaryDirectory() as tmp:
            api = self._api(Path(tmp), [], ok=False)

            async def _body():
                return {"group": "night"}

            api._json_body = _body
            out = asyncio.run(api.h_settings_reset())
            self.assertEqual(out["status"], "ok")
            self.assertEqual(out["data"]["reset"], 0)
            self.assertEqual(len(out["data"]["failed"]), len(keys))


class PanelPageContractTest(unittest.TestCase):
    def setUp(self):
        self.html = PAGE.read_text(encoding="utf-8")

    def test_relations_paging_wired(self):
        for token in ("rel_page", "relSort", "relQ", "rel_search", "state.relQuery"):
            self.assertIn(token, self.html)

    def test_expression_editor_wired(self):
        for token in ("expr_jargon_add", "expr_jargon_update", "expr_style_add",
                      "expr_style_approve", "expression/set", "state.expression",
                      "renderExpression", 'data-tab="expression"'):
            self.assertIn(token, self.html)

    def test_settings_reset_wired(self):
        for token in ("settings/reset", "set_reset", "set_reset_group"):
            self.assertIn(token, self.html)

    def test_audit_stats_rendered(self):
        self.assertIn("audit_stats", self.html)


if __name__ == "__main__":
    unittest.main()