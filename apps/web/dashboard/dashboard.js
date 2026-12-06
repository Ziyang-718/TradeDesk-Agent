(() => {
  const verdicts = {
    proceed: '可推进',
    conditions: '有条件推进',
    review: '人工复核',
    decline: '建议拒绝',
  };

  // Offline replay of demo/rules_eval.py --selftest using the example inquiries.
  const cases = [
    {
      id: 'C1', country: '德国', buyer: 'HANSA GMBH', product: 'LED 面板灯',
      amount: 8000, payment: 'T/T', verdict: 'proceed', score: 3,
      signals: [['good', 'GLEIF 存续'], ['good', '企业 MX']],
      summary: '主体存续、域名已注册多年且企业邮箱可用，评分处于可推进区间。',
      hardStops: [], floors: [], missing: [],
    },
    {
      id: 'C2', country: '法国', buyer: 'CARREFOUR', product: '宠物用品',
      amount: 45000, payment: 'NET30', verdict: 'conditions', score: 9.75,
      signals: [['good', '主体可查'], ['warn', '大额赊销']],
      summary: '首单金额和赊销条件触发结论底线，需附加付款和验货保障。',
      hardStops: [],
      floors: [
        ['F-01', '大额首单', '首单金额 45,000 美元，达到 20,000 美元门槛。'],
        ['F-02', '大额赊销', 'NET30 金额 45,000 美元，达到 10,000 美元门槛。'],
      ],
      missing: [],
      conditions: ['30% T/T 预付款，余款见提单副本', '不可撤销即期信用证', '出货前第三方验货'],
    },
    {
      id: 'C3', country: '美国', buyer: 'GLOBAL HOME SUPPLY LTD', product: '电热水壶',
      amount: 15000, payment: '50% 预付款', verdict: 'review', score: 33,
      signals: [['bad', '域名 45 天'], ['warn', '缺主体登记证据']],
      summary: '新域名、免费邮箱和主体证据缺失均需人工核对。',
      hardStops: [
        ['HS-03', '域名注册时间短', 'RDAP 显示域名注册 45 天，询盘金额超过 2,000 美元。'],
        ['HS-04', '高金额使用免费邮箱', '联系人使用 Gmail，询盘金额超过 5,000 美元。'],
        ['HS-05', '邮箱域与公司域不匹配', 'Gmail 与申报公司域不同，DNS 检查未发现企业 MX。'],
        ['HS-07', '缺少必填证据', '金额超过 5,000 美元，需提供主体登记证据。'],
      ],
      floors: [],
      missing: [['company_registry', '主体登记记录或可核验的 GLEIF LEI 记录']],
    },
    {
      id: 'C4', country: '古巴', buyer: 'ANGLO-CARIBBEAN CO., LTD.', product: 'LED 投光灯',
      amount: 12000, payment: 'T/T', verdict: 'decline', score: 34,
      signals: [['bad', '名单匹配 0.96'], ['bad', '国家高风险']],
      summary: '样例名单匹配超过硬停阈值，触发拒绝建议。',
      hardStops: [
        ['HS-01', '高置信度名单匹配', 'OFAC SDN 样例匹配分 0.96，超过 0.92 阈值。'],
        ['HS-03', '域名注册时间短', '样例域名注册 90 天，询盘金额超过 2,000 美元。'],
        ['HS-05', '邮箱域与公司域不匹配', '规则样例中，邮箱域与公司域不匹配且无企业 MX。'],
        ['HS-08', '国家风险等级高', '样例国家分级表标为高风险。'],
      ],
      floors: [], missing: [],
    },
  ];

  const matchesFilter = {
    all: () => true,
    attention: (item) => item.verdict === 'review' || item.verdict === 'decline',
    complete: (item) => item.verdict === 'proceed' || item.verdict === 'conditions',
  };
  const currency = new Intl.NumberFormat('en-US', {
    style: 'currency', currency: 'USD', maximumFractionDigits: 0,
  });

  const byId = (id) => document.getElementById(id);
  const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]);
  const modeToggle = document.querySelector('.topbar .mode-toggle');
  const filters = [...document.querySelectorAll('#cases [data-filter]')];
  const queue = byId('queue-rows');
  const detail = byId('case-detail');
  let sample = false;
  let databaseCases = [];
  let databaseTotal = 0;
  let databasePage = 1;
  let databaseQuery = '';
  let databaseLoading = false;
  const browser = document.createElement('div');
  browser.className = 'case-browser-controls';
  browser.innerHTML = '<label>搜索案例 <input type="search" maxlength="200" placeholder="询盘编号、买家或国家"></label><button type="button" data-prev>上一页</button><span data-page></span><button type="button" data-next>下一页</button><button type="button" data-reload>刷新</button>';
  byId('cases').insertBefore(browser, queue);
  const entries = (value) => Array.isArray(value) ? value : [];
  const textOf = (value) => typeof value === 'string' ? value : (value?.message || value?.description || value?.title || JSON.stringify(value));
  const fromDatabase = (item) => {
    const stops = entries(item.hardStops);
    const missing = entries(item.missing);
    const signals = [...stops.map((value) => ['bad', textOf(value)]), ...missing.map((value) => ['warn', textOf(value)])].slice(0, 3);
    return { ...item, id: String(item.caseId || item.id), verdict: item.verdict === 'proceed_with_conditions' ? 'conditions' : item.verdict === 'manual_review' ? 'review' : item.verdict,
      score: Number(item.score) || 0, hardStops: stops.map((value) => Array.isArray(value) ? value : [value.rule_id || value.code || '规则', value.title || value.name || '风险信号', textOf(value)]),
      floors: [], missing: missing.map((value) => Array.isArray(value) ? value : [value.evidence_type || value.type || '证据', textOf(value)]),
      conditions: entries(item.conditions).map(textOf), product: item.product || '—', signals: signals.length ? signals : [['good', '已有数据库结论']], summary: item.reviewStatus || '数据库查询结果' };
  };
  async function loadDatabaseCases() {
    if (!/^https?:$/.test(location.protocol)) return;
    databaseLoading = true; renderQueue();
    try {
      const params = new URLSearchParams({ page: String(databasePage), page_size: '100', q: databaseQuery, filter });
      const response = await fetch(`/api/inquiries?${params}`);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const result = await response.json();
      if (!Array.isArray(result.items) || !Number.isSafeInteger(result.total)) throw new Error('Invalid response');
      databaseCases = result.items.map(fromDatabase); databaseTotal = result.total; databasePage = result.page || databasePage;
    } catch { databaseCases = []; databaseTotal = 0; }
    databaseLoading = false; renderQueue();
  }
  let filter = 'all';
  let selectedId = null;

  function verdictPill(item) {
    const verdict = ['proceed', 'conditions', 'review', 'decline'].includes(item.verdict) ? item.verdict : '';
    return `<span class="verdict ${verdict}">${verdicts[item.verdict] || '待判定'}</span>`;
  }

  function renderRow(item) {
    const selected = item.id === selectedId;
    return `<button type="button" class="case-row${selected ? ' selected-row' : ''}" data-case="${escapeHtml(item.id)}"
      aria-pressed="${selected}" aria-controls="signals">
      <span class="buyer"><span class="case-id">${escapeHtml(item.id)}</span><strong>${escapeHtml(item.buyer)}</strong><small>${escapeHtml(item.country)} · ${escapeHtml(item.product)}</small></span>
      <span class="amount"><strong>${currency.format(Number(item.amount) || 0)}</strong><small>${escapeHtml(item.payment)}</small></span>
      <span class="signals">${item.signals.map(([type, label]) => `<span class="signal ${['good', 'warn', 'bad'].includes(type) ? type : 'warn'}">${escapeHtml(label)}</span>`).join('')}</span>
      <span>${verdictPill(item)}</span><span class="score">${(Number(item.score) || 0).toFixed(1)}</span><span class="arrow" aria-hidden="true">↗</span>
    </button>`;
  }

  function renderDetail(item) {
    if (!item) {
      detail.innerHTML = '<p>选中询盘后查看判定依据。</p>';
      return;
    }

    const rules = [...item.hardStops, ...item.floors];
    const ruleList = rules.length
      ? `<ul class="rules-list">${rules.map(([id, title, evidence]) => `<li><strong><code>${escapeHtml(id)}</code> ${escapeHtml(title)}</strong><p>${escapeHtml(evidence)}</p></li>`).join('')}</ul>`
      : '<p>未命中硬停规则或结论底线。</p>';
    const missingList = item.missing.length
      ? `<ul class="evidence-list">${item.missing.map(([id, label]) => `<li>${escapeHtml(label)} <code>${escapeHtml(id)}</code></li>`).join('')}</ul>`
      : '<p>样例结果没有缺失的必填证据。</p>';
    const conditions = item.conditions
      ? `<h4>保护条款</h4><ul class="evidence-list">${item.conditions.map((text) => `<li>${escapeHtml(text)}</li>`).join('')}</ul>`
      : '';

    detail.innerHTML = `
      <div class="detail-summary">
        <h3>${escapeHtml(item.id)} · ${escapeHtml(item.buyer)}</h3>
        ${verdictPill(item)}
        <p>${escapeHtml(item.summary)} 风险分数 ${(Number(item.score) || 0).toFixed(1)}。</p>
      </div>
      <div class="detail-grid">
        <div><h4>规则与证据</h4>${ruleList}</div>
        <div><h4>缺失证据</h4>${missingList}${conditions}</div>
      </div>
      <a class="text-link" href="#sources">查看来源记录 ↗</a>`;
  }

  function publish(item, message) {
    renderDetail(item);
    byId('desk-status').textContent = message;
    window.dispatchEvent(new CustomEvent('desk:change', { detail: { sample, caseId: selectedId } }));
  }

  function renderQueue() {
    const activeCases = sample ? cases : databaseCases;
    const visible = activeCases.filter(matchesFilter[filter]);
    if (!visible.some((item) => item.id === selectedId)) {
      selectedId = visible[0]?.id ?? null;
    }

    byId('data-mode').textContent = sample ? '演示模式' : (databaseLoading ? '数据库加载中' : '本地 SQLite');
    modeToggle.setAttribute('aria-pressed', sample);
    byId('review-count').textContent = activeCases.filter((item) => item.verdict === 'review').length;
    byId('stop-count').textContent = activeCases.filter((item) => item.hardStops.length > 0).length;
    byId('complete-count').textContent = activeCases.filter((item) => item.missing.length === 0).length;
    byId('complete-total').textContent = ` / ${activeCases.length}`;
    for (const button of filters) {
      const key = button.dataset.filter;
      button.querySelector('b').textContent = activeCases.filter(matchesFilter[key]).length;
      button.setAttribute('aria-pressed', key === filter);
      button.classList.toggle('selected', key === filter);
    }

    queue.innerHTML = visible.map(renderRow).join('');
    const empty = visible.length === 0;
    byId('queue-columns').hidden = empty;
    byId('queue-note').hidden = empty;
    byId('queue-empty').hidden = !empty;
    byId('empty-title').textContent = sample ? '没有符合筛选条件的询盘' : (databaseLoading ? '正在读取数据库' : '暂无匹配结果');
    byId('empty-description').textContent = sample ? '切换筛选可查看其他询盘。' : '可调整搜索词或筛选条件，或刷新查询。';
    byId('empty-sample').hidden = sample;
    browser.hidden = sample;
    browser.querySelector('input').value = databaseQuery;
    const pageCount = Math.max(1, Math.ceil(databaseTotal / 100));
    browser.querySelector('[data-page]').textContent = `第 ${databasePage} / ${pageCount} 页 · 共 ${databaseTotal} 条`;
    browser.querySelector('[data-prev]').disabled = databasePage <= 1 || databaseLoading;
    browser.querySelector('[data-next]').disabled = databasePage >= pageCount || databaseLoading;
    browser.querySelector('[data-reload]').disabled = databaseLoading;
    const item = visible.find((entry) => entry.id === selectedId);
    publish(item, `${sample ? '演示模式' : '空白模式'}，显示 ${visible.length} 件询盘${item ? `，已选 ${item.id}` : ''}。`);
  }

  for (const button of document.querySelectorAll('[data-mode-toggle]')) {
    button.addEventListener('click', () => {
      sample = !sample;
      filter = 'all';
      selectedId = null;
      renderQueue();
      if (!sample) loadDatabaseCases();
      if (button !== modeToggle) modeToggle.focus();
    });
  }
  for (const button of filters) {
    button.addEventListener('click', () => {
      filter = button.dataset.filter;
      databasePage = 1;
      if (!sample) loadDatabaseCases(); else renderQueue();
    });
  }
  queue.addEventListener('click', (event) => {
    const button = event.target.closest('[data-case]');
    if (!button) return;
    selectedId = button.dataset.case;
    for (const row of queue.querySelectorAll('[data-case]')) {
      const selected = row === button;
      row.setAttribute('aria-pressed', selected);
      row.classList.toggle('selected-row', selected);
    }
    const item = (sample ? cases : databaseCases).find((entry) => entry.id === selectedId);
    publish(item, `已选 ${item.id}，${verdicts[item.verdict]}。`);
  });

  browser.addEventListener('input', (event) => {
    if (!event.target.matches('input')) return;
    databaseQuery = event.target.value.trim(); databasePage = 1;
    clearTimeout(browser._timer); browser._timer = setTimeout(loadDatabaseCases, 250);
  });
  browser.addEventListener('click', (event) => {
    if (event.target.matches('[data-prev]') && databasePage > 1) databasePage--;
    else if (event.target.matches('[data-next]') && databasePage < Math.ceil(databaseTotal / 100)) databasePage++;
    else if (event.target.matches('[data-reload]')) { loadDatabaseCases(); return; }
    else return;
    loadDatabaseCases();
  });

  renderQueue();
  loadDatabaseCases();
})();
