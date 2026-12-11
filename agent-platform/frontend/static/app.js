let currentKnowledgeBase = 'daily';
let currentSkill = null;
let currentAgent = null;
let currentModelPreset = 'default';
let modelPresets = [];
let pendingDeletePresetId = null;
let userMemories = [];
let viewRevision = 0;
let availableModes = {
    skills: [{
        id: 'ai-product-due-diligence',
        type: 'skill',
        label: 'AI 产品立项尽调 Skill',
        description: 'Skill 模式加载立项调研流程和参考资料，只开放联网搜索。',
        example: '评估一个面向自由职业者的 AI 报价工具，目标市场为中国大陆。请调研竞品、付费意愿和主要风险，并设计一周内可执行的验证实验。需要搜索并引用来源。',
    }],
    agents: [{
        id: 'quote-review',
        type: 'agent',
        label: 'AI 报价审阅 Agent',
        description: '专用两阶段 Agent：先拆解报价内容，再审阅范围、付款和风险，不调用外部工具。',
        example: '客户需求：制作一个 5 页企业官网，包含首页、产品页、关于我们、案例和联系页；客户提供文案，设计和开发由我完成，要求 3 周上线，预算 12000 元，包含“必要修改”。我的报价：UI 设计 3000 元，前端开发 5000 元，后台开发 6000 元，总计 12000 元，工期 3 周，验收后付款。请审阅报价范围、金额和风险，指出应补充的条款。',
    }],
};
function findMode(type, id) {
    const list = type === 'skill' ? availableModes.skills : type === 'agent' ? availableModes.agents : [];
    return list.find(item => item.id === id) || null;
}
function renderModeOptions() {
    const selector = document.getElementById('skill-mode');
    const selected = currentSkill ? 'skill:' + currentSkill : currentAgent ? 'agent:' + currentAgent : '';
    selector.replaceChildren();
    const defaultOption = document.createElement('option');
    defaultOption.value = '';
    defaultOption.textContent = '普通助手';
    selector.appendChild(defaultOption);
    for (const skill of availableModes.skills) {
        const option = document.createElement('option');
        option.value = 'skill:' + skill.id;
        option.textContent = skill.label || skill.id;
        selector.appendChild(option);
    }
    for (const agent of availableModes.agents) {
        const option = document.createElement('option');
        option.value = 'agent:' + agent.id;
        option.textContent = agent.label || agent.id;
        selector.appendChild(option);
    }
    selector.value = selected;
}
async function loadModes() {
    try {
        const data = await responseJSON(await fetch('/api/modes'));
        if (!Array.isArray(data.skills) || !Array.isArray(data.agents)) return;
        availableModes = {skills: data.skills, agents: data.agents};
        renderModeOptions();
        renderCapabilities();
    } catch (err) {
        // 保留默认模式选项，不阻塞基础聊天功能。
        renderCapabilities();
    }
}

function tryCapability(target) {
    if (typeof document.querySelectorAll === 'function') switchTab('chat');
    launchStarter(target);
}

function buildCapabilityBadge(text, extraClass = '') {
    const badge = document.createElement('span');
    badge.className = 'cap-badge' + (extraClass ? ' ' + extraClass : '');
    badge.textContent = text;
    return badge;
}

function renderCapabilities() {
    const agentHost = document.getElementById('agent-cards');
    const skillHost = document.getElementById('skill-cards');
    if (!agentHost || !skillHost) return;

    agentHost.replaceChildren();
    if (!availableModes.agents.length) {
        agentHost.textContent = '暂无已加载的多阶段 Agent。';
    } else {
        for (const agent of availableModes.agents) {
            const card = document.createElement('div');
            card.className = 'cap-card';

            const head = document.createElement('div');
            head.className = 'cap-card-head';
            const title = document.createElement('strong');
            title.textContent = agent.label || agent.id;
            const idBadge = buildCapabilityBadge('agent:' + agent.id, 'mono');
            head.appendChild(title);
            head.appendChild(idBadge);
            card.appendChild(head);

            const desc = document.createElement('p');
            desc.className = 'cap-desc';
            desc.textContent = agent.description || '';
            card.appendChild(desc);

            const metaRow = document.createElement('div');
            metaRow.className = 'cap-badges';
            if (agent.model) {
                metaRow.appendChild(buildCapabilityBadge((agent.routed_model ? '路由模型：' : '模型：') + agent.model, agent.routed_model ? 'accent' : ''));
            }
            if (Array.isArray(agent.stages) && agent.stages.length) {
                metaRow.appendChild(buildCapabilityBadge(agent.stages.length + ' 阶段流水线'));
            }
            if (Array.isArray(agent.verifiers) && agent.verifiers.length) {
                metaRow.appendChild(buildCapabilityBadge('核验：' + agent.verifiers.join(' / '), 'accent'));
            }
            if (typeof agent.max_revisions === 'number' && agent.max_revisions > 0) {
                metaRow.appendChild(buildCapabilityBadge('自动修正 ≤ ' + agent.max_revisions + ' 轮'));
            }
            card.appendChild(metaRow);

            if (Array.isArray(agent.stages) && agent.stages.length) {
                const flow = document.createElement('div');
                flow.className = 'cap-stage-flow';
                flow.textContent = '阶段：' + agent.stages.map(s => {
                    const tags = [];
                    if (s.require_confirmation) tags.push('人工确认');
                    if (Array.isArray(s.allowed_tools) && s.allowed_tools.length) tags.push(s.allowed_tools.join(', '));
                    return (s.label || s.id) + (tags.length ? ' [' + tags.join(' / ') + ']' : '');
                }).join(' → ');
                card.appendChild(flow);
            }

            const footer = document.createElement('div');
            footer.className = 'cap-footer';
            const tryBtn = document.createElement('button');
            tryBtn.type = 'button';
            tryBtn.className = 'primary-btn compact-btn';
            tryBtn.textContent = '立即试用';
            tryBtn.onclick = () => tryCapability('agent:' + agent.id);
            footer.appendChild(tryBtn);
            card.appendChild(footer);

            agentHost.appendChild(card);
        }
    }

    skillHost.replaceChildren();
    if (!availableModes.skills.length) {
        skillHost.textContent = '暂无已加载的声明式 Skill。';
    } else {
        for (const skill of availableModes.skills) {
            const card = document.createElement('div');
            card.className = 'cap-card';

            const head = document.createElement('div');
            head.className = 'cap-card-head';
            const title = document.createElement('strong');
            title.textContent = skill.label || skill.id;
            const idBadge = buildCapabilityBadge('skill:' + skill.id, 'mono');
            head.appendChild(title);
            head.appendChild(idBadge);
            card.appendChild(head);

            const desc = document.createElement('p');
            desc.className = 'cap-desc';
            desc.textContent = skill.description || '';
            card.appendChild(desc);

            const metaRow = document.createElement('div');
            metaRow.className = 'cap-badges';
            metaRow.appendChild(buildCapabilityBadge(skill.source === 'custom' ? '自定义 Skill' : '内置 Skill', skill.source === 'custom' ? 'accent' : ''));
            metaRow.appendChild(buildCapabilityBadge(skill.disclosure === 'progressive' ? '渐进式按需加载' : '全量预加载', skill.disclosure === 'progressive' ? 'accent' : ''));
            if (skill.model) {
                metaRow.appendChild(buildCapabilityBadge((skill.routed_model ? '路由模型：' : '模型：') + skill.model));
            }
            if (Array.isArray(skill.allowed_tools) && skill.allowed_tools.length) {
                metaRow.appendChild(buildCapabilityBadge('工具：' + skill.allowed_tools.join(', ')));
            }
            if (Array.isArray(skill.files) && skill.files.length) {
                metaRow.appendChild(buildCapabilityBadge(skill.files.length + ' 份指引/参考文档'));
            }
            card.appendChild(metaRow);

            if (Array.isArray(skill.triggers) && skill.triggers.length) {
                const triggers = document.createElement('div');
                triggers.className = 'cap-stage-flow';
                triggers.textContent = '自动触发词：' + skill.triggers.join(' · ');
                card.appendChild(triggers);
            }

            const footer = document.createElement('div');
            footer.className = 'cap-footer';
            if (skill.source === 'custom') {
                const editBtn = document.createElement('button');
                editBtn.type = 'button';
                editBtn.className = 'secondary-btn compact-btn';
                editBtn.textContent = '编辑';
                editBtn.onclick = () => editCustomSkill(skill.id);
                footer.appendChild(editBtn);

                const delBtn = document.createElement('button');
                delBtn.type = 'button';
                delBtn.className = 'danger-btn compact-btn';
                delBtn.textContent = '删除';
                delBtn.onclick = () => deleteCustomSkill(skill.id);
                footer.appendChild(delBtn);
            } else {
                const forkBtn = document.createElement('button');
                forkBtn.type = 'button';
                forkBtn.className = 'secondary-btn compact-btn';
                forkBtn.textContent = '复制为自定义';
                forkBtn.onclick = () => forkSkillToCustom(skill.id);
                footer.appendChild(forkBtn);
            }
            const tryBtn = document.createElement('button');
            tryBtn.type = 'button';
            tryBtn.className = 'primary-btn compact-btn';
            tryBtn.textContent = '立即试用';
            tryBtn.onclick = () => tryCapability('skill:' + skill.id);
            footer.appendChild(tryBtn);
            card.appendChild(footer);

            skillHost.appendChild(card);
        }
    }
}

function setCustomSkillStatus(text) {
    const el = document.getElementById('custom-skill-status');
    if (el) el.textContent = text || '';
}

function setCustomSkillTools(tools) {
    const set = new Set(Array.isArray(tools) ? tools : []);
    const map = [
        ['custom-skill-tool-knowledge', 'knowledge_search'],
        ['custom-skill-tool-web-search', 'web_search'],
        ['custom-skill-tool-web-fetch', 'web_fetch'],
    ];
    for (const [elId, toolName] of map) {
        const box = document.getElementById(elId);
        if (box) box.checked = set.has(toolName);
    }
}

function collectCustomSkillTools() {
    const tools = [];
    const map = [
        ['custom-skill-tool-knowledge', 'knowledge_search'],
        ['custom-skill-tool-web-search', 'web_search'],
        ['custom-skill-tool-web-fetch', 'web_fetch'],
    ];
    for (const [elId, toolName] of map) {
        const box = document.getElementById(elId);
        if (box && box.checked) tools.push(toolName);
    }
    return tools;
}

function resetCustomSkillForm() {
    for (const id of ['custom-skill-id', 'custom-skill-label', 'custom-skill-description', 'custom-skill-triggers', 'custom-skill-example', 'custom-skill-instructions']) {
        const el = document.getElementById(id);
        if (el) el.value = '';
    }
    setCustomSkillTools(['knowledge_search']);
    setCustomSkillStatus('');
}

function fillCustomSkillTemplate(key) {
    const templates = {
        weekly: {
            id: 'weekly-report',
            label: '周报提炼 Skill',
            description: '将零散工作记录提炼为结构化周报：成果、进展、风险与下周计划。',
            triggers: ['周报', '本周总结', '工作复盘'],
            example: '请把这些零散记录整理成一份给老板看的简洁周报：完成了报价审阅功能、修复了 2 个流式超时问题、下周准备做权限治理。',
            tools: ['knowledge_search'],
            instructions: '# 周报提炼 Skill\n\n## 目标\n将用户的零散事件整理成高信息密度的结构化中文周报。\n\n## 输出结构\n1. **本周核心成果**（量化优先，不超过 5 条）\n2. **进行中事项与进度**\n3. **风险与需要协调的支持**\n4. **下周重点计划（TOP 3）**\n\n## 约束\n- 严禁编造未提及的数据或指标；缺失数据请标注“待补充”。',
        },
        meeting: {
            id: 'meeting-notes',
            label: '会议纪要行动项 Skill',
            description: '从会议速记中提取决策结论、待办清单（负责人/截止时间）与遗留争议。',
            triggers: ['会议纪要', '行动项', '会议总结'],
            example: '请整理这段产品评审会议纪要，并列出清晰的负责人和截止时间表。',
            tools: ['knowledge_search'],
            instructions: '# 会议纪要行动项 Skill\n\n## 输出结构\n1. **会议核心结论**（不超过 5 条）\n2. **行动项表格**（事项 | 负责人 | 截止日期 | 验收标准）\n3. **未决问题与下次讨论议题**\n\n## 约束\n- 原文未明确负责人或日期时标注“待确认”，不得臆测。',
        },
        competitor: {
            id: 'competitor-card',
            label: '竞品对比卡片 Skill',
            description: '结合联网搜索与网页正文，快速生成竞品定位、核心能力、定价与差异化对比表。',
            triggers: ['竞品对比', '竞品卡片', '产品对比'],
            example: '请对比 Notion AI 与飞书知识问答在团队知识沉淀和定价上的核心差异，并标注信息来源。',
            tools: ['web_search', 'web_fetch'],
            instructions: '# 竞品对比卡片 Skill\n\n## 执行步骤\n1. 先调用 web_search 检索各产品的最新定位与公开定价。\n2. 如有必要，调用 web_fetch 核验关键官方页面。\n\n## 输出结构\n1. **核心差异对比表**（定位 / 目标客群 / 核心亮点 / 定价 / 短板）\n2. **关键机会与差异化建议**\n3. **参考来源**（仅列实际检索到的 URL）',
        },
    };
    const tpl = templates[key];
    if (!tpl) return;
    const setVal = (id, v) => {
        const el = document.getElementById(id);
        if (el) el.value = v;
    };
    setVal('custom-skill-id', tpl.id);
    setVal('custom-skill-label', tpl.label);
    setVal('custom-skill-description', tpl.description);
    setVal('custom-skill-triggers', tpl.triggers.join(', '));
    setVal('custom-skill-example', tpl.example);
    setVal('custom-skill-instructions', tpl.instructions);
    setCustomSkillTools(tpl.tools);
    const details = document.getElementById('skill-form-details');
    if (details) details.open = true;
    setCustomSkillStatus('已填入「' + tpl.label + '」模板，可按需修改后保存。');
}

async function loadSkillIntoEditor(skillId, {fork = false} = {}) {
    setCustomSkillStatus('正在读取 Skill 配置…');
    try {
        const data = await responseJSON(await fetch('/api/skills/' + encodeURIComponent(skillId)));
        const skill = data.skill;
        if (!skill) throw new Error('未获取到 Skill 详情');
        const setVal = (id, v) => {
            const el = document.getElementById(id);
            if (el) el.value = v || '';
        };
        setVal('custom-skill-id', fork ? skill.id + '-custom' : skill.id);
        setVal('custom-skill-label', fork ? (skill.label || skill.id) + '（自定义）' : (skill.label || skill.id));
        setVal('custom-skill-description', skill.description || '');
        setVal('custom-skill-triggers', Array.isArray(skill.triggers) ? skill.triggers.join(', ') : '');
        setVal('custom-skill-example', skill.example || '');
        setVal('custom-skill-instructions', skill.instructions || '');
        setCustomSkillTools(skill.allowed_tools || []);
        const details = document.getElementById('skill-form-details');
        if (details) details.open = true;
        setCustomSkillStatus(fork ? '已复制内置 Skill「' + skill.label + '」，修改标识与指令后保存即可创建自定义副本。' : '正在编辑自定义 Skill「' + skill.label + '」。');
    } catch (err) {
        setCustomSkillStatus('读取 Skill 失败：' + err.message);
    }
}

function editCustomSkill(skillId) {
    return loadSkillIntoEditor(skillId, {fork: false});
}

function forkSkillToCustom(skillId) {
    return loadSkillIntoEditor(skillId, {fork: true});
}

async function saveCustomSkill() {
    const id = (document.getElementById('custom-skill-id')?.value || '').trim().toLowerCase();
    const label = (document.getElementById('custom-skill-label')?.value || '').trim();
    const description = (document.getElementById('custom-skill-description')?.value || '').trim();
    const triggersRaw = (document.getElementById('custom-skill-triggers')?.value || '').trim();
    const example = (document.getElementById('custom-skill-example')?.value || '').trim();
    const instructions = (document.getElementById('custom-skill-instructions')?.value || '').trim();
    if (!id || !label || !description || !instructions) {
        setCustomSkillStatus('请完整填写 Skill 标识、名称、简介与核心指令。');
        return;
    }
    const triggers = triggersRaw
        ? triggersRaw.split(/[,，、;\n]+/).map(s => s.trim()).filter(Boolean)
        : [];
    const btn = document.getElementById('save-custom-skill-btn');
    if (btn) btn.disabled = true;
    setCustomSkillStatus('正在保存自定义 Skill…');
    try {
        const data = await responseJSON(await fetch('/api/skills/custom', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
                id,
                label,
                description,
                instructions,
                allowed_tools: collectCustomSkillTools(),
                triggers,
                example,
            }),
        }));
        if (data.modes && Array.isArray(data.modes.skills) && Array.isArray(data.modes.agents)) {
            availableModes = {skills: data.modes.skills, agents: data.modes.agents};
            renderModeOptions();
            renderCapabilities();
        }
        setCustomSkillStatus('已保存自定义 Skill：' + (data.skill?.label || id) + '（已在模式栏与能力目录生效）');
    } catch (err) {
        setCustomSkillStatus('保存失败：' + err.message);
    } finally {
        if (btn) btn.disabled = false;
    }
}

async function deleteCustomSkill(skillId) {
    setCustomSkillStatus('正在删除自定义 Skill…');
    try {
        const data = await responseJSON(await fetch('/api/skills/custom/' + encodeURIComponent(skillId), {
            method: 'DELETE',
        }));
        if (data.modes && Array.isArray(data.modes.skills) && Array.isArray(data.modes.agents)) {
            availableModes = {skills: data.modes.skills, agents: data.modes.agents};
            if (currentSkill === skillId) {
                currentSkill = null;
                const banner = document.getElementById('skill-banner');
                if (banner) banner.hidden = true;
                const desc = document.getElementById('mode-description');
                if (desc) desc.textContent = '';
            }
            renderModeOptions();
            renderCapabilities();
        }
        setCustomSkillStatus('已删除自定义 Skill：' + skillId);
    } catch (err) {
        setCustomSkillStatus('删除失败：' + err.message);
    }
}

async function reloadModes() {
    const status = document.getElementById('capabilities-status');
    const btn = document.getElementById('reload-modes-btn');
    if (btn) btn.disabled = true;
    if (status) status.textContent = '正在热重载…';
    try {
        const data = await responseJSON(await fetch('/api/modes/reload', {method: 'POST'}));
        if (Array.isArray(data.skills) && Array.isArray(data.agents)) {
            availableModes = {skills: data.skills, agents: data.agents};
            renderModeOptions();
            renderCapabilities();
        }
        if (status) status.textContent = '已热重载：' + (data.skills_count ?? availableModes.skills.length) + ' 个 Skill，' + (data.agents_count ?? availableModes.agents.length) + ' 个 Agent';
    } catch (err) {
        if (status) status.textContent = '热重载失败：' + err.message;
    } finally {
        if (btn) btn.disabled = false;
    }
}

function renderModelPresetOptions() {
    const selector = document.getElementById('model-preset');
    if (!selector) return;
    selector.replaceChildren();
    const list = modelPresets.length ? modelPresets : [{id: 'default', label: '本地默认'}];
    if (!list.some(item => item.id === currentModelPreset)) currentModelPreset = 'default';
    for (const item of list) {
        const option = document.createElement('option');
        option.value = item.id;
        option.textContent = item.label || item.id;
        selector.appendChild(option);
    }
    selector.value = currentModelPreset;
}

function switchModelPreset() {
    const selector = document.getElementById('model-preset');
    if (!selector) return;
    currentModelPreset = selector.value || 'default';
    const found = modelPresets.find(item => item.id === currentModelPreset);
    taskStatus(found ? '已切换对话模型：' + found.label : '');
    renderModelPresetCards();
}

function useModelPreset(id) {
    currentModelPreset = id || 'default';
    renderModelPresetOptions();
    renderModelPresetCards();
    if (typeof document.querySelectorAll === 'function') switchTab('chat');
    const found = modelPresets.find(item => item.id === currentModelPreset);
    taskStatus(found ? '已切换对话模型：' + found.label : '');
}

function fillPresetTemplate(vendor) {
    const templates = {
        deepseek: {id: 'deepseek-chat', label: 'DeepSeek V3', base_url: 'https://api.deepseek.com/v1', model: 'deepseek-chat', output_tokens: 4096},
        openai: {id: 'gpt-4-1-mini', label: 'OpenAI GPT-4.1 mini', base_url: 'https://api.openai.com/v1', model: 'gpt-4.1-mini', output_tokens: 4096},
        kimi: {id: 'moonshot-k2', label: 'Kimi K2', base_url: 'https://api.moonshot.cn/v1', model: 'kimi-k2-0711-preview', output_tokens: 4096},
        ollama: {id: 'ollama-14b', label: '本地 Ollama 14B', base_url: 'http://127.0.0.1:11435/v1', model: 'qwen3:14b', output_tokens: 2048},
    };
    const tpl = templates[vendor];
    if (!tpl) return;
    document.getElementById('preset-id').value = tpl.id;
    document.getElementById('preset-label').value = tpl.label;
    document.getElementById('preset-base-url').value = tpl.base_url;
    document.getElementById('preset-model').value = tpl.model;
    document.getElementById('preset-output-tokens').value = String(tpl.output_tokens);
    const keyInput = document.getElementById('preset-api-key');
    if (keyInput) {
        keyInput.value = '';
        if (typeof keyInput.focus === 'function') keyInput.focus();
    }
}

function renderModelPresetCards() {
    const host = document.getElementById('model-preset-cards');
    if (!host) return;
    host.replaceChildren();
    const list = modelPresets.length ? modelPresets : [{id: 'default', label: '本地默认', model: 'agent-platform-local:stable', is_local: true, builtin: true}];
    for (const preset of list) {
        const card = document.createElement('div');
        card.className = 'cap-card' + (preset.id === currentModelPreset ? ' active-preset' : '');

        const head = document.createElement('div');
        head.className = 'cap-card-head';
        const title = document.createElement('strong');
        title.textContent = preset.label || preset.id;
        head.appendChild(title);
        head.appendChild(buildCapabilityBadge(preset.id === currentModelPreset ? '当前使用' : preset.id, preset.id === currentModelPreset ? 'accent' : 'mono'));
        card.appendChild(head);

        const badges = document.createElement('div');
        badges.className = 'cap-badges';
        badges.appendChild(buildCapabilityBadge(preset.is_local ? '本地模型' : '外部兼容 API', preset.is_local ? '' : 'accent'));
        if (preset.model) badges.appendChild(buildCapabilityBadge('model: ' + preset.model, 'mono'));
        if (preset.output_tokens) badges.appendChild(buildCapabilityBadge('max_tokens ' + preset.output_tokens));
        if (preset.api_key_masked) badges.appendChild(buildCapabilityBadge('密钥 ' + preset.api_key_masked));
        card.appendChild(badges);

        if (preset.base_url) {
            const meta = document.createElement('div');
            meta.className = 'cap-stage-flow';
            meta.textContent = '接口地址：' + preset.base_url;
            card.appendChild(meta);
        }

        const testStatus = document.createElement('div');
        testStatus.className = 'status-note';
        card.appendChild(testStatus);

        const footer = document.createElement('div');
        footer.className = 'cap-footer preset-card-actions';

        const testBtn = document.createElement('button');
        testBtn.type = 'button';
        testBtn.className = 'secondary-btn compact-btn';
        testBtn.textContent = '测试连通';
        testBtn.onclick = () => testModelPreset(preset.id, testStatus, testBtn);
        footer.appendChild(testBtn);

        const useBtn = document.createElement('button');
        useBtn.type = 'button';
        useBtn.className = 'primary-btn compact-btn';
        useBtn.textContent = preset.id === currentModelPreset ? '使用中' : '切换使用';
        useBtn.disabled = preset.id === currentModelPreset;
        useBtn.onclick = () => useModelPreset(preset.id);
        footer.appendChild(useBtn);

        if (!preset.builtin) {
            if (pendingDeletePresetId === preset.id) {
                const confirmBtn = document.createElement('button');
                confirmBtn.type = 'button';
                confirmBtn.className = 'danger-btn compact-btn';
                confirmBtn.textContent = '确认删除';
                confirmBtn.onclick = () => deleteModelPreset(preset.id);
                const cancelBtn = document.createElement('button');
                cancelBtn.type = 'button';
                cancelBtn.className = 'secondary-btn compact-btn';
                cancelBtn.textContent = '取消';
                cancelBtn.onclick = () => { pendingDeletePresetId = null; renderModelPresetCards(); };
                footer.appendChild(confirmBtn);
                footer.appendChild(cancelBtn);
            } else {
                const delBtn = document.createElement('button');
                delBtn.type = 'button';
                delBtn.className = 'secondary-btn compact-btn';
                delBtn.textContent = '删除';
                delBtn.onclick = () => { pendingDeletePresetId = preset.id; renderModelPresetCards(); };
                footer.appendChild(delBtn);
            }
        }
        card.appendChild(footer);
        host.appendChild(card);
    }
}

async function loadModelPresets() {
    try {
        const data = await responseJSON(await fetch('/api/models/presets'));
        if (!Array.isArray(data.presets)) return;
        modelPresets = data.presets;
        renderModelPresetOptions();
        renderModelPresetCards();
    } catch (err) {
        renderModelPresetOptions();
        renderModelPresetCards();
    }
}

async function saveModelPreset() {
    const status = document.getElementById('model-preset-status');
    const btn = document.getElementById('save-preset-btn');
    const id = (document.getElementById('preset-id').value || '').trim().toLowerCase();
    const label = (document.getElementById('preset-label').value || '').trim();
    const base_url = (document.getElementById('preset-base-url').value || '').trim();
    const model = (document.getElementById('preset-model').value || '').trim();
    const api_key = (document.getElementById('preset-api-key').value || '').trim();
    const output_tokens = Number(document.getElementById('preset-output-tokens').value || 2048);
    if (!id || !label || !base_url || !model) {
        if (status) status.textContent = '请完整填写预设 ID、显示名称、接口地址与模型名称。';
        return;
    }
    if (btn) btn.disabled = true;
    if (status) status.textContent = '正在保存模型预设…';
    try {
        const data = await responseJSON(await fetch('/api/models/presets', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({id, label, base_url, model, api_key, output_tokens}),
        }));
        modelPresets = Array.isArray(data.presets) ? data.presets : modelPresets;
        document.getElementById('preset-api-key').value = '';
        renderModelPresetOptions();
        renderModelPresetCards();
        if (status) status.textContent = '已保存模型预设：' + label + '（可在顶栏“模型”下拉框直接切换）';
    } catch (err) {
        if (status) status.textContent = '保存失败：' + err.message;
    } finally {
        if (btn) btn.disabled = false;
    }
}

async function testModelPreset(id, statusEl, button) {
    if (button) button.disabled = true;
    if (statusEl) statusEl.textContent = '正在测试连接…';
    try {
        const data = await responseJSON(await fetch('/api/models/presets/' + encodeURIComponent(id) + '/test', {method: 'POST'}));
        if (statusEl) {
            statusEl.textContent = (data.ok ? '连通正常' : '连通失败') + '（' + (data.latency_ms || 0) + 'ms）：' + (data.detail || '');
        }
    } catch (err) {
        if (statusEl) statusEl.textContent = '测试失败：' + err.message;
    } finally {
        if (button) button.disabled = false;
    }
}

async function deleteModelPreset(id) {
    const status = document.getElementById('model-preset-status');
    try {
        const data = await responseJSON(await fetch('/api/models/presets/' + encodeURIComponent(id), {method: 'DELETE'}));
        pendingDeletePresetId = null;
        if (currentModelPreset === id) currentModelPreset = 'default';
        modelPresets = Array.isArray(data.presets) ? data.presets : [];
        renderModelPresetOptions();
        renderModelPresetCards();
        if (status) status.textContent = '已删除模型预设：' + id;
    } catch (err) {
        if (status) status.textContent = '删除失败：' + err.message;
    }
}

function renderMemories() {
    const host = document.getElementById('memory-list');
    if (!host) return;
    host.replaceChildren();
    if (!userMemories.length) {
        host.textContent = '暂无长期记忆。添加后将跨会话生效，且可随时停用或删除。';
        return;
    }
    for (const item of userMemories) {
        const row = document.createElement('div');
        row.className = 'memory-row' + (item.enabled ? '' : ' is-disabled');

        const main = document.createElement('div');
        main.className = 'memory-main';
        main.appendChild(buildCapabilityBadge(item.category_label || item.category, item.enabled ? 'accent' : ''));
        const text = document.createElement('span');
        text.className = 'memory-text';
        text.textContent = item.content || '';
        main.appendChild(text);

        const actions = document.createElement('div');
        actions.className = 'memory-actions';
        const toggleBtn = document.createElement('button');
        toggleBtn.type = 'button';
        toggleBtn.className = 'secondary-btn compact-btn';
        toggleBtn.textContent = item.enabled ? '停用' : '启用';
        toggleBtn.onclick = () => toggleMemory(item.id, !item.enabled);
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'secondary-btn compact-btn';
        delBtn.textContent = '删除';
        delBtn.onclick = () => removeMemory(item.id);
        actions.appendChild(toggleBtn);
        actions.appendChild(delBtn);

        row.appendChild(main);
        row.appendChild(actions);
        host.appendChild(row);
    }
}

async function loadMemories() {
    try {
        const data = await responseJSON(await fetch('/api/memories'));
        if (!Array.isArray(data.memories)) return;
        userMemories = data.memories;
        renderMemories();
    } catch (err) {
        renderMemories();
    }
}

async function createMemory() {
    const input = document.getElementById('memory-input');
    const category = document.getElementById('memory-category');
    const status = document.getElementById('memory-status');
    const content = (input ? input.value : '').trim();
    if (!content) {
        if (status) status.textContent = '请先输入要记住的偏好或背景内容。';
        return;
    }
    try {
        const data = await responseJSON(await fetch('/api/memories', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({content, category: category ? category.value : 'preference', enabled: true}),
        }));
        userMemories = Array.isArray(data.memories) ? data.memories : userMemories;
        if (input) input.value = '';
        renderMemories();
        if (status) status.textContent = '已保存长期记忆（跨会话立即生效）。';
    } catch (err) {
        if (status) status.textContent = '保存记忆失败：' + err.message;
    }
}

async function toggleMemory(id, enabled) {
    const status = document.getElementById('memory-status');
    try {
        const data = await responseJSON(await fetch('/api/memories/' + encodeURIComponent(id), {
            method: 'PATCH',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({enabled}),
        }));
        userMemories = Array.isArray(data.memories) ? data.memories : userMemories;
        renderMemories();
        if (status) status.textContent = enabled ? '已启用该条记忆。' : '已停用该条记忆（不会注入模型上下文）。';
    } catch (err) {
        if (status) status.textContent = '更新失败：' + err.message;
    }
}

async function removeMemory(id) {
    const status = document.getElementById('memory-status');
    try {
        const data = await responseJSON(await fetch('/api/memories/' + encodeURIComponent(id), {method: 'DELETE'}));
        userMemories = Array.isArray(data.memories) ? data.memories : [];
        renderMemories();
        if (status) status.textContent = '已删除该条长期记忆。';
    } catch (err) {
        if (status) status.textContent = '删除失败：' + err.message;
    }
}
function libraryURL(path, library = currentKnowledgeBase) {
    return library === 'daily' ? path : path + '?knowledge_base=' + library;
}
function modeURL(path) {
    const params = new URLSearchParams();
    if (currentSkill) params.set('skill_id', currentSkill);
    if (currentAgent) params.set('agent_id', currentAgent);
    const query = params.toString();
    return query ? path + (path.includes('?') ? '&' : '?') + query : path;
}
function switchKnowledgeBase() {
    const selector = document.getElementById('knowledge-base');
    if (isStreaming || isUploading || knowledgeBusy) {
        selector.value = currentKnowledgeBase;
        taskStatus('请等待当前任务完成后切换知识库。');
        return;
    }
    const next = selector.value;
    if (!['daily', 'test'].includes(next) || next === currentKnowledgeBase) return;
    currentKnowledgeBase = next;
    viewRevision++;
    closeSource();
    invalidateKnowledgePreview();
    pendingDeleteSourceId = null;
    pendingDeleteFilename = null;
    document.getElementById('knowledge-replace').checked = false;
    for (const id of ['message', 'knowledge-docs', 'knowledge-query', 'knowledge-title', 'knowledge-version', 'knowledge-file', 'fileInput']) document.getElementById(id).value = '';
    for (const id of ['search-results', 'knowledge-status', 'knowledge-sources-status', 'context-warning']) document.getElementById(id).textContent = '';
    const banner = document.getElementById('library-banner');
    banner.textContent = next === 'test' ? '测试知识库：用于演示与验收，资料和会话与日常库分开。' : '日常知识库：仅检索本库资料。';
    banner.className = 'library-banner ' + next;
    newChat();
    loadKnowledgeStats();
    loadKnowledgeSources();
}
function switchSkillMode() {
    const selector = document.getElementById('skill-mode');
    if (isStreaming || isUploading || knowledgeBusy) {
        selector.value = currentSkill ? 'skill:' + currentSkill : currentAgent ? 'agent:' + currentAgent : '';
        taskStatus('请等待当前任务完成后切换 Agent 模式。');
        return;
    }
    const [type, id] = selector.value.split(':', 2);
    const mode = selector.value ? findMode(type, id) : null;
    const nextSkill = mode && type === 'skill' ? mode.id : null;
    const nextAgent = mode && type === 'agent' ? mode.id : null;
    if (selector.value && !mode) return;
    if (nextSkill === currentSkill && nextAgent === currentAgent) return;
    currentSkill = nextSkill;
    currentAgent = nextAgent;
    const banner = document.getElementById('skill-banner');
    banner.hidden = !mode;
    const modelHint = mode && mode.routed_model && mode.model ? '（模型：' + mode.model + '）' : '';
    document.getElementById('mode-description').textContent = mode ? (mode.description || '') + modelHint : '';
    const exampleBtn = document.getElementById('fill-example-btn');
    if (exampleBtn) exampleBtn.hidden = !mode || !mode.example;
    const webBtn = document.getElementById('web-search-toggle');
    if (webBtn) webBtn.disabled = Boolean(currentAgent);
    newChat();
}
function fillSkillExample() {
    const mode = currentSkill ? findMode('skill', currentSkill) : currentAgent ? findMode('agent', currentAgent) : null;
    if (!mode || !mode.example) return;
    const input = document.getElementById('message');
    input.value = mode.example;
    autoResizeComposer();
    if (typeof input.focus === 'function') input.focus();
}
function launchStarter(target) {
    if (target === 'pdf') {
        const fileInput = document.getElementById('fileInput');
        if (fileInput && typeof fileInput.click === 'function') fileInput.click();
        return;
    }
    const selector = document.getElementById('skill-mode');
    selector.value = target;
    switchSkillMode();
    fillSkillExample();
}
function autoResizeComposer() {
    const input = document.getElementById('message');
    if (!input || !input.style) return;
    input.style.height = 'auto';
    if (typeof input.scrollHeight === 'number' && input.scrollHeight > 0) {
        input.style.height = Math.min(input.scrollHeight, 180) + 'px';
    }
}
let conversationFilter = '';
function filterConversations() {
    const box = document.getElementById('conversation-search');
    conversationFilter = (box ? box.value : '').trim().toLowerCase();
    renderConversations();
}
let currentConversationId = null;
let cachedConversations = [];
let editingConversationId = null;
let pendingDeleteConversationId = null;
let isStreaming = false;
let isUploading = false;
let selectedFileUrl = null;
let webSearchEnabled = false;
let activeController = null;

function toggleWebSearch() {
    if (currentAgent) return false;
    webSearchEnabled = !webSearchEnabled;
    const btn = document.getElementById('web-search-toggle');
    if (btn) {
        btn.className = webSearchEnabled ? 'composer-tool-btn active' : 'composer-tool-btn';
        if (typeof btn.setAttribute === 'function') btn.setAttribute('aria-pressed', String(webSearchEnabled));
    }
    taskStatus(webSearchEnabled ? '已开启联网搜索（支持搜索与网页阅读）' : '已关闭联网搜索');
    return webSearchEnabled;
}
let lastAttempt = null;

function formatDuration(ms) {
    if (typeof ms !== 'number' || Number.isNaN(ms)) return '';
    return ms >= 1000 ? (ms / 1000).toFixed(1) + 's' : ms + 'ms';
}

function appendTracePanel(element, trace) {
    if (!trace || typeof trace !== 'object') return;
    const details = document.createElement('details');
    details.className = 'trace-panel';
    const summary = document.createElement('summary');
    const toolCount = Array.isArray(trace.tools) ? trace.tools.length : 0;
    const parts = [
        '执行详情',
        trace.model || '',
        formatDuration(trace.duration_ms),
        trace.steps ? trace.steps + ' 步' : '',
        toolCount ? toolCount + ' 次工具' : '未调用工具',
        trace.auto_routed_skill ? '自动命中 ' + trace.auto_routed_skill : '',
        trace.verification ? (trace.verification.passed ? '核验通过' : '核验待复核') : '',
    ].filter(Boolean);
    summary.textContent = parts.join(' · ');
    details.appendChild(summary);

    const body = document.createElement('div');
    body.className = 'trace-body';

    const metaLine = document.createElement('div');
    metaLine.className = 'trace-row';
    metaLine.textContent = [
        '模式：' + (trace.mode || 'default'),
        '知识库：' + (trace.knowledge_base === 'test' ? '测试库' : '日常库'),
        trace.routed_model ? '模型路由：独立配置' : '模型路由：默认',
    ].join(' · ');
    body.appendChild(metaLine);

    if (trace.auto_routed_skill || trace.skill_disclosure) {
        const skillLine = document.createElement('div');
        skillLine.className = 'trace-row';
        const disclosureLabel = trace.skill_disclosure === 'progressive' ? '渐进式按需加载' : '全量预加载';
        skillLine.textContent = trace.auto_routed_skill
            ? '自动路由 Skill：' + trace.auto_routed_skill + '（' + disclosureLabel + '）'
            : 'Skill 加载策略：' + disclosureLabel;
        body.appendChild(skillLine);
    }

    if (Array.isArray(trace.agent_steps) && trace.agent_steps.length) {
        const stageLine = document.createElement('div');
        stageLine.className = 'trace-row';
        stageLine.textContent = '阶段：' + trace.agent_steps.join(' → ');
        body.appendChild(stageLine);
    }

    if (trace.verification && Array.isArray(trace.verification.checks) && trace.verification.checks.length) {
        const verifyLine = document.createElement('div');
        verifyLine.className = 'trace-row';
        const rev = trace.verification.revisions ? '（自动修正 ' + trace.verification.revisions + ' 轮）' : '';
        const items = trace.verification.checks.map(c => (c.passed ? '[通过] ' : '[未过] ') + (c.detail || c.name));
        verifyLine.textContent = '核验' + rev + '：' + items.join('；');
        body.appendChild(verifyLine);
    }

    if (trace.memories_used) {
        const memLine = document.createElement('div');
        memLine.className = 'trace-row';
        memLine.textContent = '长期记忆：已载入 ' + trace.memories_used + ' 条个人偏好/背景';
        body.appendChild(memLine);
    }

    if (Array.isArray(trace.approvals) && trace.approvals.length) {
        const approvalLine = document.createElement('div');
        approvalLine.className = 'trace-row';
        const items = trace.approvals.map(item => {
            const label = item.decision === 'approved' ? '已批准' : '已拒绝';
            return label + ' ' + (Array.isArray(item.tools) ? item.tools.join('、') : '');
        });
        approvalLine.textContent = '人工审批：' + items.join('；');
        body.appendChild(approvalLine);
    }

    if (Array.isArray(trace.tools) && trace.tools.length) {
        for (const tool of trace.tools) {
            const row = document.createElement('div');
            row.className = 'trace-row';
            const statusText = tool.success ? '成功' : '失败';
            const label = document.createElement('span');
            label.textContent = '工具 ' + (tool.tool || 'unknown') + '（' + statusText + (tool.error ? '：' + tool.error : '') + '）';
            row.appendChild(label);
            if (Array.isArray(tool.hits) && tool.hits.length) {
                for (const hit of tool.hits) {
                    const hitRow = document.createElement('div');
                    hitRow.className = 'trace-hit';
                    hitRow.appendChild(citationButton(hit.source_id));
                    const scores = document.createElement('span');
                    scores.textContent = ' 向量 ' + Number(hit.vector_score || 0).toFixed(2)
                        + ' · 词法 ' + Number(hit.lexical_score || 0).toFixed(2)
                        + (hit.excerpted ? ' · 片段' : '');
                    hitRow.appendChild(scores);
                    row.appendChild(hitRow);
                }
            }
            body.appendChild(row);
        }
    }

    details.appendChild(body);
    element.appendChild(details);
}

function exportFilename(trace = null) {
    const rawMode = (trace && trace.mode)
        ? String(trace.mode).replace(/^(?:agent|skill|profile):/, '')
        : currentAgent || currentSkill || 'assistant-reply';
    const prefix = rawMode.replace(/[^a-zA-Z0-9_-]/g, '-') || 'assistant-reply';
    const now = new Date();
    const pad = n => String(n).padStart(2, '0');
    const stamp = '' + now.getFullYear() + pad(now.getMonth() + 1) + pad(now.getDate())
        + '-' + pad(now.getHours()) + pad(now.getMinutes()) + pad(now.getSeconds());
    return prefix + '-' + stamp + '.md';
}

function buildMarkdownExport(text, trace = null) {
    const modeObj = currentAgent
        ? findMode('agent', currentAgent)
        : currentSkill
            ? findMode('skill', currentSkill)
            : null;
    const modeLabel = (modeObj && modeObj.label) || (trace && trace.mode) || '普通助手';
    const kb = (trace && trace.knowledge_base) || currentKnowledgeBase;
    const header = [
        '> 导出模式：' + modeLabel,
        '> 知识库：' + (kb === 'test' ? '测试知识库' : '日常知识库'),
        trace && trace.model ? '> 模型：' + trace.model + (typeof trace.duration_ms === 'number' ? '（' + formatDuration(trace.duration_ms) + '）' : '') : '',
        '> 导出时间：' + new Date().toISOString(),
    ].filter(Boolean).join('\n');
    return header + '\n\n' + text + '\n';
}

async function copyMessageText(text, button) {
    const originalLabel = button ? button.textContent : '复制内容';
    try {
        if (typeof navigator === 'undefined' || !navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') {
            throw new Error('当前浏览器环境不支持一键复制');
        }
        await navigator.clipboard.writeText(text);
        if (button) button.textContent = '已复制';
        taskStatus('已复制内容到剪贴板');
        if (typeof setTimeout === 'function' && button) {
            setTimeout(() => { button.textContent = originalLabel; }, 1500);
        }
    } catch (err) {
        taskStatus('复制失败：' + err.message);
    }
}

function exportMarkdown(text, trace = null) {
    const filename = exportFilename(trace);
    const content = buildMarkdownExport(text, trace);
    if (typeof Blob === 'undefined' || typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') {
        taskStatus('当前浏览器环境不支持文件导出');
        return null;
    }
    const blob = new Blob([content], {type: 'text/markdown;charset=utf-8'});
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    if (typeof link.click === 'function') link.click();
    if (typeof URL.revokeObjectURL === 'function') URL.revokeObjectURL(url);
    taskStatus('已导出 ' + filename);
    return {filename, content};
}

function appendMessageActions(element, text, trace = null) {
    if (!text || !text.trim()) return;
    const bar = document.createElement('div');
    bar.className = 'message-actions';
    const copyBtn = document.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'msg-action-btn';
    copyBtn.textContent = '复制内容';
    copyBtn.onclick = () => copyMessageText(text, copyBtn);
    const exportBtn = document.createElement('button');
    exportBtn.type = 'button';
    exportBtn.className = 'msg-action-btn';
    exportBtn.textContent = '导出 .md';
    exportBtn.onclick = () => exportMarkdown(text, trace);
    bar.appendChild(copyBtn);
    bar.appendChild(exportBtn);
    element.appendChild(bar);
}

function addMessage(text, role, meta = '', trace = null, exportable = false) {
    const div = document.createElement('div');
    div.className = 'message ' + role;
    if (role === "assistant") renderCitations(div, text);
    else div.textContent = text;
    if (meta) {
        const detail = document.createElement('div');
        detail.className = 'meta';
        detail.textContent = meta;
        div.appendChild(detail);
    }
    if (role === 'assistant' && exportable) appendMessageActions(div, text, trace);
    if (role === 'assistant' && trace) appendTracePanel(div, trace);
    const chat = document.getElementById('chat');
    chat.appendChild(div);
    chat.scrollTop = chat.scrollHeight;
    return div;
}

function updateMessage(element, text, trace = null, exportable = false) {
    renderCitations(element, text);
    if (exportable) appendMessageActions(element, text, trace);
    if (trace) appendTracePanel(element, trace);
    const chat = document.getElementById('chat');
    chat.scrollTop = chat.scrollHeight;
}

async function responseJSON(response) {
    const data = await response.json();
    if (!response.ok) {
        throw new Error(typeof data.detail === 'string' ? data.detail : '请求失败，请检查输入或服务状态');
    }
    return data;
}

function renderConversations() {
    const container = document.getElementById('conversations');
    container.replaceChildren();
    const visible = conversationFilter
        ? cachedConversations.filter(c => (c.title || '未命名会话').toLowerCase().includes(conversationFilter))
        : cachedConversations;
    if (!visible.length && conversationFilter) {
        const empty = document.createElement('div');
        empty.className = 'conversation-empty';
        empty.textContent = '没有匹配的会话';
        container.appendChild(empty);
        return;
    }
    for (const c of visible) {
        const row = document.createElement('div');
        const editing = editingConversationId === c.id || pendingDeleteConversationId === c.id;
        row.className = 'conversation-row' + (c.id === currentConversationId ? ' active' : '') + (editing ? ' editing' : '');
        if (editingConversationId === c.id) {
            const input = document.createElement('input');
            input.type = 'text';
            input.className = 'conversation-edit-input';
            input.maxLength = 255;
            input.value = c.title || '';
            input.setAttribute('aria-label', '会话标题');
            input.addEventListener('keydown', event => {
                if (event.key === 'Enter' && !event.isComposing) renameConversation(c.id, input.value);
                if (event.key === 'Escape') {
                    editingConversationId = null;
                    renderConversations();
                }
            });
            const actions = document.createElement('div');
            actions.className = 'conversation-actions';
            const saveBtn = document.createElement('button');
            saveBtn.type = 'button';
            saveBtn.className = 'conv-action-btn';
            saveBtn.textContent = '保存';
            saveBtn.onclick = () => renameConversation(c.id, input.value);
            const cancelBtn = document.createElement('button');
            cancelBtn.type = 'button';
            cancelBtn.className = 'conv-action-btn';
            cancelBtn.textContent = '取消';
            cancelBtn.onclick = () => {
                editingConversationId = null;
                renderConversations();
            };
            actions.appendChild(saveBtn);
            actions.appendChild(cancelBtn);
            row.appendChild(input);
            row.appendChild(actions);
        } else if (pendingDeleteConversationId === c.id) {
            const label = document.createElement('span');
            label.className = 'conversation-confirm-label';
            label.textContent = '删除“' + (c.title || '未命名会话') + '”？';
            const actions = document.createElement('div');
            actions.className = 'conversation-actions';
            const confirmBtn = document.createElement('button');
            confirmBtn.type = 'button';
            confirmBtn.className = 'conv-action-btn danger';
            confirmBtn.textContent = '确认';
            confirmBtn.onclick = () => deleteConversation(c.id);
            const cancelBtn = document.createElement('button');
            cancelBtn.type = 'button';
            cancelBtn.className = 'conv-action-btn';
            cancelBtn.textContent = '取消';
            cancelBtn.onclick = () => {
                pendingDeleteConversationId = null;
                renderConversations();
            };
            actions.appendChild(confirmBtn);
            actions.appendChild(cancelBtn);
            row.appendChild(label);
            row.appendChild(actions);
        } else {
            const item = document.createElement('button');
            item.type = 'button';
            item.className = 'conversation-item' + (c.id === currentConversationId ? ' active' : '');
            item.textContent = c.title || '未命名会话';
            item.onclick = () => loadConversation(c.id);
            const actions = document.createElement('div');
            actions.className = 'conversation-actions';
            const renameBtn = document.createElement('button');
            renameBtn.type = 'button';
            renameBtn.className = 'conv-action-btn';
            renameBtn.setAttribute('aria-label', '重命名会话');
            renameBtn.textContent = '改名';
            renameBtn.onclick = () => {
                if (isStreaming || isUploading) return;
                pendingDeleteConversationId = null;
                editingConversationId = c.id;
                renderConversations();
            };
            const deleteBtn = document.createElement('button');
            deleteBtn.type = 'button';
            deleteBtn.className = 'conv-action-btn';
            deleteBtn.setAttribute('aria-label', '删除会话');
            deleteBtn.textContent = '删';
            deleteBtn.onclick = () => {
                if (isStreaming || isUploading) return;
                editingConversationId = null;
                pendingDeleteConversationId = c.id;
                renderConversations();
            };
            actions.appendChild(renameBtn);
            actions.appendChild(deleteBtn);
            row.appendChild(item);
            row.appendChild(actions);
        }
        container.appendChild(row);
    }
}

async function renameConversation(id, rawTitle) {
    if (isStreaming || isUploading) return;
    const title = String(rawTitle || '').trim();
    if (!title) {
        taskStatus('会话标题不能为空。');
        return;
    }
    const revision = viewRevision;
    try {
        await responseJSON(await fetch(modeURL(libraryURL('/api/conversations/' + encodeURIComponent(id))), {
            method: 'PATCH',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({title}),
        }));
        if (revision !== viewRevision) return;
        editingConversationId = null;
        taskStatus('已更新会话标题');
        await loadConversations();
    } catch (err) {
        if (revision === viewRevision) taskStatus('重命名失败：' + err.message);
    }
}

async function deleteConversation(id) {
    if (isStreaming || isUploading) return;
    const revision = viewRevision;
    try {
        await responseJSON(await fetch(modeURL(libraryURL('/api/conversations/' + encodeURIComponent(id))), {
            method: 'DELETE',
        }));
        if (revision !== viewRevision) return;
        pendingDeleteConversationId = null;
        if (currentConversationId === id) {
            currentConversationId = null;
            lastAttempt = null;
            document.getElementById('retry').hidden = true;
            document.getElementById('chat').replaceChildren();
        }
        taskStatus('已删除会话');
        await loadConversations();
    } catch (err) {
        if (revision === viewRevision) taskStatus('删除会话失败：' + err.message);
    }
}

async function loadConversations() {
    const revision = viewRevision;
    try {
        const conversations = await responseJSON(await fetch(modeURL(libraryURL('/api/conversations'))));
        if (revision !== viewRevision) return;
        cachedConversations = Array.isArray(conversations) ? conversations : [];
        if (!cachedConversations.some(c => c.id === editingConversationId)) editingConversationId = null;
        if (!cachedConversations.some(c => c.id === pendingDeleteConversationId)) pendingDeleteConversationId = null;
        renderConversations();
    } catch (err) {
        console.error('Failed to load conversations:', err);
    }
}

async function loadConversation(id) {
    if (isStreaming || isUploading) return;
    const revision = ++viewRevision;
    lastAttempt = null;
    document.getElementById("retry").hidden = true;
    currentConversationId = id;
    selectedFileUrl = null;
    document.getElementById('selected-file').textContent = '';
    document.getElementById('chat').replaceChildren();
    try {
        const messages = await responseJSON(await fetch(modeURL(libraryURL('/api/conversations/' + encodeURIComponent(id) + '/messages'))));
        if (revision !== viewRevision) return;
        messages.forEach(m => addMessage(m.content, m.role, m.attachment ? '附件：文档' : '', m.trace || null, m.role === 'assistant'));
        await loadConversations();
    } catch (err) {
        if (revision !== viewRevision) return;
        addMessage('加载失败：' + err.message, 'assistant');
    }
}

function newChat() {
    if (isStreaming || isUploading) return;
    viewRevision++;
    lastAttempt = null;
    editingConversationId = null;
    pendingDeleteConversationId = null;
    taskStatus("");
    document.getElementById("retry").hidden = true;
    currentConversationId = null;
    selectedFileUrl = null;
    document.getElementById('chat').replaceChildren();
    document.getElementById('selected-file').textContent = '';
    loadConversations();
}

async function handleFileSelect(event) {
    if (isStreaming || isUploading) return;
    const file = event.target.files[0];
    if (!file) return;
    selectedFileUrl = null;
    const status = document.getElementById('selected-file');
    if (!/\.(pdf|docx|xlsx)$/i.test(file.name) || file.size > 50 * 1024 * 1024) {
        status.textContent = '请选择不超过 50 MiB 的 PDF、Word (.docx) 或 Excel (.xlsx) 文件。';
        event.target.value = '';
        return;
    }
    isUploading = true;
    document.getElementById('send').disabled = true;
    document.getElementById('uploadBtn').disabled = true;
    status.textContent = '正在上传…';
    const form = new FormData();
    form.append('file', file);
    try {
        const data = await responseJSON(await fetch('/api/chat/upload', {method: 'POST', body: form}));
        selectedFileUrl = data.file_url;
        status.textContent = '已选择：' + data.filename;
    } catch (err) {
        status.textContent = '上传失败：' + err.message;
    } finally {
        isUploading = false;
        document.getElementById('send').disabled = false;
        document.getElementById('uploadBtn').disabled = false;
        event.target.value = '';
    }
}

async function readEvents(body, onEvent) {
    const reader = body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    try {
        while (true) {
            const {done, value} = await reader.read();
            buffer += decoder.decode(value, {stream: !done});
            let match;
            while ((match = /\r?\n\r?\n/.exec(buffer)) !== null) {
                const block = buffer.slice(0, match.index);
                buffer = buffer.slice(match.index + match[0].length);
                const data = block.split(/\r?\n/).filter(line => line.startsWith('data:'))
                    .map(line => line.slice(5).replace(/^ /, '')).join('\n');
                if (data && data !== '[DONE]') onEvent(JSON.parse(data));
            }
            if (done) break;
            if (buffer.length > 2 * 1024 * 1024) throw new Error('响应事件过大');
        }
        if (buffer.trim()) throw new Error('响应连接在事件结束前中断');
    } finally {
        await reader.cancel();
        reader.releaseLock();
    }
}

function taskStatus(text) {
    document.getElementById('task-status').textContent = text;
}

function showWarning(text) {
    const element = document.getElementById('context-warning');
    element.hidden = false;
    if (!element.textContent.includes(text)) element.textContent += (element.textContent ? '\n' : '') + text;
}

function cancelRequest() {
    if (!activeController) return;
    taskStatus('正在取消…');
    activeController.abort();
}

function retryLast() {
    if (!lastAttempt || !lastAttempt.canRetry) return;
    if (document.getElementById('message').value.trim() !== lastAttempt.text || selectedFileUrl !== lastAttempt.attachment) {
        taskStatus('内容已修改，请使用发送按钮提交新请求。');
        return;
    }
    return send(true);
}

function renderApprovalCard(element, event, attempt) {
    element.className = 'message assistant';
    element.replaceChildren();
    const items = Array.isArray(event.tools) ? event.tools : [];
    const isCheckpoint = items.length > 0 && items.every(item => item.tool === 'stage_confirmation');

    const card = document.createElement('div');
    card.className = 'approval-card' + (isCheckpoint ? ' is-checkpoint' : '');

    const title = document.createElement('div');
    title.className = 'approval-title';
    title.textContent = isCheckpoint ? '请确认阶段计划后继续' : '需要人工确认高风险操作';
    card.appendChild(title);

    const desc = document.createElement('div');
    desc.className = 'approval-desc';
    desc.textContent = isCheckpoint
        ? '助手已完成当前规划阶段，请核对下方方案；如有补充要求可填写后确认继续：'
        : '助手计划执行以下可能产生外部影响或写入文件的操作，请核对参数后决定是否放行：';
    card.appendChild(desc);

    for (const item of items) {
        const box = document.createElement('div');
        box.className = 'approval-tool';
        const head = document.createElement('div');
        head.className = 'approval-tool-head';
        const label = document.createElement('strong');
        label.textContent = item.label || item.tool || '高风险工具';
        const name = document.createElement('code');
        name.className = 'md-inline-code';
        name.textContent = item.tool || '';
        head.appendChild(label);
        head.appendChild(name);
        box.appendChild(head);

        if (isCheckpoint && item.parameters && typeof item.parameters['阶段产出预览'] === 'string') {
            const preview = document.createElement('div');
            preview.className = 'checkpoint-preview';
            renderCitations(preview, item.parameters['阶段产出预览']);
            box.appendChild(preview);
        } else {
            const pre = document.createElement('pre');
            pre.className = 'approval-params';
            pre.textContent = JSON.stringify(item.parameters || {}, null, 2);
            box.appendChild(pre);
        }
        card.appendChild(box);
    }

    let feedbackInput = null;
    if (isCheckpoint) {
        feedbackInput = document.createElement('input');
        feedbackInput.type = 'text';
        feedbackInput.className = 'approval-feedback';
        feedbackInput.maxLength = 200;
        feedbackInput.placeholder = '补充重点、排除范围或调整方向（可选）…';
        feedbackInput.setAttribute('aria-label', '补充说明');
        card.appendChild(feedbackInput);
    }

    const actions = document.createElement('div');
    actions.className = 'approval-actions';
    const approveBtn = document.createElement('button');
    approveBtn.type = 'button';
    approveBtn.className = 'primary-btn compact-btn';
    approveBtn.textContent = isCheckpoint ? '确认并继续' : '批准并继续';
    const rejectBtn = document.createElement('button');
    rejectBtn.type = 'button';
    rejectBtn.className = 'secondary-btn compact-btn';
    rejectBtn.textContent = isCheckpoint ? '取消任务' : '拒绝执行';

    approveBtn.onclick = () => {
        approveBtn.disabled = true;
        rejectBtn.disabled = true;
        const reason = feedbackInput ? feedbackInput.value.trim() : '';
        return submitApproval(event.approval_id, 'approved', attempt, reason || null);
    };
    rejectBtn.onclick = () => {
        approveBtn.disabled = true;
        rejectBtn.disabled = true;
        const reason = feedbackInput ? feedbackInput.value.trim() : '';
        return submitApproval(event.approval_id, 'rejected', attempt, reason || null);
    };

    actions.appendChild(approveBtn);
    actions.appendChild(rejectBtn);
    card.appendChild(actions);
    element.appendChild(card);

    const chat = document.getElementById('chat');
    chat.scrollTop = chat.scrollHeight;
}

async function consumeChatEvents(body, attempt) {
    let completed = false;
    let pausedForApproval = false;
    await readEvents(body, event => {
        if (event.knowledge_base && event.knowledge_base !== currentKnowledgeBase) throw new Error('响应知识库不匹配');
        if (event.conversation_id) {
            currentConversationId = event.conversation_id;
            attempt.accepted = true;
        }
        if (event.type === 'thinking') {
            taskStatus('模型正在思考…');
            if (attempt.assistant.className.includes('is-thinking')) attempt.assistant.textContent = '模型正在思考…';
        }
        if (event.type === 'agent_step') {
            taskStatus(event.content);
            if (attempt.assistant.className.includes('is-thinking')) attempt.assistant.textContent = event.content + '…';
        }
        if (event.type === 'warning') showWarning(event.content);
        if (event.type === 'message') {
            attempt.assistant.className = 'message assistant';
            updateMessage(attempt.assistant, event.content);
        }
        if (event.type === 'tool_call') {
            const labels = {knowledge_search: '检索知识库', web_search: '联网搜索', web_fetch: '阅读网页', read_file: '读取文件', read_skill_resource: '读取 Skill 参考资料', sql_query: '查询数据库', pdf_extract: '提取 PDF', office_extract: '解析 Office 文档', send_email: '发送邮件', write_file: '写入文件', http_request: '请求外部服务'};
            const statusMsg = '正在' + event.tools.map(t => labels[t.tool] || '使用工具').join('、') + '…';
            taskStatus(statusMsg);
            if (attempt.assistant.className.includes('is-thinking')) attempt.assistant.textContent = statusMsg;
            if (event.tools.some(t => ['send_email', 'write_file', 'http_request'].includes(t.tool))) {
                attempt.canRetry = false;
            }
        }
        if (event.type === 'approval_required') {
            pausedForApproval = true;
            attempt.canRetry = false;
            renderApprovalCard(attempt.assistant, event, attempt);
            taskStatus('等待人工确认高风险操作…');
        }
        if (event.type === 'error') throw new Error(event.content);
        if (event.type === 'done') {
            completed = true;
            attempt.assistant.className = 'message assistant';
            updateMessage(attempt.assistant, event.response, event.trace || null, true);
            taskStatus('已完成');
        }
    });
    return {completed, pausedForApproval};
}

async function submitApproval(approvalId, decision, attempt, reason = null) {
    if (isStreaming || isUploading) return;
    isStreaming = true;
    activeController = new AbortController();
    document.getElementById('send').disabled = true;
    document.getElementById('uploadBtn').disabled = true;
    document.getElementById('cancel').hidden = false;
    document.getElementById('retry').hidden = true;
    const statusText = decision === 'approved' ? '已确认，正在继续执行…' : '已取消，等待助手回应…';
    attempt.assistant.className = 'message assistant is-thinking';
    attempt.assistant.textContent = statusText;
    taskStatus(statusText);
    try {
        const body = reason ? {approval_id: approvalId, decision, reason} : {approval_id: approvalId, decision};
        const response = await fetch('/api/chat/approve/stream', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            signal: activeController.signal,
            body: JSON.stringify(body),
        });
        if (!response.ok) await responseJSON(response);
        const outcome = await consumeChatEvents(response.body, attempt);
        if (!outcome.completed && !outcome.pausedForApproval) throw new Error('审批恢复未完成，连接已中断');
        if (outcome.completed) lastAttempt = null;
    } catch (err) {
        const canceled = err.name === 'AbortError';
        const message = canceled ? '已取消本次审批恢复。' : '审批恢复失败：' + err.message;
        attempt.assistant.className = 'message assistant';
        updateMessage(attempt.assistant, message);
        taskStatus(message);
    } finally {
        isStreaming = false;
        activeController = null;
        document.getElementById('cancel').hidden = true;
        document.getElementById('send').disabled = false;
        document.getElementById('uploadBtn').disabled = false;
        await loadConversations();
    }
}

async function send(retry = false) {
    if (isStreaming || isUploading) return;
    const input = document.getElementById('message');
    const text = input.value.trim() || (selectedFileUrl ? '请提取并总结这份附件的核心内容。' : '');
    if (!text) return;
    if (!retry) {
        addMessage(text, 'user');
        const placeholder = addMessage('正在思考…', 'assistant');
        placeholder.className = 'message assistant is-thinking';
        lastAttempt = {text, attachment: selectedFileUrl, accepted: false, canRetry: true, assistant: placeholder};
    } else if (lastAttempt && lastAttempt.assistant) {
        lastAttempt.assistant.className = 'message assistant is-thinking';
        lastAttempt.assistant.textContent = '正在重新处理…';
    }
    const attempt = lastAttempt;
    isStreaming = true;
    activeController = new AbortController();
    document.getElementById('send').disabled = true;
    document.getElementById('uploadBtn').disabled = true;
    document.getElementById('cancel').hidden = false;
    document.getElementById('retry').hidden = true;
    const warning = document.getElementById('context-warning');
    warning.textContent = '';
    warning.hidden = true;
    taskStatus('正在准备问题和附件…');
    try {
        const response = await fetch('/api/chat/stream', {
            method: 'POST', headers: {'Content-Type': 'application/json'}, signal: activeController.signal,
            body: JSON.stringify({knowledge_base: currentKnowledgeBase, skill_id: currentSkill, agent_id: currentAgent, message: text, conversation_id: currentConversationId,
                attachment: attempt.attachment, enable_web_search: webSearchEnabled && !currentAgent, model_preset_id: currentModelPreset === 'default' ? null : currentModelPreset, retry: retry && attempt.accepted})
        });
        if (!response.ok) {
            if (response.status === 409) attempt.canRetry = false;
            await responseJSON(response);
        }
        const outcome = await consumeChatEvents(response.body, attempt);
        if (!outcome.completed && !outcome.pausedForApproval) throw new Error('任务未完成，连接已中断');
        if (input.value.trim() === text) {
            input.value = '';
            autoResizeComposer();
        }
        selectedFileUrl = null;
        document.getElementById('selected-file').textContent = '';
        if (outcome.completed) lastAttempt = null;
    } catch (err) {
        const canceled = err.name === 'AbortError';
        if (!attempt.accepted && (canceled || err instanceof TypeError)) {
            attempt.canRetry = false;
            showWarning('任务接收状态尚未确认，请先查看历史记录，再决定是否重新提交。');
        }
        const message = canceled ? '已取消本次请求。' : '处理失败：' + err.message;
        attempt.assistant.className = 'message assistant';
        updateMessage(attempt.assistant, message);
        taskStatus(message);
        if (!attempt.canRetry && attempt.accepted) showWarning('任务已尝试写入或发送操作，请先确认结果，再重新提交；此处不提供一键重试。');
        if (!input.value.trim()) input.value = text;
        document.getElementById('retry').hidden = !attempt.canRetry;
    } finally {
        isStreaming = false;
        activeController = null;
        document.getElementById('cancel').hidden = true;
        document.getElementById('send').disabled = false;
        document.getElementById('uploadBtn').disabled = false;
        await loadConversations();
    }
}

async function loadRuntime() {
    try {
        const data = await responseJSON(await fetch('/api/runtime'));
        document.getElementById('runtime-info').textContent = '本地模型：' + (data.model_label || data.model);
        const mcpPanel = document.getElementById('mcp-tools-panel');
        if (mcpPanel) {
            const tools = Array.isArray(data.mcp_tools) ? data.mcp_tools : [];
            mcpPanel.textContent = tools.length
                ? '已挂载只读 MCP 工具（' + tools.length + ' 个）：' + tools.join(' · ')
                : '当前未挂载外部 MCP 服务（可在 .env.local 配置 MCP_SERVERS 接入只读 stdio 工具）。';
        }
    } catch (err) {
        document.getElementById('runtime-info').textContent = '无法读取模型信息，请检查后端服务。';
    }
}

document.getElementById('message').addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
        if (typeof event.preventDefault === 'function') event.preventDefault();
        send();
    }
});
document.getElementById('message').addEventListener('input', autoResizeComposer);
document.getElementById('knowledge-query').addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.isComposing) searchKnowledge();
});
function onKnowledgeFileChange() {
    invalidateKnowledgePreview();
    const file = document.getElementById('knowledge-file').files[0];
    const label = document.getElementById('knowledge-file-label');
    if (label) {
        label.textContent = file
            ? file.name + '（' + Math.max(1, Math.round(file.size / 1024)) + ' KB）'
            : '拖拽文件到此处，或点击选择文件';
    }
}
const dropzone = document.getElementById('knowledge-dropzone');
if (dropzone && typeof dropzone.addEventListener === 'function') {
    dropzone.addEventListener('dragover', event => {
        event.preventDefault();
        dropzone.className = 'dropzone is-dragover';
    });
    dropzone.addEventListener('dragleave', () => {
        dropzone.className = 'dropzone';
    });
    dropzone.addEventListener('drop', event => {
        event.preventDefault();
        dropzone.className = 'dropzone';
        const files = event.dataTransfer && event.dataTransfer.files;
        if (files && files.length) {
            const input = document.getElementById('knowledge-file');
            try { input.files = files; } catch (err) {}
            onKnowledgeFileChange();
        }
    });
}
loadConversations();
loadRuntime();
loadModes();
loadModelPresets();
loadMemories();

function switchTab(tab) {
    document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
    document.querySelectorAll('.tab-content').forEach(t => t.classList.remove('active'));
    document.querySelector('.tab[onclick="switchTab(\'' + tab + '\')"]').classList.add('active');
    document.getElementById(tab + '-tab').classList.add('active');
    if (tab === 'knowledge') {
        loadKnowledgeStats();
        loadKnowledgeSources();
    }
    if (tab === 'capabilities') {
        loadModes();
        loadModelPresets();
        loadMemories();
        loadRuntime();
    }
}

async function loadKnowledgeStats() {
    const revision = viewRevision;
    const target = document.getElementById('knowledge-stats');
    try {
        const data = await responseJSON(await fetch(libraryURL('/api/knowledge/stats')));
        if (revision !== viewRevision) return;
        target.textContent = (currentKnowledgeBase === 'test' ? '测试' : '日常') + '知识库 · ' + (data.total_documents || 0) + ' 个资料片段';
    } catch (err) {
        if (revision !== viewRevision) return;
        target.textContent = '读取失败：' + err.message;
    }
}

async function addKnowledge() {
    if (knowledgeBusy) return;
    const textarea = document.getElementById('knowledge-docs');
    const status = document.getElementById('knowledge-status');
    const text = textarea.value.trim();
    if (!text) { status.textContent = '请先填写资料正文。'; return; }
    knowledgeBusy = true;
    status.textContent = '正在导入…';
    try {
        await responseJSON(await fetch(libraryURL('/api/knowledge/add'), {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({documents: [text]})
        }));
        status.textContent = '资料已导入，换行与段落已保留。';
        textarea.value = '';
        await loadKnowledgeStats();
        await loadKnowledgeSources();
    } catch (err) { status.textContent = '导入失败：' + err.message; }
    finally { knowledgeBusy = false; }
}

let knowledgePreview = null;
let knowledgeBusy = false;
let knowledgeRevision = 0;
let knowledgeSources = [];
let pendingDeleteSourceId = null;
let pendingDeleteFilename = null;

function invalidateKnowledgePreview() {
    knowledgeRevision++;
    knowledgePreview = null;
    document.getElementById('knowledge-import-btn').disabled = true;
    document.getElementById('knowledge-preview-panel').hidden = true;
    document.getElementById('knowledge-file-status').textContent = '内容已变更，请生成预览。尚未写入知识库。';
}

async function previewKnowledge() {
    if (knowledgeBusy) return;
    const file = document.getElementById('knowledge-file').files[0];
    const status = document.getElementById('knowledge-file-status');
    invalidateKnowledgePreview();
    if (!file) { status.textContent = '请先选择资料文件。'; return; }
    if (!/\.(md|markdown|txt|pdf|docx|xlsx)$/i.test(file.name) || file.size > 50 * 1024 * 1024) {
        status.textContent = '请选择不超过 50 MiB 的 Markdown、TXT、PDF、Word (.docx) 或 Excel (.xlsx)。'; return;
    }
    const revision = knowledgeRevision;
    const form = new FormData();
    form.append('file', file);
    form.append('title', document.getElementById('knowledge-title').value.trim());
    form.append('version', document.getElementById('knowledge-version').value.trim());
    knowledgeBusy = true;
    document.getElementById('knowledge-preview-btn').disabled = true;
    status.textContent = '正在提取文字，尚未写入知识库…';
    try {
        const data = await responseJSON(await fetch(libraryURL('/api/knowledge/preview'), {method: 'POST', body: form}));
        if (revision !== knowledgeRevision) return;
        knowledgePreview = data;
        const parts = data.payload.parts;
        const meta = parts[0].metadata;
        const existingNotice = data.payload.existing_parts ? ' · 当前库已有同名旧版 ' + data.payload.existing_parts + ' 个片段' : '';
        document.getElementById('knowledge-preview-meta').textContent = meta.filename + ' · 版本 ' + meta.version + ' · ' + parts.length + ' 个片段' + existingNotice + ((data.payload.warnings || []).length ? '。注意：' + data.payload.warnings.join('；') : '');
        document.getElementById('knowledge-preview-text').textContent = parts.map(p => p.content).join('\n\n────────\n\n');
        document.getElementById('preview-heading').textContent = '待导入内容';
        document.getElementById('knowledge-preview-panel').hidden = false;
        document.getElementById('knowledge-import-btn').disabled = false;
        status.textContent = '请核对下方全部内容，确认后再导入。预览有效期 30 分钟，服务重启后需重新预览。';
    } catch (err) {
        if (revision === knowledgeRevision) status.textContent = '预览失败：' + err.message;
    } finally {
        knowledgeBusy = false;
        document.getElementById('knowledge-preview-btn').disabled = false;
    }
}

async function importKnowledge() {
    if (knowledgeBusy || !knowledgePreview) return;
    const revision = knowledgeRevision;
    const preview = knowledgePreview;
    const status = document.getElementById('knowledge-file-status');
    knowledgeBusy = true;
    document.getElementById('knowledge-import-btn').disabled = true;
    document.getElementById('knowledge-preview-btn').disabled = true;
    status.textContent = '正在导入，请稍候…';
    const replaceExisting = Boolean(document.getElementById('knowledge-replace').checked);
    const requestBody = replaceExisting
        ? {payload: preview.payload, signature: preview.signature, replace_existing: true}
        : {payload: preview.payload, signature: preview.signature};
    for (const id of ['knowledge-file', 'knowledge-title', 'knowledge-version', 'knowledge-replace']) document.getElementById(id).disabled = true;
    try {
        const data = await responseJSON(await fetch(libraryURL('/api/knowledge/import'), {
            method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(requestBody)
        }));
        if (revision === knowledgeRevision) {
            knowledgePreview = null;
            document.getElementById('preview-heading').textContent = data.added ? '已导入内容' : '已存在的资料';
            const replacedText = data.replaced ? '，已替换旧版 ' + data.replaced + ' 个片段' : '';
            status.textContent = data.added ? '已导入 ' + data.added + ' 个片段' + replacedText + '，可以开始提问并点击引用核对原文。' : '相同内容已存在，未重复导入。';
        }
        await loadKnowledgeStats();
        await loadKnowledgeSources();
    } catch (err) {
        if (revision === knowledgeRevision) {
            status.textContent = '导入未确认：' + err.message + '。相同预览重复提交不会新增重复片段。';
            document.getElementById('knowledge-import-btn').disabled = false;
        }
    } finally {
        knowledgeBusy = false;
        for (const id of ['knowledge-file', 'knowledge-title', 'knowledge-version', 'knowledge-replace']) document.getElementById(id).disabled = false;
        document.getElementById('knowledge-preview-btn').disabled = false;
    }
}

function citationButton(id) {
    const library = currentKnowledgeBase;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'citation';
    button.textContent = id;
    button.setAttribute('aria-label', '查看引用原文 ' + id);
    button.onclick = () => openSource(id, library);
    return button;
}

function renderInlineContent(parent, text) {
    const pattern = /(\bKB-[a-f0-9]{16}\b|\*\*[^*\n]+\*\*|`[^`\n]+`)/g;
    let cursor = 0;
    let match;
    while ((match = pattern.exec(text)) !== null) {
        if (match.index > cursor) {
            const span = document.createElement('span');
            span.textContent = text.slice(cursor, match.index);
            parent.appendChild(span);
        }
        const token = match[0];
        if (token.startsWith('KB-')) {
            parent.appendChild(citationButton(token));
        } else if (token.startsWith('**') && token.endsWith('**')) {
            const strong = document.createElement('strong');
            renderInlineContent(strong, token.slice(2, -2));
            parent.appendChild(strong);
        } else if (token.startsWith('`') && token.endsWith('`')) {
            const code = document.createElement('code');
            code.className = 'md-inline-code';
            code.textContent = token.slice(1, -1);
            parent.appendChild(code);
        }
        cursor = match.index + token.length;
    }
    if (cursor < text.length) {
        const tail = document.createElement('span');
        tail.textContent = text.slice(cursor);
        parent.appendChild(tail);
    }
}

function parseTableRow(line) {
    return line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(cell => cell.trim());
}

function isTableSeparator(line) {
    return /^\s*\|?(\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?\s*$/.test(line);
}

function renderMarkdownDOM(element, text) {
    const body = document.createElement('div');
    body.className = 'md-body';
    const lines = text.replace(/\r\n/g, '\n').split('\n');
    let i = 0;
    while (i < lines.length) {
        const line = lines[i];
        if (!line.trim()) { i++; continue; }

        // 围栏代码块
        const fence = line.match(/^```(.*)$/);
        if (fence) {
            const lang = fence[1].trim().split(/\s+/)[0] || 'text';
            const codeLines = [];
            i++;
            while (i < lines.length && !/^```\s*$/.test(lines[i])) {
                codeLines.push(lines[i]);
                i++;
            }
            if (i < lines.length) i++;
            const codeText = codeLines.join('\n');
            const box = document.createElement('div');
            box.className = 'md-code-block';
            const header = document.createElement('div');
            header.className = 'md-code-header';
            const langLabel = document.createElement('span');
            langLabel.textContent = lang;
            const copyBtn = document.createElement('button');
            copyBtn.type = 'button';
            copyBtn.className = 'md-code-copy';
            copyBtn.textContent = '复制代码';
            copyBtn.onclick = () => copyMessageText(codeText, copyBtn);
            header.appendChild(langLabel);
            header.appendChild(copyBtn);
            const pre = document.createElement('pre');
            const code = document.createElement('code');
            code.textContent = codeText;
            pre.appendChild(code);
            box.appendChild(header);
            box.appendChild(pre);
            body.appendChild(box);
            continue;
        }

        // 水平分隔线
        if (/^\s*(?:---|\*\*\*|___)\s*$/.test(line)) {
            body.appendChild(document.createElement('hr'));
            i++;
            continue;
        }

        // 标题 #..####
        const heading = line.match(/^(#{1,4})\s+(.*)$/);
        if (heading) {
            const h = document.createElement('h' + heading[1].length);
            renderInlineContent(h, heading[2].trim());
            body.appendChild(h);
            i++;
            continue;
        }

        // Markdown 表格
        if (line.includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
            const wrap = document.createElement('div');
            wrap.className = 'md-table-wrap';
            const table = document.createElement('table');
            table.className = 'md-table';
            const thead = document.createElement('thead');
            const headRow = document.createElement('tr');
            for (const cell of parseTableRow(line)) {
                const th = document.createElement('th');
                renderInlineContent(th, cell);
                headRow.appendChild(th);
            }
            thead.appendChild(headRow);
            table.appendChild(thead);
            i += 2;
            const tbody = document.createElement('tbody');
            while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
                const tr = document.createElement('tr');
                for (const cell of parseTableRow(lines[i])) {
                    const td = document.createElement('td');
                    renderInlineContent(td, cell);
                    tr.appendChild(td);
                }
                tbody.appendChild(tr);
                i++;
            }
            table.appendChild(tbody);
            wrap.appendChild(table);
            body.appendChild(wrap);
            continue;
        }

        // 引用块
        if (/^\s*>\s?/.test(line)) {
            const quoteLines = [];
            while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
                quoteLines.push(lines[i].replace(/^\s*>\s?/, ''));
                i++;
            }
            const bq = document.createElement('blockquote');
            renderInlineContent(bq, quoteLines.join('\n'));
            body.appendChild(bq);
            continue;
        }

        // 无序列表（含任务清单 - [ ] / - [x]）
        if (/^\s*[-*+]\s+/.test(line)) {
            const ul = document.createElement('ul');
            while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
                const rawItem = lines[i].replace(/^\s*[-*+]\s+/, '');
                const li = document.createElement('li');
                const task = rawItem.match(/^\[([ xX])\]\s+(.+)$/);
                if (task) {
                    li.className = 'md-task';
                    const box = document.createElement('span');
                    box.className = 'md-task-box';
                    box.textContent = task[1] === ' ' ? '[ ]' : '[x]';
                    const content = document.createElement('span');
                    renderInlineContent(content, task[2]);
                    li.appendChild(box);
                    li.appendChild(content);
                } else {
                    renderInlineContent(li, rawItem);
                }
                ul.appendChild(li);
                i++;
            }
            body.appendChild(ul);
            continue;
        }

        // 有序列表
        if (/^\s*\d+\.\s+/.test(line)) {
            const ol = document.createElement('ol');
            while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
                const li = document.createElement('li');
                renderInlineContent(li, lines[i].replace(/^\s*\d+\.\s+/, ''));
                ol.appendChild(li);
                i++;
            }
            body.appendChild(ol);
            continue;
        }

        // 普通段落
        const paraLines = [];
        while (
            i < lines.length &&
            lines[i].trim() &&
            !/^```/.test(lines[i]) &&
            !/^#{1,4}\s+/.test(lines[i]) &&
            !/^\s*[-*+]\s+/.test(lines[i]) &&
            !/^\s*\d+\.\s+/.test(lines[i]) &&
            !/^\s*>\s?/.test(lines[i]) &&
            !/^\s*(?:---|\*\*\*|___)\s*$/.test(lines[i]) &&
            !(lines[i].includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1]))
        ) {
            paraLines.push(lines[i]);
            i++;
        }
        if (!paraLines.length) {
            paraLines.push(lines[i]);
            i++;
        }
        const p = document.createElement('p');
        paraLines.forEach((pLine, idx) => {
            if (idx > 0) p.appendChild(document.createElement('br'));
            renderInlineContent(p, pLine);
        });
        body.appendChild(p);
    }
    element.replaceChildren();
    element.appendChild(body);
    if (!String(element.className || '').includes('rich-markdown')) {
        element.className = (element.className ? element.className + ' ' : '') + 'rich-markdown';
    }
}

function renderCitations(element, text) {
    const hasMarkdown = /(?:^|\n)\s*(?:#{1,4}\s|[-*+]\s|\d+\.\s|>\s|```|\|[^\n]+\|\s*\n\s*\|[-:\s|]+\|)|\*\*[^*\n]+\*\*|`[^`\n]+`/m.test(text);
    const hasCitation = /\bKB-[a-f0-9]{16}\b/.test(text);
    if (!hasMarkdown && !hasCitation) {
        element.textContent = text;
        return;
    }
    if (!hasMarkdown) {
        element.replaceChildren();
        renderInlineContent(element, text);
        return;
    }
    renderMarkdownDOM(element, text);
}

let sourceRequest = 0;
function closeSource() { sourceRequest++; document.getElementById('source-dialog').close(); }

async function openSource(id, library = currentKnowledgeBase) {
    const request = ++sourceRequest;
    const dialog = document.getElementById('source-dialog');
    const title = document.getElementById('source-title');
    const meta = document.getElementById('source-meta');
    const text = document.getElementById('source-content');
    title.textContent = '正在读取原文';
    meta.textContent = id;
    text.textContent = '请稍候…';
    if (!dialog.open) dialog.showModal();
    try {
        const data = await responseJSON(await fetch(libraryURL('/api/knowledge/sources/' + encodeURIComponent(id), library)));
        if (request !== sourceRequest) return;
        const info = data.metadata || {};
        title.textContent = info.title || '知识库原文';
        meta.textContent = [id, info.filename || '旧资料未记录文件名', '版本 ' + (info.version || '未注明'),
            info.part ? '片段 ' + info.part + '/' + info.parts : '', info.page ? '第 ' + info.page + ' 页' : ''].filter(Boolean).join(' · ');
        text.textContent = data.original_content ?? data.content;
    } catch (err) {
        if (request !== sourceRequest) return;
        title.textContent = '暂时无法查看引用';
        text.textContent = err.message;
    }
}

document.getElementById('source-dialog').addEventListener('close', () => { sourceRequest++; });

function sourceMetaText(info, chars) {
    return [
        info.filename || '手动录入或旧资料',
        '版本 ' + (info.version || '未注明'),
        info.part ? '片段 ' + info.part + '/' + info.parts : '',
        info.page ? '第 ' + info.page + ' 页' : '',
        chars ? chars + ' 字' : '',
    ].filter(Boolean).join(' · ');
}

function buildSourceItem(source, library) {
    const info = source.metadata || {};
    const item = document.createElement('div');
    item.className = 'doc-item';

    const header = document.createElement('div');
    header.className = 'doc-item-header';

    const titleGroup = document.createElement('div');
    titleGroup.className = 'doc-item-title';
    const title = document.createElement('strong');
    title.textContent = info.title || '未命名资料';
    titleGroup.appendChild(title);
    titleGroup.appendChild(citationButton(source.source_id));
    header.appendChild(titleGroup);

    const actions = document.createElement('div');
    actions.className = 'doc-item-actions';
    if (pendingDeleteSourceId === source.source_id) {
        const confirmBtn = document.createElement('button');
        confirmBtn.type = 'button';
        confirmBtn.className = 'danger-btn';
        confirmBtn.textContent = '确认删除';
        confirmBtn.onclick = () => deleteKnowledgeSource(source.source_id, library);
        const cancelBtn = document.createElement('button');
        cancelBtn.type = 'button';
        cancelBtn.className = 'secondary-btn';
        cancelBtn.textContent = '取消';
        cancelBtn.onclick = () => {
            pendingDeleteSourceId = null;
            renderKnowledgeSources(library);
        };
        actions.appendChild(confirmBtn);
        actions.appendChild(cancelBtn);
    } else {
        const deleteBtn = document.createElement('button');
        deleteBtn.type = 'button';
        deleteBtn.className = 'secondary-btn';
        deleteBtn.textContent = '删除';
        deleteBtn.onclick = () => {
            if (knowledgeBusy) return;
            pendingDeleteFilename = null;
            pendingDeleteSourceId = source.source_id;
            renderKnowledgeSources(library);
        };
        actions.appendChild(deleteBtn);
    }
    header.appendChild(actions);
    item.appendChild(header);

    const meta = document.createElement('div');
    meta.className = 'doc-item-meta';
    meta.textContent = sourceMetaText(info, source.chars);
    item.appendChild(meta);

    const preview = document.createElement('p');
    const text = source.preview || '';
    preview.textContent = text + (source.chars > text.length ? '…' : '');
    item.appendChild(preview);
    return item;
}

function groupKnowledgeSources(sources) {
    const entries = [];
    const byFile = new Map();
    for (const source of sources) {
        const filename = source.metadata && source.metadata.filename;
        if (!filename) {
            entries.push({filename: null, items: [source]});
            continue;
        }
        if (!byFile.has(filename)) {
            const group = {filename, items: []};
            byFile.set(filename, group);
            entries.push(group);
        }
        byFile.get(filename).items.push(source);
    }
    return entries;
}

function renderKnowledgeSources(library = currentKnowledgeBase) {
    const target = document.getElementById('knowledge-sources');
    target.replaceChildren();
    if (!knowledgeSources.length) {
        target.textContent = '当前知识库暂无资料。';
        return;
    }
    for (const group of groupKnowledgeSources(knowledgeSources)) {
        if (!group.filename || group.items.length === 1) {
            target.appendChild(buildSourceItem(group.items[0], library));
            continue;
        }
        const firstInfo = group.items[0].metadata || {};
        const versions = [...new Set(group.items.map(item => (item.metadata && item.metadata.version) || '未注明'))];
        const totalChars = group.items.reduce((sum, item) => sum + (item.chars || 0), 0);

        const card = document.createElement('div');
        card.className = 'doc-item doc-group';

        const header = document.createElement('div');
        header.className = 'doc-item-header';

        const titleGroup = document.createElement('div');
        titleGroup.className = 'doc-item-title';
        const title = document.createElement('strong');
        title.textContent = firstInfo.title || group.filename;
        const badge = document.createElement('span');
        badge.className = 'doc-group-badge';
        badge.textContent = group.items.length + ' 个片段';
        titleGroup.appendChild(title);
        titleGroup.appendChild(badge);
        header.appendChild(titleGroup);

        const actions = document.createElement('div');
        actions.className = 'doc-item-actions';
        if (pendingDeleteFilename === group.filename) {
            const confirmBtn = document.createElement('button');
            confirmBtn.type = 'button';
            confirmBtn.className = 'danger-btn';
            confirmBtn.textContent = '确认删全部 ' + group.items.length + ' 片';
            confirmBtn.onclick = () => deleteKnowledgeFile(group.filename, library);
            const cancelBtn = document.createElement('button');
            cancelBtn.type = 'button';
            cancelBtn.className = 'secondary-btn';
            cancelBtn.textContent = '取消';
            cancelBtn.onclick = () => {
                pendingDeleteFilename = null;
                renderKnowledgeSources(library);
            };
            actions.appendChild(confirmBtn);
            actions.appendChild(cancelBtn);
        } else {
            const deleteBtn = document.createElement('button');
            deleteBtn.type = 'button';
            deleteBtn.className = 'secondary-btn';
            deleteBtn.textContent = '删除整份文件';
            deleteBtn.onclick = () => {
                if (knowledgeBusy) return;
                pendingDeleteSourceId = null;
                pendingDeleteFilename = group.filename;
                renderKnowledgeSources(library);
            };
            actions.appendChild(deleteBtn);
        }
        header.appendChild(actions);
        card.appendChild(header);

        const meta = document.createElement('div');
        meta.className = 'doc-item-meta';
        meta.textContent = [group.filename, '版本 ' + versions.join(' / '), totalChars ? '共 ' + totalChars + ' 字' : ''].filter(Boolean).join(' · ');
        card.appendChild(meta);

        const details = document.createElement('details');
        details.className = 'doc-group-parts';
        if (group.items.some(item => item.source_id === pendingDeleteSourceId)) {
            details.open = true;
        }
        const summary = document.createElement('summary');
        summary.textContent = '展开查看全部 ' + group.items.length + ' 个片段';
        details.appendChild(summary);
        for (const item of group.items) {
            details.appendChild(buildSourceItem(item, library));
        }
        card.appendChild(details);
        target.appendChild(card);
    }
}

async function loadKnowledgeSources() {
    const revision = viewRevision;
    const library = currentKnowledgeBase;
    const target = document.getElementById('knowledge-sources');
    try {
        const data = await responseJSON(await fetch(libraryURL('/api/knowledge/sources', library)));
        if (revision !== viewRevision) return;
        knowledgeSources = Array.isArray(data.sources) ? data.sources : [];
        if (!knowledgeSources.some(item => item.source_id === pendingDeleteSourceId)) {
            pendingDeleteSourceId = null;
        }
        if (!knowledgeSources.some(item => item.metadata && item.metadata.filename === pendingDeleteFilename)) {
            pendingDeleteFilename = null;
        }
        renderKnowledgeSources(library);
    } catch (err) {
        if (revision !== viewRevision) return;
        target.textContent = '读取资料列表失败：' + err.message;
    }
}

async function deleteKnowledgeFile(filename, library = currentKnowledgeBase) {
    if (knowledgeBusy) return;
    const revision = viewRevision;
    const status = document.getElementById('knowledge-sources-status');
    knowledgeBusy = true;
    status.textContent = '正在删除文件 ' + filename + ' 的全部片段…';
    try {
        const params = new URLSearchParams({filename});
        if (library !== 'daily') params.set('knowledge_base', library);
        const data = await responseJSON(await fetch('/api/knowledge/files?' + params.toString(), {
            method: 'DELETE',
        }));
        pendingDeleteFilename = null;
        closeSource();
        if (revision === viewRevision) {
            status.textContent = '已删除文件 ' + filename + '（共 ' + (data.deleted || 0) + ' 个片段）。';
            document.getElementById('search-results').textContent = '知识库内容已更新，请重新检索。';
            await loadKnowledgeStats();
            await loadKnowledgeSources();
        }
    } catch (err) {
        if (revision === viewRevision) status.textContent = '删除文件失败：' + err.message;
    } finally {
        knowledgeBusy = false;
    }
}

async function deleteKnowledgeSource(sourceId, library = currentKnowledgeBase) {
    if (knowledgeBusy) return;
    const revision = viewRevision;
    const status = document.getElementById('knowledge-sources-status');
    knowledgeBusy = true;
    status.textContent = '正在删除资料 ' + sourceId + '…';
    try {
        await responseJSON(await fetch(libraryURL('/api/knowledge/sources/' + encodeURIComponent(sourceId), library), {
            method: 'DELETE',
        }));
        pendingDeleteSourceId = null;
        closeSource();
        if (revision === viewRevision) {
            status.textContent = '已删除资料 ' + sourceId + '。';
            document.getElementById('search-results').textContent = '知识库内容已更新，请重新检索。';
            await loadKnowledgeStats();
            await loadKnowledgeSources();
        }
    } catch (err) {
        if (revision === viewRevision) status.textContent = '删除失败：' + err.message;
    } finally {
        knowledgeBusy = false;
    }
}

async function searchKnowledge() {
    const revision = viewRevision;
    const query = document.getElementById('knowledge-query').value.trim();
    const target = document.getElementById('search-results');
    target.textContent = query ? '正在检索…' : '请先输入要查找的内容。';
    if (!query) return;
    try {
        const data = await responseJSON(await fetch(libraryURL('/api/knowledge/search'), {
            method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({query, top_k: 5})
        }));
        if (revision !== viewRevision) return;
        target.replaceChildren();
        for (const result of data.results || []) {
            const item = document.createElement('div');
            item.className = 'doc-item';
            item.appendChild(citationButton(result.source_id));
            const text = document.createElement('p');
            text.textContent = result.content.slice(0, 240) + (result.content.length > 240 ? '…' : '');
            item.appendChild(text);
            target.appendChild(item);
        }
        if (!data.results?.length) target.textContent = '没有检索到相关资料。';
    } catch (err) { if (revision !== viewRevision) return; target.textContent = '检索失败：' + err.message; }
}

function applyTheme(theme) {
    const next = theme === 'dark' ? 'dark' : 'light';
    if (document.documentElement && typeof document.documentElement.setAttribute === 'function') {
        document.documentElement.setAttribute('data-theme', next);
    }
    const btn = document.getElementById('theme-toggle');
    if (btn && typeof btn.setAttribute === 'function') {
        btn.setAttribute('aria-label', next === 'dark' ? '切换到浅色主题' : '切换到深色主题');
        btn.setAttribute('title', next === 'dark' ? '切换到浅色主题' : '切换到深色主题');
    }
    try {
        if (typeof localStorage !== 'undefined') localStorage.setItem('agent-platform-theme', next);
    } catch (err) {
        // 忽略受限环境下的存储写入失败。
    }
    return next;
}

function toggleTheme() {
    const current = (document.documentElement && typeof document.documentElement.getAttribute === 'function')
        ? document.documentElement.getAttribute('data-theme')
        : 'light';
    return applyTheme(current === 'dark' ? 'light' : 'dark');
}

try {
    if (typeof localStorage !== 'undefined') {
        const savedTheme = localStorage.getItem('agent-platform-theme');
        if (savedTheme === 'dark' || savedTheme === 'light') applyTheme(savedTheme);
    }
} catch (err) {
    // 忽略受限环境下的存储读取失败。
}
