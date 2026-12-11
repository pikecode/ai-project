"""声明式多阶段 Agent 执行引擎（支持阶段内工具调用、人工检查点与确定性核验闭环）。"""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Callable
from typing import Any

from jsonschema import validate
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph

from src.agent.context import ContextLimitError, fit_messages
from src.agent.memory import build_memory_prompt
from src.agent.model_presets import resolve_preset_target
from src.agent.nodes import create_llm, is_tool_parse_error
from src.agent.skills import AgentSpec, WorkflowStageSpec, load_agent_prompt
from src.agent.state import AgentState
from src.agent.verifiers import run_post_verifiers, run_pre_verifiers
from src.config import Config, resolve_llm_target
from src.tools.base import registry
from src.tools.rag import get_knowledge_tool

REVISE_PROMPT_PREFIX = """你是质量自检修正节点。请保留原回答中准确、客观的内容，仅针对以下确定性核验指出的缺失或错误进行补充与修正，不要编造原文未提及的条款、数字、链接或服务："""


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


def _format_injected_inputs(
    stage: WorkflowStageSpec,
    stage_outputs: dict[str, str],
    checkpoint_feedback: str | None = None,
) -> str:
    blocks: list[str] = []
    for key in stage.inject_inputs:
        value = stage_outputs.get(key)
        if not value:
            continue
        if key == "review_notes":
            blocks.append("第一阶段提取的要点：\n" + value)
        else:
            blocks.append(f"前置阶段【{key}】输出：\n" + value)
    if checkpoint_feedback:
        blocks.append(f"用户在阶段检查点补充的重点与约束：\n{checkpoint_feedback}")
    return "\n\n".join(blocks)


async def _run_stage_tool_calls(
    tool_calls: list[dict],
    *,
    allowed: frozenset[str],
    knowledge_base: str,
) -> tuple[list[dict], list[ToolMessage]]:
    records: list[dict] = []
    messages: list[ToolMessage] = []
    max_bytes = max(512, Config.from_env().context_tokens // max(2, len(tool_calls)))
    for call in tool_calls:
        name = str(call.get("name") or "")
        call_id = str(call.get("id") or "")
        params = call.get("args") if isinstance(call.get("args"), dict) else {}
        tool = (
            get_knowledge_tool(knowledge_base) if name == "knowledge_search" else registry.get(name)
        )
        try:
            if name not in allowed:
                raise ValueError("当前阶段不允许调用此工具")
            if tool is None:
                raise ValueError(f"Tool '{name}' not found")
            schema = {**tool.parameters, "additionalProperties": False}
            validate(params, schema)
            async with asyncio.timeout(45):
                if inspect.iscoroutinefunction(tool.execute):
                    result = await tool.execute(**params)
                else:
                    result = await asyncio.to_thread(tool.execute, **params)
            if not isinstance(result, dict):
                raise TypeError("Tool returned an invalid result")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            result = {"success": False, "error": str(exc)[:500] or "Tool timed out"}

        records.append(
            {
                "tool": name,
                "success": bool(result.get("success")),
                "result": result,
                "error": result.get("error"),
            }
        )
        payload = {k: v for k, v in result.items() if k != "image_base64"}
        serialized = json.dumps(payload, ensure_ascii=False, default=str)
        if len(serialized.encode("utf-8")) > max_bytes:
            serialized = json.dumps(
                {"success": False, "error": "工具结果过大，请缩小检索范围或读取字符数。"},
                ensure_ascii=False,
            )
        messages.append(ToolMessage(content=serialized, tool_call_id=call_id, name=name))
    return records, messages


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
    preset_llms: dict[tuple[Any, str], Any] = {}
    for stage in spec.stages:
        stage_llms[stage.id] = _build_stage_llm(
            spec, stage.id, base_url=base_url, model=model, llm_factory=llm_factory
        )
        stage_prompts[stage.id] = load_agent_prompt(spec, stage)

    def select_stage_llm(stage_id: str, state: AgentState) -> Any:
        if state.model_preset_id and state.model_preset_id != "default":
            resolved = resolve_preset_target(state.model_preset_id, Config.from_env())
            if resolved is not None:
                target, effort = resolved
                effective_effort = effort or (
                    spec.reasoning_effort if _is_local_ollama(target.base_url) else ""
                )
                cache_key = (target, effective_effort)
                if cache_key not in preset_llms:
                    try:
                        preset_llms[cache_key] = llm_factory(
                            target.base_url,
                            target.model,
                            api_key=target.api_key,
                            output_tokens=target.output_tokens,
                            reasoning_effort=effective_effort or None,
                        )
                    except TypeError:
                        preset_llms[cache_key] = llm_factory(
                            target.base_url,
                            target.model,
                            api_key=target.api_key,
                            output_tokens=target.output_tokens,
                        )
                return preset_llms[cache_key]
        return stage_llms[stage_id]

    final_stage = spec.stages[-1]

    def make_stage_node(stage: WorkflowStageSpec, step_index: int):
        base_prompt = stage_prompts[stage.id]
        allowed_tools = frozenset(stage.allowed_tools)

        async def run_stage(state: AgentState):
            llm = select_stage_llm(stage.id, state)
            outputs = dict(state.stage_outputs)
            if state.review_notes and "review_notes" not in outputs:
                outputs["review_notes"] = state.review_notes

            prompt = base_prompt
            injected = _format_injected_inputs(stage, outputs, state.checkpoint_feedback)
            if injected:
                prompt = f"{prompt}\n\n{injected}"
            memories_used = 0
            if stage.final:
                memory_block, memories_used = build_memory_prompt()
                if memory_block:
                    prompt += memory_block

            if not allowed_tools:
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
                new_tool_results: list[dict] = []
                steps_used = max(state.current_step + 1, step_index)
            else:
                schemas = [
                    schema
                    for schema in registry.list_tools()
                    if schema["function"]["name"] in allowed_tools
                ]
                messages, removed = fit_messages(
                    state.messages,
                    extra_prompt_bytes=len(prompt.encode("utf-8")),
                    tools=schemas,
                )
                working = list(messages)
                new_tool_results = []
                stage_warnings: list[str] = []
                content = ""
                rounds = 0
                max_rounds = max(1, stage.max_tool_steps)
                tool_llm = llm.bind_tools(schemas) if schemas else llm
                for _ in range(max_rounds):
                    rounds += 1
                    try:
                        response = await tool_llm.ainvoke([SystemMessage(content=prompt), *working])
                    except Exception as exc:
                        if not schemas or not is_tool_parse_error(exc):
                            raise
                        retry_prompt = (
                            prompt
                            + "\n\n【格式提醒】上一轮工具调用格式解析失败，请每次仅调用 1 个工具并严格按参数格式输出。"
                        )
                        try:
                            response = await tool_llm.ainvoke(
                                [SystemMessage(content=retry_prompt), *working]
                            )
                        except Exception as retry_exc:
                            if not is_tool_parse_error(retry_exc):
                                raise
                            stage_warnings.append(
                                "本地模型工具调用格式解析异常，已基于已收集证据继续整理本阶段结果。"
                            )
                            break
                    if response.response_metadata.get("finish_reason") == "length":
                        raise ContextLimitError(
                            f"{spec.label}在阶段“{stage.label}”达到输出上限，请缩小内容或调整 OUTPUT_TOKENS。"
                        )
                    if getattr(response, "invalid_tool_calls", None):
                        stage_warnings.append(
                            "检测到无效工具参数，已结束本阶段检索并整理已有证据。"
                        )
                        break
                    if not response.tool_calls:
                        content = str(response.content or "").strip()
                        break
                    working.append(response)
                    records, tool_msgs = await _run_stage_tool_calls(
                        response.tool_calls,
                        allowed=allowed_tools,
                        knowledge_base=state.knowledge_base,
                    )
                    new_tool_results.extend(records)
                    working.extend(tool_msgs)
                if not content:
                    synth_prompt = (
                        prompt
                        + "\n\n请基于以上工具返回的全部真实结果整理本阶段的证据与来源链接摘要，不要再调用工具。"
                    )
                    final_resp = await llm.ainvoke([SystemMessage(content=synth_prompt), *working])
                    if final_resp.response_metadata.get("finish_reason") == "length":
                        raise ContextLimitError(
                            f"{spec.label}在阶段“{stage.label}”汇总达到输出上限，请缩小内容或调整 OUTPUT_TOKENS。"
                        )
                    content = str(final_resp.content or "").strip()
                    rounds += 1
                if not content:
                    raise ValueError(f"{spec.label}在阶段“{stage.label}”未能整理出有效证据")
                steps_used = max(state.current_step + rounds, step_index)

            outputs[stage.save_as] = content
            merged_tools = [*state.tool_results, *new_tool_results]
            warnings = ["较早的对话已从本次模型上下文中移除，历史记录仍保留。"] if removed else []
            if allowed_tools:
                warnings.extend(stage_warnings)
            update: dict[str, Any] = {
                "stage_outputs": outputs,
                "current_step": steps_used,
                "agent_step": stage.label,
                "resume_stage": None,
                "approval_decision": None,
                "warnings": warnings,
            }
            if new_tool_results:
                update["tool_results"] = merged_tools
            if memories_used:
                update["memories_used"] = memories_used
            if stage.save_as == "review_notes":
                update["review_notes"] = content
            if stage.final:
                update["final_answer"] = content
            return update

        return run_stage

    def make_checkpoint_node(stage: WorkflowStageSpec, next_node: str, next_label: str):
        async def checkpoint_node(state: AgentState):
            preview = str(state.stage_outputs.get(stage.save_as) or "").strip()
            return {
                "resume_stage": next_node,
                "should_continue": False,
                "agent_step": f"等待人工确认：{stage.label}",
                "pending_approval_calls": [
                    {
                        "id": f"checkpoint:{stage.id}",
                        "tool": "stage_confirmation",
                        "label": f"确认进入下一阶段（{next_label}）",
                        "parameters": {
                            "已完成阶段": stage.label,
                            "下一阶段": next_label,
                            "阶段产出预览": preview,
                        },
                    }
                ],
            }

        return checkpoint_node

    async def checkpoint_cancelled_node(state: AgentState):
        reason = f"（原因：{state.approval_reason}）" if state.approval_reason else ""
        return {
            "final_answer": f"已按您的选择取消后续阶段执行{reason}，未发起额外检索或外部操作。",
            "resume_stage": None,
            "approval_decision": None,
            "pending_approval_calls": [],
            "agent_step": "用户取消后续阶段执行",
        }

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
            warnings.append("部分确定性核验未完全满足，请人工复核关键章节、链接与数字。")
        return {
            "verification": verification,
            "agent_step": status_text,
            "warnings": warnings,
        }

    async def revise_node(state: AgentState):
        llm = select_stage_llm(final_stage.id, state)
        issues = (state.verification or {}).get("issues") or []
        issue_lines = "\n".join(f"- {issue}" for issue in issues)
        injected = _format_injected_inputs(
            final_stage, state.stage_outputs, state.checkpoint_feedback
        )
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
    # 先收集全部阶段节点与检查点映射，支持从任意检查点精确恢复。
    stage_node_names = [f"stage_{stage.id}" for stage in spec.stages]
    node_order: list[str] = []
    checkpoint_targets: dict[str, str] = {}

    for idx, stage in enumerate(spec.stages):
        if stage.final and spec.verifiers.pre_final:
            workflow.add_node("pre_verify", pre_verify_node)
            node_order.append("pre_verify")
        node_name = stage_node_names[idx]
        workflow.add_node(node_name, make_stage_node(stage, idx + 1))
        node_order.append(node_name)
        if stage.require_confirmation and idx + 1 < len(spec.stages):
            next_stage = spec.stages[idx + 1]
            next_node = (
                "pre_verify"
                if next_stage.final and spec.verifiers.pre_final
                else stage_node_names[idx + 1]
            )
            cp_name = f"checkpoint_{stage.id}"
            workflow.add_node(cp_name, make_checkpoint_node(stage, next_node, next_stage.label))
            checkpoint_targets[cp_name] = next_node
            node_order.append(cp_name)

    has_checkpoints = bool(checkpoint_targets)
    if has_checkpoints:
        workflow.add_node("checkpoint_cancelled", checkpoint_cancelled_node)
        workflow.add_edge("checkpoint_cancelled", END)
        resume_routes = {
            node_order[0]: node_order[0],
            "checkpoint_cancelled": "checkpoint_cancelled",
            **{target: target for target in checkpoint_targets.values()},
        }

        def route_entry(state: AgentState) -> str:
            if state.resume_stage:
                if state.approval_decision == "rejected":
                    return "checkpoint_cancelled"
                if state.resume_stage in resume_routes:
                    return state.resume_stage
            return node_order[0]

        workflow.add_conditional_edges(START, route_entry, resume_routes)
    else:
        workflow.set_entry_point(node_order[0])

    for prev_node, next_node in zip(node_order, node_order[1:], strict=False):
        if prev_node in checkpoint_targets:
            workflow.add_edge(prev_node, END)
        else:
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
