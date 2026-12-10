"""报价审阅专用 Agent：先拆解，再审阅。"""

from langchain_core.messages import SystemMessage
from langgraph.graph import END, StateGraph

from src.agent.context import ContextLimitError, fit_messages
from src.agent.nodes import create_llm
from src.agent.state import AgentState
from src.config import Config, resolve_llm_target

EXTRACT_PROMPT = """你是报价审阅 Agent 的拆解阶段。只从用户原文中简明提取事实要点：
项目目标、交付项、数量或工时、分项金额与总价、工期、付款节点、修改约定、反馈期限和未说明事项。
未提到的项目直接写“未说明”；不写风险分析、不写建议、不补造价格。"""

REVIEW_PROMPT = """你是面向自由职业者的报价审阅 Agent。基于用户原文与第一阶段提取要点，检查报价是否清楚且可执行。
重点检查：需求与交付项是否对应、范围与排除项是否明确、修改次数与验收标准、工期与客户反馈期限、付款节点、分项金额之和与总价是否一致。
证据边界优先：以用户原文为唯一事实来源；第一阶段提取内容仅供参考，不能当作用户原话。每项风险必须引用原文依据；未提到的内容标为“报价未说明”，不扩展用户未提及的功能。
除非用户明确提及，不要引入 CMS、SEO、移动端适配、域名、服务器、第三方授权、税费或维护服务。
区分已知事实、风险推断与建议，避免“必须”“无法回款”等绝对断言。不得编造市场价、具体付款比例（如 30%、50%）、具体修改轮数、日期、维护期或法律条款；示例条款必须使用占位符（如 [X]%、[N] 轮、[M] 个工作日）并标明待双方确认。
若分项金额合计与总价不同，先列出分项相加之和并明确指出合计不一致；若报价未提供金额或交付清单不足，明确指出未提供金额、交付范围不足，应先补充需求后再报价，绝不猜测价格。
金额算术正确时也提醒发送前人工核对总价；无法可靠核算时明确要求人工复核，不提供未经核实的财务或法律结论。
按以下四节简明输出，不重复摘抄大段原文：总体判断、缺失/风险项（按优先级）、针对性占位条款建议、发送前核对清单。"""


def _is_local_ollama(base_url: str) -> bool:
    return "127.0.0.1" in base_url or "localhost" in base_url


def create_quote_review_graph(base_url="http://localhost:11434/v1", model="qwen3.5:4b"):
    cfg = Config.from_env()
    target = resolve_llm_target(cfg, base_url=base_url, model=model, agent_id="quote-review")
    default_effort = cfg.llm_reasoning_effort.strip() or (
        "none" if _is_local_ollama(target.base_url) else ""
    )
    if target.routed:
        llm = create_llm(
            target.base_url,
            target.model,
            api_key=target.api_key,
            output_tokens=target.output_tokens,
            reasoning_effort=default_effort or None,
        )
    elif default_effort:
        try:
            llm = create_llm(target.base_url, target.model, reasoning_effort=default_effort)
        except TypeError:
            llm = create_llm(target.base_url, target.model)
    else:
        llm = create_llm(target.base_url, target.model)

    async def extract(state: AgentState):
        messages, removed = fit_messages(
            state.messages,
            extra_prompt_bytes=len(EXTRACT_PROMPT.encode("utf-8")),
            tools=[],
        )
        response = await llm.ainvoke([SystemMessage(content=EXTRACT_PROMPT), *messages])
        if response.response_metadata.get("finish_reason") == "length":
            raise ContextLimitError("报价拆解达到输出上限，请缩小内容或调整 OUTPUT_TOKENS。")
        if (
            response.tool_calls
            or not isinstance(response.content, str)
            or not response.content.strip()
        ):
            raise ValueError("报价审阅 Agent 未能提取有效信息")
        return {
            "review_notes": response.content,
            "agent_step": "第一阶段：拆解需求和报价内容",
            "warnings": (
                ["较早的对话已从本次模型上下文中移除，历史记录仍保留。"] if removed else []
            ),
        }

    async def review(state: AgentState):
        prompt = REVIEW_PROMPT
        if state.review_notes:
            prompt += "\n\n第一阶段提取的要点：\n" + state.review_notes
        messages, removed = fit_messages(
            state.messages,
            extra_prompt_bytes=len(prompt.encode("utf-8")),
            tools=[],
        )
        response = await llm.ainvoke([SystemMessage(content=prompt), *messages])
        if response.response_metadata.get("finish_reason") == "length":
            raise ContextLimitError("报价审阅回复达到输出上限，请缩小内容或调整 OUTPUT_TOKENS。")
        if (
            response.tool_calls
            or not isinstance(response.content, str)
            or not response.content.strip()
        ):
            raise ValueError("报价审阅 Agent 未能生成有效审阅结果")
        return {
            "final_answer": response.content,
            "current_step": 2,
            "agent_step": "第二阶段：检查风险并生成修改建议",
            "warnings": (
                ["较早的对话已从本次模型上下文中移除，历史记录仍保留。"] if removed else []
            ),
        }

    workflow = StateGraph(AgentState)
    workflow.add_node("extract", extract)
    workflow.add_node("review", review)
    workflow.set_entry_point("extract")
    workflow.add_edge("extract", "review")
    workflow.add_edge("review", END)
    return workflow.compile()
