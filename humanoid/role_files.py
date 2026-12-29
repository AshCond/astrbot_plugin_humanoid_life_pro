"""按角色分文件的文件名与旧文件归属判断。

role_id 可能是 QQ 号，也可能是 `persona-id:阿莉娜` 这样的中文人格键。
旧版直接用清洗后的 role_id 拼文件名，非 ASCII 字符全变成下划线，
「阿莉娜」和「娜莉灵」会落到同一个 style_/jargon_ 文件里，互相读到
对方的最近回复、表达偏好和黑话。这里改成「可读前缀 + role_id 哈希」，
并只允许未经过有损清洗的旧文件迁移到新路径。
"""

from __future__ import annotations

import hashlib
import re

_UNSAFE_RE = re.compile(r"[^A-Za-z0-9_.-]")


def safe_name(value: str) -> str:
    return _UNSAFE_RE.sub("_", str(value or "default"))[:60] or "default"


def role_file_tag(role_id: str) -> str:
    """文件名用的角色标签：可读前缀 + 原始 role_id 的稳定哈希。"""
    raw = str(role_id or "")
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"{safe_name(raw)}_{digest}"


def legacy_name_is_identity(role_id: str) -> bool:
    """旧文件名是否就是这个角色原样拼出来的（没被清洗/截断）。

    `persona-id:阿莉娜` 这类经过有损清洗的 role_id，旧文件可能被多个角色
    共用，无法判断归属，因此不迁移；只有 QQ 号这种原样可用的 role_id
    才继续沿用旧文件里的数据。
    """
    raw = str(role_id or "")
    return bool(raw) and safe_name(raw) == raw
