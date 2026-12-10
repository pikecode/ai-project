# 第06课：可靠性排查、可观测性与带教

核对日期：2026-12-10。前置课程：[第01课](01-tool-registry.md) 至 [第05课](05-readonly-mcp.md)。建议学习时长：40 分钟。

## 本课目标与场景

把智能体代码跑通只是起点，真正决定平台能不能日常使用、以及你能不能指导别人的，是**出问题时能否在几分钟内定位到具体层次**，而不是盲目“改一下 Prompt 碰运气”。

学完后应能回答：
1. 一次问答结果不理想或报错时，如何按“入口/网络 → 检索/上下文预算 → 模型推理/引用校验”三层快速定位？
2. 平台提供的单轮 Trace（`build_chat_trace`）和自动化验收（`evaluate.py`）分别解决什么问题？
3. 带教其他人理解本项目时，如何避免“替对方做完”而确保对方真正建立排查心智？

## 对照真实代码

本课串联平台中 4 个关键可靠性模块，建议逐一对照阅读：

1. **单轮可观测 Trace**：打开 [main.py](../../src/api/main.py) 搜索 `build_chat_trace` 与 `summarize_tool_trace`。每次成功对话都会持久化脱敏 Trace（生效模型、是否独立路由、总耗时 `duration_ms`、步数、工具结果及混合检索的 `vector_score` / `lexical_score`），前端折叠面板直接展示，不再盲猜“到底搜没搜到、慢在哪一步”。
2. **保守上下文预算**：打开 [context.py](../../src/agent/context.py) 搜索 `input_budget` 与 `fit_messages`。预算按 UTF-8 字节上界计算，会扣除工具描述和 Skill/阶段提示词字节数，只丢弃完整旧轮次、绝不静默截断当前问题。
3. **机械引用防线**：打开 [nodes.py](../../src/agent/nodes.py) 搜索 `normalize_references` 与 `reference_error`。知识库模式下若模型编造不存在的 `KB-` 标识、链接或条款页码，最多触发一次自纠正，仍失败则明确报错拒绝落库。
4. **本地运行时与真实验收**：打开 [local.py](../../scripts/local.py) 和 [evaluate.py](../../scripts/evaluate.py)，关注非交互子进程 `stdin=subprocess.DEVNULL`、单次请求超时 `LLM_TIMEOUT`、以及本地 Qwen3.5 思考链控制 `LLM_REASONING_EFFORT`。

### 项目中的两个真实排障案例（复盘范本）

- **案例 A（本地守护进程启动即退出）**：非交互终端运行 `./start.sh start` 时，`var/logs/api.log` 出现 `Fatal Python error: init_sys_streams: Bad file descriptor`。根因不是 FastAPI 代码，而是 `local.py` 的 `Popen` 未显式传入 `stdin=subprocess.DEVNULL`。教训：**先看日志最后 20 行分清进程层还是业务层错误**。
- **案例 B（报价审阅两阶段频繁撞 120s 超时）**：真实验收中单题耗时 98–152 秒。按阶段时间拆解定位到并非网络卡顿，而是本地 Qwen3.5 4B 默认耗费大量隐藏 `reasoning` token；改用标准参数 `reasoning_effort="none"` 后，同一 4 题总耗时从 `473.97s` 降至 `77.41s`（提速 6.1 倍）且零超时。教训：**优化前先抓真实耗时拆分与最小对比实验，不用猜测替代测量**。

## 设计比较

- **方案一：出现答错或超时就直接拉长 Prompt 或盲目调大超时**。往往掩盖根因（例如检索根本没召回、或小模型在隐藏思考链里空转），还会让维护越来越脆弱。
- **方案二：先分层观测（Trace + 日志 + 最小复现脚本），再做最小针对性修复并补回归测试（项目采用）**。符合 KISS 与可验证工程原则：每一条防线都有对应单测（`test_context.py`、`test_chat.py`、`test_hybrid_retrieval.py`、`test_mcp.py`、`test_local.py`），确保修好的坑不再复发。

## 先预测，再实践

在 `agent-platform/` 下运行以下练习。它直接调用 `build_chat_trace`、`fit_messages` 和 `reference_error`，模拟三个常见线上故障现象（超预算、编造引用、检索得分观测），完全不触碰正式数据或外部服务。

运行前先预测 3 段输出分别会命中什么结论：

```bash
.venv/bin/python - <<'PY'
import json
from langchain_core.messages import HumanMessage, ToolMessage
from src.agent.context import ContextLimitError, fit_messages
from src.agent.nodes import reference_error
from src.agent.state import AgentState
from src.api.main import build_chat_trace

# 场景1：模拟当前单条问题超过上下文预算
try:
    fit_messages([HumanMessage(content="测试" * 5000)], extra_prompt_bytes=8000, tools=[])
    print("scene1: passed")
except ContextLimitError as exc:
    print("scene1 blocked:", exc)

# 场景2：模拟模型在回答中编造检索结果里没有的 KB 标识
tool_msg = ToolMessage(
    content=json.dumps({"success": True, "results": [{"source_id": "KB-1111111111111111", "content": "差旅住宿上限600元"}]}),
    tool_call_id="t1",
    name="knowledge_search",
)
print("scene2 error:", reference_error("住宿上限600元 [KB-9999999999999999]", [tool_msg]))

# 场景3：生成脱敏 Trace，检查大段正文是否会被复制到 Trace
trace = build_chat_trace(
    AgentState(messages=[], knowledge_base="test"),
    steps=2,
    duration_ms=850,
    tools=[{
        "tool": "knowledge_search",
        "success": True,
        "result": {
            "results": [{
                "source_id": "KB-1111111111111111",
                "content": "绝不应原样复制到Trace的大段正文",
                "score": 0.03,
                "vector_score": 0.78,
                "lexical_score": 3.5,
                "excerpted": False,
            }]
        },
    }],
    agent_steps=[],
    warnings=[],
)
print("scene3 trace hits:", trace["tools"][0]["hits"], "body_leaked:", "大段正文" in json.dumps(trace, ensure_ascii=False))
PY
```

<details>
<summary>实践后查看参考结果与解释</summary>

- `scene1 blocked: 当前问题或工具结果超出上下文预算，请缩小问题或文件范围。`（当总字节超限时明确拒答，绝不悄悄截断）。
- `scene2 error: 引用必须使用本次检索结果的source_id，不能省略或编造KB标识。`（`reference_error` 机械拦截编造的 `KB-9999...`）。
- `scene3 trace hits: [{'source_id': 'KB-1111111111111111', 'score': 0.03, 'vector_score': 0.78, 'lexical_score': 3.5, 'excerpted': False}] body_leaked: False`（Trace 只保留用于排查的得分与引用标识，不冗余复制原文，也不包含密钥）。

</details>

## 独立练习与带教清单

1. **故障定位练习**：假设用户反馈“我问了制度编号 `FIN-2026-09`，回答却说现有资料不足”。请按顺序写出你会检查的 3 件事（提示：当前知识库是否切错 `daily`/`test` → 展开 Trace 查看 `knowledge_search` 是否调用及 `lexical_score`/`vector_score` → 到知识库列表核对原文档是否已导入）。
2. **回归验证演练**：在 `agent-platform/` 依次跑通三层测试命令（`.venv/bin/pytest`、`cd frontend && go test -race ./... && node --test static/app.test.cjs`），观察失败与成功输出格式。
3. **带教复述检查清单（指导他人时使用）**：
   - 先问对方的预测，再一起运行命令；不把自己的 [学习记录](PROGRESS.md) 进度复制给新学习者；
   - 让对方用自己的话讲清楚“工具注册 → 校验执行 → 声明式 Skill → 只读 MCP → Trace 排障”五层分别挡住什么风险；
   - 当对方答偏时，用最小可运行的对比脚本（10–20 行局部代码）证明现象，而不是只给口头结论。

## 验收与复习

完成标准：能独立按三层排查法定位一次检索漏召回、超预算或超时问题，能看懂前端折叠 Trace 面板的各项字段含义，并能使用本套 6 课材料带一位新手完成第 01–02 课的结对练习。完成后更新 [学习记录](PROGRESS.md)。
