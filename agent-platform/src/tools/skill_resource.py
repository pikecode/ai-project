"""按需读取声明式 Skill 指引与参考资料的只读工具（支持渐进式披露）。"""

from src.agent.skills import read_skill_resource_file
from src.tools.base import BaseTool, registry


class SkillResourceTool(BaseTool):
    name = "read_skill_resource"
    description = (
        "按需读取指定 Skill 的 SKILL.md 或 references/assets/examples 参考资料，"
        "用于渐进式加载专业工作流规范，避免一次性塞满上下文。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "skill_id": {
                "type": "string",
                "description": "Skill 唯一标识，例如 ai-product-due-diligence 或 project-research",
            },
            "resource_path": {
                "type": "string",
                "description": "Skill 目录内的相对文件路径，默认 SKILL.md",
                "default": "SKILL.md",
            },
        },
        "required": ["skill_id"],
    }

    async def execute(self, skill_id: str, resource_path: str = "SKILL.md") -> dict:
        data = read_skill_resource_file(skill_id, resource_path)
        return {"success": True, **data}


def init_skill_resource_tool() -> SkillResourceTool:
    tool = SkillResourceTool()
    registry.register(tool)
    return tool
