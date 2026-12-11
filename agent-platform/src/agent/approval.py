"""高风险工具人工审批策略与单次有效中断状态存储。"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

HIGH_RISK_TOOLS = frozenset({"write_file", "send_email", "http_request"})

TOOL_RISK_LABELS: dict[str, str] = {
    "write_file": "写入本地工作区文件",
    "send_email": "发送外部邮件",
    "http_request": "发起外部 HTTP 请求",
    "stage_confirmation": "确认阶段计划并继续",
}

SENSITIVE_PARAM_KEYS = frozenset(
    {"password", "passwd", "secret", "token", "api_key", "authorization", "cookie"}
)


def requires_approval(tool_calls: list[dict], *, enabled: bool = True) -> list[dict]:
    """返回本次工具调用中需要人工审批的高风险操作列表。"""
    if not enabled or not tool_calls:
        return []
    return [call for call in tool_calls if call.get("tool") in HIGH_RISK_TOOLS]


def sanitize_parameters(value: Any, *, max_str: int = 240) -> Any:
    """脱敏工具参数用于前端审批展示，避免泄露敏感字段或超大正文。"""
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if key_str.lower() in SENSITIVE_PARAM_KEYS:
                sanitized[key_str] = "***"
            else:
                sanitized[key_str] = sanitize_parameters(v, max_str=max_str)
        return sanitized
    if isinstance(value, list):
        return [sanitize_parameters(item, max_str=max_str) for item in value[:20]]
    if isinstance(value, str) and len(value) > max_str:
        return value[:max_str] + f"…（共 {len(value)} 字）"
    return value


def describe_pending_calls(tool_calls: list[dict]) -> list[dict]:
    """生成前端可直接渲染的高风险工具或阶段检查点审批清单。"""
    items: list[dict] = []
    for call in tool_calls:
        name = str(call.get("tool") or "")
        max_len = 1600 if name == "stage_confirmation" else 240
        items.append(
            {
                "id": str(call.get("id") or ""),
                "tool": name,
                "label": str(
                    call.get("label") or TOOL_RISK_LABELS.get(name, f"执行高风险工具 {name}")
                ),
                "parameters": sanitize_parameters(call.get("parameters") or {}, max_str=max_len),
            }
        )
    return items


@dataclass
class PendingApproval:
    approval_id: str
    conversation_id: str
    state: Any
    pending_calls: list[dict]
    tools: list[dict] = field(default_factory=list)
    agent_steps: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    approvals: list[dict] = field(default_factory=list)
    started: float = field(default_factory=time.perf_counter)
    expires_at: float = field(default_factory=lambda: time.monotonic() + 600.0)


class ApprovalStore:
    """进程内单次有效、带 TTL 与容量上限的待审批会话存储。"""

    def __init__(self, *, ttl_seconds: float = 600.0, max_items: int = 128):
        self._ttl_seconds = ttl_seconds
        self._max_items = max_items
        self._items: dict[str, PendingApproval] = {}

    def _prune(self) -> None:
        now = time.monotonic()
        expired = [key for key, item in self._items.items() if item.expires_at <= now]
        for key in expired:
            self._items.pop(key, None)
        while len(self._items) >= self._max_items:
            oldest = next(iter(self._items))
            self._items.pop(oldest, None)

    def create(
        self,
        *,
        conversation_id: str,
        state: Any,
        pending_calls: list[dict],
        tools: list[dict],
        agent_steps: list[str],
        warnings: list[str],
        approvals: list[dict],
        started: float,
    ) -> PendingApproval:
        self._prune()
        approval_id = str(uuid4())
        entry = PendingApproval(
            approval_id=approval_id,
            conversation_id=conversation_id,
            state=state,
            pending_calls=list(pending_calls),
            tools=list(tools),
            agent_steps=list(agent_steps),
            warnings=list(warnings),
            approvals=list(approvals),
            started=started,
            expires_at=time.monotonic() + self._ttl_seconds,
        )
        self._items[approval_id] = entry
        return entry

    def pop(self, approval_id: str) -> PendingApproval | None:
        self._prune()
        return self._items.pop(approval_id, None)

    def restore(self, entry: PendingApproval) -> None:
        """在只读检查点恢复遇到瞬时异常时归还待审批状态，避免白跑前置阶段。"""
        self._prune()
        entry.expires_at = time.monotonic() + self._ttl_seconds
        self._items[entry.approval_id] = entry

    def clear(self) -> None:
        self._items.clear()
