"""表达偏好学习与回复避重（v5.1.0）。

参考 novira 的相处学习（response_style / response_correction）与 echo_guard：
- 只认本人明确说出的表达纠正，不从单次情绪或普通夸奖推断；
- 先进入候选，管理员用 /拟人 表达 采用 <编号> 后才生效；
- 生效的偏好只在注入里给一句，不改人设、不改权限；
- 另记她最近说过的话，注入时提醒别原样重复。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Optional

from astrbot.api import logger as _logger

from .role_files import legacy_name_is_identity, role_file_tag, safe_name
from .text_utils import has_stale_gap_mention, is_unusable_reply

_FEEDBACK_PATTERNS = (
    re.compile(r"(?:以后|之后|下次|平时|说话|回复|语气|用词|表达).{0,10}(?:别|不要|不许|少|改|换)"),
    re.compile(r"(?:别|不要|不许)(?:老|总是|一直)?(?:叫|喊|说|用|这么|那么)"),
    re.compile(r"(?:换个|换一种|换种)说法"),
    re.compile(r"(?:说话|回复|语气).{0,6}(?:自然|简短|直接|正式|温柔|轻松|随便|活泼|冷静)点"),
    re.compile(r"(?:太|有点)(?:正式|客气|生硬|端着|啰嗦|官方|机械)"),
    re.compile(r"别叫我"),
)
_QUESTION_TAIL = ("吗", "呢", "?", "？")


def looks_like_feedback(text: str) -> bool:
    """像不像本人明确提出的表达纠正。只做保守的正则筛查，不猜。"""
    body = str(text or "").strip()
    if len(body) < 4 or len(body) > 120:
        return False
    if body.startswith("/") or body.startswith("／"):
        return False
    if body.endswith(_QUESTION_TAIL):
        return False
    return any(p.search(body) for p in _FEEDBACK_PATTERNS)


class StyleStore:
    """按角色保存表达偏好（带来源与审查状态）以及最近回复。"""

    def __init__(
        self,
        data_dir: Any,
        role_id: str,
        *,
        config_provider=None,
        logger=None,
        time_source=None,
    ):
        self._dir = Path(data_dir)
        self.role_id = str(role_id or "")
        self._config_provider = config_provider
        self._log = logger or _logger
        self._time = time_source or time.time
        self.path = self._dir / f"style_{role_file_tag(self.role_id)}.json"
        self._legacy_path = self._dir / f"style_{safe_name(self.role_id)}.json"
        self._loaded_from_legacy = False
        self._data = self._load()
        if self._loaded_from_legacy:
            self._save()
        self._purge_stale_gap_replies()

    def _cfg(self, name: str, default: Any) -> Any:
        try:
            cfg = self._config_provider() if self._config_provider else None
            return getattr(cfg, name, default) if cfg is not None else default
        except Exception:
            return default

    def enabled(self) -> bool:
        return bool(self._cfg("style_learning_enabled", True))

    def echo_enabled(self) -> bool:
        return bool(self._cfg("reply_echo_enabled", True))

    # ---------- 存储 ----------
    def _load(self) -> dict[str, Any]:
        paths = [self.path]
        # 旧文件名（style_<safe>.json）只有在 role_id 没被有损清洗时才归这个角色；
        # persona-id:中文 这类旧文件可能被多个角色共用，不能再读。
        if not self.path.exists() and legacy_name_is_identity(self.role_id):
            paths.append(self._legacy_path)
        for index, path in enumerate(paths):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(raw, dict):
                continue
            owner = str(raw.get("role_id") or "")
            if owner and owner != self.role_id:
                continue
            raw.setdefault("version", 1)
            raw.setdefault("items", [])
            raw.setdefault("replies", {})
            raw["role_id"] = self.role_id
            self._loaded_from_legacy = index > 0
            return raw
        return {"version": 1, "role_id": self.role_id, "items": [], "replies": {}}

    def _save(self) -> None:
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self._data, ensure_ascii=False, indent=1), encoding="utf-8"
            )
            os.replace(tmp, self.path)
        except Exception as exc:
            self._log.debug(f"[humanoid_life_pro] 表达偏好保存失败: {exc}")

    # ---------- 学习 ----------
    def _purge_stale_gap_replies(self) -> None:
        """一次性清掉旧回复里“走/离开几个钟头”这类会把旧数字喂回去的样例。"""
        replies = self._data.get("replies")
        if not isinstance(replies, dict):
            return
        removed = 0
        for uid, rows in list(replies.items()):
            if not isinstance(rows, list):
                continue
            kept = [
                row for row in rows
                if not (
                    isinstance(row, dict)
                    and has_stale_gap_mention(str(row.get("text") or ""))
                )
            ]
            removed += len(rows) - len(kept)
            if kept:
                replies[uid] = kept
            else:
                replies.pop(uid, None)
        if removed:
            self._save()
            try:
                self._log.debug(
                    f"[humanoid_life_pro] 清理表达样例里的过期间隔话术：{removed} 条"
                )
            except Exception:
                pass

    def observe(self, text: str, user_id: str = "", is_group: bool = False) -> None:
        if not self.enabled():
            return
        if not looks_like_feedback(text):
            return
        body = str(text or "").strip()[:80]
        uid = str(user_id or "")
        items = self._data.setdefault("items", [])
        for row in items:
            if (
                isinstance(row, dict)
                and row.get("status") != "retired"
                and row.get("user_id") == uid
                and row.get("text") == body
            ):
                return
        item_id = hashlib.sha1(
            f"{uid}|{body}|{self._time()}".encode("utf-8")
        ).hexdigest()[:8]
        items.append(
            {
                "id": item_id,
                "text": body,
                "user_id": uid,
                "status": "review",
                "created_at": self._time(),
                "is_group": bool(is_group),
            }
        )
        # 封顶：退休的先丢，再丢最旧的候选
        if len(items) > 50:
            items.sort(key=lambda r: (r.get("status") == "retired", r.get("created_at", 0)))
            self._data["items"] = items[-50:]
        self._save()

    def note_reply(self, user_id: str, text: str) -> None:
        if not self.echo_enabled():
            return
        body = str(text or "").strip()
        if not body or is_unusable_reply(body) or has_stale_gap_mention(body):
            return
        uid = str(user_id or "")
        replies = self._data.setdefault("replies", {})
        rows = replies.get(uid)
        if not isinstance(rows, list):
            rows = []
            replies[uid] = rows
        rows.append({"text": body[:120], "ts": self._time()})
        if len(rows) > 12:
            del rows[:-12]
        if len(replies) > 200:
            # 只保留最近活跃的 200 个用户
            keep = sorted(
                replies.items(), key=lambda kv: float(kv[1][-1].get("ts", 0) if kv[1] else 0), reverse=True
            )[:200]
            self._data["replies"] = dict(keep)
        self._save()

    # ---------- 注入与查询 ----------
    def inject_block(self, user_id: str, text: str = "") -> str:
        uid = str(user_id or "")
        parts: list[str] = []
        if self.enabled():
            prefs = [
                r
                for r in (self._data.get("items") or [])
                if isinstance(r, dict)
                and r.get("user_id") == uid
                and r.get("status") == "active"
            ]
            prefs.sort(key=lambda r: float(r.get("created_at", 0) or 0))
            max_items = max(1, int(self._cfg("style_max_inject", 5) or 5))
            lines: list[str] = []
            used = 0
            for row in prefs[-max_items:]:
                line = "- " + str(row.get("text") or "")[:80]
                if used + len(line) > 300:
                    break
                lines.append(line)
                used += len(line)
            if lines:
                parts.append("他明确说过的表达偏好（照做，不要念出来）：\n" + "\n".join(lines))
        if self.echo_enabled():
            rows = (self._data.get("replies") or {}).get(uid) or []
            has_recent = False
            for row in rows[-6:]:
                body = str(row.get("text") or "").strip()[:120] if isinstance(row, dict) else ""
                if (
                    body
                    and not is_unusable_reply(body)
                    and not has_stale_gap_mention(body)
                ):
                    has_recent = True
                    break
            if has_recent:
                # 只提醒「别复读」，不再把最近回复的原文列出来：把原文塞进提示词
                # 等于把要避开的句子亲手递到模型面前，模型反而照着上一轮复述。
                parts.append("提醒：别原样重复你最近说过的话或开头，换一种说法。")
        return "\n".join(parts)

    def list_items(self, user_id: Optional[str] = None) -> list[dict[str, Any]]:
        rows = [r for r in (self._data.get("items") or []) if isinstance(r, dict)]
        if user_id is not None:
            rows = [r for r in rows if r.get("user_id") == str(user_id)]
        rows.sort(key=lambda r: (r.get("status") == "review", r.get("created_at", 0)))
        return rows

    def add(
        self,
        text: str,
        user_id: str,
        *,
        status: str = "active",
        is_group: bool = False,
    ) -> Optional[dict[str, Any]]:
        """面板/管理员手动新增一条表达偏好；同一用户的相同文本复用原条目。"""
        body = str(text or "").strip()[:80]
        uid = str(user_id or "").strip()
        if not body or not uid:
            return None
        state = status if status in ("review", "active") else "active"
        items = self._data.setdefault("items", [])
        for row in items:
            if (
                isinstance(row, dict)
                and row.get("user_id") == uid
                and row.get("text") == body
                and row.get("status") != "retired"
            ):
                row["status"] = state
                self._save()
                return row
        item_id = hashlib.sha1(
            f"{uid}|{body}|{self._time()}|{len(items)}".encode("utf-8")
        ).hexdigest()[:8]
        row = {
            "id": item_id,
            "text": body,
            "user_id": uid,
            "status": state,
            "created_at": self._time(),
            "is_group": bool(is_group),
            "source": "manual",
        }
        items.append(row)
        if len(items) > 50:
            items.sort(key=lambda r: (r.get("status") == "retired", r.get("created_at", 0)))
            self._data["items"] = items[-50:]
        self._save()
        return row

    def update_text(self, item_id: str, text: str) -> Optional[dict[str, Any]]:
        """改一条表达偏好的文本；空文本或找不到返回 None。"""
        body = str(text or "").strip()[:80]
        if not body:
            return None
        target = str(item_id or "").strip().lower()
        for row in self._data.get("items") or []:
            if not isinstance(row, dict):
                continue
            rid = str(row.get("id", "")).lower()
            if rid == target or rid.startswith(target):
                row["text"] = body
                row["updated_at"] = self._time()
                self._save()
                return row
        return None

    def approve(self, item_id: str) -> Optional[dict[str, Any]]:
        target = str(item_id or "").strip().lower()
        for row in self._data.get("items") or []:
            if not isinstance(row, dict):
                continue
            if str(row.get("id", "")).lower() == target or str(row.get("id", "")).lower().startswith(target):
                row["status"] = "active"
                self._save()
                return row
        return None

    def remove(self, item_id: str) -> bool:
        target = str(item_id or "").strip().lower()
        for row in self._data.get("items") or []:
            if not isinstance(row, dict):
                continue
            if str(row.get("id", "")).lower() == target or str(row.get("id", "")).lower().startswith(target):
                row["status"] = "retired"
                self._save()
                return True
        return False

    def summary(self) -> dict[str, int]:
        items = [r for r in (self._data.get("items") or []) if isinstance(r, dict)]
        return {
            "active": len([r for r in items if r.get("status") == "active"]),
            "review": len([r for r in items if r.get("status") == "review"]),
            "replies": sum(
                len(v) for v in (self._data.get("replies") or {}).values() if isinstance(v, list)
            ),
        }
