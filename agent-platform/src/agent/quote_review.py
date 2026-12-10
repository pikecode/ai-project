"""报价审阅专用 Agent 兼容入口（底层由声明式多阶段工作流引擎驱动）。"""

from src.agent.nodes import create_llm
from src.agent.skills import get_agent
from src.agent.workflow import create_workflow_agent_graph


def create_quote_review_graph(base_url="http://localhost:11434/v1", model="qwen3.5:4b"):
    spec = get_agent("quote-review")
    if spec is None:
        raise RuntimeError("缺少声明式 Agent 配置：quote-review")
    return create_workflow_agent_graph(
        spec,
        base_url=base_url,
        model=model,
        llm_factory=create_llm,
    )
