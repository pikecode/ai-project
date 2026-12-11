"""声明式 Skill 与多阶段 Agent 模式注册表。"""

import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from src.config import Config

MODE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"
AGENTS_DIR = Path(__file__).resolve().parents[2] / "agents"
CUSTOM_SKILL_ALLOWED_TOOLS = frozenset(
    {
        "knowledge_search",
        "web_search",
        "web_fetch",
        "read_skill_resource",
        "query_database",
        "list_files",
        "read_file",
    }
)
SUPPORTED_PRE_VERIFIERS = frozenset({"quote_arithmetic"})
SUPPORTED_POST_VERIFIERS = frozenset(
    {
        "required_sections",
        "quote_arithmetic_reported",
        "citation_integrity",
        "url_citation_integrity",
    }
)
SUPPORTED_REASONING_EFFORTS = frozenset({"", "none", "low", "medium", "high"})
SUPPORTED_DISCLOSURES = frozenset({"eager", "progressive"})


@dataclass(frozen=True)
class SkillSpec:
    id: str
    label: str
    description: str
    example: str
    allowed_tools: tuple[str, ...]
    files: tuple[str, ...]
    directory: Path
    disclosure: str = "eager"
    triggers: tuple[str, ...] = ()
    source: str = "builtin"

    def to_public_dict(self) -> dict:
        return {
            "id": self.id,
            "type": "skill",
            "label": self.label,
            "description": self.description,
            "example": self.example,
            "allowed_tools": list(self.allowed_tools),
            "disclosure": self.disclosure,
            "triggers": list(self.triggers),
            "files": list(self.files),
            "source": self.source,
        }


@dataclass(frozen=True)
class WorkflowStageSpec:
    id: str
    label: str
    prompt_file: str
    save_as: str
    inject_inputs: tuple[str, ...] = ()
    allowed_tools: tuple[str, ...] = ()
    max_tool_steps: int = 0
    require_confirmation: bool = False
    final: bool = False


@dataclass(frozen=True)
class WorkflowVerifierSpec:
    pre_final: tuple[str, ...] = ()
    post_final: tuple[str, ...] = ()
    required_sections: tuple[str, ...] = ()
    max_revisions: int = 0


@dataclass(frozen=True)
class AgentSpec:
    id: str
    label: str
    description: str
    example: str
    allowed_tools: tuple[str, ...] = ()
    stages: tuple[WorkflowStageSpec, ...] = ()
    verifiers: WorkflowVerifierSpec = WorkflowVerifierSpec()
    reasoning_effort: str = ""
    directory: Path | None = None

    def to_public_dict(self) -> dict:
        return {
            "id": self.id,
            "type": "agent",
            "label": self.label,
            "description": self.description,
            "example": self.example,
            "allowed_tools": list(self.allowed_tools),
            "stages": [
                {
                    "id": stage.id,
                    "label": stage.label,
                    "allowed_tools": list(stage.allowed_tools),
                    "require_confirmation": stage.require_confirmation,
                }
                for stage in self.stages
            ],
            "verifiers": list(self.verifiers.pre_final) + list(self.verifiers.post_final),
            "required_sections": list(self.verifiers.required_sections),
            "max_revisions": self.verifiers.max_revisions,
        }


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    meta: dict[str, str] = {}
    body = text
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            for line in text[4:end].splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    meta[key.strip()] = value.strip().strip("\"'")
            body = text[end + 5 :]
    heading = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
    if heading:
        meta.setdefault("heading", heading.group(1).strip())
    return meta, body


def _discover_default_files(skill_dir: Path) -> tuple[str, ...]:
    files = ["SKILL.md"]
    for subdir in ("references", "assets"):
        folder = skill_dir / subdir
        if folder.is_dir():
            for item in sorted(folder.glob("*.md")):
                if item.is_file():
                    files.append(f"{subdir}/{item.name}")
    return tuple(files)


def _safe_relative_file(base_dir: Path, relative_path: str, kind: str = "Skill") -> Path:
    root = base_dir.resolve()
    target = (root / relative_path).resolve()
    if not target.is_relative_to(root) or target == root:
        raise ValueError(f"{kind} 文件路径越界：{relative_path}")
    return target


def _safe_skill_file(skill_dir: Path, relative_path: str) -> Path:
    return _safe_relative_file(skill_dir, relative_path, kind="Skill")


def _load_skill_spec(skill_dir: Path, *, source: str = "builtin") -> SkillSpec:
    skill_id = skill_dir.name
    if not MODE_ID_RE.fullmatch(skill_id):
        raise ValueError(f"非法的 Skill 标识：{skill_id}")
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        raise RuntimeError(f"Skill 缺少 SKILL.md：{skill_id}")

    frontmatter, _ = _parse_frontmatter(skill_md.read_text(encoding="utf-8"))
    manifest: dict = {}
    manifest_path = skill_dir / "skill.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError(f"Skill 清单格式无效：{skill_id}")

    raw_files = manifest.get("files")
    if raw_files is None:
        files = _discover_default_files(skill_dir)
    else:
        if (
            not isinstance(raw_files, list)
            or not raw_files
            or not all(isinstance(item, str) and item.strip() for item in raw_files)
        ):
            raise ValueError(f"Skill 清单 files 字段无效：{skill_id}")
        files = tuple(raw_files)

    for relative_path in files:
        target = _safe_skill_file(skill_dir, relative_path)
        if not target.is_file():
            raise RuntimeError(f"Skill 文件缺失：{relative_path}")

    raw_tools = manifest.get("allowed_tools", ["web_search"])
    if not isinstance(raw_tools, list) or not all(
        isinstance(tool, str) and tool.strip() for tool in raw_tools
    ):
        raise ValueError(f"Skill 清单 allowed_tools 字段无效：{skill_id}")

    disclosure = str(manifest.get("disclosure") or "eager").strip().lower()
    if disclosure not in SUPPORTED_DISCLOSURES:
        raise ValueError(f"Skill 清单 disclosure 字段无效：{skill_id}")

    raw_triggers = manifest.get("triggers", [])
    if not isinstance(raw_triggers, list) or not all(
        isinstance(item, str) and item.strip() for item in raw_triggers
    ):
        raise ValueError(f"Skill 清单 triggers 字段无效：{skill_id}")

    label = str(manifest.get("label") or frontmatter.get("heading") or skill_id).strip()
    description = str(
        manifest.get("description") or frontmatter.get("description") or f"Skill 模式：{label}"
    ).strip()
    example = str(manifest.get("example") or "").strip()

    return SkillSpec(
        id=skill_id,
        label=label,
        description=description,
        example=example,
        allowed_tools=tuple(raw_tools),
        files=files,
        directory=skill_dir.resolve(),
        disclosure=disclosure,
        triggers=tuple(item.strip() for item in raw_triggers),
        source=source,
    )


def _load_agent_spec(agent_dir: Path) -> AgentSpec:
    agent_id = agent_dir.name
    if not MODE_ID_RE.fullmatch(agent_id):
        raise ValueError(f"非法的 Agent 标识：{agent_id}")
    manifest_path = agent_dir / "agent.json"
    if not manifest_path.is_file():
        raise RuntimeError(f"Agent 缺少 agent.json：{agent_id}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError(f"Agent 清单格式无效：{agent_id}")

    raw_stages = manifest.get("stages")
    if not isinstance(raw_stages, list) or not raw_stages:
        raise ValueError(f"Agent 清单必须定义至少一个阶段：{agent_id}")

    stages: list[WorkflowStageSpec] = []
    seen_stage_ids: set[str] = set()
    for index, item in enumerate(raw_stages):
        if not isinstance(item, dict):
            raise ValueError(f"Agent 阶段配置必须是对象：{agent_id}")
        stage_id = str(item.get("id") or "").strip()
        if not MODE_ID_RE.fullmatch(stage_id):
            raise ValueError(f"非法的 Agent 阶段标识：{stage_id}")
        if stage_id in seen_stage_ids:
            raise ValueError(f"Agent 阶段标识重复：{stage_id}")
        seen_stage_ids.add(stage_id)

        prompt_file = str(item.get("prompt_file") or "").strip()
        if not prompt_file:
            raise ValueError(f"Agent 阶段缺少 prompt_file：{agent_id}/{stage_id}")
        prompt_path = _safe_relative_file(agent_dir, prompt_file, kind="Agent")
        if not prompt_path.is_file():
            raise RuntimeError(f"Agent 提示词文件缺失：{prompt_file}")

        raw_inject = item.get("inject_inputs", [])
        if not isinstance(raw_inject, list) or not all(
            isinstance(name, str) and name.strip() for name in raw_inject
        ):
            raise ValueError(f"Agent 阶段 inject_inputs 字段无效：{agent_id}/{stage_id}")

        raw_stage_tools = item.get("allowed_tools", [])
        if not isinstance(raw_stage_tools, list) or not all(
            isinstance(tool, str) and tool.strip() for tool in raw_stage_tools
        ):
            raise ValueError(f"Agent 阶段 allowed_tools 字段无效：{agent_id}/{stage_id}")
        default_tool_steps = 4 if raw_stage_tools else 0
        max_tool_steps = item.get("max_tool_steps", default_tool_steps)
        if not isinstance(max_tool_steps, int) or not 0 <= max_tool_steps <= 8:
            raise ValueError(
                f"Agent 阶段 max_tool_steps 必须是 0 到 8 的整数：{agent_id}/{stage_id}"
            )
        require_confirmation = bool(item.get("require_confirmation", False))
        is_final = bool(item.get("final", index == len(raw_stages) - 1))
        if require_confirmation and is_final:
            raise ValueError(
                f"Agent 最终阶段不支持设置 require_confirmation：{agent_id}/{stage_id}"
            )

        stages.append(
            WorkflowStageSpec(
                id=stage_id,
                label=str(item.get("label") or f"阶段 {index + 1}：{stage_id}").strip(),
                prompt_file=prompt_file,
                save_as=str(item.get("save_as") or stage_id).strip(),
                inject_inputs=tuple(name.strip() for name in raw_inject),
                allowed_tools=tuple(tool.strip() for tool in raw_stage_tools),
                max_tool_steps=max_tool_steps,
                require_confirmation=require_confirmation,
                final=is_final,
            )
        )

    if sum(1 for stage in stages if stage.final) != 1 or not stages[-1].final:
        raise ValueError(f"Agent 最后一个阶段必须且仅有一个 final=true：{agent_id}")

    raw_verifiers = manifest.get("verifiers") or {}
    if not isinstance(raw_verifiers, dict):
        raise ValueError(f"Agent verifiers 配置无效：{agent_id}")
    pre_final = raw_verifiers.get("pre_final", [])
    post_final = raw_verifiers.get("post_final", [])
    required_sections = raw_verifiers.get("required_sections", [])
    max_revisions = raw_verifiers.get("max_revisions", 0)
    if not isinstance(pre_final, list) or any(
        name not in SUPPORTED_PRE_VERIFIERS for name in pre_final
    ):
        raise ValueError(f"Agent 包含不支持的 pre_final 核验器：{agent_id}")
    if not isinstance(post_final, list) or any(
        name not in SUPPORTED_POST_VERIFIERS for name in post_final
    ):
        raise ValueError(f"Agent 包含不支持的 post_final 核验器：{agent_id}")
    if not isinstance(required_sections, list) or not all(
        isinstance(section, str) and section.strip() for section in required_sections
    ):
        raise ValueError(f"Agent required_sections 字段无效：{agent_id}")
    if not isinstance(max_revisions, int) or not 0 <= max_revisions <= 2:
        raise ValueError(f"Agent max_revisions 必须是 0 到 2 之间的整数：{agent_id}")

    raw_tools = manifest.get("allowed_tools", [])
    if not isinstance(raw_tools, list) or not all(
        isinstance(tool, str) and tool.strip() for tool in raw_tools
    ):
        raise ValueError(f"Agent 清单 allowed_tools 字段无效：{agent_id}")

    reasoning_effort = str(manifest.get("reasoning_effort") or "").strip().lower()
    if reasoning_effort not in SUPPORTED_REASONING_EFFORTS:
        raise ValueError(f"Agent reasoning_effort 配置无效：{agent_id}")

    label = str(manifest.get("label") or agent_id).strip()
    description = str(manifest.get("description") or f"专用 Agent：{label}").strip()
    example = str(manifest.get("example") or "").strip()

    return AgentSpec(
        id=agent_id,
        label=label,
        description=description,
        example=example,
        allowed_tools=tuple(raw_tools),
        stages=tuple(stages),
        verifiers=WorkflowVerifierSpec(
            pre_final=tuple(pre_final),
            post_final=tuple(post_final),
            required_sections=tuple(section.strip() for section in required_sections),
            max_revisions=max_revisions,
        ),
        reasoning_effort=reasoning_effort,
        directory=agent_dir.resolve(),
    )


def get_custom_skills_dir(config: Config | None = None) -> Path:
    """自定义 Skill 存储目录（位于工作区父目录下，与 git 源码内置 skills/ 隔离）。"""
    cfg = config or Config.from_env()
    return Path(cfg.workspace_dir).resolve().parent / "custom_skills"


def _scan_skills_root(root: Path, *, source: str) -> dict[str, SkillSpec]:
    if not root.is_dir():
        return {}
    discovered: dict[str, SkillSpec] = {}
    for entry in sorted(root.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        if not (entry / "SKILL.md").is_file():
            continue
        spec = _load_skill_spec(entry, source=source)
        discovered[spec.id] = spec
    return discovered


def discover_skills(skills_dir: Path | None = None) -> dict[str, SkillSpec]:
    if skills_dir is not None:
        return _scan_skills_root(skills_dir.resolve(), source="builtin")
    discovered = _scan_skills_root(SKILLS_DIR.resolve(), source="builtin")
    custom_root = get_custom_skills_dir()
    if custom_root.is_dir():
        for entry in sorted(custom_root.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            if not (entry / "SKILL.md").is_file():
                continue
            try:
                spec = _load_skill_spec(entry, source="custom")
            except (ValueError, RuntimeError, json.JSONDecodeError, OSError):
                continue
            if spec.id not in discovered:
                discovered[spec.id] = spec
    return discovered


def get_skill_detail(skill_id: str, skills_dir: Path | None = None) -> dict:
    """获取单个 Skill 的元数据与 SKILL.md 正文，供编辑或基于内置模板复制。"""
    spec = get_skill(skill_id, skills_dir=skills_dir)
    if spec is None:
        raise ValueError("未知的 Skill")
    skill_md = _safe_skill_file(spec.directory, "SKILL.md")
    if not skill_md.is_file():
        raise RuntimeError("Skill 文件缺失：SKILL.md")
    data = spec.to_public_dict()
    data["instructions"] = skill_md.read_text(encoding="utf-8")
    return data


def save_custom_skill(
    *,
    skill_id: str,
    label: str,
    description: str,
    instructions: str,
    allowed_tools: list[str] | tuple[str, ...] = (),
    triggers: list[str] | tuple[str, ...] = (),
    example: str = "",
    disclosure: str = "eager",
    config: Config | None = None,
) -> dict:
    """创建或更新声明式自定义 Skill（写入独立 custom_skills 目录，不修改内置 skills/）。"""
    clean_id = (skill_id or "").strip().lower()
    if not MODE_ID_RE.fullmatch(clean_id):
        raise ValueError("Skill 标识仅支持小写字母、数字、连字符和下划线（1-64 字符）")
    if clean_id in _scan_skills_root(SKILLS_DIR.resolve(), source="builtin"):
        raise ValueError(f"不能覆盖内置 Skill：{clean_id}，请换一个新的标识")
    if clean_id in discover_agents():
        raise ValueError(f"Skill 标识与已有 Agent 冲突：{clean_id}")

    clean_label = (label or "").strip()
    if not clean_label or len(clean_label) > 60:
        raise ValueError("Skill 名称不能为空且不超过 60 字")
    clean_desc = (description or "").strip()
    if not clean_desc or len(clean_desc) > 240:
        raise ValueError("Skill 简介不能为空且不超过 240 字")
    clean_instructions = (instructions or "").strip()
    if not clean_instructions or len(clean_instructions) > 20000:
        raise ValueError("SKILL.md 核心指令不能为空且不超过 20000 字")
    clean_example = (example or "").strip()
    if len(clean_example) > 300:
        raise ValueError("示例问题不能超过 300 字")

    clean_disclosure = (disclosure or "eager").strip().lower()
    if clean_disclosure not in SUPPORTED_DISCLOSURES:
        raise ValueError("disclosure 仅支持 eager 或 progressive")

    clean_tools: list[str] = []
    for raw_tool in allowed_tools:
        tool_name = str(raw_tool or "").strip()
        if not tool_name:
            continue
        if tool_name not in CUSTOM_SKILL_ALLOWED_TOOLS:
            raise ValueError(f"自定义 Skill 不支持配置工具：{tool_name}")
        if tool_name not in clean_tools:
            clean_tools.append(tool_name)

    clean_triggers: list[str] = []
    for raw_trigger in triggers:
        token = str(raw_trigger or "").strip()
        if not token:
            continue
        if len(token) > 32:
            raise ValueError(f"触发词过长（最多 32 字）：{token}")
        if token not in clean_triggers:
            clean_triggers.append(token)
    if len(clean_triggers) > 12:
        raise ValueError("触发词最多配置 12 个")

    custom_root = get_custom_skills_dir(config)
    custom_root.mkdir(parents=True, exist_ok=True)
    os.chmod(custom_root, 0o700)
    target_dir = (custom_root / clean_id).resolve()
    if not target_dir.is_relative_to(custom_root.resolve()) or target_dir == custom_root.resolve():
        raise ValueError("非法的自定义 Skill 目录")
    target_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(target_dir, 0o700)

    skill_md_path = target_dir / "SKILL.md"
    skill_md_path.write_text(clean_instructions + "\n", encoding="utf-8")
    os.chmod(skill_md_path, 0o600)

    manifest = {
        "label": clean_label,
        "description": clean_desc,
        "example": clean_example,
        "allowed_tools": clean_tools,
        "disclosure": clean_disclosure,
        "triggers": clean_triggers,
        "files": ["SKILL.md"],
    }
    manifest_path = target_dir / "skill.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.chmod(manifest_path, 0o600)

    spec = _load_skill_spec(target_dir, source="custom")
    detail = spec.to_public_dict()
    detail["instructions"] = clean_instructions + "\n"
    return detail


def delete_custom_skill(skill_id: str, config: Config | None = None) -> dict:
    """删除用户自定义的 Skill（拒绝删除内置 Skill）。"""
    clean_id = (skill_id or "").strip().lower()
    if not MODE_ID_RE.fullmatch(clean_id):
        raise ValueError("非法的 Skill 标识")
    if clean_id in _scan_skills_root(SKILLS_DIR.resolve(), source="builtin"):
        raise ValueError("内置 Skill 不可删除")
    custom_root = get_custom_skills_dir(config).resolve()
    target_dir = (custom_root / clean_id).resolve()
    if not target_dir.is_relative_to(custom_root) or target_dir == custom_root:
        raise ValueError("非法的自定义 Skill 路径")
    if not target_dir.is_dir():
        raise ValueError("未找到对应的自定义 Skill")
    shutil.rmtree(target_dir)
    return {"deleted": True, "id": clean_id}


def discover_agents(agents_dir: Path | None = None) -> dict[str, AgentSpec]:
    root = (agents_dir or AGENTS_DIR).resolve()
    if not root.is_dir():
        return {}
    discovered: dict[str, AgentSpec] = {}
    for entry in sorted(root.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        if not (entry / "agent.json").is_file():
            continue
        spec = _load_agent_spec(entry)
        discovered[spec.id] = spec
    return discovered


def get_skill(skill_id: str | None, skills_dir: Path | None = None) -> SkillSpec | None:
    if skill_id is None:
        return None
    if not MODE_ID_RE.fullmatch(skill_id):
        raise ValueError("未知的 Skill")
    skills = discover_skills(skills_dir)
    if skill_id not in skills:
        raise ValueError("未知的 Skill")
    return skills[skill_id]


def get_agent(agent_id: str | None, agents_dir: Path | None = None) -> AgentSpec | None:
    if agent_id is None:
        return None
    if not MODE_ID_RE.fullmatch(agent_id):
        raise ValueError("未知的 Agent")
    agents = discover_agents(agents_dir)
    if agent_id not in agents:
        raise ValueError("未知的 Agent")
    return agents[agent_id]


def load_skill_context(
    skill_id: str | None,
    skills_dir: Path | None = None,
    *,
    progressive: bool | None = None,
) -> str:
    spec = get_skill(skill_id, skills_dir=skills_dir)
    if spec is None:
        return ""
    use_progressive = spec.disclosure == "progressive" if progressive is None else progressive
    if use_progressive:
        entry_rel = "SKILL.md" if "SKILL.md" in spec.files else spec.files[0]
        entry_path = _safe_skill_file(spec.directory, entry_rel)
        if not entry_path.is_file():
            raise RuntimeError(f"Skill 文件缺失：{entry_rel}")
        sections = [f"\n\n--- {entry_rel} ---\n{entry_path.read_text(encoding='utf-8')}"]
        extras = [rel for rel in spec.files if rel != entry_rel]
        if extras:
            listing = []
            for rel in extras:
                path = _safe_skill_file(spec.directory, rel)
                size = path.stat().st_size if path.is_file() else 0
                listing.append(f"- {rel}（约 {size} 字节）")
            sections.append(
                "\n\n--- 按需参考资料目录（渐进式加载）---\n"
                f"需要查阅以下详细规范或模板时，调用工具 read_skill_resource"
                f'(skill_id="{spec.id}", resource_path="相对路径") 按需读取：\n'
                + "\n".join(listing)
            )
        return "\n\n以下是当前任务的 Skill 核心指引（渐进式加载）：" + "".join(sections)

    files = []
    for relative_path in spec.files:
        path = _safe_skill_file(spec.directory, relative_path)
        if not path.is_file():
            raise RuntimeError(f"Skill 文件缺失：{relative_path}")
        files.append(f"\n\n--- {relative_path} ---\n{path.read_text(encoding='utf-8')}")
    return "\n\n以下是当前任务的 Skill 指引和参考资料：" + "".join(files)


def read_skill_resource_file(
    skill_id: str,
    resource_path: str = "SKILL.md",
    skills_dir: Path | None = None,
) -> dict:
    """安全读取单个声明式 Skill 内的指定文档（用于渐进式披露）。"""
    spec = get_skill(skill_id, skills_dir=skills_dir)
    if spec is None:
        raise ValueError("未知的 Skill")
    normalized = str(resource_path or "SKILL.md").strip()
    if normalized not in spec.files:
        raise ValueError(
            f"Skill {spec.id} 未声明资源 {normalized}；可用资源：{', '.join(spec.files)}"
        )
    target = _safe_skill_file(spec.directory, normalized)
    if not target.is_file():
        raise RuntimeError(f"Skill 文件缺失：{normalized}")
    return {
        "skill_id": spec.id,
        "resource_path": normalized,
        "content": target.read_text(encoding="utf-8"),
        "available_resources": list(spec.files),
    }


def build_skill_catalog_prompt(skills_dir: Path | None = None) -> str:
    """构建轻量 Skill 目录提示词，供普通助手按需调用 read_skill_resource。"""
    skills = discover_skills(skills_dir)
    if not skills:
        return ""
    lines = [f"- {spec.id}（{spec.label}）：{spec.description}" for spec in skills.values()]
    return "\n\n可用专业 Skill 目录（仅在任务明确匹配时，先调用 read_skill_resource 读取对应 SKILL.md 再执行）：\n" + "\n".join(
        lines
    )


def match_skill_for_message(message: str, skills_dir: Path | None = None) -> SkillSpec | None:
    """基于声明式 triggers 与名称做确定性 Skill 自动路由，零额外模型调用开销。"""
    text = (message or "").strip().lower()
    if len(text) < 4:
        return None
    skills = discover_skills(skills_dir)
    best_spec: SkillSpec | None = None
    best_score = (0, 0)
    for spec in skills.values():
        score = 0
        matched_chars = 0
        if spec.id.lower() in text:
            score += 3
            matched_chars += len(spec.id)
        label_core = re.sub(r"\s*skill\s*$", "", spec.label, flags=re.IGNORECASE).strip().lower()
        if len(label_core) >= 4 and label_core in text:
            score += 3
            matched_chars += len(label_core)
        for trigger in spec.triggers:
            token = trigger.lower()
            if token and token in text:
                score += 2
                matched_chars += len(token)
        if score >= 2 and (score, matched_chars) > best_score:
            best_score = (score, matched_chars)
            best_spec = spec
    return best_spec


def load_agent_prompt(spec: AgentSpec, stage: WorkflowStageSpec) -> str:
    if spec.directory is None:
        raise RuntimeError(f"Agent 缺少目录配置：{spec.id}")
    path = _safe_relative_file(spec.directory, stage.prompt_file, kind="Agent")
    if not path.is_file():
        raise RuntimeError(f"Agent 提示词文件缺失：{stage.prompt_file}")
    return path.read_text(encoding="utf-8").strip()


def list_modes(skills_dir: Path | None = None, agents_dir: Path | None = None) -> dict:
    skills = discover_skills(skills_dir)
    agents = discover_agents(agents_dir)
    return {
        "skills": [spec.to_public_dict() for spec in skills.values()],
        "agents": [spec.to_public_dict() for spec in agents.values()],
    }
