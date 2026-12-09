# Repository Guidelines

## 项目结构与模块组织

主要应用位于 `agent-platform/`：

- `src/agent/`：LangGraph 智能体状态、节点、声明式 Skill/Agent 模式注册表、上下文预算与执行图。
- `src/api/`：FastAPI 接口、知识库预览/导入/列表/删除接口和流式响应；`src/models/`：数据库访问。
- `src/tools/`：SQL、邮件、文件、混合检索（BM25 + FAISS）、只读 MCP 客户端等工具；优先复用已有实现。
- `skills/`：声明式本地 Skill 目录（含 `SKILL.md` 与可选 `skill.json`）。
- `frontend/`：Go 反向代理（`main.go`）及嵌入静态资源（`templates/index.html`、`static/app.js`、`static/style.css`）。
- `scripts/`：本地运行时管理（`local.py`）、自动化验收（`evaluate.py`）与数据库脚本；`docs/`：部署、验收与结对教程文档。
- `var/`、`backups/`、`data/`、`uploads/`、`frontend/uploads/`：本地运行数据、备份与上传文件，禁止作为源码提交。

## 构建、测试与本地开发

除特别说明外，先执行 `cd agent-platform`。Python 要求 3.11 以上，Go 模块声明版本为 1.21。

- `python3 -m venv .venv && source .venv/bin/activate`：创建并激活虚拟环境。
- `pip install -e '.[dev]'`：安装应用及测试、格式化工具。
- `./start.sh`：准备 Ollama 模型并启动后端与前端；脚本可能下载模型并安装依赖。
- `python -m uvicorn src.api.main:app --reload --port 8000`：单独启动开发 API。
- `cd frontend && go run main.go`：单独启动前端。
- `cd frontend && go build ./...`：检查 Go 构建。

API 文档位于 `http://localhost:8000/docs`；启动脚本标示前端端口为 8653，Compose 配置使用 8080。

## 编码风格与命名

Python 使用四空格缩进、`snake_case` 函数与模块名、`PascalCase` 类名。Black 和 Ruff 均配置为 100 字符行宽、Python 3.11 目标版本。提交前运行 `black --check src tests scripts` 和 `ruff check src tests scripts`；需要格式化时运行 `black src tests scripts`。Go 使用 `gofmt -w frontend/main.go frontend/main_test.go`，沿用现有命名与 JSON 字段约定。新增文档和注释使用中文，文件保存为 UTF-8，无 BOM。

保持修改范围最小；遵循 KISS、YAGNI、SOLID、DRY，复用已有模块边界，避免为假设需求添加抽象。

## 测试规范

仓库已建立 Python、Go 和前端 JS 三层回归测试：

- Python 测试位于 `tests/test_<模块>.py`，测试函数命名为 `test_<行为>`，使用 `pytest` 与 `pytest-asyncio`（在 `agent-platform/` 下运行 `.venv/bin/pytest`）；覆盖成功、失败与边界路径。
- Go 测试位于 `frontend/*_test.go`，执行 `go test -race ./...` 与 `go vet ./...`。
- 前端 JS 测试位于 `frontend/static/app.test.cjs`，执行 `node --test static/app.test.cjs`。
- 外部模型、邮件、HTTP 与外部 MCP 服务在单元测试中优先模拟或使用本地 Stub，避免真实发送或依赖在线服务。

## 提交与合并请求

### 分支管理

- `main` 是稳定主线，只保留可交付代码；日常开发不得直接提交或推送到 `main`。
- 每项任务从最新 `main` 新建一个短期分支，完成后通过 GitHub Pull Request 合并；合并后删除远端任务分支。
- 分支名使用 `<类型>/<简短英文主题>`：`feat/` 新功能、`fix/` 缺陷修复、`docs/` 文档、`refactor/` 重构、`test/` 测试、`chore/` 工程维护。例如 `fix/stream-response`。
- 分支只处理一个目标。开始前同步主线：`git switch main && git pull --ff-only`，再执行 `git switch -c feat/<主题>`。
- 提交信息使用 `<类型>: <中文简述>`，类型采用 `feat`、`fix`、`docs`、`refactor`、`test`、`chore`。例如 `fix: 修复流式响应`。
- 推送任务分支使用 `git push -u origin <分支名>`；PR 目标为 `main`。合并前检查改动范围、运行与改动相关的验证，并在 PR 描述中记录行为、验证结果和风险。
- 本地 `main` 更新使用 `git pull --ff-only`；不要对共享分支强推、重写历史或提交密钥、数据库、上传文件和运行状态。

仓库已建立 Git 历史。PR 描述需说明问题、修改行为、验证命令及结果；关联相关问题，界面变更附截图，配置或数据库变更注明迁移步骤。

## 安全与配置

参考 `.env.example` 配置环境变量；配置入口是 `src/config.py`，通过进程环境读取。不要假设启动脚本会自动加载 `.env`。禁止提交密钥、SMTP 凭据、用户上传内容或本地数据库。默认数据库为 SQLite；使用 PostgreSQL 时显式配置 `DATABASE_URL`。部署前替换 Compose 示例凭据，并核实端口暴露范围。
