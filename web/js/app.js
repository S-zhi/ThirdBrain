/** 同源只读检索。密钥仅保留在表单中，文档内容始终按文本显示。 */
(function () {
  'use strict';

  const byId = id => document.getElementById(id);
  const form = byId('queryForm');
  const question = byId('question');
  const key = byId('serviceKey');
  const namespace = byId('namespace');
  const version = byId('version');
  const controls = byId('controls');
  const button = byId('askButton');
  const status = byId('queryStatus');
  const loadingView = byId('loadingView');
  const resultView = byId('resultView');
  const results = byId('results');
  const health = byId('health');
  let demo = false;

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function setStatus(message = '', field) {
    form.querySelector('[aria-invalid]')?.removeAttribute('aria-invalid');
    status.hidden = !message;
    status.textContent = message;
    if (field) {
      field.setAttribute('aria-invalid', 'true');
      field.focus();
    }
  }

  function updateCount() {
    byId('charCount').textContent = `${question.value.length} / 1000`;
  }

  function firstSourceUrl(hit) {
    const urls = (hit.provenance || []).map(item => item.source_url);
    for (const value of [...urls, hit.source_origin?.url]) {
      if (!value) continue;
      try {
        const url = new URL(value, location.origin);
        if (['http:', 'https:'].includes(url.protocol)) return url.href;
      } catch {
        // 忽略无效来源，继续检查下一条证据。
      }
    }
    return null;
  }

  async function copyText(button, text) {
    let fallback;
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      fallback = element('textarea');
      fallback.readOnly = true;
      fallback.value = text;
      fallback.setAttribute('aria-label', '手动复制 API 文档');
      button.after(fallback);
      fallback.select();
      try {
        if (!document.execCommand('copy')) throw new Error();
      } catch {
        button.textContent = '请手动复制选中文本';
        fallback.addEventListener('blur', () => {
          fallback.remove();
          button.textContent = '复制文档';
        }, { once: true });
        return;
      }
      fallback.remove();
      button.focus();
    }
    button.textContent = '已复制';
    window.setTimeout(() => { button.textContent = '复制文档'; }, 2000);
  }

  // 仅解析摄取器生成的标题、围栏代码和参数表。其他 Markdown 保留原文。
  const headings = new Map([
    ['Description', '说明'], ['Prerequisites', '前置条件'], ['Signature', '函数签名'],
    ['Input Parameters', '输入参数'], ['Output Parameters', '输出参数与返回值'],
    ['Parameters', '参数'], ['Returns', '返回值'], ['Examples', '调用示例'],
  ]);

  function renderMarkdown(parent, text) {
    const lines = text.split(/\r?\n/);
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      if (!line.trim()) continue;
      if (line.startsWith('```')) {
        const code = [];
        while (++i < lines.length && !lines[i].startsWith('```')) code.push(lines[i]);
        parent.append(element('pre', code.join('\n')));
      } else if (/^#{1,4} /.test(line)) {
        const title = line.slice(line.indexOf(' ') + 1);
        parent.append(element('h3', headings.get(title) || title));
      } else if (line.startsWith('|') && /^\|[ :|-]+\|$/.test(lines[i + 1])) {
        const table = element('table');
        const start = i;
        for (; lines[i]?.startsWith('|'); i++) {
          if (i === start + 1) continue;
          const row = table.insertRow();
          for (const cell of lines[i].slice(1).replace(/\|$/, '').split(/(?<!\\)\|/)) {
            row.append(element(i === start ? 'th' : 'td', cell.trim().replaceAll('\\|', '|')));
          }
        }
        i--;
        parent.append(table);
      } else {
        parent.append(element('p', line));
      }
    }
  }

  function renderDocument(parent, hit) {
    if (hit.description) parent.append(element('p', hit.description));
    if (hit.signature) parent.append(element('h3', '函数签名'), element('pre', hit.signature));
    if (hit.parameters_md) renderMarkdown(parent, hit.parameters_md);
    if (hit.returns_json && hit.returns_json !== '[]') {
      let value = hit.returns_json;
      try {
        value = JSON.stringify(JSON.parse(value), null, 2);
      } catch {
        // 旧版文档也允许纯文本返回值。
      }
      if (hit.parameters_md?.includes('### Output Parameters')) {
        const raw = element('details', '', 'raw');
        raw.append(element('summary', '查看返回值 JSON'), element('pre', value));
        parent.append(raw);
      } else {
        parent.append(element('h3', '返回值'), element('pre', value));
      }
    }
    if (hit.examples?.length) {
      parent.append(element('h3', '调用示例'));
      for (const example of hit.examples) parent.append(element('pre', example));
    }
    if (!hit.signature && !hit.parameters_md && !hit.examples?.length && hit.source_markdown) {
      renderMarkdown(parent, hit.source_markdown);
    }
  }

  function showHit(hit, index) {
    const details = element('details');
    details.open = index === 0;
    const summary = element('summary');
    const label = element('span');
    const content = (hit.content || '').trim();
    const title = hit.name || content.match(/^# (.+)/)?.[1] || hit.title || hit.id;
    const meta = [hit.namespace, hit.version, hit.language].filter(Boolean).join(' · ');
    label.append(element('strong', title), element('span', meta, 'meta'));
    summary.append(element('span', String(index + 1).padStart(2, '0'), 'rank'), label);
    const body = element('div', '', 'detail');
    if (hit.deprecated) body.append(element('p', hit.deprecation_note || '此 API 已弃用'));
    if (hit.api_id) {
      renderDocument(body, hit);
    } else {
      const markdown = content.replace(/^# [^\n]+\n/, '').trim();
      if (hit.summary && !markdown.includes(hit.summary)) body.append(element('p', hit.summary));
      renderMarkdown(body, markdown);
    }
    if (!body.childElementCount) body.append(element('p', '当前文档未提供详细内容。'));

    const tools = element('div', '', 'tools');
    const copy = element('button', '复制文档');
    copy.type = 'button';
    copy.setAttribute('aria-live', 'polite');
    const documentText = hit.api_id
      ? [hit.description, hit.signature, hit.parameters_md, hit.returns_json, ...(hit.examples || [])]
          .filter(Boolean).join('\n')
      : content;
    const text = [title, meta, hit.summary, documentText || hit.source_markdown]
      .filter(Boolean).join('\n');
    copy.addEventListener('click', () => copyText(copy, text));
    tools.append(copy);
    const url = firstSourceUrl(hit);
    if (url) {
      const link = element('a', '查看来源 ↗');
      link.href = url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      tools.append(link);
    }
    body.append(tools);
    details.append(summary, body);
    results.append(details);
  }

  function rankedHits(data) {
    if (!data.found || data.abstention?.recommended) return [];
    // 回退检索时，按服务端融合顺序展示，避免弱 Wiki 结果挤掉原始文档。
    const ranks = new Map(data.recall_capsule?.items.map((item, index) => [item.id, index]));
    const hits = [...(data.knowledge_hits || []), ...(data.source_hits || [])];
    return hits.sort((a, b) => (ranks.get(a.id) ?? Infinity) - (ranks.get(b.id) ?? Infinity)
      || b.score - a.score);
  }

  function showResults(data, exact, limit, elapsed) {
    const hits = exact ? data.documents : rankedHits(data);
    const visible = hits.slice(0, limit);
    byId('resultState').textContent = `${visible.length} 条结果`;
    byId('latency').textContent = `${Math.round(elapsed)} ms`;
    if (visible.length) {
      visible.forEach(showHit);
    } else {
      const empty = element('div', '', 'empty');
      const reason = data.found ? '匹配度过低，无法提供可靠的调用依据' : '当前范围内没有匹配的文档';
      empty.append(element('strong', reason),
        element('p', '检查命名空间、版本和 API 名称，或改用综合检索描述调用场景。'));
      results.append(empty);
    }
    resultView.hidden = false;
    resultView.focus({ preventScroll: true });
    resultView.scrollIntoView({ block: 'start' });
  }

  async function submitQuestion(event) {
    event.preventDefault();
    if (controls.disabled || button.disabled) return;
    setStatus();
    resultView.hidden = true;
    results.replaceChildren();
    const query = question.value.trim();
    const filters = { namespace: namespace.value.trim(), version: version.value.trim() };
    if (!query) return setStatus('请输入 API 名称或调用问题。', question);
    if (!filters.namespace) return setStatus('请填写文档的完整命名空间。', namespace);
    if (!filters.version) return setStatus('请填写要查询的版本。', version);
    const credential = key.value.trim();
    if (demo && !credential) return setStatus('请输入启动演示时终端显示的服务密钥。', key);

    const exact = form.elements.mode.value === 'name';
    const top_k = Number(byId('topK').value);
    const payload = exact ? { query, query_type: 'name', filters, top_k } : {
      query, ...filters, top_k, wiki_id: 'wiki-1', budget: 'small',
      expand_relations: false, update_wiki: false,
    };
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 25000);
    const start = performance.now();
    controls.disabled = true;
    loadingView.hidden = false;
    try {
      const response = await fetch(exact ? '/api/v1/agent/query/once' : '/api/v1/retrieval/query', {
        method: 'POST', credentials: 'same-origin', redirect: 'error',
        headers: { 'Content-Type': 'application/json', ...(credential ? { 'X-API-Key': credential } : {}) },
        body: JSON.stringify(payload), signal: controller.signal,
      });
      if (!response.ok) {
        controls.disabled = false;
        if (response.status === 401 || response.status === 403) {
          return setStatus(credential ? '服务密钥无效或权限不足，请重新输入或联系管理员。' :
            '缺少服务密钥，请输入密钥或检查同源代理的鉴权配置。', key);
        }
        if (response.status === 422) return setStatus('请检查查询内容、命名空间、版本与结果上限。');
        if (response.status === 503) {
          const error = await response.json().catch(() => ({}));
          return setStatus(error.detail === 'Service authentication is not configured' ?
            '服务端未设置 KNOWLEDGE_API_KEY，请联系管理员。' :
            '检索服务暂不可用，请稍后重试。若仍失败，请检查数据库和向量模型配置。');
        }
        return setStatus(`检索失败（HTTP ${response.status}），请稍后重试。`);
      }
      const data = await response.json();
      showResults(data, exact, top_k, performance.now() - start);
    } catch (error) {
      setStatus(error.name === 'AbortError' ? '检索超过 25 秒，请稍后重试。' :
        '无法读取检索结果，请检查网络和网关配置后重试。');
    } finally {
      window.clearTimeout(timeout);
      controls.disabled = false;
      loadingView.hidden = true;
    }
  }

  function resetQuery() {
    resultView.hidden = true;
    results.replaceChildren();
    question.value = '';
    updateCount();
    question.focus();
  }

  async function checkHealth() {
    try {
      const response = await fetch('/health', { signal: AbortSignal.timeout(5000) });
      if (!response.ok) throw new Error();
      const data = await response.json();
      health.dataset.state = data.status;
      demo = data.mode === 'demo';
      if (demo) {
        health.textContent = '离线演示';
        namespace.value = data.namespace;
        version.value = data.version;
        key.placeholder = '输入演示密钥';
        question.placeholder = '试试 CreateTensor';
        byId('queryHelp').textContent = '使用终端显示的演示密钥，查询 CreateTensor。';
      } else if (data.status === 'degraded') {
        health.textContent = '服务未就绪';
        setStatus(!data.auth_configured ? '请联系管理员配置 KNOWLEDGE_API_KEY。' :
          !data.mongo ? '请检查 MongoDB 连接和索引初始化状态。' : '请检查向量模型配置和服务凭证。');
      } else {
        health.textContent = '服务在线';
      }
    } catch {
      health.textContent = '连接异常';
      health.dataset.state = 'degraded';
      setStatus('无法读取服务状态，请检查连接或刷新页面。');
    } finally {
      button.disabled = false;
    }
  }

  form.addEventListener('submit', submitQuestion);
  form.addEventListener('input', () => {
    setStatus();
    resultView.hidden = true;
  });
  form.addEventListener('change', event => {
    if (event.target.name === 'mode') {
      question.placeholder = event.target.value === 'name' ? '输入完整的 API 名称或 ID' :
        demo ? '试试 CreateTensor' : '输入 API 名称或描述你的调用场景…';
    }
  });
  question.addEventListener('input', updateCount);
  question.addEventListener('keydown', event => {
    if ((event.metaKey || event.ctrlKey) && event.key === 'Enter' && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
  byId('resetButton').addEventListener('click', resetQuery);
  question.value = (new URLSearchParams(location.search).get('q') || '').slice(0, 1000);
  updateCount();
  checkHealth();
})();
