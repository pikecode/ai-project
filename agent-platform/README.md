# Agent Platform

**本地优先、证据可溯源、能力可声明、执行可控**的轻量级 AI Agent 平台：Go 提供嵌入式页面与安全反向代理，FastAPI 提供后端接口与持久化会话，LangGraph 驱动通用工具调用图与声明式多阶段工作流引擎。本地稳定版默认运行 Qwen3.5 4B 与独立隔离的 Ollama 0.40.6，不覆盖系统已有安装。

## 架构总览

```mermaid
flowchart LR
    UI["浏览器工作台<br/>纯 DOM Markdown / 知识库双栏 / 能力目录 / 审批卡片"] --> Go["Go 反向代理 (:8653)<br/>白名单路由 / BasicAuth / CSRF 校验"]
    Go --> API["FastAPI 后端 (:8000)<br/>SSE 流式 / 审批恢复 / 知识库 / 热重载"]
    API --> General["通用 ReAct 执行图<br/>自动 Skill 路由 + 渐进式加载 + 高风险审批"]
    API --> Workflow["声明式多阶段 Workflow 引擎<br/>阶段工具 + 人工检查点 + 确定性 Verifier"]
    General --> Tools["工具层<br/>混合检索 / PDF·Word·Excel / 真联网·网页抓取 / 只读 MCP"]
    Workflow --> Tools
    General --> LLM["本地 Ollama / 页面模型预设 / MODE_LLM_ROUTES"]
    Workflow --> LLM
```

## 核心能力一览

| 维度 | 能力说明 |
| --- | --- |
| **声明式多阶段 Agent** | 内置 `quote-review`（报价审阅）、`contract-review`（合同/协议审阅）、`deep-research`（深度调研）；支持按阶段独立配置提示词、工具白名单、人工检查点与模型路由 |
| **确定性 Verifier 自检** | `quote_arithmetic`（Python `Decimal` 精确验算分项金额）、`required_sections`、`citation_integrity`（`[KB-xxxx]` 校验）、`url_citation_integrity`（拦截编造 URL），不通过自动修正 |
| **声明式 Skill 与工作台** | 内置 `ai-product-due-diligence` 与 `project-research`；支持触发词自动路由、`progressive` 渐进式披露（节省 50%+ 上下文），以及在「能力目录」直接新建/编辑/复制内置模板的**页面化自定义 Skill**（隔离存储在 `var/custom_skills/`） |
| **页面级模型切换** | 顶部「模型」选择器与「能力目录」支持一键配置和切换本地默认与 DeepSeek / OpenAI / Kimi / 本地大模型，提供连通测试；密钥仅存 `0600` 权限本地文件且接口绝不回显 |
| **可控跨会话长期记忆** | 在「能力目录」显式管理个人背景、输出偏好、业务口径与红线约束，支持逐条启停与 UTF-8 字节上限裁剪注入（不覆盖 RAG/工具事实），并在 Trace 中展示命中条数 |
| **Human-in-the-Loop** | `write_file`/`send_email`/`http_request` 高风险调用前与 Workflow 规划检查点自动暂停，浏览器内联卡片支持核对参数、补充方向或拒绝取消 |
| **真联网 & 网页阅读** | `web_search` 支持 Tavily / 博查 / Serper / SearXNG，无 Key 默认 Bing RSS + Wikipedia；`web_fetch` 内置严格公网 DNS/重定向防 SSRF 校验；对话输入框提供「联网搜索」开关 |
| **办公文档与混合 RAG** | 对话附件与知识库导入均支持 **PDF、Word (`.docx`)、Excel (`.xlsx`)、Markdown、TXT**；本地 BM25 + FAISS RRF 混合检索，双库隔离（日常/测试），文件分组与旧版原子替换 |
| **可观测、MCP 与热重载** | 折叠 Trace 面板展示模型、耗时、步骤、工具得分、记忆条数、核验状态与审批记录；「能力目录」展示外部只读 MCP 工具状态并支持一键热重载无需重启 |

## 环境要求

- Python 3.11 或更高版本（本地稳定版已在 Apple Silicon macOS 与 Python 3.14 上验收）。
- Go 1.21 或更高版本；Node.js 20+（运行前端单测）。
- 首次安装和模型下载需要网络及充足磁盘空间。
- 配置参考 `.env.example`。不要提交 `.env`、`.env.local`、密钥、数据库、上传资料或运行数据。

## 本地启动

已配置的本机可直接运行：

```bash
cd agent-platform
./start.sh start
./start.sh status
```

页面：`http://127.0.0.1:8653`。首次安装：

```bash
./start.sh setup       # 校验并安装应用专属 Ollama，创建虚拟环境和本地配置
./start.sh model       # 下载模型并核对固定摘要
# 如需导入旧数据，在首次 start 前执行；目标 var/ 必须不存在
./start.sh import --database agent.db --uploads uploads --knowledge data
./start.sh start
```

常用运维命令：

```bash
./start.sh stop        # 仅停止本脚本创建且身份匹配的进程
./start.sh logs        # 查看管理器、API、前端和模型日志末尾
./start.sh backup      # 服务停止后对 var/ 持久数据做一致性快照
```

- `var/agent.db`：SQLite 会话库；`var/uploads/`：上传附件；`var/knowledge/`：双库索引；`var/custom_skills/`：页面化自定义 Skill（权限 `700`/`600`）；`var/model_presets.json` 与 `var/user_memories.json`：模型预设与可控长期记忆（权限 `600`）；`var/logs/`：运行日志；`backups/`：快照备份。
- `.env.local`（权限 `600`）优先级最高且不入库，仅支持单行 `KEY=VALUE`。

## 5 分钟新增一个声明式 Skill 或多阶段 Agent

无需修改 Python 后端代码，放好配置文件后点击页面 **「能力目录 → 热重载配置」** 即可生效。

### 1. 新增声明式 Skill（页面创建或 `skills/<skill-id>/`）

- **零代码方式（推荐）**：打开页面 **「能力目录 → 声明式 Skill → 新建或编辑自定义 Skill」**，可直接选用内置模板（周报提炼、会议纪要、竞品对比）或一键「复制为自定义」已有内置 Skill，保存后立即可用并自动接入触发词路由。
- **源码目录方式**：在 `skills/my-skill/` 下放入 `SKILL.md` 与 `skill.json`，随后点击「热重载配置」：

```json
{
  "label": "我的调研 Skill",
  "description": "按固定调研清单输出结构化结论。",
  "example": "帮我调研一个细分工具方向",
  "disclosure": "progressive",
  "triggers": ["细分工具调研", "市场评估"],
  "allowed_tools": ["web_search", "web_fetch"],
  "files": ["SKILL.md", "references/checklist.md"]
}
```

### 2. 新增多阶段 Workflow Agent（`agents/<agent-id>/`）

在 `agents/my-agent/` 下放入 `agent.json` 与 `prompts/*.md`：

```json
{
  "label": "我的多阶段 Agent",
  "description": "先拆解确认，再联网取证并核验输出。",
  "example": "请分析这份材料",
  "allowed_tools": ["web_search", "web_fetch"],
  "reasoning_effort": "none",
  "stages": [
    {
      "id": "plan",
      "label": "第一阶段：制定计划",
      "prompt_file": "prompts/plan.md",
      "save_as": "plan_notes",
      "require_confirmation": true
    },
    {
      "id": "gather",
      "label": "第二阶段：联网取证",
      "prompt_file": "prompts/gather.md",
      "save_as": "evidence",
      "inject_inputs": ["plan_notes"],
      "allowed_tools": ["web_search", "web_fetch"],
      "max_tool_steps": 4
    },
    {
      "id": "report",
      "label": "第三阶段：生成报告",
      "prompt_file": "prompts/report.md",
      "save_as": "final_report",
      "inject_inputs": ["plan_notes", "evidence"],
      "final": true
    }
  ],
  "verifiers": {
    "pre_final": [],
    "post_final": ["required_sections", "url_citation_integrity"],
    "required_sections": ["核心结论", "关键发现", "风险与局限"],
    "max_revisions": 1
  }
}
```

### 3. 多模型路由、联网引擎与只读 MCP

- **页面级模型切换 & 路由**：日常可在「能力目录」添加 OpenAI 兼容模型预设并在对话顶栏一键切换；如需按模式/阶段精细路由，可在 `.env.local` 配置 `MODE_LLM_ROUTES`（支持 `agent:<id>:<stage_id>` > `agent:<id>` > `skill:<id>` > `profile:<profile>`，推荐通过 `api_key_env` 引用密钥变量，页面与接口绝不泄露密钥）。
- **商业搜索源**：默认 `WEB_SEARCH_PROVIDER=auto` 无 Key 使用 Bing RSS + Wikipedia；配置 `TAVILY_API_KEY`、`BOCHA_API_KEY`、`SERPER_API_KEY` 或 `SEARXNG_BASE_URL` 后自动切换。
- **只读 MCP**：通过 `MCP_SERVERS` 配置 stdio 服务，仅注册声明 `annotations.readOnlyHint == true` 的工具，并可在「能力目录」底部面板查看当前挂载状态。

## 安全与能力边界

- **文档上限**：PDF 最多读取 200 页 / 20 万字符（暂不支持扫描件 OCR）；Word/Excel 纯标准库解析，校验 ZIP 签名并内置 ZIP 炸弹防护（500 条目 / 25 MiB 解压上限）。
- **上下文与容错**：按 UTF-8 字节上界保守预算；工具结果按剩余预算动态裁剪，预算趋紧自动收起工具收敛作答；本地 Ollama 工具 XML 解析 500 错误自动重试与平滑降级。
- **权限与防注入**：文件访问限定在 `WORKSPACE_DIR` 且写入不覆盖；代码执行关闭；`web_fetch` 逐跳校验公网 DNS IP 防 SSRF；前端纯 DOM 渲染零 `innerHTML`。

## 开发、测试与量化评测

创建开发环境：

```bash
cd agent-platform
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
```

三层回归测试与量化 Eval（均在 `agent-platform/` 下执行）：

```bash
.venv/bin/pytest -q
.venv/bin/ruff check src tests scripts
.venv/bin/black --check src tests scripts
(cd frontend && go test -race -count=1 ./... && go vet ./...)
(cd frontend && node --test static/app.test.cjs)
.venv/bin/python scripts/evaluate.py --self-check
.venv/bin/python scripts/evaluate.py --eval-skills
```

端到端模型实测（使用临时数据库，不污染正式知识库）：

```bash
.venv/bin/python scripts/evaluate.py
.venv/bin/python scripts/evaluate.py --agent quote-review
.venv/bin/python scripts/evaluate.py --agent contract-review
```

## 文档与学习资料

- [部署、迁移与回退](docs/DEPLOYMENT.md) · [本地稳定版验收](docs/LOCAL_STABLE_ACCEPTANCE.md) · [恢复演练](docs/RESTORE_DRILL.md)
- [内部资料问答指南](docs/KNOWLEDGE_AGENT.md) · [资料导入说明](docs/KNOWLEDGE_IMPORT.md) · [两库验收](docs/KNOWLEDGE_LIBRARIES_ACCEPTANCE.md)
- [个人业务试用清单](docs/PERSONAL_TRIAL.md) · [结对学习 6 课教程路线](docs/tutorials/README.md)
