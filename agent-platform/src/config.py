"""应用配置。"""

import json
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class LLMTarget:
    base_url: str
    model: str
    api_key: str = "ollama"
    output_tokens: int = 1024
    routed: bool = False


@dataclass(frozen=True)
class Config:
    llm_base_url: str = "http://localhost:11434/v1"
    llm_model: str = "qwen3.5:4b"
    llm_api_key: str = "ollama"
    mode_llm_routes: str = ""
    mcp_servers: str = ""
    context_tokens: int = 16384
    output_tokens: int = 1024
    llm_timeout: int = 120
    llm_reasoning_effort: str = ""
    require_tool_approval: bool = True
    web_search_provider: str = "auto"
    web_search_api_key: str = ""
    searxng_base_url: str = ""
    agent_profile: str = "general"
    vision_model: str = "llava"
    database_url: str = "sqlite:///./agent.db"
    workspace_dir: str = "./uploads"
    api_token: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_use_tls: bool = True
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    api_workers: int = 1

    @classmethod
    def from_env(cls) -> "Config":
        values = {}
        for name, field in cls.__dataclass_fields__.items():
            value = os.getenv(name.upper(), field.default)
            if isinstance(field.default, bool):
                value = str(value).lower() == "true"
            elif isinstance(field.default, int):
                value = int(value)
            values[name] = value
        return cls(**values)


def parse_mode_llm_routes(raw: str) -> dict[str, dict]:
    """解析 MODE_LLM_ROUTES 单行 JSON 配置并校验结构。"""
    if not raw or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("MODE_LLM_ROUTES 必须是合法的 JSON 对象") from exc
    if not isinstance(parsed, dict):
        raise ValueError("MODE_LLM_ROUTES 必须是 JSON 对象")
    routes: dict[str, dict] = {}
    for key, value in parsed.items():
        if not isinstance(key, str) or not key.strip() or not isinstance(value, dict):
            raise ValueError("MODE_LLM_ROUTES 每一项都必须是对象配置")
        if "base_url" in value:
            scheme = urlsplit(str(value["base_url"])).scheme
            if scheme not in {"http", "https"}:
                raise ValueError(f"模型路由 {key} 的 base_url 仅支持 http/https")
        if "model" in value and (not isinstance(value["model"], str) or not value["model"].strip()):
            raise ValueError(f"模型路由 {key} 的 model 必须是非空字符串")
        if "output_tokens" in value and (
            not isinstance(value["output_tokens"], int) or value["output_tokens"] < 128
        ):
            raise ValueError(f"模型路由 {key} 的 output_tokens 必须是不小于 128 的整数")
        routes[key.strip()] = value
    return routes


def resolve_llm_target(
    config: Config | None = None,
    *,
    base_url: str | None = None,
    model: str | None = None,
    skill_id: str | None = None,
    agent_id: str | None = None,
    stage_id: str | None = None,
    profile: str | None = None,
) -> LLMTarget:
    """按 agent:stage > agent > skill > profile > 默认配置解析目标模型，不向外泄露密钥。"""
    cfg = config or Config.from_env()
    routes = parse_mode_llm_routes(cfg.mode_llm_routes)
    candidates = []
    if agent_id and stage_id:
        candidates.append(f"agent:{agent_id}:{stage_id}")
    if agent_id:
        candidates.append(f"agent:{agent_id}")
    if skill_id:
        candidates.append(f"skill:{skill_id}")
    candidates.append(f"profile:{profile or cfg.agent_profile}")

    matched = None
    for key in candidates:
        if key in routes:
            matched = routes[key]
            break

    default_base = base_url or cfg.llm_base_url
    default_model = model or cfg.llm_model
    default_key = cfg.llm_api_key or "ollama"
    if matched is None:
        return LLMTarget(
            base_url=default_base,
            model=default_model,
            api_key=default_key,
            output_tokens=cfg.output_tokens,
            routed=False,
        )

    api_key = default_key
    if matched.get("api_key_env"):
        api_key = os.getenv(str(matched["api_key_env"]), "").strip()
        if not api_key:
            raise ValueError(f"模型路由引用的环境变量 {matched['api_key_env']} 未设置")
    elif "api_key" in matched and matched["api_key"]:
        api_key = str(matched["api_key"])

    return LLMTarget(
        base_url=str(matched.get("base_url") or default_base),
        model=str(matched.get("model") or default_model),
        api_key=api_key,
        output_tokens=int(matched.get("output_tokens") or cfg.output_tokens),
        routed=True,
    )


def active_web_search_provider(config: Config | None = None) -> str:
    """返回当前生效的联网搜索引擎标识（脱敏，绝不暴露密钥）。"""
    cfg = config or Config.from_env()
    provider = (cfg.web_search_provider or "auto").strip().lower()
    if provider != "auto":
        return provider
    if os.getenv("TAVILY_API_KEY", "").strip():
        return "tavily"
    if os.getenv("BOCHA_API_KEY", "").strip():
        return "bocha"
    if os.getenv("SERPER_API_KEY", "").strip():
        return "serper"
    if cfg.searxng_base_url.strip():
        return "searxng"
    return "bing_rss"


def public_mode_models(config: Config | None = None) -> dict[str, str]:
    """返回脱敏后的模式到模型名映射，绝不包含 API Key 或敏感 URL。"""
    cfg = config or Config.from_env()
    routes = parse_mode_llm_routes(cfg.mode_llm_routes)
    return {key: str(value.get("model") or cfg.llm_model) for key, value in routes.items()}


def parse_mcp_servers(raw: str) -> dict[str, dict]:
    """解析 MCP_SERVERS 单行 JSON 配置并严格校验只读 stdio 服务声明。"""
    if not raw or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("MCP_SERVERS 必须是合法的 JSON 对象") from exc
    if not isinstance(parsed, dict):
        raise ValueError("MCP_SERVERS 必须是 JSON 对象")
    servers: dict[str, dict] = {}
    for name, item in parsed.items():
        if (
            not isinstance(name, str)
            or not name
            or not all(ch.islower() or ch.isdigit() or ch in {"-", "_"} for ch in name)
            or len(name) > 32
            or not (name[0].islower() or name[0].isdigit())
        ):
            raise ValueError(f"非法的 MCP 服务名：{name}")
        if not isinstance(item, dict):
            raise ValueError(f"MCP 服务 {name} 配置必须是对象")
        command = item.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ValueError(f"MCP 服务 {name} 缺少有效的 command")
        args = item.get("args", [])
        if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
            raise ValueError(f"MCP 服务 {name} 的 args 必须是字符串列表")
        allowed_tools = item.get("allowed_tools")
        if allowed_tools is not None and (
            not isinstance(allowed_tools, list)
            or not all(isinstance(tool, str) and tool.strip() for tool in allowed_tools)
        ):
            raise ValueError(f"MCP 服务 {name} 的 allowed_tools 必须是字符串列表")
        timeout = item.get("timeout", 20)
        if not isinstance(timeout, (int, float)) or not 1 <= timeout <= 60:
            raise ValueError(f"MCP 服务 {name} 的 timeout 必须在 1 到 60 秒之间")
        servers[name] = {
            "command": command.strip(),
            "args": args,
            "allowed_tools": set(allowed_tools) if allowed_tools is not None else None,
            "timeout": float(timeout),
        }
    return servers


def workspace_path(source: str) -> Path:
    """把工具文件访问限制在工作目录内，包括符号链接的目标。"""
    root = Path(Config.from_env().workspace_dir).resolve()
    path = Path(source)
    if not path.is_absolute():
        if path.parts and path.parts[0] == "uploads":
            path = Path(*path.parts[1:])
        path = root / path
    path = path.resolve()
    if not path.is_relative_to(root) or path == root:
        raise ValueError("File access is limited to WORKSPACE_DIR")
    return path
