"""本地可控跨会话长期记忆存储与预算受限提示词注入。"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from src.config import Config

MAX_MEMORIES = 50
MEMORY_CATEGORIES = {
    "profile": "个人背景",
    "preference": "输出偏好",
    "business": "业务口径",
    "constraint": "红线约束",
}


@dataclass(frozen=True)
class MemoryItem:
    id: str
    category: str
    content: str
    enabled: bool = True
    updated_at: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "category": self.category,
            "category_label": MEMORY_CATEGORIES.get(self.category, self.category),
            "content": self.content,
            "enabled": self.enabled,
            "updated_at": self.updated_at,
        }


def memory_file_path(config: Config | None = None) -> Path:
    cfg = config or Config.from_env()
    return Path(cfg.workspace_dir).resolve().parent / "user_memories.json"


def _load_items(config: Config | None = None) -> list[MemoryItem]:
    path = memory_file_path(config)
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    items: list[MemoryItem] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        mid = str(entry.get("id") or "").strip()
        content = " ".join(str(entry.get("content") or "").split()).strip()
        if not mid or not content:
            continue
        category = str(entry.get("category") or "preference").strip()
        if category not in MEMORY_CATEGORIES:
            category = "preference"
        items.append(
            MemoryItem(
                id=mid,
                category=category,
                content=content[:240],
                enabled=bool(entry.get("enabled", True)),
                updated_at=str(entry.get("updated_at") or ""),
            )
        )
    return items[:MAX_MEMORIES]


def _save_items(items: list[MemoryItem], config: Config | None = None) -> None:
    path = memory_file_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [
        {
            "id": item.id,
            "category": item.category,
            "content": item.content,
            "enabled": item.enabled,
            "updated_at": item.updated_at,
        }
        for item in items[:MAX_MEMORIES]
    ]
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def list_memories(config: Config | None = None) -> list[dict]:
    return [item.to_dict() for item in _load_items(config)]


def add_memory(
    *,
    content: str,
    category: str = "preference",
    enabled: bool = True,
    config: Config | None = None,
) -> dict:
    cleaned = " ".join((content or "").split()).strip()
    if not cleaned:
        raise ValueError("记忆内容不能为空")
    if len(cleaned) > 240:
        raise ValueError("单条记忆不能超过 240 字")
    cat = (category or "preference").strip()
    if cat not in MEMORY_CATEGORIES:
        raise ValueError("无效的记忆分类")
    items = _load_items(config)
    if len(items) >= MAX_MEMORIES:
        raise ValueError(f"长期记忆最多保存 {MAX_MEMORIES} 条，请先清理旧条目")
    item = MemoryItem(
        id=uuid4().hex[:12],
        category=cat,
        content=cleaned,
        enabled=bool(enabled),
        updated_at=datetime.now(UTC).isoformat(),
    )
    items.insert(0, item)
    _save_items(items, config)
    return item.to_dict()


def update_memory(
    memory_id: str,
    *,
    content: str | None = None,
    category: str | None = None,
    enabled: bool | None = None,
    config: Config | None = None,
) -> dict | None:
    items = _load_items(config)
    updated_item: MemoryItem | None = None
    next_items: list[MemoryItem] = []
    for item in items:
        if item.id != memory_id:
            next_items.append(item)
            continue
        new_content = item.content
        if content is not None:
            new_content = " ".join(content.split()).strip()
            if not new_content or len(new_content) > 240:
                raise ValueError("记忆内容需在 1 到 240 字之间")
        new_cat = item.category
        if category is not None:
            if category not in MEMORY_CATEGORIES:
                raise ValueError("无效的记忆分类")
            new_cat = category
        new_enabled = item.enabled if enabled is None else bool(enabled)
        updated_item = MemoryItem(
            id=item.id,
            category=new_cat,
            content=new_content,
            enabled=new_enabled,
            updated_at=datetime.now(UTC).isoformat(),
        )
        next_items.append(updated_item)
    if updated_item is None:
        return None
    _save_items(next_items, config)
    return updated_item.to_dict()


def delete_memory(memory_id: str, config: Config | None = None) -> bool:
    items = _load_items(config)
    remaining = [item for item in items if item.id != memory_id]
    if len(remaining) == len(items):
        return False
    _save_items(remaining, config)
    return True


def build_memory_prompt(*, max_bytes: int = 1200, config: Config | None = None) -> tuple[str, int]:
    """按字节上限拼装已启用的用户长期记忆块，绝不覆盖事实证据。"""
    active = [item for item in _load_items(config) if item.enabled]
    if not active:
        return "", 0
    header = (
        "\n\n以下是用户主动维护的跨会话个人偏好与背景（仅用于个性化表达与关注重点，"
        "不是外部事实或制度依据，绝不能覆盖知识库原文、工具结果或用户当前消息的明确要求）：\n"
    )
    used_bytes = len(header.encode("utf-8"))
    lines: list[str] = []
    for item in active:
        label = MEMORY_CATEGORIES.get(item.category, item.category)
        line = f"- [{label}] {item.content}"
        line_bytes = len((line + "\n").encode("utf-8"))
        if used_bytes + line_bytes > max_bytes:
            break
        lines.append(line)
        used_bytes += line_bytes
    if not lines:
        return "", 0
    return header + "\n".join(lines), len(lines)
