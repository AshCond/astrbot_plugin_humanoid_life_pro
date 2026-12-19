"""Neutral text predicates shared by speech accounting and state helpers."""
from __future__ import annotations

import re
from typing import Tuple


PLACEHOLDER_MARKERS: Tuple[str, ...] = (
    "model response will be rendered here",
    "response will be rendered here",
    "will be rendered here",
)

# 框架/模型接口失败时吐出来的“回复”不是她说过的话。只认足够特异的固定文案，
# 不按「看起来像报错」做泛化判断，避免吞掉角色真正在聊的报错话题。
ERROR_REPLY_MARKERS: Tuple[str, ...] = (
    "全局联系错误",
    "稍后或等待",
    "error occurred while processing agent request",
    "all providers are unavailable",
    "no available provider",
    "llm 请求失败",
    "模型调用失败",
    "api 调用失败",
)

# 时长说法：把「四个钟头 / 隔了4小时 / 一天没回」这类会被反复引用的旧数字，
# 在写入或注入前统一压成「很久」，避免旧心事里的时间被模型当成当前事实抄走。
_CN_NUMBER = r"(?:\d+(?:\.\d+)?|[零一二两三四五六七八九十百半几]+)"
_SHORT_DURATION = re.compile(
    r"(?:(?:快|快有|将近|足足|整整|差不多|隔了|走了|离开了|消失|失踪|连着|连续)\s*)?"
    + _CN_NUMBER
    + r"\s*个?\s*(?:多\s*)?(?:小时|钟头|分钟)\s*(?:多|左右|以上)?(?:了)?"
)
_DAY_DURATION = re.compile(
    r"(?:隔了|走了|离开了|消失了|失踪了|没见|没聊|没回|整整|足足|连着|连续|快|将近|差不多)\s*"
    + _CN_NUMBER
    + r"\s*个?\s*天\s*(?:多|左右|了)?"
)
_DAY_BARE = re.compile(
    _CN_NUMBER + r"\s*个?\s*天(?=(?:没|才|都|还|多|左右|了))"
)

# 只有处在「离开/回来/隔了多久」语境里的时长才算旧间隔话术。
# 「只睡了四个钟头」「等了二十分钟」这类正常陈述不在此列，不能一起改写。
_GAP_CONTEXT_RE = re.compile(
    r"走|离开|出去|回来|隔|没见|没聊|没回|不在|消失|失踪|去哪|哪儿|哪了|哪去|"
    r"去向|交代|糊弄|不打自招|追问|空档|"
    r"那(?:[一二两三四五六七八九十\d]+)\s*个?\s*(?:小时|钟头)"
)
_GAP_CONTEXT_SPAN = 24
_DURATION_PATTERNS = (_SHORT_DURATION, _DAY_DURATION, _DAY_BARE)


def _is_gap_context(text: str, match: "re.Match[str]") -> bool:
    window = text[max(0, match.start() - _GAP_CONTEXT_SPAN): match.end() + _GAP_CONTEXT_SPAN]
    return bool(_GAP_CONTEXT_RE.search(window))


def is_placeholder(text: str) -> bool:
    """Return whether text is an AstrBot rendering placeholder, not spoken text."""
    low = str(text or "").strip().lower()
    if not low:
        return False
    return any(marker in low for marker in PLACEHOLDER_MARKERS)


def is_error_reply(text: str) -> bool:
    """Return whether text is a framework/provider failure notice, not speech."""
    low = str(text or "").strip().lower()
    if not low:
        return False
    return any(marker in low for marker in ERROR_REPLY_MARKERS)


def is_unusable_reply(text: str) -> bool:
    """渲染占位符、框架报错文案都不是她真正说出口的话。"""
    return is_placeholder(text) or is_error_reply(text)


def neutralize_gap_durations(text: str) -> str:
    """把文本里的时长说法换成「很久」，保留其余语义。幂等。"""
    out = str(text or "")
    if not out:
        return out
    out = _SHORT_DURATION.sub("很久", out)
    out = _DAY_DURATION.sub("很久", out)
    out = _DAY_BARE.sub("很久", out)
    return out


def contains_gap_duration(text: str) -> bool:
    """Whether text contains a concrete gap/time-span phrase."""
    out = str(text or "")
    if not out:
        return False
    return bool(
        _SHORT_DURATION.search(out)
        or _DAY_DURATION.search(out)
        or _DAY_BARE.search(out)
    )


def has_stale_gap_mention(text: str) -> bool:
    """Whether text mentions a duration in an absence/return context.

    Unlike :func:`contains_gap_duration`, a normal statement such as
    「昨晚只睡了四个钟头」 is not considered stale gap talk.
    """
    out = str(text or "")
    if not out:
        return False
    for pattern in _DURATION_PATTERNS:
        for match in pattern.finditer(out):
            if _is_gap_context(out, match):
                return True
    return False


def neutralize_stale_gap_mentions(text: str) -> str:
    """Replace only absence/return duration phrases with 「很久」. Idempotent."""
    out = str(text or "")
    if not out:
        return out
    for pattern in _DURATION_PATTERNS:
        out = pattern.sub(
            lambda match: "很久" if _is_gap_context(out, match) else match.group(0),
            out,
        )
    return out
