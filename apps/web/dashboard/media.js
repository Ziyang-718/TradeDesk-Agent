(() => {
  const mount = document.querySelector('#media');
  if (!mount) return;

  const channels = {
    all: '全部',
    email: '邮件',
    whatsapp: 'WhatsApp',
    social: '社媒'
  };
  const sources = {
    email: '样例邮件归档',
    whatsapp: '样例对话导出',
    social: '样例公开帖文快照'
  };
  const fixtures = {
    C1: [
      ['email', '09:32', '询价及产品规格', '采购联系人提交 LED 面板灯规格，询问首单交期。', ['panel-spec.pdf', 'application/pdf', '84 KB']],
      ['whatsapp', '09:10', '确认采购数量', '采购联系人确认预计数量，并请我方邮件回复。'],
      ['social', '08:45', '公开企业主页', '样例主页包含照明产品类别和企业简介。']
    ],
    C2: [
      ['email', '10:05', '首单账期申请', '采购联系人提出 NET30，并附宠物用品采购清单。', ['pet-order.csv', 'text/csv', '12 KB']],
      ['whatsapp', '09:48', '交付窗口沟通', '采购联系人询问样品是否可在计划窗口前送达。'],
      ['social', '09:21', '公开采购动态', '样例帖文提及宠物用品品类扩充。']
    ],
    C3: [
      ['email', '10:40', '电热水壶首单询盘', '联系人提出预付 50%，询问插头规格和交货周期。', ['kettle-rfq.pdf', 'application/pdf', '96 KB']],
      ['whatsapp', '10:24', '请求补充主体资料', '已请联系人提供注册资料，对话样例中尚无附件。'],
      ['social', '09:57', '公开主页快照', '样例主页展示产品图片和同名账号。', ['profile-capture.png', 'image/png', '142 KB']]
    ],
    C4: [
      ['email', '10:41', '泛光灯采购请求', '联系人询问 LED 泛光灯，附计划数量与交付地。', ['floodlight-rfq.csv', 'text/csv', '9 KB']],
      ['whatsapp', '10:18', '确认付款方式', '联系人表示希望用 T/T 付款。'],
      ['social', '09:50', '公开公司简介', '样例帖文记录了公司自述的市场与产品信息。']
    ]
  };

  mount.setAttribute('aria-labelledby', 'media-title');
  mount.innerHTML = `
    <div class="section-head">
      <div><div class="eyebrow">COMMUNICATIONS / EVIDENCE</div>
        <h2 id="media-title">通讯证据<span class="period">.</span></h2>
      </div>
      <span class="media-mode"></span>
    </div>
    <div class="media-toolbar" role="group" aria-label="通讯渠道">
      ${Object.entries(channels).map(([value, label]) => `
        <button type="button" data-channel="${value}" aria-pressed="false">${label}</button>
      `).join('')}
    </div>
    <p class="media-status" role="status"></p>
    <div class="media-layout">
      <ol class="media-timeline" aria-label="通讯时间线"></ol>
      <article class="media-detail" id="media-detail" aria-labelledby="media-detail-title"></article>
    </div>
  `;

  const mode = mount.querySelector('.media-mode');
  const toolbar = mount.querySelector('.media-toolbar');
  const status = mount.querySelector('.media-status');
  const timeline = mount.querySelector('.media-timeline');
  const detail = mount.querySelector('.media-detail');
  const filters = [...toolbar.querySelectorAll('button')];
  let sample = false;
  let caseId = null;
  let channel = 'all';
  let selected = null;

  function getEntries() {
    if (!sample || !Object.hasOwn(fixtures, caseId)) return [];
    return fixtures[caseId].map(([type, time, title, summary, attachment], index) => ({
      id: `SAMPLE-${caseId}-${String(index + 1).padStart(2, '0')}`,
      type, time, title, summary, attachment
    })).filter(entry => channel === 'all' || channel === entry.type);
  }

  function renderDetail(entry) {
    detail.hidden = !entry;
    if (!entry) {
      detail.replaceChildren();
      return;
    }
    const { id, type, time, title, summary, attachment } = entry;
    const attachmentLabel = attachment
      ? `<strong>${attachment[0]}</strong><span>${attachment[1]} · ${attachment[2]}</span>`
      : '<span>无附件</span>';
    detail.innerHTML = `
      <div class="eyebrow">EVIDENCE DETAIL</div>
      <h3 id="media-detail-title">${title}</h3>
      <p>${summary}</p>
      <dl>
        <dt>证据编号</dt><dd><code>${id}</code></dd>
        <dt>来源</dt><dd>${sources[type]} · 离线合成样例</dd>
        <dt>记录时间</dt><dd>2026-12-06 ${time} (UTC+08:00)</dd>
        <dt>附件元数据</dt><dd class="media-attachment">${attachmentLabel}</dd>
      </dl>
    `;
  }

  function selectEntry(entry) {
    selected = entry?.id ?? null;
    for (const button of timeline.querySelectorAll('button')) {
      button.setAttribute('aria-pressed', String(button.dataset.entry === selected));
    }
    renderDetail(entry);
  }

  function render() {
    const entries = getEntries();
    const selection = entries.find(entry => entry.id === selected) ?? entries[0];
    mode.textContent = sample ? '离线样例' : '未连接';
    mode.dataset.sample = String(sample);
    toolbar.hidden = !sample || !Object.hasOwn(fixtures, caseId);
    for (const button of filters) {
      button.setAttribute('aria-pressed', String(button.dataset.channel === channel));
    }
    status.textContent = sample
      ? (toolbar.hidden ? '请选择询盘以查看通讯样例。' : `${caseId} · ${entries.length} 条离线样例记录 · 时间为 UTC+08:00`)
      : '邮件、WhatsApp 和社媒渠道均未连接。';
    timeline.hidden = entries.length === 0;
    timeline.innerHTML = entries.map(({ id, type, time, title }) => `
      <li>
        <button type="button" data-entry="${id}" aria-pressed="false" aria-controls="media-detail">
          <time datetime="2026-12-06T${time}:00+08:00">${time}</time>
          <span><small>${channels[type]}</small><strong>${title}</strong></span>
          <span aria-hidden="true">↗</span>
        </button>
      </li>
    `).join('');
    selectEntry(selection);
  }

  toolbar.addEventListener('click', event => {
    const button = event.target.closest('button[data-channel]');
    if (!button || channel === button.dataset.channel) return;
    channel = button.dataset.channel;
    render();
  });

  timeline.addEventListener('click', event => {
    const button = event.target.closest('button[data-entry]');
    if (button) selectEntry(getEntries().find(entry => entry.id === button.dataset.entry));
  });

  window.addEventListener('desk:change', event => {
    const state = event.detail;
    if (!state) return;
    if (sample !== state.sample || caseId !== state.caseId) {
      channel = 'all';
      selected = null;
    }
    sample = state.sample;
    caseId = state.caseId;
    render();
  });

  render();
})();
