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
  const modeToggle = document.querySelector('.topbar .mode-toggle');
  const filters = [...document.querySelectorAll('#cases [data-filter]')];
  const queue = byId('queue-rows');
  const detail = byId('case-detail');
  let sample = false;
  let filter = 'all';
  let selectedId = null;

  function verdictPill(item) {
    return `<span class="verdict ${item.verdict}">${verdicts[item.verdict]}</span>`;
  }

  function renderRow(item) {
    const selected = item.id === selectedId;
    return `<button type="button" class="case-row${selected ? ' selected-row' : ''}" data-case="${item.id}"
      aria-pressed="${selected}" aria-controls="signals">
      <span class="buyer"><span class="case-id">${item.id}</span><strong>${item.buyer}</strong><small>${item.country} · ${item.product}</small></span>
      <span class="amount"><strong>${currency.format(item.amount)}</strong><small>${item.payment}</small></span>
      <span class="signals">${item.signals.map(([type, label]) => `<span class="signal ${type}">${label}</span>`).join('')}</span>
      <span>${verdictPill(item)}</span><span class="score">${item.score.toFixed(1)}</span><span class="arrow" aria-hidden="true">↗</span>
    </button>`;
  }

  function renderDetail(item) {
    if (!item) {
      detail.innerHTML = '<p>选中询盘后查看判定依据。</p>';
      return;
    }

    const rules = [...item.hardStops, ...item.floors];
    const ruleList = rules.length
      ? `<ul class="rules-list">${rules.map(([id, title, evidence]) => `<li><strong><code>${id}</code> ${title}</strong><p>${evidence}</p></li>`).join('')}</ul>`
      : '<p>未命中硬停规则或结论底线。</p>';
    const missingList = item.missing.length
      ? `<ul class="evidence-list">${item.missing.map(([id, label]) => `<li>${label} <code>${id}</code></li>`).join('')}</ul>`
      : '<p>样例结果没有缺失的必填证据。</p>';
    const conditions = item.conditions
      ? `<h4>保护条款</h4><ul class="evidence-list">${item.conditions.map((text) => `<li>${text}</li>`).join('')}</ul>`
      : '';

    detail.innerHTML = `
      <div class="detail-summary">
        <h3>${item.id} · ${item.buyer}</h3>
        ${verdictPill(item)}
        <p>${item.summary} 风险分数 ${item.score.toFixed(1)}。</p>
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
    const activeCases = sample ? cases : [];
    const visible = activeCases.filter(matchesFilter[filter]);
    if (!visible.some((item) => item.id === selectedId)) {
      selectedId = visible[0]?.id ?? null;
    }

    byId('data-mode').textContent = sample ? '演示模式' : '空白模式';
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
    byId('empty-title').textContent = sample ? '没有符合筛选条件的询盘' : '暂无询盘';
    byId('empty-description').textContent = sample ? '切换筛选可查看其他询盘。' : '开启演示数据可查看四种判定示例。';
    byId('empty-sample').hidden = sample;
    const item = visible.find((entry) => entry.id === selectedId);
    publish(item, `${sample ? '演示模式' : '空白模式'}，显示 ${visible.length} 件询盘${item ? `，已选 ${item.id}` : ''}。`);
  }

  for (const button of document.querySelectorAll('[data-mode-toggle]')) {
    button.addEventListener('click', () => {
      sample = !sample;
      filter = 'all';
      selectedId = null;
      renderQueue();
      if (button !== modeToggle) modeToggle.focus();
    });
  }
  for (const button of filters) {
    button.addEventListener('click', () => {
      filter = button.dataset.filter;
      renderQueue();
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
    const item = cases.find((entry) => entry.id === selectedId);
    publish(item, `已选 ${item.id}，${verdicts[item.verdict]}。`);
  });

  renderQueue();
})();
