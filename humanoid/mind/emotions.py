"""情绪本体与动力学（Mind Runtime）。

这一层不是「从表里挑一句台词」：它维护每个联系人的背景情绪（PAD）、
带原因与对象的离散情绪实例，以及随时间衰减/合并/被抑制的演化。
注入只给一句「此刻主导情绪 + 原因」，行为由情绪驱动的状态机消费。
"""

from __future__ import annotations

import math
import re
import time
from typing import Any, Dict, List, Optional, Tuple

# 家族先验：(愉悦 P, 唤醒 A, 掌控 D, 半衰期小时)
FAMILY_PRIORS: Dict[str, Tuple[float, float, float, float]] = {
    "joy": (0.85, 0.55, 0.35, 3.0),
    "gratitude": (0.65, 0.30, 0.10, 4.5),
    "calm": (0.50, -0.35, 0.20, 6.0),
    "hope": (0.55, 0.45, 0.30, 5.0),
    "curiosity": (0.40, 0.55, 0.15, 2.5),
    "affection": (0.75, 0.40, 0.00, 8.0),
    "shy": (0.20, 0.50, -0.30, 2.0),
    "social_anxiety": (-0.30, 0.55, -0.40, 2.0),
    "fear": (-0.65, 0.75, -0.55, 1.5),
    "sadness": (-0.60, -0.20, -0.35, 6.0),
    "anger": (-0.50, 0.65, 0.40, 3.0),
    "shame": (-0.45, 0.35, -0.50, 3.0),
}

# 用户列出的 100 个情绪词，按家族归组。
FAMILY_WORDS: Dict[str, Tuple[str, ...]] = {
    "joy": (
        "喜悦", "快乐", "兴奋", "激动", "欣喜", "欣慰", "满足", "幸福", "甜蜜",
    ),
    "gratitude": (
        "感激", "感动", "温暖", "安心", "宽慰", "慈悲", "怜悯", "同情", "温柔", "柔情",
    ),
    "calm": (
        "平静", "放松", "舒适", "惬意", "坦然", "释然", "轻松", "踏实", "专注", "投入", "充实",
    ),
    "hope": (
        "希望", "期待", "憧憬", "乐观", "自信", "自豪", "骄傲", "得意",
    ),
    "curiosity": (
        "好奇", "兴趣", "惊喜", "惊艳", "赞叹", "敬佩", "崇拜", "欣赏",
    ),
    "affection": (
        "喜爱", "爱慕", "依恋", "亲密", "信任", "归属", "认同", "接纳", "包容",
    ),
    "shy": ("羞涩", "害羞", "腼腆"),
    "social_anxiety": (
        "尴尬", "局促", "紧张", "焦虑", "担忧", "忧虑", "不安", "恐慌",
    ),
    "fear": (
        "恐惧", "害怕", "惊恐", "惊吓", "畏惧", "胆怯", "慌张", "慌乱", "无助",
    ),
    "sadness": (
        "绝望", "悲伤", "难过", "伤心", "痛苦", "心痛", "心碎", "失落", "沮丧",
        "消沉", "低落", "郁闷",
    ),
    "anger": (
        "烦躁", "烦闷", "恼怒", "生气", "愤怒", "暴怒", "憎恨", "厌恶", "反感", "嫉妒", "羡慕",
    ),
    "shame": ("羞愧", "内疚"),
}

ONTOLOGY: Dict[str, Tuple[str, float, float, float, float]] = {}
for _family, _words in FAMILY_WORDS.items():
    _p, _a, _d, _hl = FAMILY_PRIORS[_family]
    for _word in _words:
        ONTOLOGY[_word] = (_family, _p, _a, _d, _hl)

# 校验：本体必须覆盖用户点名的全部词。
REQUIRED_WORDS = (
    "喜悦 快乐 兴奋 激动 欣喜 欣慰 满足 幸福 甜蜜 感激 感动 温暖 安心 平静 放松 舒适 惬意 "
    "坦然 释然 轻松 希望 期待 憧憬 乐观 自信 自豪 骄傲 得意 充实 踏实 专注 投入 好奇 兴趣 "
    "惊喜 惊艳 赞叹 敬佩 崇拜 欣赏 喜爱 爱慕 依恋 亲密 信任 归属 认同 接纳 包容 宽慰 慈悲 "
    "怜悯 同情 温柔 柔情 羞涩 害羞 腼腆 尴尬 局促 紧张 焦虑 担忧 忧虑 不安 恐慌 恐惧 害怕 "
    "惊恐 惊吓 畏惧 胆怯 慌张 慌乱 无助 绝望 悲伤 难过 伤心 痛苦 心痛 心碎 失落 沮丧 消沉 "
    "低落 郁闷 烦躁 烦闷 恼怒 生气 愤怒 暴怒 憎恨 厌恶 反感 嫉妒 羡慕 羞愧 内疚"
).split()
MISSING_WORDS = [w for w in REQUIRED_WORDS if w not in ONTOLOGY]

DEFAULT_PAD = (0.10, 0.00, 0.05)
MAX_ACTIVE = 12
MIN_INTENSITY = 0.05
PAD_HALF_LIFE_HOURS = 3.0


def _clamp(value: float, low: float, high: float) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return low
    if out != out:  # NaN
        return low
    return max(low, min(high, out))


def _finite(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def family_of(word: str) -> str:
    row = ONTOLOGY.get(str(word or "").strip())
    return row[0] if row else "calm"


def prior_of(word: str) -> Tuple[float, float, float, float]:
    return ONTOLOGY.get(str(word or "").strip(), ("calm", *DEFAULT_PAD, 4.0))


# 强度词边界集中定义：<0.30 隐约 / <0.60 明显 / >=0.60 很强。
STRENGTH_WORDS: Tuple[Tuple[float, str], ...] = (
    (0.30, "隐约"),
    (0.60, "明显"),
    (float("inf"), "很强"),
)


def strength_word(intensity: float) -> str:
    value = _clamp(intensity, 0.0, 1.0)
    for upper, word in STRENGTH_WORDS:
        if value < upper:
            return word
    return STRENGTH_WORDS[-1][1]


# 情绪家族 → 说话语气倾向。只给方向，不写台词；由 summary() 拼进情绪短句。
TONE_HINTS: Dict[str, str] = {
    "joy": "轻快、有活力",
    "gratitude": "温和、真诚",
    "calm": "平和、放松",
    "hope": "带着期待",
    "curiosity": "好奇、愿意追问",
    "affection": "柔软、亲近",
    "shy": "羞怯、含糊",
    "social_anxiety": "局促、不安",
    "fear": "紧张、谨慎",
    "sadness": "低落、句子偏短",
    "anger": "冲、句子短",
    "shame": "歉疚、回避",
}


def tone_hint(word: str) -> str:
    """按情绪词所属家族给一句短语气倾向；未知词返回空串。"""
    row = ONTOLOGY.get(str(word or "").strip())
    if not row:
        return ""
    return TONE_HINTS.get(row[0], "")


class EmotionRuntime:
    """每个联系人一份情绪状态，存在 RoleScope 的 user 键 ``mind_emotion`` 里。"""

    KEY = "mind_emotion"

    def __init__(self, scope: Any, now_fn: Any = None) -> None:
        self._scope = scope
        self._now = now_fn or time.time

    # ── 存取 ──────────────────────────────────────────────
    def _default(self) -> Dict[str, Any]:
        return {
            "pad": list(DEFAULT_PAD),
            "active": [],
            "updated_at": 0.0,
            "last_injected": {"sig": "", "at": 0.0},
        }

    def _read(self, user_id: str, *, create: bool = False) -> Optional[Dict[str, Any]]:
        uid = str(user_id or "")
        if not uid:
            return None
        try:
            raw = self._scope.peek_user(uid, self.KEY, None)
        except Exception:
            raw = None
        if isinstance(raw, dict):
            data = self._default()
            data.update(raw)
            if not isinstance(data.get("pad"), list) or len(data["pad"]) != 3:
                data["pad"] = list(DEFAULT_PAD)
            if not isinstance(data.get("active"), list):
                data["active"] = []
            if not isinstance(data.get("last_injected"), dict):
                data["last_injected"] = {"sig": "", "at": 0.0}
            return data
        if not create:
            return None
        data = self._default()
        data["updated_at"] = _finite(self._now())
        self._write(uid, data)
        return data

    def _write(self, user_id: str, data: Dict[str, Any]) -> None:
        try:
            self._scope.set_user(str(user_id), self.KEY, data)
        except Exception:
            pass

    # ── 演化 ──────────────────────────────────────────────
    def _decay_data(self, data: Dict[str, Any], moment: float) -> Dict[str, Any]:
        """按时间衰减一份数据；不写盘，调用方决定是否落回 scope。"""
        last = _finite(data.get("updated_at"), moment)
        dt = max(0.0, moment - last)
        if dt > 0:
            active: List[Dict[str, Any]] = []
            for item in data.get("active") or []:
                if not isinstance(item, dict):
                    continue
                word = str(item.get("word") or "")
                if word not in ONTOLOGY:
                    continue
                half = prior_of(word)[4]
                intensity = _finite(item.get("intensity"), 0.0) * (0.5 ** (dt / (max(0.1, half) * 3600.0)))
                if intensity >= MIN_INTENSITY:
                    item = dict(item)
                    item["intensity"] = round(intensity, 3)
                    active.append(item)
            active.sort(key=lambda r: -_finite(r.get("intensity"), 0.0))
            data["active"] = active[:MAX_ACTIVE]
            pad = data.get("pad") or list(DEFAULT_PAD)
            relax = 0.5 ** (dt / (PAD_HALF_LIFE_HOURS * 3600.0))
            data["pad"] = [
                round(DEFAULT_PAD[i] + (_finite(pad[i], DEFAULT_PAD[i]) - DEFAULT_PAD[i]) * relax, 4)
                for i in range(3)
            ]
            data["updated_at"] = moment
        return data

    def decay(self, user_id: str, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        data = self._read(user_id)
        if data is None:
            return None
        moment = _finite(now, _finite(self._now()))
        before = data.get("updated_at")
        data = self._decay_data(data, moment)
        if data.get("updated_at") != before:
            self._write(user_id, data)
        return data

    def feel(
        self,
        user_id: str,
        word: str,
        intensity: float = 0.5,
        *,
        cause: str = "",
        target: str = "",
        now: Optional[float] = None,
    ) -> None:
        word = str(word or "").strip()
        if word not in ONTOLOGY:
            return
        moment = _finite(now, _finite(self._now()))
        data = self.decay(user_id, moment) or self._read(user_id, create=True)
        if data is None:
            return
        intensity = _clamp(intensity, 0.0, 1.0)
        if intensity <= 0:
            return
        active = [dict(item) for item in data.get("active") or [] if isinstance(item, dict)]
        merged = False
        for item in active:
            if str(item.get("word") or "") == word:
                item["intensity"] = round(min(1.0, _finite(item.get("intensity"), 0.0) + intensity * 0.6), 3)
                item["at"] = moment
                if cause:
                    item["cause"] = str(cause)[:60]
                if target:
                    item["target"] = str(target)[:60]
                merged = True
                break
        if not merged:
            active.append({
                "word": word,
                "intensity": round(intensity, 3),
                "cause": str(cause or "")[:60],
                "target": str(target or "")[:60],
                "at": moment,
            })
        # 相反效价的情绪互相压制（不是删除，按比例压低）。
        _family, p, a, d, _hl = ONTOLOGY[word]
        for item in active:
            other = str(item.get("word") or "")
            if other == word or other not in ONTOLOGY:
                continue
            _f2, p2, _a2, _d2, _h2 = ONTOLOGY[other]
            if (p > 0 and p2 < 0) or (p < 0 and p2 > 0):
                item["intensity"] = round(max(0.0, _finite(item.get("intensity"), 0.0) * 0.85), 3)
        active = [i for i in active if _finite(i.get("intensity"), 0.0) >= MIN_INTENSITY]
        active.sort(key=lambda r: -_finite(r.get("intensity"), 0.0))
        data["active"] = active[:MAX_ACTIVE]
        pad = data.get("pad") or list(DEFAULT_PAD)
        weight = min(0.35, 0.08 + intensity * 0.25)
        data["pad"] = [
            round(_clamp(_finite(pad[i], DEFAULT_PAD[i]) * (1 - weight) + (p, a, d)[i] * weight, -1.0, 1.0), 4)
            for i in range(3)
        ]
        data["updated_at"] = moment
        self._write(user_id, data)

    # ── 事件评价（本地词表） ───────────────────────────────
    _PRAISE = ("谢谢", "喜欢你", "爱你", "想你", "抱抱", "辛苦", "厉害", "可爱", "乖", "真好", "佩服")
    _APOLOGY = ("对不起", "抱歉", "不好意思", "我的错", "别生气")
    _REJECT = ("讨厌", "烦死", "滚", "闭嘴", "别烦", "不想理", "烦人", "垃圾")
    _CARE = ("在吗", "怎么了", "还好吗", "你还好吗", "想你了", "注意身体", "早点睡")

    def appraise_text(
        self,
        user_id: str,
        text: str,
        *,
        now: Optional[float] = None,
        speaker: str = "peer",
        is_group: bool = False,
    ) -> List[str]:
        """把一句话粗评成情绪触发；返回触发的情绪词。"""
        body = str(text or "")
        if not body:
            return []
        moment = _finite(now, _finite(self._now()))
        fired: List[str] = []
        if any(w in body for w in self._PRAISE):
            fired.append("欣喜")
            self.feel(user_id, "感激", 0.45, cause="TA的话", target=speaker, now=moment)
        if any(w in body for w in self._APOLOGY):
            fired.append("宽慰")
            self.feel(user_id, "释然", 0.4, cause="TA道歉了", target=speaker, now=moment)
        if any(w in body for w in self._REJECT):
            fired.append("难过")
            self.feel(user_id, "失落", 0.5, cause="TA的话有点伤人", target=speaker, now=moment)
            self.feel(user_id, "委屈", 0.35, cause="被冷落", target=speaker, now=moment)
        # 2026-12-25：去掉「任意问号→好奇」和「在吗→期待」的机械触发；
        # 只有带明确情绪词的句子才进入评价，普通提问不再凭空生成情绪。
        if any(w in body for w in self._CARE if w not in ("在吗", "怎么了")):
            fired.append("期待")
            self.feel(user_id, "期待", 0.22, cause="TA主动关心", target=speaker, now=moment)
        if is_group:
            # 群聊里对陌生人的情绪强度压到很低，避免背景流量把情绪刷满。
            for item in (self._read(user_id) or {}).get("active") or []:
                if isinstance(item, dict):
                    item["intensity"] = round(_finite(item.get("intensity"), 0.0) * 0.7, 3)
            data = self._read(user_id)
            if data is not None:
                self._write(user_id, data)
        return fired

    # ── 读出 ──────────────────────────────────────────────
    def _top_from_data(self, data: Dict[str, Any], limit: int = 3) -> List[Dict[str, Any]]:
        out = []
        for item in data.get("active") or []:
            if isinstance(item, dict) and str(item.get("word") or "") in ONTOLOGY:
                out.append(dict(item))
        out.sort(key=lambda r: -_finite(r.get("intensity"), 0.0))
        return out[: max(1, limit)]

    def top(self, user_id: str, now: Optional[float] = None, limit: int = 3) -> List[Dict[str, Any]]:
        data = self.decay(user_id, now)
        if not data:
            return []
        return self._top_from_data(data, limit)

    @staticmethod
    def _pad_label_of(pad: Any) -> str:
        p, a, d = (_finite(pad[i], DEFAULT_PAD[i]) for i in range(3))
        if p > 0.25 and a > 0.25:
            return "心情不错"
        if p > 0.2:
            return "平静偏暖"
        if p < -0.3 and a > 0.3:
            return "烦躁不安"
        if p < -0.25:
            return "有点低落"
        if a < -0.2:
            return "懒懒的"
        return "平和"

    def pad_label(self, user_id: str, now: Optional[float] = None) -> str:
        data = self.decay(user_id, now)
        return self._pad_label_of((data or {}).get("pad") or list(DEFAULT_PAD))

    @staticmethod
    def _layers_from_top(top: List[Dict[str, Any]]) -> Dict[str, Optional[Dict[str, Any]]]:
        if not top:
            return {"dominant": None, "mixed": None, "slight": None}
        dominant = top[0]
        base = _finite(dominant.get("intensity"), 0.0)
        mixed = None
        slight = None
        if len(top) > 1 and _finite(top[1].get("intensity"), 0.0) > base * 0.3:
            mixed = top[1]
            if len(top) > 2:
                slight = top[2]
        return {"dominant": dominant, "mixed": mixed, "slight": slight}

    def layers(self, user_id: str, now: Optional[float] = None) -> Dict[str, Optional[Dict[str, Any]]]:
        """主导 / 夹杂 / 微带三层。

        夹杂（第二名）必须超过主导强度的 30% 才算；微带（第三名）只在有夹杂时
        跟着显示。阈值和三层口径参考 emotionai，但数据仍用本体的强度与衰减。
        """
        return self._layers_from_top(self.top(user_id, now, limit=3))

    def peek_layers(self, user_id: str, now: Optional[float] = None) -> Dict[str, Optional[Dict[str, Any]]]:
        """只读三层：在内存里按时间衰减，不写回状态。"""
        data = self._read(user_id)
        if data is None:
            return {"dominant": None, "mixed": None, "slight": None}
        moment = _finite(now, _finite(self._now()))
        data = self._decay_data(data, moment)
        return self._layers_from_top(self._top_from_data(data, 3))

    def peek_pad_label(self, user_id: str, now: Optional[float] = None) -> str:
        data = self._read(user_id)
        if data is None:
            return self._pad_label_of(DEFAULT_PAD)
        moment = _finite(now, _finite(self._now()))
        data = self._decay_data(data, moment)
        return self._pad_label_of(data.get("pad") or list(DEFAULT_PAD))

    @staticmethod
    def _summary_parts(layers: Dict[str, Optional[Dict[str, Any]]]) -> Tuple[str, str]:
        dominant = layers.get("dominant")
        if not dominant:
            return "", ""
        word = str(dominant.get("word") or "")
        intensity = _finite(dominant.get("intensity"), 0.0)
        cause = re.sub(r"\d+\.\d+|%", "", str(dominant.get("cause") or "").strip()).strip()
        piece = f"{strength_word(intensity)}{word}"
        if cause:
            piece += f"（因为{cause[:24]}）"
        parts = [piece]
        mixed = layers.get("mixed")
        if mixed:
            parts.append(f"夹杂{str(mixed.get('word') or '')}")
        slight = layers.get("slight")
        if slight:
            parts.append(f"微带{str(slight.get('word') or '')}")
        text = "，".join(parts)
        shown = [item for item in (dominant, mixed, slight) if item]
        sig = "|".join(
            f"{str(i.get('word'))}:{round(_finite(i.get('intensity'), 0.0), 2)}" for i in shown
        )
        tone = tone_hint(word)
        line = f"此刻心里{text}"
        if tone:
            line += f"；语气倾向：{tone}"
        return line + "；这只是底色，不要把它当台词念出来", sig

    def summary(self, user_id: str, now: Optional[float] = None, *, consume: bool = False) -> str:
        """给注入用的短句；同一签名在 10 分钟内不重复推送。"""
        data = self.decay(user_id, now)
        if not data:
            return ""
        line, sig = self._summary_parts(self.layers(user_id, now))
        if not line:
            return ""
        moment = _finite(now, _finite(self._now()))
        last = data.get("last_injected") if isinstance(data.get("last_injected"), dict) else {}
        if consume:
            if str(last.get("sig") or "") == sig and moment - _finite(last.get("at"), 0.0) < 600.0:
                return ""
            data["last_injected"] = {"sig": sig, "at": moment}
            self._write(user_id, data)
        return line

    def peek_summary(self, user_id: str, now: Optional[float] = None) -> str:
        """只读短句：给门面/主动消息看，不消费也不落盘。"""
        data = self._read(user_id)
        if data is None:
            return ""
        moment = _finite(now, _finite(self._now()))
        data = self._decay_data(data, moment)
        line, _sig = self._summary_parts(
            self._layers_from_top(self._top_from_data(data, 3))
        )
        return line

    def snapshot(self, user_id: str, now: Optional[float] = None) -> Dict[str, Any]:
        data = self.decay(user_id, now) or self._default()
        return {
            "pad": list(data.get("pad") or DEFAULT_PAD),
            "pad_label": self.pad_label(user_id, now),
            "active": self.top(user_id, now, limit=6),
            "updated_at": _finite(data.get("updated_at"), 0.0),
        }

    def reset(self, user_id: str) -> None:
        self._write(user_id, self._default())
