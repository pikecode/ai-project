"""本地脱敏模型预设存储与按请求模型解析（支持外部 OpenAI 兼容强模型与本地多模型切换）。"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from src.config import Config, LLMTarget

PRESET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
SUPPORTED_EFFORTS = frozenset({"", "none", "low", "medium", "high"})


@dataclass(frozen=True)
class ModelPreset:
    id: str
    label: str
    base_url: str
    model: str
    api_key: str = ""
    api_key_env: str = ""
    output_tokens: int = 2048
    reasoning_effort: str = ""
    builtin: bool = False

    def to_public_dict(self) -> dict:
        """返回前端可展示的脱敏信息，绝不包含明文密钥或 URL 凭据。"""
        parsed = urlsplit(self.base_url)
        safe_base = (
            f"{parsed.scheme}://{parsed.hostname}"
            + (f":{parsed.port}" if parsed.port else "")
            + (parsed.path or "")
        )
        has_key = bool(
            self.api_key or (self.api_key_env and os.getenv(self.api_key_env, "").strip())
        )
        masked = ""
        if self.api_key:
            masked = (
                f"{self.api_key[:3]}***{self.api_key[-4:]}" if len(self.api_key) >= 10 else "***"
            )
        elif self.api_key_env:
            masked = f"env:{self.api_key_env}"
        is_local = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        return {
            "id": self.id,
            "label": self.label,
            "base_url": safe_base,
            "model": self.model,
            "output_tokens": self.output_tokens,
            "reasoning_effort": self.reasoning_effort,
            "has_api_key": has_key,
            "api_key_masked": masked,
            "is_local": is_local,
            "builtin": self.builtin,
        }


def presets_file_path(config: Config | None = None) -> Path:
    cfg = config or Config.from_env()
    workspace = Path(cfg.workspace_dir).resolve()
    return workspace.parent / "model_presets.json"


def _default_preset(config: Config | None = None) -> ModelPreset:
    cfg = config or Config.from_env()
    label = (
        "本地默认（Qwen3.5 4B）"
        if cfg.llm_model == "agent-platform-local:stable"
        else f"本地默认（{cfg.llm_model}）"
    )
    return ModelPreset(
        id="default",
        label=label,
        base_url=cfg.llm_base_url,
        model=cfg.llm_model,
        api_key="",
        output_tokens=cfg.output_tokens,
        reasoning_effort=cfg.llm_reasoning_effort,
        builtin=True,
    )


def _validate_base_url(base_url: str) -> str:
    cleaned = (base_url or "").strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("base_url 必须是合法的 http 或 https 地址")
    if parsed.username or parsed.password:
        raise ValueError("base_url 不允许内嵌用户名或密码，请使用 api_key 字段")
    return cleaned


def _load_custom_presets(config: Config | None = None) -> dict[str, ModelPreset]:
    path = presets_file_path(config)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, list):
        return {}
    items: dict[str, ModelPreset] = {}
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        pid = str(entry.get("id") or "").strip()
        if not PRESET_ID_RE.fullmatch(pid) or pid == "default":
            continue
        try:
            base_url = _validate_base_url(str(entry.get("base_url") or ""))
        except ValueError:
            continue
        model = str(entry.get("model") or "").strip()
        if not model:
            continue
        effort = str(entry.get("reasoning_effort") or "").strip().lower()
        if effort not in SUPPORTED_EFFORTS:
            effort = ""
        output_tokens = int(entry.get("output_tokens") or 2048)
        output_tokens = max(128, min(output_tokens, 16384))
        items[pid] = ModelPreset(
            id=pid,
            label=str(entry.get("label") or pid).strip()[:60],
            base_url=base_url,
            model=model[:120],
            api_key=str(entry.get("api_key") or "").strip(),
            api_key_env=str(entry.get("api_key_env") or "").strip(),
            output_tokens=output_tokens,
            reasoning_effort=effort,
            builtin=False,
        )
    return items


def _save_custom_presets(items: dict[str, ModelPreset], config: Config | None = None) -> None:
    path = presets_file_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = [
        {
            "id": item.id,
            "label": item.label,
            "base_url": item.base_url,
            "model": item.model,
            "api_key": item.api_key,
            "api_key_env": item.api_key_env,
            "output_tokens": item.output_tokens,
            "reasoning_effort": item.reasoning_effort,
        }
        for item in items.values()
    ]
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(serialized, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def list_model_presets(config: Config | None = None) -> list[dict]:
    cfg = config or Config.from_env()
    default = _default_preset(cfg)
    customs = _load_custom_presets(cfg)
    return [default.to_public_dict(), *(item.to_public_dict() for item in customs.values())]


def get_model_preset(preset_id: str | None, config: Config | None = None) -> ModelPreset | None:
    if not preset_id or preset_id == "default":
        return _default_preset(config) if preset_id == "default" else None
    if not PRESET_ID_RE.fullmatch(preset_id):
        raise ValueError("非法的模型预设标识")
    customs = _load_custom_presets(config)
    if preset_id not in customs:
        raise ValueError(f"未知的模型预设：{preset_id}")
    return customs[preset_id]


def upsert_model_preset(
    *,
    preset_id: str,
    label: str,
    base_url: str,
    model: str,
    api_key: str = "",
    api_key_env: str = "",
    output_tokens: int = 2048,
    reasoning_effort: str = "",
    config: Config | None = None,
) -> dict:
    pid = (preset_id or "").strip().lower()
    if not PRESET_ID_RE.fullmatch(pid) or pid == "default":
        raise ValueError("模型预设 ID 仅支持小写字母、数字、- 和 _，且不能为 default")
    cleaned_label = " ".join((label or "").split()).strip()[:60]
    if not cleaned_label:
        raise ValueError("模型显示名称不能为空")
    cleaned_url = _validate_base_url(base_url)
    cleaned_model = (model or "").strip()[:120]
    if not cleaned_model:
        raise ValueError("模型名称（model）不能为空")
    if not isinstance(output_tokens, int) or not 128 <= output_tokens <= 16384:
        raise ValueError("output_tokens 必须在 128 到 16384 之间")
    effort = (reasoning_effort or "").strip().lower()
    if effort not in SUPPORTED_EFFORTS:
        raise ValueError("reasoning_effort 仅支持留空、none、low、medium 或 high")
    env_name = (api_key_env or "").strip()
    if env_name and not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", env_name):
        raise ValueError("api_key_env 必须是合法的大写环境变量名")

    customs = _load_custom_presets(config)
    existing = customs.get(pid)
    final_key = (api_key or "").strip()
    if not final_key and not env_name and existing is not None:
        final_key = existing.api_key

    preset = ModelPreset(
        id=pid,
        label=cleaned_label,
        base_url=cleaned_url,
        model=cleaned_model,
        api_key=final_key,
        api_key_env=env_name,
        output_tokens=output_tokens,
        reasoning_effort=effort,
        builtin=False,
    )
    customs[pid] = preset
    _save_custom_presets(customs, config)
    return preset.to_public_dict()


def delete_model_preset(preset_id: str, config: Config | None = None) -> bool:
    if not preset_id or preset_id == "default":
        raise ValueError("默认本地模型预设不可删除")
    customs = _load_custom_presets(config)
    if preset_id not in customs:
        return False
    customs.pop(preset_id)
    _save_custom_presets(customs, config)
    return True


def resolve_preset_target(
    preset_id: str | None, config: Config | None = None
) -> tuple[LLMTarget, str] | None:
    """将用户选择的预设解析为 LLMTarget 与 reasoning_effort（内部调用，不向外泄露密钥）。"""
    if not preset_id or preset_id == "default":
        return None
    preset = get_model_preset(preset_id, config=config)
    if preset is None:
        return None
    api_key = preset.api_key
    if preset.api_key_env:
        api_key = os.getenv(preset.api_key_env, "").strip()
        if not api_key:
            raise ValueError(f"模型预设引用的环境变量 {preset.api_key_env} 未设置")
    return (
        LLMTarget(
            base_url=preset.base_url,
            model=preset.model,
            api_key=api_key or "ollama",
            output_tokens=preset.output_tokens,
            routed=True,
        ),
        preset.reasoning_effort,
    )
