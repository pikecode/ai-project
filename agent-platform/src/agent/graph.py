"""单智能体工具执行图（支持高风险工具人工审批暂停与恢复）。"""

from langgraph.graph import END, START, StateGraph

from src.agent.approval import requires_approval
from src.agent.model_presets import resolve_preset_target
from src.agent.nodes import create_llm, execute_node, observe_node, plan_node, profile_policy
from src.agent.state import AgentState
from src.config import Config, resolve_llm_target


def route_entry(state: AgentState) -> str:
    if state.approval_decision in {"approved", "rejected"} and state.tool_calls:
        return "execute"
    return "plan"


def should_continue(state: AgentState) -> str:
    if (
        state.final_answer is not None
        or state.current_step >= state.max_steps
        or not state.should_continue
    ):
        return END
    return "execute"


def route_after_plan(state: AgentState) -> str:
    if (
        state.final_answer is not None
        or state.current_step >= state.max_steps
        or not state.should_continue
    ):
        return END
    if (
        state.require_approval
        and state.approval_decision is None
        and requires_approval(state.tool_calls)
    ):
        return "await_approval"
    return "execute"


def await_approval_node(state: AgentState):
    return {
        "pending_approval_calls": list(state.tool_calls),
        "should_continue": False,
        "agent_step": "等待人工确认高风险工具调用",
    }


def create_agent_graph(base_url="http://localhost:11434/v1", model="qwen3.5:4b"):
    cfg = Config.from_env()
    profile = cfg.agent_profile
    profile_policy(profile)
    default_target = resolve_llm_target(cfg, base_url=base_url, model=model, profile=profile)
    default_llm = (
        create_llm(
            default_target.base_url,
            default_target.model,
            api_key=default_target.api_key,
            output_tokens=default_target.output_tokens,
        )
        if default_target.routed
        else create_llm(default_target.base_url, default_target.model)
    )
    routed_llms = {}

    def select_llm(state: AgentState):
        if state.model_preset_id and state.model_preset_id != "default":
            resolved = resolve_preset_target(state.model_preset_id, Config.from_env())
            if resolved is not None:
                target, effort = resolved
                cache_key = (target, effort)
                if cache_key not in routed_llms:
                    try:
                        routed_llms[cache_key] = create_llm(
                            target.base_url,
                            target.model,
                            api_key=target.api_key,
                            output_tokens=target.output_tokens,
                            reasoning_effort=effort or None,
                        )
                    except TypeError:
                        routed_llms[cache_key] = create_llm(
                            target.base_url,
                            target.model,
                            api_key=target.api_key,
                            output_tokens=target.output_tokens,
                        )
                return routed_llms[cache_key]
        active_skill = state.skill_id or state.auto_routed_skill
        if not active_skill:
            return default_llm
        target = resolve_llm_target(
            Config.from_env(),
            base_url=base_url,
            model=model,
            skill_id=active_skill,
            profile=profile,
        )
        if not target.routed or target == default_target:
            return default_llm
        if target not in routed_llms:
            routed_llms[target] = create_llm(
                target.base_url,
                target.model,
                api_key=target.api_key,
                output_tokens=target.output_tokens,
            )
        return routed_llms[target]

    async def plan(state):
        return await plan_node(state, select_llm(state), profile)

    async def execute(state):
        return await execute_node(state, profile)

    workflow = StateGraph(AgentState)
    workflow.add_node("plan", plan)
    workflow.add_node("await_approval", await_approval_node)
    workflow.add_node("execute", execute)
    workflow.add_node("observe", observe_node)
    workflow.add_conditional_edges(START, route_entry, {"plan": "plan", "execute": "execute"})
    workflow.add_conditional_edges(
        "plan",
        route_after_plan,
        {"execute": "execute", "await_approval": "await_approval", END: END},
    )
    workflow.add_edge("await_approval", END)
    workflow.add_edge("execute", "observe")
    workflow.add_conditional_edges("observe", should_continue, {"execute": "plan", END: END})
    return workflow.compile()
