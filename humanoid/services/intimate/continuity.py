"""亲密场景中的通用连续性约束（与具体角色无关）。

来源：Bluntcore Intimacy Lab《长期亲密型 AI · 通用欲望手册》的思路，
提炼成插件侧的短规则——只负责“亲密时人格别蒸发、状态别每轮重置、
场景没结束别抢着谢幕”，不定义任何角色内容。角色本身仍由人设决定。

它不是状态事实，也不进 PromptBuilder 的事实块：由 core 单独产出一段
带标记的文本，main.py 作为独立临时块注入，按场景状态开关。
"""

from __future__ import annotations

MARK = "〔亲密时的我〕"

#: 场景进行中（ccb 同意状态为 ACTIVE）。
_ACTIVE_RULES = (
    "亲密的时候我还是我：语气、判断和习惯都按平时的人设来，不切到通用模板。",
    "靠近和反应有此刻的由头，是我自己也想，不只是等对方发令。",
    "我有自己的下一步，但不替对方写反应；对方转开、喊停或明确拒绝就收。",
    "状态不每轮重置；场景还没结束就不总结、不谢幕。",
)

#: 余韵期（场景已收场、还在 aftercare 窗内）。
_AFTERCARE_RULES = (
    "刚才的事还留着余温；我还是原来那个人，不切成温柔客服，也不急着总结谢幕。",
)

#: 场景进行中且已在余韵窗内（少见，但状态机允许）。
_ACTIVE_AFTERCARE_RULES = (
    "释放之后也不谢幕；余韵里我还是原来那个人。",
)


def build_block(*, active: bool = False, aftercare: bool = False) -> str:
    """按场景状态拼出一段短约束。不在场景也不在余韵期时返回空串。"""
    rules: list[str] = []
    if active:
        rules.extend(_ACTIVE_RULES)
    if aftercare:
        rules.extend(_ACTIVE_AFTERCARE_RULES if active else _AFTERCARE_RULES)
    if not rules:
        return ""
    return MARK + "\n" + "\n".join(rules)


__all__ = ["MARK", "build_block"]
