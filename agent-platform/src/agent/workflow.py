"""声明式多阶段 Agent 执行引擎（支持分阶段模型路由与确定性核验自检闭环）。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, StateGraph

from src.agent.context import ContextLimitError, fit_messages
from src.agent.nodes import create_llm
from src.agent.skills import AgentSpec, WorkflowStageSpec, load_agent_prompt
from src.agent.state import AgentState
from src.agent.verifiers import run_post_verifiers, run_pre_verifiers
from src.config import Config, resolve_llm_target

REVISE_PROMPT_PREFIX = """你是质量自检修正节点。请保留原回答中准确、客观的内容，仅针对以下确定性核验指出的缺失或错误进行补充与修正，不要编造原文未提及的条款、数字或服务："""


def _is_local_ollama(base_url: str) -> bool:
    return "127.0.0.1" in base_url or "localhost" in base_url


def _latest_user_text(state: AgentState) -> str:
    for msg in reversed(state.messages):
        if isinstance(msg, HumanMessage) and isinstance(msg.content, str):
            return msg.content
    return ""


def _build_stage_llm(
    spec: AgentSpec,
    stage_id: str,
    *,
    base_url: str,
    model: str,
    llm_factory: Callable[..., Any],
) -> Any:
    cfg = Config.from_env()
    target = resolve_llm_target(
        cfg,
        base_url=base_url,
        model=model,
        agent_id=spec.id,
        stage_id=stage_id,
        profile=cfg.agent_profile,
    )
    effort = (
        cfg.llm_reasoning_effort.strip()
        or spec.reasoning_effort.strip()
        or ("none" if _is_local_ollama(target.base_url) else "")
    )
    if target.routed:
        try:
            return llm_factory(
                target.base_url,
                target.model,
                api_key=target.api_key,
                output_tokens=target.output_tokens,
                reasoning_effort=effort or None,
            )
        except TypeError:
            return llm_factory(
                target.base_url,
                target.model,
                api_key=target.api_key,
                output_tokens=target.output_tokens,
            )
    if effort:
        try:
            return llm_factory(target.base_url, target.model, reasoning_effort=effort)
        except TypeError:
            return llm_factory(target.base_url, target.model)
    return llm_factory(target.base_url, target.model)


def _format_injected_inputs(stage: WorkflowStageSpec, stage_outputs: dict[str, str]) -> str:
    blocks: list[str] = []
    for key in stage.inject_inputs:
        value = stage_outputs.get(key)
        if not value:
            continue
        if key == "review_notes":
            blocks.append("第一阶段提取的要点：\n" + value)
        else:
            blocks.append(f"前置阶段【{key}】输出：\n" + value)
    return "\n\n".join(blocks)


def create_workflow_agent_graph(
    spec: AgentSpec,
    *,
    base_url: str = "http://localhost:11434/v1",
    model: str = "qwen3.5:4b",
    llm_factory: Callable[..., Any] = create_llm,
):
    """根据声明式 AgentSpec 动态编译多阶段 LangGraph 工作流。"""
    if not spec.stages:
        raise ValueError(f"Agent {spec.id} 未定义可执行阶段")

    stage_llms: dict[str, Any] = {}
    stage_prompts: dict[str, str] = {}
    for stage in spec.stages:
        stage_llms[stage.id] = _build_stage_llm(
            spec, stage.id, base_url=base_url, model=model, llm_factory=llm_factory
        )
        stage_prompts[stage.id] = load_agent_prompt(spec, stage)

    final_stage = spec.stages[-1]

    def make_stage_node(stage: WorkflowStageSpec, step_index: int):
        llm = stage_llms[stage.id]
        base_prompt = stage_prompts[stage.id]

        async def run_stage(state: AgentState):
            outputs = dict(state.stage_outputs)
            if state.review_notes and "review_notes" not in outputs:
                outputs["review_notes"] = state.review_notes

            prompt = base_prompt
            injected = _format_injected_inputs(stage, outputs)
            if injected:
                prompt = f"{prompt}\n\n{injected}"

            messages, removed = fit_messages(
                state.messages,
                extra_prompt_bytes=len(prompt.encode("utf-8")),
                tools=[],
            )
            response = await llm.ainvoke([SystemMessage(content=prompt), *messages])
            if response.response_metadata.get("finish_reason") == "length":
                raise ContextLimitError(
                    f"{spec.label}在阶段“{stage.label}”达到输出上限，请缩小内容或调整 OUTPUT_TOKENS。"
                )
            if (
                response.tool_calls
                or not isinstance(response.content, str)
                or not response.content.strip()
            ):
                raise ValueError(f"{spec.label}在阶段“{stage.label}”未能生成有效内容")

            content = response.content
            outputs[stage.save_as] = content
            update: dict[str, Any] = {
                "stage_outputs": outputs,
                "current_step": step_index,
                "agent_step": stage.label,
                "warnings": (
                    ["较早的对话已从本次模型上下文中移除，历史记录仍保留。"] if removed else []
                ),
            }
            if stage.save_as == "review_notes":
                update["review_notes"] = content
            if stage.final:
                update["final_answer"] = content
            return update

        return run_stage

    async def pre_verify_node(state: AgentState):
        user_text = _latest_user_text(state)
        pre_results = run_pre_verifiers(spec.verifiers.pre_final, user_text)
        outputs = dict(state.stage_outputs)
        for key, result in pre_results.items():
            if result.get("note"):
                outputs[key] = str(result["note"])
        summary_note = next(
            (str(item["note"]) for item in pre_results.values() if item.get("mismatch")),
            "完成确定性前置核验",
        )
        return {
            "stage_outputs": outputs,
            "agent_step": f"确定性核验：{summary_note[:48]}",
            "verification": {
                "passed": True,
                "pre_checks": pre_results,
                "checks": [],
                "issues": [],
                "revisions": state.revision_count,
            },
        }

    async def post_verify_node(state: AgentState):
        pre_results = (state.verification or {}).get("pre_checks") or {}
        report = run_post_verifiers(
            spec.verifiers.post_final,
            answer=state.final_answer or "",
            pre_results=pre_results,
            required_sections=spec.verifiers.required_sections,
            tool_results=state.tool_results,
        )
        verification = {
            "passed": report["passed"],
            "pre_checks": pre_results,
            "checks": report["checks"],
            "issues": report["issues"],
            "revisions": state.revision_count,
        }
        status_text = (
            "确定性核验通过"
            if report["passed"]
            else f"确定性核验发现 {len(report['issues'])} 项待修正"
        )
        warnings: list[str] = []
        if not report["passed"] and state.revision_count >= spec.verifiers.max_revisions:
            warnings.append("部分确定性核验未完全满足，请人工复核关键章节与数字。")
        return {
            "verification": verification,
            "agent_step": status_text,
            "warnings": warnings,
        }

    async def revise_node(state: AgentState):
        llm = stage_llms[final_stage.id]
        issues = (state.verification or {}).get("issues") or []
        issue_lines = "\n".join(f"- {issue}" for issue in issues)
        injected = _format_injected_inputs(final_stage, state.stage_outputs)
        prompt = (
            f"{REVISE_PROMPT_PREFIX}\n{issue_lines}\n\n"
            f"原审阅要求：\n{stage_prompts[final_stage.id]}\n\n"
            f"{(injected + chr(10) + chr(10)) if injected else ''}"
            f"待修正的上一版回答：\n{state.final_answer or ''}"
        )
        messages, removed = fit_messages(
            state.messages,
            extra_prompt_bytes=len(prompt.encode("utf-8")),
            tools=[],
        )
        response = await llm.ainvoke([SystemMessage(content=prompt), *messages])
        if response.response_metadata.get("finish_reason") == "length":
            raise ContextLimitError(
                f"{spec.label}在自动修正阶段达到输出上限，请缩小内容或调整 OUTPUT_TOKENS。"
            )
        if (
            response.tool_calls
            or not isinstance(response.content, str)
            or not response.content.strip()
        ):
            raise ValueError(f"{spec.label}在自动修正阶段未能生成有效内容")
        return {
            "final_answer": response.content,
            "revision_count": state.revision_count + 1,
            "current_step": state.current_step + 1,
            "agent_step": f"自动修正第 {state.revision_count + 1} 轮：补齐核验缺失项",
            "warnings": (
                ["较早的对话已从本次模型上下文中移除，历史记录仍保留。"] if removed else []
            ),
        }

    def route_after_post_verify(state: AgentState) -> str:
        verification = state.verification or {}
        if not verification.get("passed") and state.revision_count < spec.verifiers.max_revisions:
            return "revise"
        return END

    workflow = StateGraph(AgentState)
    node_order: list[str] = []
    for index, stage in enumerate(spec.stages, start=1):
        if stage.final and spec.verifiers.pre_final:
            workflow.add_node("pre_verify", pre_verify_node)
            node_order.append("pre_verify")
        node_name = f"stage_{stage.id}"
        workflow.add_node(node_name, make_stage_node(stage, index))
        node_order.append(node_name)

    workflow.set_entry_point(node_order[0])
    for prev_node, next_node in zip(node_order, node_order[1:], strict=False):
        workflow.add_edge(prev_node, next_node)

    if spec.verifiers.post_final:
        workflow.add_node("post_verify", post_verify_node)
        workflow.add_edge(node_order[-1], "post_verify")
        if spec.verifiers.max_revisions > 0:
            workflow.add_node("revise", revise_node)
            workflow.add_conditional_edges(
                "post_verify",
                route_after_post_verify,
                {"revise": "revise", END: END},
            )
            workflow.add_edge("revise", "post_verify")
        else:
            workflow.add_edge("post_verify", END)
    else:
        workflow.add_edge(node_order[-1], END)

    return workflow.compile()
