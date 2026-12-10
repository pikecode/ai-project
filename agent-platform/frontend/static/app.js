let currentKnowledgeBase = 'daily';
let currentSkill = null;
let currentAgent = null;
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
    } catch (err) {
        // 保留默认模式选项，不阻塞基础聊天功能。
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
    newChat();
}
function fillSkillExample() {
    const mode = currentSkill ? findMode('skill', currentSkill) : currentAgent ? findMode('agent', currentAgent) : null;
    if (!mode || !mode.example) return;
    document.getElementById('message').value = mode.example;
    if (typeof document.getElementById('message').focus === 'function') document.getElementById('message').focus();
}
let currentConversationId = null;
let cachedConversations = [];
let editingConversationId = null;
let pendingDeleteConversationId = null;
let isStreaming = false;
let isUploading = false;
let selectedFileUrl = null;
let activeController = null;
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

    if (Array.isArray(trace.agent_steps) && trace.agent_steps.length) {
        const stageLine = document.createElement('div');
        stageLine.className = 'trace-row';
        stageLine.textContent = '阶段：' + trace.agent_steps.join(' → ');
        body.appendChild(stageLine);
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
    try {
        if (typeof navigator === 'undefined' || !navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') {
            throw new Error('当前浏览器环境不支持一键复制');
        }
        await navigator.clipboard.writeText(text);
        if (button) button.textContent = '已复制';
        taskStatus('已复制内容到剪贴板');
        if (typeof setTimeout === 'function' && button) {
            setTimeout(() => { button.textContent = '复制内容'; }, 1500);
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
    for (const c of cachedConversations) {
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
        messages.forEach(m => addMessage(m.content, m.role, m.attachment ? '附件：PDF' : '', m.trace || null, m.role === 'assistant'));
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
    taskStatus("就绪");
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
    if (!file.name.toLowerCase().endsWith('.pdf') || file.size > 50 * 1024 * 1024) {
        status.textContent = '请选择不超过 50 MiB 的 PDF 文件。';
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

async function send(retry = false) {
    if (isStreaming || isUploading) return;
    const input = document.getElementById('message');
    const text = input.value.trim() || (selectedFileUrl ? '请提取这份 PDF 的文字。' : '');
    if (!text) return;
    if (!retry) {
        addMessage(text, 'user');
        lastAttempt = {text, attachment: selectedFileUrl, accepted: false, canRetry: true,
            assistant: addMessage('正在处理…', 'assistant')};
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
    let completed = false;
    try {
        const response = await fetch('/api/chat/stream', {
            method: 'POST', headers: {'Content-Type': 'application/json'}, signal: activeController.signal,
            body: JSON.stringify({knowledge_base: currentKnowledgeBase, skill_id: currentSkill, agent_id: currentAgent, message: text, conversation_id: currentConversationId,
                attachment: attempt.attachment, retry: retry && attempt.accepted})
        });
        if (!response.ok) {
            if (response.status === 409) attempt.canRetry = false;
            await responseJSON(response);
        }
        await readEvents(response.body, event => {
            if (event.knowledge_base && event.knowledge_base !== currentKnowledgeBase) throw new Error('响应知识库不匹配');
            if (event.conversation_id) {
                currentConversationId = event.conversation_id;
                attempt.accepted = true;
            }
            if (event.type === 'thinking') taskStatus('模型正在处理…');
            if (event.type === 'agent_step') taskStatus(event.content);
            if (event.type === 'warning') showWarning(event.content);
            if (event.type === 'message') updateMessage(attempt.assistant, event.content);
            if (event.type === 'tool_call') {
                const labels = {knowledge_search: '检索知识库', read_file: '读取文件', sql_query: '查询数据库', pdf_extract: '提取 PDF', send_email: '发送邮件', write_file: '写入文件', http_request: '请求外部服务'};
                taskStatus('正在' + event.tools.map(t => labels[t.tool] || '使用工具').join('、') + '…');
                if (event.tools.some(t => ['send_email', 'write_file', 'http_request'].includes(t.tool))) {
                    attempt.canRetry = false;
                }
            }
            if (event.type === 'error') throw new Error(event.content);
            if (event.type === 'done') {
                completed = true;
                updateMessage(attempt.assistant, event.response, event.trace || null, true);
                taskStatus('已完成');
            }
        });
        if (!completed) throw new Error('任务未完成，连接已中断');
        if (input.value.trim() === text) input.value = '';
        selectedFileUrl = null;
        document.getElementById('selected-file').textContent = '';
        lastAttempt = null;
    } catch (err) {
        const canceled = err.name === 'AbortError';
        if (!attempt.accepted && (canceled || err instanceof TypeError)) {
            attempt.canRetry = false;
            showWarning('任务接收状态尚未确认，请先查看历史记录，再决定是否重新提交。');
        }
        const message = canceled ? '已取消本次请求。' : '处理失败：' + err.message;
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
    } catch (err) {
        document.getElementById('runtime-info').textContent = '无法读取模型信息，请检查后端服务。';
    }
}

document.getElementById('message').addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.isComposing) send();
});
loadConversations();
loadRuntime();
loadModes();

function switchTab(tab) {
    document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
    document.querySelectorAll('.tab-content').forEach(t => t.classList.remove('active'));
    document.querySelector('.tab[onclick="switchTab(\'' + tab + '\')"]').classList.add('active');
    document.getElementById(tab + '-tab').classList.add('active');
    if (tab === 'knowledge') {
        loadKnowledgeStats();
        loadKnowledgeSources();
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
    if (!/\.(md|markdown|txt|pdf)$/i.test(file.name) || file.size > 50 * 1024 * 1024) {
        status.textContent = '请选择不超过 50 MiB 的 Markdown、TXT 或 PDF。'; return;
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

function renderCitations(element, text) {
    const matches = [...text.matchAll(/\bKB-[a-f0-9]{16}\b/g)];
    if (!matches.length) { element.textContent = text; return; }
    element.replaceChildren();
    let cursor = 0;
    for (const match of matches) {
        const span = document.createElement('span');
        span.textContent = text.slice(cursor, match.index);
        element.appendChild(span);
        element.appendChild(citationButton(match[0]));
        cursor = match.index + match[0].length;
    }
    const tail = document.createElement('span');
    tail.textContent = text.slice(cursor);
    element.appendChild(tail);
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
