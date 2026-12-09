"""本地打包的 Agent Skills。"""

from pathlib import Path

SKILLS = {
    "ai-product-due-diligence": (
        "SKILL.md",
        "references/feasibility-and-cost.md",
        "references/risk-review.md",
        "references/experiment-design.md",
        "assets/report-template.md",
    ),
}
SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"


def load_skill_context(skill_id: str | None) -> str:
    if skill_id is None:
        return ""
    if skill_id not in SKILLS:
        raise ValueError("未知的 Skill")

    skill_dir = SKILLS_DIR / skill_id
    files = []
    for relative_path in SKILLS[skill_id]:
        path = skill_dir / relative_path
        if not path.is_file():
            raise RuntimeError(f"Skill 文件缺失：{relative_path}")
        files.append(f"\n\n--- {relative_path} ---\n{path.read_text(encoding='utf-8')}")
    return "\n\n以下是当前任务的 Skill 指引和参考资料：" + "".join(files)
