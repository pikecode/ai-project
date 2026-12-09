# 第04课：声明式 Skill 任务规范

核对日期：2026-12-09。前置课程：[第02课](02-full-tool-call.md)。建议学习时长：30 分钟。

## 本课目标与场景

当平台需要支持“AI 产品立项尽调”“项目调研”等多种任务方法时，如果每增加一种流程都去修改 API 参数类型、节点工具白名单和前端下拉框，很快就会变成难以维护的硬编码分支。

本课对照真实实现，学习如何把“任务方法、参考材料、工具权限和前端元信息”收口到声明式 Skill 目录中。学完后应能回答：
1. Skill 目录由哪些文件组成，程序如何自动发现它们？
2. Skill 改变了系统的哪三件事（提示词、工具白名单、上下文预算）？
3. 为什么清单里的文件路径必须做越界校验？

## 对照真实代码

打开 [skills.py](../../src/agent/skills.py)，搜索 `discover_skills`、`_load_skill_spec`、`_safe_skill_file` 和 `list_modes`。同时查看内置目录 [skills/ai-product-due-diligence/](../../skills/ai-product-due-diligence) 与 [skills/project-research/](../../skills/project-research)。

核心协作链路：

1. **目录发现**：`discover_skills` 扫描 `agent-platform/skills/` 下包含 `SKILL.md` 的子目录，自动解析 `SKILL.md` 顶部 frontmatter 与可选 `skill.json`。
2. **安全加载**：`_safe_skill_file` 用 `Path.resolve()` 和 `is_relative_to(root)` 确认清单中 `files` 指向的文件都在当前 Skill 目录内，拒绝 `../` 路径穿越。
3. **统一驱动前后端**：
   - 后端 [main.py](../../src/api/main.py) 的 `validate_mode` 按注册表动态校验 `skill_id`（未知返回 `422`），`/modes` 接口向前端提供名称、说明、示例问题与当前生效模型。
   - [nodes.py](../../src/agent/nodes.py) 的 `plan_node` 与 `execute_node` 从 `get_skill(state.skill_id)` 读取 `allowed_tools`，并把 `skill_context` 的 UTF-8 字节数计入 `fit_messages` 上下文预算，同时在 `AGENT_PROFILE=knowledge` 下自动以 `SYSTEM_PROMPT` 覆盖知识库约束，避免提示词冲突。

## 设计比较

- **方案一：在 Python 代码里写死 `Literal` 和字典映射**。适合只有 1 个实验性 Skill 时快速验证（YAGNI）。
- **方案二：目录 + 可选 `skill.json` 声明式发现（项目采用）**。新增一个 Skill 只需放入目录，不改后端路由和前端下拉框代码（开放封闭原则 SOLID、消除多处重复 DRY），同时通过最小 JSON 清单保持结构简单（KISS），不引入复杂的插件热加载框架。

## 先预测，再实践

在 `agent-platform/` 下运行以下练习。它只读取临时目录中的测试 Skill，不修改仓库里的任何文件，也不调用模型。

运行前先预测：无 `skill.json` 时 `files` 和 `allowed_tools` 分别会是什么？当清单里写入 `../secret.txt` 时会发生什么？

```bash
.venv/bin/python - <<'PY'
import json
import tempfile
from pathlib import Path
from src.agent.skills import discover_skills

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    good = root / "mini-check"
    (good / "references").mkdir(parents=True)
    (good / "SKILL.md").write_text("---\ndescription: 最小核对流程\n---\n# 核对助手\n步骤1", encoding="utf-8")
    (good / "references" / "checklist.md").write_text("检查项A", encoding="utf-8")

    found = discover_skills(root)
    spec = found["mini-check"]
    print("discovered:", spec.label, spec.files, spec.allowed_tools)

    bad = root / "bad-skill"
    bad.mkdir()
    (bad / "SKILL.md").write_text("# 越界示例", encoding="utf-8")
    (bad / "skill.json").write_text(json.dumps({"files": ["../outside.txt"]}), encoding="utf-8")
    try:
        discover_skills(root)
    except ValueError as exc:
        print("blocked:", exc)
PY
```

<details>
<summary>实践后查看参考结果与解释</summary>

- `discovered: 核对助手 ('SKILL.md', 'references/checklist.md') ('web_search',)`：未提供 `skill.json` 时，自动从 `# 标题` 提取名称、从 `SKILL.md` + `references/*.md` + `assets/*.md` 收集文件，默认仅开放只读 `web_search`。
- `blocked: Skill 文件路径越界：../outside.txt`：`_safe_skill_file` 解析真实路径后发现超出当前 Skill 目录范围，直接抛出 `ValueError` 拦截。

</details>

## 独立练习

1. 在临时目录中新增一份 `skill.json`，把 `allowed_tools` 设为 `[]`（不允许任何工具），预测并验证 `discover_skills` 的输出。
2. 对照 [test_skills.py](../../tests/test_skills.py) 中的 `test_skill_allowed_tools_from_manifest_enforced_in_plan_and_execute`，说明如果一个 Skill 声明 `allowed_tools: ["weather"]`，模型却尝试调用 `web_search`，会在哪个函数里被拦住？

## 验收与复习

完成标准：能解释 Skill（声明式任务规范 + 提示词 + 工具白名单）与专用 Agent（独立多阶段执行图，如 [quote_review.py](../../src/agent/quote_review.py)）的区别，并能独立写出一个最小可用的 Skill 目录结构。练习后更新 [学习记录](PROGRESS.md)。
