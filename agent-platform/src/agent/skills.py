"""声明式 Skill 与专用 Agent 模式注册表。"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

MODE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"


@dataclass(frozen=True)
class SkillSpec:
    id: str
    label: str
    description: str
    example: str
    allowed_tools: tuple[str, ...]
    files: tuple[str, ...]
    directory: Path

    def to_public_dict(self) -> dict:
        return {
            "id": self.id,
            "type": "skill",
            "label": self.label,
            "description": self.description,
            "example": self.example,
            "allowed_tools": list(self.allowed_tools),
        }


@dataclass(frozen=True)
class AgentSpec:
    id: str
    label: str
    description: str
    example: str
    allowed_tools: tuple[str, ...] = ()

    def to_public_dict(self) -> dict:
        return {
            "id": self.id,
            "type": "agent",
            "label": self.label,
            "description": self.description,
            "example": self.example,
            "allowed_tools": list(self.allowed_tools),
        }


AGENTS: dict[str, AgentSpec] = {
    "quote-review": AgentSpec(
        id="quote-review",
        label="AI 报价审阅 Agent",
        description="专用两阶段 Agent：先拆解报价内容，再审阅范围、付款和风险，不调用外部工具。",
        example=(
            "客户需求：制作一个 5 页企业官网，包含首页、产品页、关于我们、案例和联系页；"
            "客户提供文案，设计和开发由我完成，要求 3 周上线，预算 12000 元，包含“必要修改”。"
            "我的报价：UI 设计 3000 元，前端开发 5000 元，后台开发 6000 元，总计 12000 元，"
            "工期 3 周，验收后付款。请审阅报价范围、金额和风险，指出应补充的条款。"
        ),
        allowed_tools=(),
    ),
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


def _safe_skill_file(skill_dir: Path, relative_path: str) -> Path:
    root = skill_dir.resolve()
    target = (root / relative_path).resolve()
    if not target.is_relative_to(root) or target == root:
        raise ValueError(f"Skill 文件路径越界：{relative_path}")
    return target


def _load_skill_spec(skill_dir: Path) -> SkillSpec:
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
    )


def discover_skills(skills_dir: Path | None = None) -> dict[str, SkillSpec]:
    root = (skills_dir or SKILLS_DIR).resolve()
    if not root.is_dir():
        return {}
    discovered: dict[str, SkillSpec] = {}
    for entry in sorted(root.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        if not (entry / "SKILL.md").is_file():
            continue
        spec = _load_skill_spec(entry)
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


def get_agent(agent_id: str | None) -> AgentSpec | None:
    if agent_id is None:
        return None
    if agent_id not in AGENTS:
        raise ValueError("未知的 Agent")
    return AGENTS[agent_id]


def load_skill_context(skill_id: str | None, skills_dir: Path | None = None) -> str:
    spec = get_skill(skill_id, skills_dir=skills_dir)
    if spec is None:
        return ""
    files = []
    for relative_path in spec.files:
        path = _safe_skill_file(spec.directory, relative_path)
        if not path.is_file():
            raise RuntimeError(f"Skill 文件缺失：{relative_path}")
        files.append(f"\n\n--- {relative_path} ---\n{path.read_text(encoding='utf-8')}")
    return "\n\n以下是当前任务的 Skill 指引和参考资料：" + "".join(files)


def list_modes(skills_dir: Path | None = None) -> dict:
    skills = discover_skills(skills_dir)
    return {
        "skills": [spec.to_public_dict() for spec in skills.values()],
        "agents": [spec.to_public_dict() for spec in AGENTS.values()],
    }
