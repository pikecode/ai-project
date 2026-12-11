const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function setup() {
    class Element {
        constructor(tag = '') { this.tagName = tag.toUpperCase(); this.children = []; this.textContent = ''; this.value = ''; this.files = []; }
        setAttribute(key, value) { this[key] = value; }
        showModal() { this.open = true; }
        close() { this.open = false; }
        appendChild(child) { this.children.push(child); }
        replaceChildren() { this.children = []; }
        addEventListener() {}
        set innerHTML(value) { throw new Error('Unexpected HTML rendering: ' + value); }
    }
    const elements = new Map();
    const documentElement = new Element('html');
    documentElement.getAttribute = key => documentElement[key] || null;
    const document = {
        documentElement,
        createElement: tag => new Element(tag),
        getElementById: id => {
            if (!elements.has(id)) elements.set(id, new Element());
            return elements.get(id);
        }
    };
    class FormData { append() {} }
    const context = vm.createContext({document, TextDecoder, AbortController, FormData, URLSearchParams, Blob, URL, console,
        fetch: async () => ({ok: true, json: async () => []})});
    vm.runInContext(fs.readFileSync(__dirname + '/app.js', 'utf8'), context);
    return {context, document, api: vm.runInContext('({readEvents, addMessage, updateMessage, send, openSource, previewKnowledge, importKnowledge, invalidateKnowledgePreview, addKnowledge, loadKnowledgeSources, deleteKnowledgeSource, loadModes, reloadModes, renderCapabilities, fillCustomSkillTemplate, editCustomSkill, forkSkillToCustom, saveCustomSkill, deleteCustomSkill, resetCustomSkillForm, loadModelPresets, fillPresetTemplate, saveModelPreset, switchModelPreset, deleteModelPreset, loadMemories, createMemory, toggleMemory, removeMemory, switchSkillMode, fillSkillExample, launchStarter, filterConversations, toggleWebSearch, buildMarkdownExport, exportMarkdown, loadConversations, toggleTheme})', context)};
}

function stream(text, bytewise = false) {
    const bytes = new TextEncoder().encode(text);
    return new ReadableStream({start(controller) {
        if (bytewise) for (const byte of bytes) controller.enqueue(Uint8Array.of(byte));
        else controller.enqueue(bytes);
        controller.close();
    }});
}

test('SSE handles Chinese UTF-8 and CRLF across individual network bytes', async () => {
    const {api} = setup();
    const events = [];
    await api.readEvents(stream('data: {"type":"message","content":"中文内容"}\r\n\r\ndata: {"type":"done"}\n\n', true), event => events.push(event));
    assert.equal(events.length, 2);
    assert.equal(events[0].content, '中文内容');
    assert.equal(events[1].type, 'done');
});

test('SSE rejects interrupted frames and reports server errors', async () => {
    const {api} = setup();
    await assert.rejects(api.readEvents(stream('data: {"type":"message"}'), () => {}), /中断/);
    await assert.rejects(api.readEvents(stream('data: {"type":"error"}\n\n'), () => {throw new Error('server failed');}), /server failed/);
});

test('chat content and updates are rendered as text', () => {
    const {api} = setup();
    const payload = '<img src=x onerror=alert(1)>';
    const element = api.addMessage(payload, 'assistant');
    assert.equal(element.textContent, payload);
    api.updateMessage(element, payload + '\n第二行');
    assert.equal(element.textContent, payload + '\n第二行');
});

test('send preserves attachment question and replaces final message instead of appending', async () => {
    const {api, context, document} = setup();
    vm.runInContext('selectedFileUrl = "uploads/test.pdf"', context);
    document.getElementById('message').value = '文件结论是什么？';
    let request;
    context.fetch = async (url, options) => {
        if (url === '/api/conversations') return {ok: true, json: async () => []};
        request = JSON.parse(options.body);
        return {ok: true, body: stream('data: {"type":"message","content":"回答"}\n\ndata: {"type":"done","response":"回答","conversation_id":"test"}\n\n', true)};
    };
    await api.send();
    assert.equal(request.message, '文件结论是什么？');
    assert.equal(request.attachment, 'uploads/test.pdf');
    assert.equal(document.getElementById('chat').children[1].textContent, '回答');
    assert.equal(document.getElementById('send').disabled, false);
});

test('skill mode is sent to the agent and scopes conversation history', async () => {
    const {api, context, document} = setup();
    vm.runInContext('currentSkill = "ai-product-due-diligence"', context);
    document.getElementById('message').value = '评估一个 AI 产品';
    let request;
    let historyUrl;
    context.fetch = async (url, options) => {
        if (url.startsWith('/api/conversations')) {
            historyUrl = url;
            return {ok: true, json: async () => []};
        }
        request = JSON.parse(options.body);
        return {ok: true, body: stream('data: {"type":"done","response":"完成","conversation_id":"skill-chat"}\n\n')};
    };
    await api.send();
    assert.equal(request.skill_id, 'ai-product-due-diligence');
    assert.match(historyUrl, /skill_id=ai-product-due-diligence/);
});

test('quote review Agent selects its workflow and sends the agent id', async () => {
    const {api, context, document} = setup();
    document.getElementById('skill-mode').value = 'agent:quote-review';
    vm.runInContext('switchSkillMode()', context);
    assert.equal(vm.runInContext('currentAgent', context), 'quote-review');
    assert.equal(document.getElementById('skill-banner').hidden, false);
    document.getElementById('message').value = '审阅我的报价';
    let request;
    context.fetch = async (url, options) => {
        if (url.startsWith('/api/conversations')) return {ok: true, json: async () => []};
        request = JSON.parse(options.body);
        return {ok: true, body: stream('data: {"type":"agent_step","content":"正在检查"}\n\ndata: {"type":"done","response":"审阅完成","conversation_id":"review-chat"}\n\n')};
    };
    await api.send();
    assert.equal(request.agent_id, 'quote-review');
    assert.equal(request.skill_id, null);
    assert.match(document.getElementById('task-status').textContent, /已完成/);
});

test('failed request keeps input and retries the same user message', async () => {
    const {api, context, document} = setup();
    document.getElementById('message').value = '不要丢失的问题';
    let attempt = 0;
    const payloads = [];
    context.fetch = async (url, options) => {
        if (url === '/api/conversations') return {ok: true, json: async () => []};
        payloads.push(JSON.parse(options.body));
        attempt++;
        const data = attempt === 1 ? 'data: {"type":"thinking","conversation_id":"cid"}\n\ndata: {"type":"error","content":"暂时不可用"}\n\n' : 'data: {"type":"done","response":"恢复成功","conversation_id":"cid"}\n\n';
        return {ok: true, body: stream(data)};
    };
    await api.send();
    assert.equal(document.getElementById('message').value, '不要丢失的问题');
    assert.equal(document.getElementById('retry').hidden, false);
    await vm.runInContext('retryLast()', context);
    assert.equal(payloads[1].retry, true);
    assert.equal(document.getElementById('chat').children.length, 2);
    assert.equal(document.getElementById('chat').children[1].textContent, '恢复成功');
});

test('cancel aborts network wait and restores controls without losing the question', async () => {
    const {api, context, document} = setup();
    document.getElementById('message').value = '等待取消的问题';
    context.fetch = (url, options) => {
        if (url === '/api/conversations') return Promise.resolve({ok: true, json: async () => []});
        return new Promise((resolve, reject) => options.signal.addEventListener('abort', () => {
            const error = new Error('aborted'); error.name = 'AbortError'; reject(error);
        }));
    };
    const pending = api.send();
    vm.runInContext('cancelRequest()', context);
    await pending;
    assert.equal(document.getElementById('send').disabled, false);
    assert.equal(document.getElementById('cancel').hidden, true);
    assert.equal(document.getElementById('message').value, '等待取消的问题');
    assert.match(document.getElementById('task-status').textContent, /已取消/);
});

test('side effects disable one-click retry', async () => {
    const {api, context, document} = setup();
    document.getElementById('message').value = '发送操作';
    context.fetch = async (url) => {
        if (url === '/api/conversations') return {ok: true, json: async () => []};
        return {ok: true, body: stream('data: {"type":"thinking","conversation_id":"cid"}\n\ndata: {"type":"tool_call","tools":[{"tool":"send_email"}]}\n\ndata: {"type":"error","content":"结果未知"}\n\n')};
    };
    await api.send();
    assert.equal(document.getElementById('retry').hidden, true);
    assert.match(document.getElementById('context-warning').textContent, /确认结果/);
});

test('citation buttons show escaped original text and file provenance', async () => {
    const {api, context, document} = setup();
    const id = 'KB-1234567890abcdef';
    const element = api.addMessage('<img onerror=alert(1)> [' + id + ']', 'assistant');
    assert.match(element.children[0].textContent, /<img/);
    assert.equal(element.children[1].textContent, id);
    context.fetch = async url => {
        assert.equal(url, '/api/knowledge/sources/' + id);
        return {ok: true, json: async () => ({content: 'generated metadata header', original_content: '<script>not executable</script>', metadata: {filename: '制度.md', title: '制度', version: '1.2', part: 2, parts: 3}})};
    };
    await element.children[1].onclick();
    assert.equal(document.getElementById('source-content').textContent, '<script>not executable</script>');
    assert.match(document.getElementById('source-meta').textContent, /制度.md.*1.2.*2\/3/);
    assert.equal(document.getElementById('source-dialog').open, true);
});

test('source race cannot display the previous document and missing sources are explained', async () => {
    const {api, context, document} = setup();
    const pending = [];
    context.fetch = () => new Promise(resolve => pending.push(resolve));
    const first = api.openSource('KB-1111111111111111');
    const second = api.openSource('KB-2222222222222222');
    pending[1]({ok: true, json: async () => ({content: 'second', metadata: {title: '第二份'}})});
    await second;
    pending[0]({ok: true, json: async () => ({content: 'first', metadata: {title: '第一份'}})});
    await first;
    assert.equal(document.getElementById('source-content').textContent, 'second');
    context.fetch = async () => ({ok: false, json: async () => ({detail: '当前知识库没有此引用'})});
    await api.openSource('KB-aaaaaaaaaaaaaaaa');
    assert.match(document.getElementById('source-content').textContent, /没有此引用/);
});

function previewData() {
    return {payload: {expires_at: 123456, parts: [{content: '# 标题\n第一行\n第二行', metadata: {filename: '资料.md', version: '1.0'}}]}, signature: 'a'.repeat(64)};
}

test('file preview requires a separate confirmation and metadata changes invalidate it', async () => {
    const {api, context, document} = setup();
    document.getElementById('knowledge-file').files = [{name: '资料.md', size: 30}];
    const calls = [];
    context.fetch = async (url, options) => {
        calls.push(url);
        if (url.endsWith('/preview')) return {ok: true, json: async () => previewData()};
        if (url.endsWith('/import')) {
            assert.deepEqual(JSON.parse(options.body), previewData());
            return {ok: true, json: async () => ({added: 1})};
        }
        return {ok: true, json: async () => ({total_documents: 1})};
    };
    await api.previewKnowledge();
    assert.deepEqual(calls, ['/api/knowledge/preview']);
    assert.match(document.getElementById('knowledge-preview-text').textContent, /第一行\n第二行/);
    api.invalidateKnowledgePreview();
    await api.importKnowledge();
    assert.deepEqual(calls, ['/api/knowledge/preview']);
    await api.previewKnowledge();
    await api.importKnowledge();
    assert.equal(calls.filter(url => url.endsWith('/import')).length, 1);
    assert.equal(document.getElementById('knowledge-import-btn').disabled, true);
});

test('a stale preview never enables confirmation for a changed file', async () => {
    const {api, context, document} = setup();
    document.getElementById('knowledge-file').files = [{name: 'a.md', size: 20}];
    let complete;
    context.fetch = () => new Promise(resolve => {complete = resolve;});
    const preview = api.previewKnowledge();
    api.invalidateKnowledgePreview();
    complete({ok: true, json: async () => previewData()});
    await preview;
    assert.equal(document.getElementById('knowledge-import-btn').disabled, true);
    assert.equal(document.getElementById('knowledge-preview-panel').hidden, true);
});

test('manual import preserves multiline content as one document', async () => {
    const {api, context, document} = setup();
    document.getElementById('knowledge-docs').value = '# 制度\n版本：1.0\n## 审批\n正文';
    let payload;
    context.fetch = async (url, options) => {
        if (options) payload = JSON.parse(options.body);
        return {ok: true, json: async () => ({success: true, total_documents: 1})};
    };
    await api.addKnowledge();
    assert.deepEqual(payload.documents, ['# 制度\n版本：1.0\n## 审批\n正文']);
});

test('switching libraries clears chat, attachments and preview and scopes requests', async () => {
    const {context, document} = setup();
    await new Promise(resolve => setImmediate(resolve));
    const urls = [];
    context.fetch = async url => { urls.push(url); return {ok: true, json: async () => url.includes('stats') ? {total_documents: 0} : []}; };
    vm.runInContext('selectedFileUrl = "uploads/old.pdf"; knowledgePreview = {old:true}; lastAttempt = {old:true}', context);
    document.getElementById('knowledge-base').value = 'test';
    vm.runInContext('switchKnowledgeBase()', context);
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(vm.runInContext('currentKnowledgeBase', context), 'test');
    assert.equal(vm.runInContext('selectedFileUrl', context), null);
    assert.equal(vm.runInContext('knowledgePreview', context), null);
    assert.equal(vm.runInContext('lastAttempt', context), null);
    assert(urls.includes('/api/conversations?knowledge_base=test'));
    assert(urls.includes('/api/knowledge/stats?knowledge_base=test'));
    vm.runInContext('knowledgeBusy = true', context);
    document.getElementById('knowledge-base').value = 'daily';
    vm.runInContext('switchKnowledgeBase()', context);
    assert.equal(document.getElementById('knowledge-base').value, 'test');
});

test('late history cannot populate a different library', async () => {
    const {context, document} = setup();
    await new Promise(resolve => setImmediate(resolve));
    let release;
    context.fetch = async url => {
        if (url.includes('/messages')) return new Promise(resolve => {release = resolve;});
        return {ok: true, json: async () => url.includes('stats') ? {} : []};
    };
    const pending = vm.runInContext('loadConversation("old")', context);
    document.getElementById('knowledge-base').value = 'test';
    vm.runInContext('switchKnowledgeBase()', context);
    release({ok: true, json: async () => [{role:'assistant', content:'旧库机密'}]});
    await pending;
    assert.equal(document.getElementById('chat').children.length, 0);
});

test('knowledge source list escapes text and requires confirmation before deleting', async () => {
    const {api, context, document} = setup();
    const id = 'KB-1234567890abcdef';
    let deleted = false;
    const calls = [];
    context.fetch = async (url, options = {}) => {
        calls.push((options.method || 'GET') + ' ' + url);
        if (options.method === 'DELETE') {
            deleted = true;
            return {ok: true, json: async () => ({success: true, deleted: 1, total_documents: 0})};
        }
        if (url.includes('/stats')) return {ok: true, json: async () => ({total_documents: deleted ? 0 : 1})};
        return {
            ok: true,
            json: async () => ({
                sources: deleted ? [] : [{
                    source_id: id,
                    metadata: {title: '<img onerror=alert(1)>制度', filename: 'policy.md', version: '1.0'},
                    preview: '<script>bad</script>正文',
                    chars: 21,
                }],
            }),
        };
    };
    await api.loadKnowledgeSources();
    const list = document.getElementById('knowledge-sources');
    assert.equal(list.children.length, 1);
    const firstItem = list.children[0];
    assert.equal(firstItem.children[0].children[0].children[0].textContent, '<img onerror=alert(1)>制度');
    assert.equal(firstItem.children[2].textContent, '<script>bad</script>正文');
    // 第一次点击“删除”只进入确认状态，不直接发 DELETE 请求。
    firstItem.children[0].children[1].children[0].onclick();
    assert.equal(calls.filter(c => c.startsWith('DELETE ')).length, 0);
    const actions = list.children[0].children[0].children[1].children;
    assert.equal(actions[0].textContent, '确认删除');
    assert.equal(actions[1].textContent, '取消');
    // 点击“确认删除”后发送 DELETE 并刷新统计和列表。
    await actions[0].onclick();
    assert(calls.includes('DELETE /api/knowledge/sources/' + id));
    assert.equal(list.textContent, '当前知识库暂无资料。');
    assert.match(document.getElementById('knowledge-sources-status').textContent, /已删除/);
});

test('late knowledge source list cannot overwrite another library', async () => {
    const {api, context, document} = setup();
    await new Promise(resolve => setImmediate(resolve));
    let release;
    context.fetch = async url => {
        if (url === '/api/knowledge/sources') return new Promise(resolve => {release = resolve;});
        if (url.includes('/sources')) return {ok: true, json: async () => ({sources: []})};
        return {ok: true, json: async () => url.includes('stats') ? {total_documents: 0} : []};
    };
    const pending = api.loadKnowledgeSources();
    document.getElementById('knowledge-base').value = 'test';
    vm.runInContext('switchKnowledgeBase()', context);
    await new Promise(resolve => setImmediate(resolve));
    release({ok: true, json: async () => ({sources: [{source_id: 'KB-1111111111111111', metadata: {title: '日常机密'}, preview: 'secret', chars: 6}]})});
    await pending;
    assert.equal(document.getElementById('knowledge-sources').textContent, '当前知识库暂无资料。');
});

test('modes are loaded dynamically and drive selector, description and example', async () => {
    const {api, context, document} = setup();
    context.fetch = async url => {
        if (url === '/api/modes') {
            return {
                ok: true,
                json: async () => ({
                    skills: [{
                        id: 'project-research',
                        type: 'skill',
                        label: '项目调研 Skill',
                        description: '按调研流程评估项目想法。',
                        example: '调研一个自动对账工具',
                    }],
                    agents: [{
                        id: 'quote-review',
                        type: 'agent',
                        label: 'AI 报价审阅 Agent',
                        description: '审阅报价单',
                        example: '审阅我的报价',
                    }],
                }),
            };
        }
        return {ok: true, json: async () => []};
    };
    await api.loadModes();
    const selector = document.getElementById('skill-mode');
    assert.deepEqual(
        selector.children.map(option => option.value),
        ['', 'skill:project-research', 'agent:quote-review']
    );
    selector.value = 'skill:project-research';
    api.switchSkillMode();
    assert.equal(vm.runInContext('currentSkill', context), 'project-research');
    assert.equal(document.getElementById('mode-description').textContent, '按调研流程评估项目想法。');
    api.fillSkillExample();
    assert.equal(document.getElementById('message').value, '调研一个自动对账工具');
});

test('assistant message renders collapsible trace panel with retrieval hits', async () => {
    const {api, context, document} = setup();
    document.getElementById('message').value = '查制度';
    const trace = {
        model: 'qwen3.5:4b',
        routed_model: false,
        mode: 'profile:general',
        knowledge_base: 'daily',
        duration_ms: 1250,
        steps: 2,
        agent_steps: [],
        tools: [{
            tool: 'knowledge_search',
            success: true,
            hits: [{
                source_id: 'KB-1234567890abcdef',
                vector_score: 0.82,
                lexical_score: 3.15,
                excerpted: true,
            }],
        }],
    };
    context.fetch = async url => {
        if (url.startsWith('/api/conversations')) return {ok: true, json: async () => []};
        return {
            ok: true,
            body: stream('data: ' + JSON.stringify({type: 'done', response: '结论', conversation_id: 'c1', trace}) + '\n\n'),
        };
    };
    await api.send();
    const assistantBubble = document.getElementById('chat').children[1];
    const details = assistantBubble.children.find(child => child.className === 'trace-panel');
    assert.ok(details);
    assert.match(details.children[0].textContent, /qwen3\.5:4b.*1\.3s.*2 步.*1 次工具/);
    const toolRow = details.children[1].children[1];
    assert.match(toolRow.children[0].textContent, /knowledge_search/);
    assert.equal(toolRow.children[1].children[0].textContent, 'KB-1234567890abcdef');
    assert.match(toolRow.children[1].children[1].textContent, /向量 0\.82.*词法 3\.15/);
});

test('knowledge import sends replace_existing when checkbox is checked and shows existing notice', async () => {
    const {api, context, document} = setup();
    document.getElementById('knowledge-file').files = [{name: 'policy.md', size: 40}];
    let importPayload;
    context.fetch = async (url, options) => {
        if (url.endsWith('/preview')) {
            return {
                ok: true,
                json: async () => ({
                    payload: {
                        expires_at: 123456,
                        existing_parts: 2,
                        parts: [{content: '# 制度\n新版', metadata: {filename: 'policy.md', version: '2.0'}}],
                    },
                    signature: 'b'.repeat(64),
                }),
            };
        }
        if (url.endsWith('/import')) {
            importPayload = JSON.parse(options.body);
            return {ok: true, json: async () => ({added: 1, replaced: 2, total: 1})};
        }
        return {ok: true, json: async () => ({total_documents: 1, sources: []})};
    };
    await api.previewKnowledge();
    assert.match(document.getElementById('knowledge-preview-meta').textContent, /已有同名旧版 2 个片段/);
    document.getElementById('knowledge-replace').checked = true;
    await api.importKnowledge();
    assert.equal(importPayload.replace_existing, true);
    assert.match(document.getElementById('knowledge-file-status').textContent, /已替换旧版 2 个片段/);
});

test('completed assistant reply supports one-click copy and Markdown export', async () => {
    const {api, context, document} = setup();
    let copied = null;
    let revoked = null;
    let clickedLink = null;
    context.navigator = {clipboard: {writeText: async text => { copied = text; }}};
    context.URL = {
        createObjectURL: () => 'blob:mock-report',
        revokeObjectURL: url => { revoked = url; },
    };
    const origCreate = document.createElement;
    document.createElement = tag => {
        const el = origCreate(tag);
        if (tag === 'a') el.click = () => { clickedLink = el; };
        return el;
    };
    document.getElementById('skill-mode').value = 'agent:quote-review';
    api.switchSkillMode();
    document.getElementById('message').value = '审阅报价';
    const trace = {model: 'qwen3.5:4b', mode: 'agent:quote-review', knowledge_base: 'daily', duration_ms: 18500, steps: 2, tools: []};
    context.fetch = async url => {
        if (url.startsWith('/api/conversations')) return {ok: true, json: async () => []};
        return {
            ok: true,
            body: stream('data: ' + JSON.stringify({type: 'done', response: '### 总体判断\n建议补充条款。', conversation_id: 'q1', trace}) + '\n\n'),
        };
    };
    await api.send();
    const bubble = document.getElementById('chat').children[1];
    const bar = bubble.children.find(child => child.className === 'message-actions');
    assert.ok(bar);
    assert.equal(bar.children[0].textContent, '复制内容');
    assert.equal(bar.children[1].textContent, '导出 .md');

    await bar.children[0].onclick();
    assert.equal(copied, '### 总体判断\n建议补充条款。');
    assert.equal(bar.children[0].textContent, '已复制');

    bar.children[1].onclick();
    assert.ok(clickedLink);
    assert.match(clickedLink.download, /^quote-review-\d{8}-\d{6}\.md$/);
    assert.equal(revoked, 'blob:mock-report');
    const exported = api.buildMarkdownExport('### 总体判断\n建议补充条款。', trace);
    assert.match(exported, /AI 报价审阅 Agent/);
    assert.match(exported, /qwen3\.5:4b（18\.5s）/);
    assert.match(exported, /### 总体判断/);
});

test('sidebar supports inline conversation rename and two-step delete clearing active chat', async () => {
    const {api, context, document} = setup();
    let conversations = [{id: 'conv-1', title: '旧标题'}];
    const calls = [];
    context.fetch = async (url, options = {}) => {
        const method = options.method || 'GET';
        calls.push(method + ' ' + url);
        if (method === 'PATCH') {
            const body = JSON.parse(options.body);
            conversations = [{id: 'conv-1', title: body.title}];
            return {ok: true, json: async () => conversations[0]};
        }
        if (method === 'DELETE') {
            conversations = [];
            return {ok: true, json: async () => ({success: true, id: 'conv-1'})};
        }
        return {ok: true, json: async () => conversations};
    };
    vm.runInContext('currentConversationId = "conv-1"', context);
    api.addMessage('历史内容', 'user');
    await api.loadConversations();

    const list = document.getElementById('conversations');
    assert.equal(list.children.length, 1);
    // 点击“改名”进入内联编辑，修改后点“保存”。
    list.children[0].children[1].children[0].onclick();
    list.children[0].children[0].value = '归档后的会话';
    await list.children[0].children[1].children[0].onclick();
    assert(calls.includes('PATCH /api/conversations/conv-1'));
    assert.equal(list.children[0].children[0].textContent, '归档后的会话');

    // 点击“删”仅进入确认态，不直接发送 DELETE。
    list.children[0].children[1].children[1].onclick();
    assert.equal(calls.filter(c => c.startsWith('DELETE ')).length, 0);
    await list.children[0].children[1].children[0].onclick();
    assert(calls.includes('DELETE /api/conversations/conv-1'));
    assert.equal(list.children.length, 0);
    assert.equal(vm.runInContext('currentConversationId', context), null);
    assert.equal(document.getElementById('chat').children.length, 0);
});

test('multi-part files group into collapsible card and support atomic whole-file delete', async () => {
    const {api, context, document} = setup();
    let grouped = [
        {source_id: 'KB-1111111111111111', metadata: {title: '员工手册', filename: 'handbook.pdf', version: '2026', part: 1, parts: 2, page: 1}, preview: '第1页正文', chars: 50},
        {source_id: 'KB-2222222222222222', metadata: {title: '员工手册', filename: 'handbook.pdf', version: '2026', part: 2, parts: 2, page: 2}, preview: '第2页正文', chars: 60},
        {source_id: 'KB-3333333333333333', metadata: {title: '单页通知', filename: 'notice.md', version: '1.0'}, preview: '通知内容', chars: 20},
    ];
    const calls = [];
    context.fetch = async (url, options = {}) => {
        const method = options.method || 'GET';
        calls.push(method + ' ' + url);
        if (method === 'DELETE' && url.startsWith('/api/knowledge/files')) {
            grouped = grouped.filter(item => item.metadata.filename !== 'handbook.pdf');
            return {ok: true, json: async () => ({success: true, deleted: 2, total_documents: 1})};
        }
        if (url.includes('/stats')) return {ok: true, json: async () => ({total_documents: grouped.length})};
        return {ok: true, json: async () => ({sources: grouped})};
    };
    await api.loadKnowledgeSources();
    const list = document.getElementById('knowledge-sources');
    // 3 条片段应渲染为 2 项：1 个分组卡片（handbook.pdf）+ 1 个单条卡片（notice.md）。
    assert.equal(list.children.length, 2);
    const groupCard = list.children[0];
    assert.match(groupCard.className, /doc-group/);
    assert.equal(groupCard.children[0].children[0].children[1].textContent, '2 个片段');
    // 第一次点“删除整份文件”只进入确认态。
    groupCard.children[0].children[1].children[0].onclick();
    assert.equal(calls.filter(c => c.startsWith('DELETE ')).length, 0);
    assert.equal(list.children[0].children[0].children[1].children[0].textContent, '确认删全部 2 片');
    // 点击确认删除整份文件。
    await list.children[0].children[0].children[1].children[0].onclick();
    assert(calls.includes('DELETE /api/knowledge/files?filename=handbook.pdf'));
    assert.equal(list.children.length, 1);
    assert.match(document.getElementById('knowledge-sources-status').textContent, /共 2 个片段/);
});

test('theme toggle switches light and dark modes and persists preference', () => {
    const {api, context, document} = setup();
    const store = new Map();
    context.localStorage = {
        getItem: k => store.get(k) || null,
        setItem: (k, v) => store.set(k, v),
    };
    assert.equal(api.toggleTheme(), 'dark');
    assert.equal(document.documentElement.getAttribute('data-theme'), 'dark');
    assert.equal(store.get('agent-platform-theme'), 'dark');
    assert.equal(api.toggleTheme(), 'light');
    assert.equal(document.documentElement.getAttribute('data-theme'), 'light');
});

function collectText(node) {
    if (!node) return '';
    return (node.textContent || '') + (node.children || []).map(collectText).join('');
}

test('assistant Markdown renders headings, tables, task lists, code blocks, citations and escapes XSS with zero innerHTML', async () => {
    const {api, context} = setup();
    let copied = null;
    context.navigator = {clipboard: {writeText: async text => { copied = text; }}};
    const id = 'KB-abcdef1234567890';
    const md = [
        '### 审阅结论 <img src=x onerror=alert(1)>',
        '',
        '核对要点：**分项合计 14000 元**，详见 `' + 'subtotal' + '` [' + id + ']',
        '',
        '| 项目 | 金额 |',
        '| --- | --- |',
        '| UI 设计 | 3000 |',
        '',
        '- [ ] 补充验收条款',
        '- [x] 核对总额',
        '',
        '```python demo.py',
        'print("<script>safe</script>")',
        '```',
        '',
        '### ',
    ].join('\n');
    const bubble = api.addMessage(md, 'assistant');
    assert.match(bubble.className, /rich-markdown/);
    const body = bubble.children[0];
    assert.equal(body.className, 'md-body');
    const tags = body.children.map(el => el.tagName);
    assert.deepEqual(tags, ['H3', 'P', 'DIV', 'UL', 'DIV', 'H3']);
    assert.match(collectText(body.children[0]), /<img src=x onerror=alert\(1\)>/);

    // 段落包含加粗、行内代码与可点击引用按钮。
    const para = body.children[1];
    assert.ok(para.children.some(el => el.tagName === 'STRONG' && collectText(el) === '分项合计 14000 元'));
    assert.ok(para.children.some(el => el.tagName === 'CODE' && el.textContent === 'subtotal'));
    assert.ok(para.children.some(el => el.tagName === 'BUTTON' && el.textContent === id));

    // 表格包含表头和数据行。
    const table = body.children[2].children[0];
    assert.equal(table.tagName, 'TABLE');
    assert.equal(collectText(table.children[0]), '项目金额');
    assert.equal(collectText(table.children[1]), 'UI 设计3000');

    // 任务清单正确解析未完成/已完成项。
    const ul = body.children[3];
    assert.equal(ul.children.length, 2);
    assert.equal(ul.children[0].className, 'md-task');
    assert.equal(ul.children[0].children[0].textContent, '[ ]');
    assert.equal(ul.children[1].children[0].textContent, '[x]');

    // 代码块带语言标题与一键复制按钮。
    const codeBox = body.children[4];
    assert.equal(codeBox.className, 'md-code-block');
    assert.equal(codeBox.children[0].children[0].textContent, 'python');
    const copyBtn = codeBox.children[0].children[1];
    assert.equal(copyBtn.textContent, '复制代码');
    await copyBtn.onclick();
    assert.equal(copied, 'print("<script>safe</script>")');
    assert.equal(copyBtn.textContent, '已复制');
});

test('sidebar search filters conversations in real time and shows empty state', async () => {
    const {api, context, document} = setup();
    context.fetch = async () => ({
        ok: true,
        json: async () => [
            {id: 'c1', title: '企业官网报价审阅'},
            {id: 'c2', title: 'AI 客服立项尽调'},
        ],
    });
    await api.loadConversations();
    const list = document.getElementById('conversations');
    assert.equal(list.children.length, 2);

    document.getElementById('conversation-search').value = '报价';
    api.filterConversations();
    assert.equal(list.children.length, 1);
    assert.equal(list.children[0].children[0].textContent, '企业官网报价审阅');

    document.getElementById('conversation-search').value = '不存在的关键词';
    api.filterConversations();
    assert.equal(list.children.length, 1);
    assert.equal(list.children[0].textContent, '没有匹配的会话');

    document.getElementById('conversation-search').value = '';
    api.filterConversations();
    assert.equal(list.children.length, 2);
});

test('starter card switches to target agent mode and prefills example prompt', () => {
    const {api, context, document} = setup();
    api.launchStarter('agent:quote-review');
    assert.equal(vm.runInContext('currentAgent', context), 'quote-review');
    assert.equal(document.getElementById('skill-banner').hidden, false);
    assert.match(document.getElementById('message').value, /客户需求：制作一个 5 页企业官网/);
});

test('trace panel displays deterministic verification results and revision count', async () => {
    const {api, context, document} = setup();
    document.getElementById('message').value = '审阅报价';
    const trace = {
        model: 'qwen3.5:4b',
        routed_model: false,
        mode: 'agent:quote-review',
        knowledge_base: 'daily',
        duration_ms: 4200,
        steps: 3,
        agent_steps: ['第一阶段：拆解', '第二阶段：审阅', '确定性核验通过'],
        tools: [],
        verification: {
            passed: true,
            revisions: 1,
            checks: [
                {name: 'required_sections', passed: true, detail: '全部必填章节齐全'},
                {name: 'quote_arithmetic_reported', passed: true, detail: '已明确指出分项合计 14000 元与总价不一致'},
            ],
        },
    };
    context.fetch = async url => {
        if (url.startsWith('/api/conversations')) return {ok: true, json: async () => []};
        return {
            ok: true,
            body: stream('data: ' + JSON.stringify({type: 'done', response: '审阅完成', conversation_id: 'v1', trace}) + '\n\n'),
        };
    };
    await api.send();
    const bubble = document.getElementById('chat').children[1];
    const details = bubble.children.find(child => child.className === 'trace-panel');
    assert.ok(details);
    assert.match(details.children[0].textContent, /核验通过/);
    const verifyRow = details.children[1].children.find(row => row.textContent.includes('自动修正 1 轮'));
    assert.ok(verifyRow);
    assert.match(verifyRow.textContent, /全部必填章节齐全/);
    assert.match(verifyRow.textContent, /14000 元/);
});

test('trace panel displays auto-routed skill and progressive disclosure status', async () => {
    const {api, context, document} = setup();
    document.getElementById('message').value = '帮我做一轮立项调研';
    const trace = {
        model: 'qwen3.5:4b',
        routed_model: false,
        mode: 'profile:general',
        knowledge_base: 'daily',
        duration_ms: 2100,
        steps: 2,
        auto_routed_skill: 'project-research',
        skill_disclosure: 'progressive',
        agent_steps: ['自动命中 Skill：项目调研 Skill（渐进式加载）'],
        tools: [{tool: 'read_skill_resource', success: true}],
    };
    context.fetch = async url => {
        if (url.startsWith('/api/conversations')) return {ok: true, json: async () => []};
        return {
            ok: true,
            body: stream('data: ' + JSON.stringify({type: 'done', response: '调研结论', conversation_id: 's1', trace}) + '\n\n'),
        };
    };
    await api.send();
    const bubble = document.getElementById('chat').children[1];
    const details = bubble.children.find(child => child.className === 'trace-panel');
    assert.ok(details);
    assert.match(details.children[0].textContent, /自动命中 project-research/);
    const skillRow = details.children[1].children.find(row => row.textContent.includes('自动路由 Skill'));
    assert.ok(skillRow);
    assert.match(skillRow.textContent, /project-research（渐进式按需加载）/);
});

test('high-risk approval event renders inline card and resumes stream on user approval', async () => {
    const {api, context, document} = setup();
    document.getElementById('message').value = '保存报告到 report.md';
    let approvePayload = null;
    context.fetch = async (url, options = {}) => {
        if (url.startsWith('/api/conversations')) return {ok: true, json: async () => []};
        if (url === '/api/chat/stream') {
            return {
                ok: true,
                body: stream(
                    'data: ' + JSON.stringify({
                        type: 'approval_required',
                        approval_id: '00000000-0000-0000-0000-000000000001',
                        conversation_id: 'conv-hitl',
                        knowledge_base: 'daily',
                        tools: [{id: 't1', tool: 'write_file', label: '写入本地工作区文件', parameters: {path: 'report.md', content: '<script>safe</script>'}}],
                    }) + '\n\n'
                ),
            };
        }
        if (url === '/api/chat/approve/stream') {
            approvePayload = JSON.parse(options.body);
            return {
                ok: true,
                body: stream(
                    'data: ' + JSON.stringify({
                        type: 'done',
                        conversation_id: 'conv-hitl',
                        response: '已写入 report.md。',
                        trace: {
                            model: 'qwen3.5:4b',
                            mode: 'profile:general',
                            knowledge_base: 'daily',
                            duration_ms: 900,
                            steps: 2,
                            tools: [{tool: 'write_file', success: true}],
                            approvals: [{decision: 'approved', tools: ['write_file']}],
                        },
                    }) + '\n\n'
                ),
            };
        }
        return {ok: true, json: async () => ({})};
    };

    await api.send();
    const bubble = document.getElementById('chat').children[1];
    const card = bubble.children.find(child => child.className === 'approval-card');
    assert.ok(card);
    assert.equal(card.children[0].textContent, '需要人工确认高风险操作');
    const actions = card.children.find(child => child.className === 'approval-actions');
    assert.equal(actions.children[0].textContent, '批准并继续');
    assert.equal(actions.children[1].textContent, '拒绝执行');

    // 点击“批准并继续”后恢复流式执行并在 Trace 中记录人工审批。
    await actions.children[0].onclick();
    assert.deepEqual(approvePayload, {
        approval_id: '00000000-0000-0000-0000-000000000001',
        decision: 'approved',
    });
    const details = bubble.children.find(child => child.className === 'trace-panel');
    assert.ok(details);
    const approvalRow = details.children[1].children.find(row => row.textContent.includes('人工审批'));
    assert.ok(approvalRow);
    assert.match(approvalRow.textContent, /已批准 write_file/);
});

test('capabilities workbench renders skill/agent cards and supports hot reload', async () => {
    const {api, context, document} = setup();
    const calls = [];
    context.fetch = async (url, options = {}) => {
        calls.push((options.method || 'GET') + ' ' + url);
        if (url === '/api/modes/reload') {
            return {
                ok: true,
                json: async () => ({
                    reloaded: true,
                    skills_count: 1,
                    agents_count: 1,
                    skills: [{
                        id: 'project-research',
                        type: 'skill',
                        label: '项目调研 Skill',
                        description: '渐进式加载项目调研流程',
                        example: '帮我调研一个产品',
                        disclosure: 'progressive',
                        allowed_tools: ['web_search'],
                        files: ['SKILL.md', 'examples/idea-brief.md'],
                        triggers: ['项目调研', '最小验证计划'],
                        model: 'qwen3.5:4b',
                    }],
                    agents: [{
                        id: 'contract-review',
                        type: 'agent',
                        label: '合同审阅 Agent',
                        description: '两阶段合同审阅',
                        example: '审阅协议草稿',
                        stages: [{id: 'extract', label: '拆解'}, {id: 'review', label: '审阅'}],
                        verifiers: ['required_sections'],
                        max_revisions: 1,
                        model: 'qwen3.5:4b',
                    }],
                }),
            };
        }
        return {ok: true, json: async () => []};
    };

    await api.reloadModes();
    assert(calls.includes('POST /api/modes/reload'));
    assert.match(document.getElementById('capabilities-status').textContent, /已热重载：1 个 Skill，1 个 Agent/);

    const agentCards = document.getElementById('agent-cards');
    const skillCards = document.getElementById('skill-cards');
    assert.equal(agentCards.children.length, 1);
    assert.equal(skillCards.children.length, 1);
    assert.match(collectText(agentCards.children[0]), /合同审阅 Agent.*拆解 → 审阅/);
    assert.match(collectText(skillCards.children[0]), /渐进式按需加载.*项目调研 · 最小验证计划/);

    // 点击 Agent 卡片上的“立即试用”切换到该 Agent 并填入示例。
    const tryBtn = agentCards.children[0].children.find(el => el.className === 'cap-footer').children[0];
    tryBtn.onclick();
    assert.equal(vm.runInContext('currentAgent', context), 'contract-review');
    assert.equal(document.getElementById('message').value, '审阅协议草稿');
});

test('web search toggle sends enable_web_search in chat stream payload', async () => {
    const {api, context, document} = setup();
    assert.equal(api.toggleWebSearch(), true);
    assert.equal(document.getElementById('web-search-toggle')['aria-pressed'], 'true');
    document.getElementById('message').value = '查一下今天 AI 新闻';
    let payload = null;
    context.fetch = async (url, options = {}) => {
        if (url.startsWith('/api/conversations')) return {ok: true, json: async () => []};
        payload = JSON.parse(options.body);
        return {
            ok: true,
            body: stream('data: ' + JSON.stringify({type: 'done', response: '已联网检索', conversation_id: 'w1'}) + '\n\n'),
        };
    };
    await api.send();
    assert.equal(payload.enable_web_search, true);
    assert.equal(api.toggleWebSearch(), false);
    assert.equal(document.getElementById('web-search-toggle')['aria-pressed'], 'false');
});

test('workflow stage checkpoint renders plan preview and sends optional user feedback', async () => {
    const {api, context, document} = setup();
    document.getElementById('message').value = '深度调研开源 Agent 框架';
    let resumeBody = null;
    context.fetch = async (url, options = {}) => {
        if (url.startsWith('/api/conversations')) return {ok: true, json: async () => []};
        if (url === '/api/chat/stream') {
            return {
                ok: true,
                body: stream(
                    'data: ' + JSON.stringify({
                        type: 'approval_required',
                        approval_id: '00000000-0000-0000-0000-000000000099',
                        conversation_id: 'conv-dr',
                        knowledge_base: 'daily',
                        tools: [{
                            id: 'checkpoint:plan',
                            tool: 'stage_confirmation',
                            label: '确认进入下一阶段（联网取证）',
                            parameters: {'阶段产出预览': '### 调研提纲\n- 对比 LangGraph 与 Dify'},
                        }],
                    }) + '\n\n'
                ),
            };
        }
        if (url === '/api/chat/approve/stream') {
            resumeBody = JSON.parse(options.body);
            return {
                ok: true,
                body: stream('data: ' + JSON.stringify({type: 'done', conversation_id: 'conv-dr', response: '调研报告完成'}) + '\n\n'),
            };
        }
        return {ok: true, json: async () => ({})};
    };

    await api.send();
    const bubble = document.getElementById('chat').children[1];
    const card = bubble.children.find(child => child.className === 'approval-card is-checkpoint');
    assert.ok(card);
    assert.equal(card.children[0].textContent, '请确认阶段计划后继续');
    const feedback = card.children.find(child => child.className === 'approval-feedback');
    assert.ok(feedback);
    feedback.value = '重点看中文文档和免费部署';
    const actions = card.children.find(child => child.className === 'approval-actions');
    assert.equal(actions.children[0].textContent, '确认并继续');
    await actions.children[0].onclick();
    assert.deepEqual(resumeBody, {
        approval_id: '00000000-0000-0000-0000-000000000099',
        decision: 'approved',
        reason: '重点看中文文档和免费部署',
    });
});

test('knowledge preview accepts docx and xlsx files alongside markdown and pdf', async () => {
    const {api, context, document} = setup();
    document.getElementById('knowledge-file').files = [{name: '报价单.xlsx', size: 1024}];
    const calls = [];
    context.fetch = async url => {
        calls.push(url);
        return {ok: true, json: async () => previewData()};
    };
    await api.previewKnowledge();
    assert.deepEqual(calls, ['/api/knowledge/preview']);
    assert.equal(document.getElementById('knowledge-import-btn').disabled, false);
});

test('model preset UI fills template, saves preset, switches model and sends model_preset_id', async () => {
    const {api, context, document} = setup();
    let savedBody = null;
    let chatBody = null;
    context.fetch = async (url, options = {}) => {
        if (url === '/api/models/presets' && options.method === 'POST') {
            savedBody = JSON.parse(options.body);
            return {
                ok: true,
                json: async () => ({
                    preset: {id: savedBody.id, label: savedBody.label, model: savedBody.model, base_url: savedBody.base_url, has_api_key: true, api_key_masked: 'sk-***1234', is_local: false, builtin: false},
                    presets: [
                        {id: 'default', label: '本地默认', model: 'qwen3.5:4b', is_local: true, builtin: true},
                        {id: savedBody.id, label: savedBody.label, model: savedBody.model, base_url: savedBody.base_url, has_api_key: true, api_key_masked: 'sk-***1234', is_local: false, builtin: false},
                    ],
                }),
            };
        }
        if (url === '/api/chat/stream') {
            chatBody = JSON.parse(options.body);
            return {
                ok: true,
                body: stream('data: ' + JSON.stringify({type: 'done', response: '来自强模型', conversation_id: 'm1'}) + '\n\n'),
            };
        }
        return {ok: true, json: async () => []};
    };

    api.fillPresetTemplate('deepseek');
    assert.equal(document.getElementById('preset-id').value, 'deepseek-chat');
    assert.equal(document.getElementById('preset-base-url').value, 'https://api.deepseek.com/v1');
    document.getElementById('preset-api-key').value = 'sk-test-1234';
    await api.saveModelPreset();
    assert.equal(savedBody.id, 'deepseek-chat');
    // 保存后自动清空页面密码框，防止残留。
    assert.equal(document.getElementById('preset-api-key').value, '');

    const selector = document.getElementById('model-preset');
    assert.deepEqual(selector.children.map(o => o.value), ['default', 'deepseek-chat']);
    selector.value = 'deepseek-chat';
    api.switchModelPreset();

    document.getElementById('message').value = '用强模型分析一下';
    await api.send();
    assert.equal(chatBody.model_preset_id, 'deepseek-chat');
});

test('user memory UI creates, toggles, deletes memories and renders trace memory count', async () => {
    const {api, context, document} = setup();
    let store = [];
    context.fetch = async (url, options = {}) => {
        const method = options.method || 'GET';
        if (url === '/api/memories' && method === 'POST') {
            const body = JSON.parse(options.body);
            store = [{id: 'm1', category: body.category, category_label: '业务口径', content: body.content, enabled: true}];
            return {ok: true, json: async () => ({memory: store[0], memories: store})};
        }
        if (url === '/api/memories/m1' && method === 'PATCH') {
            const body = JSON.parse(options.body);
            store = [{...store[0], enabled: body.enabled}];
            return {ok: true, json: async () => ({memory: store[0], memories: store})};
        }
        if (url === '/api/memories/m1' && method === 'DELETE') {
            store = [];
            return {ok: true, json: async () => ({deleted: true, memories: store})};
        }
        if (url === '/api/chat/stream') {
            return {
                ok: true,
                body: stream('data: ' + JSON.stringify({
                    type: 'done',
                    conversation_id: 'mem-c1',
                    response: '已按您的偏好答复。',
                    trace: {model: 'qwen3.5:4b', mode: 'profile:general', knowledge_base: 'daily', duration_ms: 400, steps: 1, tools: [], memories_used: 2},
                }) + '\n\n'),
            };
        }
        return {ok: true, json: async () => []};
    };

    document.getElementById('memory-category').value = 'business';
    document.getElementById('memory-input').value = '<script>safe</script>默认不含税';
    await api.createMemory();
    const list = document.getElementById('memory-list');
    assert.equal(list.children.length, 1);
    assert.match(collectText(list.children[0]), /<script>safe<\/script>默认不含税/);

    await api.toggleMemory('m1', false);
    assert.match(list.children[0].className, /is-disabled/);

    await api.removeMemory('m1');
    assert.match(list.textContent, /暂无长期记忆/);

    document.getElementById('message').value = '你好';
    await api.send();
    const bubble = document.getElementById('chat').children[1];
    const details = bubble.children.find(child => child.className === 'trace-panel');
    assert.ok(details.children[1].children.some(row => row.textContent.includes('已载入 2 条个人偏好/背景')));
});

test('custom skill studio fills template, saves, forks builtin, and deletes with zero innerHTML', async () => {
    const {api, context, document} = setup();
    const collectText = node => (node.textContent || '') + (node.children || []).map(collectText).join(' ');
    const builtinSkill = {
        id: 'ai-product-due-diligence',
        type: 'skill',
        source: 'builtin',
        label: 'AI 产品立项尽调 Skill',
        description: '立项尽调',
        allowed_tools: ['web_search'],
        triggers: ['立项尽调'],
        files: ['SKILL.md'],
        disclosure: 'progressive',
    };
    let savedPayload = null;
    context.fetch = async (url, options = {}) => {
        if (url === '/api/skills/custom' && options.method === 'POST') {
            savedPayload = JSON.parse(options.body);
            const custom = {
                id: savedPayload.id,
                type: 'skill',
                source: 'custom',
                label: savedPayload.label,
                description: savedPayload.description,
                allowed_tools: savedPayload.allowed_tools,
                triggers: savedPayload.triggers,
                files: ['SKILL.md'],
                disclosure: 'eager',
            };
            return {
                ok: true,
                json: async () => ({
                    skill: custom,
                    modes: {skills: [builtinSkill, custom], agents: []},
                }),
            };
        }
        if (url === '/api/skills/ai-product-due-diligence') {
            return {
                ok: true,
                json: async () => ({
                    skill: {...builtinSkill, instructions: '# 内置立项尽调指令'},
                }),
            };
        }
        if (url === '/api/skills/custom/weekly-report' && options.method === 'DELETE') {
            return {
                ok: true,
                json: async () => ({
                    deleted: true,
                    id: 'weekly-report',
                    modes: {skills: [builtinSkill], agents: []},
                }),
            };
        }
        return {ok: true, json: async () => ({})};
    };

    api.fillCustomSkillTemplate('weekly');
    assert.equal(document.getElementById('custom-skill-id').value, 'weekly-report');
    assert.equal(document.getElementById('custom-skill-tool-knowledge').checked, true);

    await api.saveCustomSkill();
    assert.equal(savedPayload.id, 'weekly-report');
    assert.deepEqual(savedPayload.allowed_tools, ['knowledge_search']);
    assert.ok(savedPayload.triggers.includes('周报'));

    const skillCards = document.getElementById('skill-cards');
    assert.equal(skillCards.children.length, 2);
    assert.match(collectText(skillCards.children[1]), /自定义 Skill/);
    assert.match(collectText(skillCards.children[1]), /周报提炼 Skill/);

    // 下拉模式选择器立即同步新 Skill
    const modeSelect = document.getElementById('skill-mode');
    assert.ok(modeSelect.children.some(opt => opt.value === 'skill:weekly-report'));

    // 复制内置 Skill 到编辑器
    await api.forkSkillToCustom('ai-product-due-diligence');
    assert.equal(document.getElementById('custom-skill-id').value, 'ai-product-due-diligence-custom');
    assert.match(document.getElementById('custom-skill-instructions').value, /内置立项尽调指令/);

    // 删除自定义 Skill 并回退当前选中态
    vm.runInContext('currentSkill = "weekly-report"', context);
    await api.deleteCustomSkill('weekly-report');
    assert.equal(vm.runInContext('currentSkill', context), null);
    assert.equal(skillCards.children.length, 1);
});
