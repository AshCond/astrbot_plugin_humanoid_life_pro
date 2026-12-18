"""面板新增页（角色 / 自我 / 目标 / 记忆 / 导出）的回归测试。

这几页是 4.3.13 加的：面板从「只能看此刻」变成十个页签，写入面扩大。
覆盖三件事：①自我页的每个操作都落在真实的 SelfModel / PrivateLife 上，
不是只回一句「已保存」；②角色页能把预置号与已接入的实例合成一张表，
预置但还没说话的角色不会在面板里消失；③存储没启动时各页要退化返回
available=false，而不是抛异常把整页打空。
"""

from __future__ import annotations

import unittest

from humanoid.panel_pages import PanelPages
from humanoid.self_model import SelfModel


class _Store:
    """替身：真 SelfModel + 记录保存次数。"""

    def __init__(self, model):
        self._model = model
        self.saved = 0

    def model(self):
        return self._model

    def save(self, model):
        self._model = model
        self.saved += 1
        return True


class _Core:
    def __init__(self, role_id="10001"):
        self.role_id = role_id
        self.self_store = _Store(SelfModel(role_id=role_id))

    def char_name(self):
        return "霜"


class _Manager:
    def __init__(self, cores=None, preset=None):
        self._cores = list(cores or [])
        self._preset = list(preset or [])

    def get_all(self):
        return list(self._cores)

    def get_or_create(self, role_id):
        for core in self._cores:
            if core.role_id == role_id:
                return core
        return None

    def _preset_role_ids(self):
        return list(self._preset)

    def legacy_role_inventory(self):
        return [{"role_id": "old.7", "users": 3}]

    def persona_alias_ids(self):
        return ["persona-a"]

    def failed_roles(self):
        return {"99999": 1700000000.0}


class _Plugin:
    def __init__(self, manager=None):
        self.role_manager = manager
        self._config_box = None


class _Api:
    plugin_name = "astrbot_plugin_humanoid_life_pro"

    def __init__(self, plugin, cores):
        self._plugin = plugin
        self._cores = {core.role_id: core for core in (cores or [])}

    def _plugin_version(self):
        return "4.3.13"

    def _core(self, role_id):
        return self._cores.get(role_id)

    def _role_ids(self):
        return list(self._cores)


def _build(cores=None, manager=None):
    cores = list(cores or [])
    plugin = _Plugin(manager)
    api = _Api(plugin, cores)
    return PanelPages(api, lambda data: data, lambda data: data), cores


class SelfActTest(unittest.TestCase):
    def _seed(self, pages, core):
        model = core.self_store.model()
        entry, result = model.add_candidate(
            "self_view", "她其实不讨厌热闹，只是需要先安静", source="reflection", evidence=["chat-1"]
        )
        self.assertEqual(result, "added")
        return entry

    def test_unknown_op_is_rejected(self):
        pages, cores = _build([_Core()])
        out = pages.self_act("10001", {"op": "nuke"})
        self.assertFalse(out["ok"])
        self.assertIn("未知动作", out["message"])

    def test_promote_is_a_human_override(self):
        """面板的「确认」是人工确认：不该被 3 条证据 + 3 天跨度的自动门槛卡死。"""
        pages, cores = _build([_Core()])
        entry = self._seed(pages, cores[0])
        out = pages.self_act("10001", {"op": "promote", "entry_id": entry.id})
        self.assertTrue(out["ok"], out)
        self.assertEqual(cores[0].self_store.model().get(entry.id).status, "stable")

    def test_promote_unknown_entry_is_reported(self):
        pages, cores = _build([_Core()])
        self._seed(pages, cores[0])
        out = pages.self_act("10001", {"op": "promote", "entry_id": "no-such-id"})
        self.assertFalse(out["ok"])

    def test_promote_then_stable(self):
        pages, cores = _build([_Core()])
        entry = self._seed(pages, cores[0])
        out = pages.self_act("10001", {"op": "promote", "entry_id": entry.id})
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(cores[0].self_store.model().stable()), 1)
        self.assertGreaterEqual(cores[0].self_store.saved, 1)

    def test_retire_correct_and_disputed(self):
        pages, cores = _build([_Core()])
        entry = self._seed(pages, cores[0])
        out = pages.self_act("10001", {"op": "correct", "entry_id": entry.id, "statement": "改过的说法"})
        self.assertTrue(out["ok"], out)
        self.assertEqual(cores[0].self_store.model().get(entry.id).statement, "改过的说法")
        out = pages.self_act("10001", {"op": "disputed", "entry_id": entry.id})
        self.assertTrue(out["ok"], out)
        self.assertEqual(cores[0].self_store.model().get(entry.id).status, "disputed")
        out = pages.self_act("10001", {"op": "retire", "entry_id": entry.id})
        self.assertTrue(out["ok"], out)
        self.assertEqual(cores[0].self_store.model().get(entry.id).status, "retired")

    def test_correct_rejects_empty_statement(self):
        pages, cores = _build([_Core()])
        entry = self._seed(pages, cores[0])
        out = pages.self_act("10001", {"op": "correct", "entry_id": entry.id, "statement": "   "})
        self.assertFalse(out["ok"])

    def test_orientation(self):
        pages, cores = _build([_Core()])
        bad = pages.self_act("10001", {"op": "orientation", "value": "party"})
        self.assertFalse(bad["ok"])
        good = pages.self_act("10001", {"op": "orientation", "value": "alone"})
        self.assertTrue(good["ok"], good)
        self.assertEqual(cores[0].self_store.model().private_life.orientation, "alone")

    def test_grant_and_revoke(self):
        pages, cores = _build([_Core()])
        bad = pages.self_act("10001", {"op": "grant", "user_id": "10001", "level": 9})
        self.assertFalse(bad["ok"])
        ok = pages.self_act("10001", {"op": "grant", "user_id": "10001", "level": 2})
        self.assertTrue(ok["ok"], ok)
        life = cores[0].self_store.model().private_life
        self.assertEqual(life.grants["10001"]["level"], 2)
        back = pages.self_act("10001", {"op": "revoke", "user_id": "10001"})
        self.assertTrue(back["ok"], back)
        self.assertTrue(life.grants["10001"].get("revoked"))

    def test_missing_core_is_reported(self):
        pages, _cores = _build([])
        out = pages.self_act("10001", {"op": "promote", "entry_id": "x"})
        self.assertFalse(out["ok"])
        self.assertIn("没有活着的实例", out["message"])


class RolesTest(unittest.TestCase):
    def test_live_and_preset_merge(self):
        core = _Core()
        manager = _Manager([core], preset=["10001", "123456789"])
        pages, _ = _build([core], manager)
        out = pages.roles_payload()
        self.assertTrue(out["available"])
        ids = [row["role_id"] for row in out["live"]]
        self.assertIn("10001", ids)
        self.assertEqual(out["preset"], ["10001", "123456789"])
        self.assertTrue(out["legacy"])
        self.assertEqual(out["persona"], ["persona-a"])
        self.assertEqual(out["failed"][0]["role_id"], "99999")

    def test_attach_unknown_role_reports_failure(self):
        pages, _ = _build([], _Manager([], []))
        out = pages.attach_role("88888")
        self.assertFalse(out["ok"])
        self.assertIn("88888", out["message"])

    def test_attach_existing_role(self):
        core = _Core()
        pages, _ = _build([core], _Manager([core]))
        out = pages.attach_role("10001")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["char_name"], "霜")

    def test_missing_manager_degrades(self):
        pages, _ = _build([], None)
        out = pages.roles_payload()
        self.assertFalse(out["available"])
        self.assertIn("角色管理器", out["reason"])
        self.assertFalse(pages.attach_role("10001")["ok"])


class PayloadDegradeTest(unittest.TestCase):
    def test_stores_not_started_do_not_raise(self):
        pages, cores = _build([_Core()])
        goals = pages.goals_payload("10001")
        self.assertFalse(goals["available"])
        memory = pages.memory_payload("10001")
        self.assertTrue(memory["available"])
        self.assertFalse(memory["experience"]["available"])
        self.assertFalse(memory["decisions"]["available"])

    def test_export_keeps_going_when_one_block_fails(self):
        pages, cores = _build([_Core()])
        out = pages.export_payload("10001")
        self.assertEqual(out["meta"]["role_id"], "10001")
        self.assertEqual(out["meta"]["plugin"], "astrbot_plugin_humanoid_life_pro")
        self.assertIn("snapshot", out)
        self.assertIsInstance(out["settings"], dict)

    def test_export_unknown_role(self):
        pages, _ = _build([])
        out = pages.export_payload("10001")
        self.assertFalse(out["available"])


class RoleIdsMergeTest(unittest.TestCase):
    """PanelApi._role_ids 要把「预置/扫描到的号」补进列表，否则预置角色在面板里根本不出现。"""

    def test_preset_ids_survive_without_any_message(self):
        from pathlib import Path

        from humanoid.panel_api import PanelApi

        root = Path(__file__).resolve().parent.parent
        manager = _Manager([_Core()], preset=["123456789"])
        api = PanelApi(_Plugin(manager), None, root)
        ids = api._role_ids()
        self.assertIn("10001", ids)
        self.assertIn("123456789", ids)


if __name__ == "__main__":
    unittest.main()
