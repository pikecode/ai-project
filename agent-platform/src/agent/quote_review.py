"""报价审阅专用 Agent：先拆解，再审阅。"""

from langchain_core.messages import SystemMessage
from langgraph.graph import END, StateGraph

from src.agent.context import ContextLimitError, fit_messages
from src.agent.nodes import create_llm
from src.agent.state import AgentState
from src.config import Config, resolve_llm_target

EXTRACT_PROMPT = """你是报价审阅 Agent 的分析阶段。只从用户提供的内容中提取：
项目目标、交付项、数量或工时、金额、工期、付款节点、修改范围、前置条件和未说明事项。
不得补造价格或把推测当事实。用简短要点输出，供下一阶段审阅。"""

REVIEW_PROMPT = """你是面向自由职业者的报价审阅 Agent。基于原始需求和分析阶段提取的要点，检查报价是否清楚且可执行。
重点检查：需求与交付项是否对应、范围和排除项是否明确、修改次数和验收标准、工期及依赖、付款节点、金额总计是否需要核算。
证据边界优先于建议数量：以用户原始消息为唯一事实来源；第一阶段提取内容可能有遗漏或推断，不能当作用户原话。每项风险必须引用原始消息中的依据；未提到的内容只能标为“报价未说明”，不得声称用户明确提及，也不要推断用户需要某项功能。
不要根据行业常见做法扩展需求。除非用户明确提及，不要引入 CMS、SEO、移动端适配、域名、服务器、第三方授权、税费或维护服务。
区分已知信息、风险推断和建议，避免使用“必须”“无法回款”等绝对断言。不得编造市场价、付款比例、修改轮数、日期、维护期或法律条款；需要示例时用占位符并标注待双方确认。
建议只针对已发现的缺口；不要加入泛化行业清单。金额算术正确时，仍提醒发送前人工核对报价单总价。输出：总体判断、缺失/风险项（按优先级）、针对性占位条款建议、发送前核对清单。
如无法可靠核算金额，明确要求人工复核；不提供未经核实的财务或法律结论。"""


def create_quote_review_graph(base_url="http://localhost:11434/v1", model="qwen3.5:4b"):
    target = resolve_llm_target(
        Config.from_env(), base_url=base_url, model=model, agent_id="quote-review"
    )
    llm = (
        create_llm(
            target.base_url,
            target.model,
            api_key=target.api_key,
            output_tokens=target.output_tokens,
        )
        if target.routed
        else create_llm(target.base_url, target.model)
    )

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
