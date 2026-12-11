# AI Project · 本地优先 Skill & Agent 平台

本仓库实现了一套**本地优先、证据可溯源、能力可声明、执行可控**的轻量级 AI Agent 平台（应用源码与运行脚本位于 [`agent-platform/`](agent-platform/)）。

## 核心特性

- **声明式多阶段 Workflow Agent 引擎**：通过 `agents/<id>/agent.json` 编排多阶段流水线，支持阶段独立工具白名单、分阶段模型路由、人工确认检查点与确定性 Verifier 自动修正闭环；内置 **报价审阅**、**合同/协议审阅** 与 **深度调研** 三个专用 Agent。
- **渐进式披露 & 自动路由 Skill**：通过 `skills/<id>/` 声明任务指引与参考资料，支持普通对话触发词自动命中与 `read_skill_resource` 按需加载（降低 50%+ 上下文占用）。
- **Human-in-the-Loop 可控执行**：高风险工具（写文件、发邮件、外部 HTTP）执行前与多阶段规划检查点自动暂停，支持浏览器内联卡片核对参数、补充约束或拒绝取消。
- **多引擎真联网 & 防 SSRF 网页阅读**：支持 Tavily / 博查 / Serper / SearXNG，无 Key 默认 Bing RSS + Wikipedia；内置防内网 SSRF 的 `web_fetch` 网页正文提取与对话按需「联网搜索」开关。
- **多格式文档解析与混合检索知识库**：原生支持 **PDF、Word (`.docx`)、Excel (`.xlsx`)、Markdown 与 TXT** 的附件直审与知识库预览导入；采用 BM25 + FAISS RRF 混合检索、双库隔离（日常/测试）、按文件分组管理、版本原子替换与 `[KB-xxxx]` 原文页码溯源。
- **零 `innerHTML` 纯 DOM 产品级界面**：支持 Markdown 富文本渲染（标题、表格、代码块一键复制、任务清单）、自适应多行 Composer、深浅主题、NotebookLM 双栏知识库、能力目录热重载与执行 Trace 面板。

## 快速开始

```bash
cd agent-platform
./start.sh setup
./start.sh model
./start.sh start
```

启动后访问 `http://127.0.0.1:8653`。完整架构说明、扩展指南、环境变量与验证命令请查看 [应用 README](agent-platform/README.md)。

## 项目目录

- `agent-platform/src/agent/`：LangGraph 执行图、声明式注册表、多阶段 Workflow 引擎、确定性核验器与审批策略。
- `agent-platform/src/api/`：FastAPI 对话、审批恢复、知识库预览/导入/管理与能力热重载接口。
- `agent-platform/src/tools/`：联网搜索、防 SSRF 网页抓取、PDF/Word/Excel 解析、混合检索、只读 MCP 客户端与 Skill 资源读取工具。
- `agent-platform/skills/`：声明式 Skill 目录（`ai-product-due-diligence`、`project-research`）。
- `agent-platform/agents/`：声明式多阶段 Agent 目录（`quote-review`、`contract-review`、`deep-research`）。
- `agent-platform/frontend/`：Go 反向代理与嵌入式静态前端资源。
- `agent-platform/tests/` & `agent-platform/scripts/`：三层回归测试与量化 Eval 基准。
- `agent-platform/docs/`：部署、使用、验收与 6 课结对教程。

运行数据库、上传内容、知识库、环境变量文件和日志均为本地数据，禁止提交到 Git。分支与提交约定见 [AGENTS.md](AGENTS.md)。
