(() => {
  const root = document.getElementById('worklist');
  if (!root) return;

  const isServed = location.protocol === 'http:' || location.protocol === 'https:';
  const verdicts = new Map([
    ['proceed', '可推进'], ['proceed_with_conditions', '有条件推进'],
    ['manual_review', '人工复核'], ['decline', '建议拒绝'],
  ]);
  const verdictClasses = new Map([['proceed_with_conditions', 'conditions'], ['manual_review', 'review']]);
  const dataModes = new Map([['fixture', '演示数据'], ['mixed', '混合数据'], ['live', '实际采集']]);
  const marks = new Map([['followup', '待跟进'], ['watch', '关注中']]);
  const savedPageSize = 25;
  const viewLimit = 250;
  const viewStorageLimit = 900_000;
  const viewVersion = 2;
  const viewKey = 'tradedesk:worklist:views:v1';
  const number = new Intl.NumberFormat('zh-CN');
  const tradeNumber = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 20 });
  const currency = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
  const localDate = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' });

  root.classList.add('panel');
  root.setAttribute('aria-labelledby', 'worklist-title');
  root.innerHTML = `
    <div class="worklist-head">
      <h2 id="worklist-title">询盘工作台</h2>
      <label class="worklist-modes">数据源
        <select data-field="mode"><option value="empty">空白</option><option value="sample">合成样例</option><option value="sqlite">本地 SQLite</option></select>
      </label>
    </div>
    <form class="worklist-controls" role="search" aria-label="查找询盘">
      <label>搜索 <input type="search" data-field="q" maxlength="200" placeholder="询盘编号、买家、国家" autocomplete="off"></label>
      <label>起始日期 <input type="date" data-field="from"></label>
      <label>结束日期 <input type="date" data-field="to"></label>
      <label>风险筛选 <select data-field="filter"><option value="all">全部</option><option value="attention">需关注</option><option value="complete">可推进</option></select></label>
      <label>排序 <select data-field="sort"><option value="newest">时间从新到旧</option><option value="oldest">时间从旧到新</option><option value="score_desc">分数从高到低</option><option value="score_asc">分数从低到高</option></select></label>
      <button type="reset">重置筛选</button>
    </form>
    <div class="worklist-actions" role="group" aria-label="批量标记">
      <span data-role="selection">已选择 0 项</span>
      <button type="button" data-mark="followup">标为待跟进</button>
      <button type="button" data-mark="watch">加入关注</button>
      <button type="button" data-mark="clear">清除标记</button>
      <button type="button" data-role="refresh" hidden>刷新当前页</button>
      <button type="button" data-role="export" hidden>导出当前范围 Excel</button>
      <button type="button" data-role="export-today" hidden>导出今天 Excel</button>
    </div>
    <p class="worklist-status" data-role="status" role="status" aria-atomic="true"></p>
    <p data-role="mark-status" role="status" aria-atomic="true" hidden></p>
    <button type="button" data-role="retry" hidden>重新加载</button>
    <div class="worklist-scroll" data-role="results" role="region" aria-label="询盘查询结果" tabindex="0" hidden>
      <table class="worklist-table" aria-label="多日询盘">
        <thead><tr>
          <th scope="col"><input type="checkbox" data-role="select-all" aria-label="选择本页所有询盘"></th>
          <th scope="col">询盘 / 买家</th><th scope="col">收到日期</th><th scope="col">待办 / 原因</th>
          <th scope="col">自上次查看</th><th scope="col">负责人 / 截止</th><th scope="col">本机标记</th>
        </tr></thead>
        <tbody></tbody>
      </table>
    </div>
    <div class="worklist-page" role="group" aria-label="询盘分页">
      <button type="button" data-role="previous">上一页</button>
      <span data-role="page"></span>
      <button type="button" data-role="next">下一页</button>
      <label>每页 <select data-field="page_size"><option>25</option><option>50</option><option>100</option></select> 条</label>
    </div>
    <section class="worklist-detail" aria-labelledby="worklist-detail-title" hidden>
      <h3 id="worklist-detail-title" tabindex="-1">询盘详情</h3>
      <div data-role="detail"></div>
    </section>
    <details class="worklist-saved">
      <summary data-role="saved-summary">本机跟进与关注（0）</summary>
      <p>标记保存在当前浏览器，按数据源区分。每条询盘可同时设为待跟进和关注。</p>
      <p>打开详情会更新本机的对照记录，保留最近查看的 ${viewLimit} 条询盘。</p>
      <ul data-role="saved"></ul>
      <div class="worklist-page" data-role="saved-page" role="group" aria-label="本机标记分页" hidden>
        <button type="button" data-role="saved-previous">上一页</button>
        <span data-role="saved-page-number"></span>
        <button type="button" data-role="saved-next">下一页</button>
      </div>
    </details>`;

  const field = (name) => root.querySelector(`[data-field="${name}"]`);
  const role = (name) => root.querySelector(`[data-role="${name}"]`);
  const form = root.querySelector('form');
  const body = root.querySelector('tbody');
  const detail = root.querySelector('.worklist-detail');
  const detailTitle = root.querySelector('#worklist-detail-title');
  const selectAll = role('select-all');
  const buttons = [...root.querySelectorAll('[data-mark]')];
  const mode = field('mode');
  if (isServed) mode.value = 'sqlite';

  const chosen = new Set();
  const storageCache = new Map();
  const views = readViews();
  let items = [];
  let page = 1;
  let pages = 0;
  let savedPage = 1;
  let storageScope;
  let generation = 0;
  let pending;
  let debounce;

  function elem(tag, content, className) {
    const element = document.createElement(tag);
    if (content !== undefined) element.textContent = content;
    if (className) element.className = className;
    return element;
  }

  function labels() {
    const key = storageScope;
    if (!key) return new Map();
    if (!storageCache.has(key)) {
      let records = [];
      try {
        const stored = JSON.parse(localStorage.getItem(`tradedesk:worklist:marks:v1:${key}`));
        if (Array.isArray(stored)) records = stored.filter((entry) =>
          entry && typeof entry.id === 'string' && Array.isArray(entry.marks));
      } catch {
        // A disabled or malformed local store starts with an in-memory list.
      }
      storageCache.set(key, new Map(records.map((entry) => [entry.id, entry])));
    }
    return storageCache.get(key);
  }

  function persist() {
    try {
      localStorage.setItem(`tradedesk:worklist:marks:v1:${storageScope}`, JSON.stringify([...labels().values()]));
      return true;
    } catch {
      return false;
    }
  }

  function markText(id) {
    return labels().get(String(id))?.marks.map((mark) => marks.get(mark)).filter(Boolean).join('、') || '—';
  }

  function renderSaved() {
    const records = labels();
    const list = role('saved');
    role('saved-summary').textContent = `本机跟进与关注（${number.format(records.size)}）`;
    list.replaceChildren();
    if (!records.size) list.append(elem('li', '当前数据源没有标记。'));
    const savedPages = Math.ceil(records.size / savedPageSize);
    savedPage = Math.min(savedPage, savedPages || 1);
    role('saved-page').hidden = savedPages < 2;
    role('saved-previous').disabled = savedPage <= 1;
    role('saved-next').disabled = savedPage >= savedPages;
    role('saved-page-number').textContent = `第 ${savedPage} / ${savedPages} 页`;
    const recordsOnPage = [...records].reverse().slice((savedPage - 1) * savedPageSize, savedPage * savedPageSize);
    for (const [id, entry] of recordsOnPage) {
      const item = elem('li');
      const find = elem('button', entry.caseId || id, 'worklist-open');
      find.type = 'button';
      find.setAttribute('aria-label', `查找已标记的询盘 ${entry.caseId || id}`);
      find.addEventListener('click', () => {
        field('q').value = id;
        field('from').value = '';
        field('to').value = '';
        field('filter').value = 'all';
        field('q').focus();
        resetPage();
      });
      item.append(find, elem('span', markText(id)));
      for (const key of entry.marks) {
        if (!marks.has(key)) continue;
        const remove = elem('button', `移除${marks.get(key)}`);
        remove.type = 'button';
        remove.setAttribute('aria-label', `移除 ${entry.caseId || id} 的${marks.get(key)}标记`);
        remove.addEventListener('click', () => {
          const remaining = entry.marks.filter((mark) => mark !== key);
          if (remaining.length) records.set(id, { ...entry, marks: remaining });
          else records.delete(id);
          const saved = persist();
          updateVisibleMarks();
          renderSaved();
          role('saved-summary').focus();
          announceMarks(saved, '已更新本机标记。');
        });
        item.append(remove);
      }
      list.append(item);
    }
  }

  function updateVisibleMarks() {
    for (const cell of body.querySelectorAll('[data-mark-id]')) cell.textContent = markText(cell.dataset.markId);
  }

  function syncSelection() {
    selectAll.disabled = items.length === 0;
    selectAll.checked = items.length > 0 && chosen.size === items.length;
    selectAll.indeterminate = chosen.size > 0 && chosen.size < items.length;
    role('selection').textContent = `已选择 ${chosen.size} 项`;
    for (const button of buttons) button.disabled = chosen.size === 0 || !storageScope;
  }

  function announceMarks(saved, message) {
    const status = role('mark-status');
    status.hidden = false;
    status.textContent = saved ? message : '浏览器无法保存标记，变更仅保留于当前页面。';
  }

  function applyMarks(action) {
    const records = labels();
    for (const item of items) {
      const id = String(item.id);
      if (!chosen.has(id)) continue;
      if (action === 'clear') records.delete(id);
      else {
        const existing = records.get(id)?.marks || [];
        records.set(id, { id, caseId: item.caseId, marks: [...new Set([...existing, action])] });
      }
    }
    const saved = persist();
    updateVisibleMarks();
    renderSaved();
    const message = action === 'clear' ? '已清除' : `已标为${marks.get(action)}，共`;
    announceMarks(saved, `${message} ${chosen.size} 项。`);
  }

  function valueText(value) {
    if (Array.isArray(value)) return value.map(valueText).join(' · ');
    if (value && typeof value === 'object') return Object.values(value).map(valueText).join(' · ');
    return value == null || value === '' ? '—' : String(value);
  }

  function asList(value) {
    return Array.isArray(value) ? value : [];
  }

  const reviewLabels = new Map([
    ['pending', '待复核'], ['unreviewed', '待复核'], ['auto_proposed', '待人工确认'], ['in_review', '复核中'],
    ['confirmed', '已确认'], ['overridden', '已人工调整'], ['reviewed', '已复核'], ['resolved', '已处理'], ['completed', '已处理'],
  ]);

  function reviewLabel(status) {
    return reviewLabels.get(status) || (status ? valueText(status) : '未知');
  }

  function reasonText(value) {
    return valueText(value?.message ?? value?.description ?? value);
  }

  function verdictText(item) {
    return verdicts.get(item.verdict) || '待判定';
  }

  function verdictPill(item) {
    const className = verdicts.has(item.verdict) ? verdictClasses.get(item.verdict) || item.verdict : '';
    return elem('span', verdictText(item), `verdict ${className}`);
  }

  function taskFor(item) {
    const missing = asList(item.missing);
    const stops = asList(item.hardStops);
    const conditions = asList(item.conditions);
    const first = stops[0] || missing[0] || conditions[0];
    const reason = first ? reasonText(first) : '';
    if (item.verdict === 'decline') return ['复核拒绝依据', reason || '建议拒绝', '核对命中依据，记录是否采纳拒绝建议。'];
    if (missing.length) return ['补齐证据', reasonText(missing[0]), '收集缺失证据后重新判定。'];
    if (item.verdict === 'manual_review' || stops.length) return ['人工复核', reason || '等待人工核对', '核对关键原因及相关来源，记录人工结论。'];
    if (item.verdict === 'proceed_with_conditions') return ['确认推进条件', reason || '需落实推进条件', '确认列出的条件能够落实，再推进询盘。'];
    if (item.verdict === 'proceed') return ['推进询盘', reason || '当前结论可推进', '核实交易条款，继续跟进询盘。'];
    return ['核对询盘', reason || '等待风险判定', '查阅询盘记录和证据，等待风险判定。'];
  }

  function citationsFor(item) {
    return asList(item.citations).filter((item) => item && typeof item === 'object');
  }

  function readViews() {
    try {
      const records = JSON.parse(localStorage.getItem(viewKey));
      if (Array.isArray(records)) {
        return new Map(records.slice(-viewLimit).filter((record) =>
          Array.isArray(record) && typeof record[0] === 'string' && record[1] && typeof record[1] === 'object'));
      }
    } catch {
      // Use the in-memory baseline if browser storage is unavailable.
    }
    return new Map();
  }

  function viewId(item) {
    return JSON.stringify([storageScope, String(item.id)]);
  }

  function valueSnapshot(value) {
    const text = valueText(value);
    const serialized = JSON.stringify(value ?? null);
    let hash = 2166136261;
    for (let index = 0; index < serialized.length; index++) {
      hash = Math.imul(hash ^ serialized.charCodeAt(index), 16777619);
    }
    return { display: text.length > 140 ? `${text.slice(0, 139)}…` : text, hash };
  }

  function comparisonText(value) {
    return typeof value === 'string' ? value.normalize('NFKC').trim().toLowerCase().replace(/\s+/g, ' ') : '';
  }

  function orderedNames(values) {
    const unique = new Map();
    for (const value of asList(values).filter((value) => typeof value === 'string').sort()) {
      const key = comparisonText(value);
      if (key && !unique.has(key)) unique.set(key, value);
    }
    return Object.fromEntries([...unique].sort(([left], [right]) => left.localeCompare(right)));
  }

  function observedFacts(records) {
    const facts = new Map();
    const citations = new Map();
    const conflicts = new Set();
    function collect(key, value, index) {
      if (conflicts.has(key)) return;
      const existing = facts.get(key);
      if (existing && JSON.stringify(existing) !== JSON.stringify(value)) {
        // Conflicting observations across active citations need review before claiming a specific change.
        conflicts.add(key);
        facts.delete(key);
        citations.delete(key);
      } else if (!existing) {
        facts.set(key, value);
        citations.set(key, index);
      }
    }

    for (const [index, record] of records.entries()) {
      const source = comparisonText(record.source || record.kind);
      if (!source) continue;
      const entity = record.entity;
      const entityId = typeof entity?.id === 'string' ? entity.id.trim() : '';
      if (entityId) {
        const attributes = Object.fromEntries([
          ['名称', comparisonText(entity.name)],
          ['国家或地区', Object.keys(orderedNames(entity.countries))],
          ['主体类型', comparisonText(entity.type)],
          ['项目', Object.keys(orderedNames(entity.programs))],
          ['数据集', Object.keys(orderedNames(entity.datasets))],
          ['关键词', Object.keys(orderedNames(entity.keywords))],
        ]);
        const key = JSON.stringify(['entity', source, entityId]);
        collect(key, { kind: 'entity', aliases: orderedNames(entity.aliases), attributes }, index);
      }
      const trade = record.trade;
      const dimensions = trade ? ['reporter', 'partner', 'flow', 'hs', 'frequency', 'metric', 'unit'].map((key) => comparisonText(trade[key])) : [];
      if (dimensions.some(Boolean)) {
        for (const point of asList(trade.points)) {
          const period = comparisonText(point?.period);
          if (!period || !Number.isFinite(point.value)) continue;
          const key = JSON.stringify(['trade', source, ...dimensions, period]);
          collect(key, { kind: 'trade', value: point.value }, index);
        }
      }
    }
    return { facts: Object.fromEntries(facts), citations };
  }

  function snapshot(item, records) {
    const task = taskFor(item);
    const genericSources = records.filter((record) => !record.entity && !record.trade)
      .map((record) => JSON.stringify([record.source, record.kind, record.summary, record.url || record.sourceUrl]));
    const values = {
      '建议结论': verdictText(item),
      '待办': task[0],
      '风险分数': item.score,
      '缺失证据': asList(item.missing).map(reasonText),
      '关键原因': asList(item.hardStops).map(reasonText),
      '推进条件': asList(item.conditions).map(reasonText),
      '来源记录': [...new Set(genericSources)].sort().map((entry) => JSON.parse(entry)),
      '复核状态': reviewLabel(item.reviewStatus),
      '负责人': item.owner || '未分配',
      '截止日期': item.dueAt || '未设置',
      '买家': item.buyer,
      '国家': item.country,
      '收到日期': item.receivedAt,
      '金额': item.amount,
      '付款条件': item.payment,
    };
    return Object.fromEntries(Object.entries(values).map(([label, value]) => [label, valueSnapshot(value)]));
  }

  function businessChanges(item, observed, previous) {
    const changes = [];
    const buyer = comparisonText(item.buyer);
    for (const [key, value] of Object.entries(observed.facts)) {
      const prior = previous[key];
      if (!prior || value.kind !== prior.kind) continue;
      const citationIndex = observed.citations.get(key);
      if (value.kind === 'trade') {
        if (!Number.isFinite(prior.value) || prior.value === value.value) continue;
        const [, , reporter, partner, flow, hs, frequency, metric, unit, period] = JSON.parse(key);
        const context = [reporter, partner, flow, hs, metric].filter(Boolean).join(' / ');
        const suffix = unit ? ` ${unit === 'usd' ? 'USD' : unit}` : '';
        const monthly = ['m', 'monthly', 'month', '月度'].includes(frequency) || /^\d{4}-\d{2}$/.test(period);
        changes.push({
          label: `${period} ${monthly ? '月度贸易数值修订' : '贸易数值修订'}`,
          before: `${tradeNumber.format(prior.value)}${suffix}`, after: `${tradeNumber.format(value.value)}${suffix}`, citationIndex, context,
        });
        continue;
      }
      if (!prior.aliases || !prior.attributes) continue;
      const beforeAliases = Object.keys(prior.aliases);
      const nowAliases = Object.keys(value.aliases);
      if (buyer && Object.hasOwn(value.aliases, buyer) && !Object.hasOwn(prior.aliases, buyer)) {
        changes.push({
          label: '新增与买家名称匹配的别名', before: '无匹配别名', after: value.aliases[buyer], citationIndex,
        });
      } else if (JSON.stringify(beforeAliases) !== JSON.stringify(nowAliases)) {
        changes.push({
          label: '主体别名更新', before: Object.values(prior.aliases).join('、'), after: Object.values(value.aliases).join('、'), citationIndex,
        });
      }
      for (const [label, field] of Object.entries(value.attributes)) {
        if (JSON.stringify(prior.attributes[label]) !== JSON.stringify(field)) {
          changes.push({ label: `主体${label}更新`, before: valueText(prior.attributes[label]), after: valueText(field), citationIndex });
        }
      }
    }
    return changes;
  }

  function compareView(item) {
    const records = citationsFor(item);
    const fields = snapshot(item, records);
    const observed = observedFacts(records);
    const record = views.get(viewId(item));
    const previous = record?.fields;
    const legacySources = Boolean(previous && (record.version !== viewVersion || !record.facts));
    const unmatchedFacts = previous && !legacySources && (
      Object.keys(observed.facts).some((key) => !Object.hasOwn(record.facts, key)) ||
      Object.keys(record.facts).some((key) => !Object.hasOwn(observed.facts, key))
    );
    const changes = previous ? Object.entries(fields)
      .filter(([field, value]) => !(legacySources && field === '来源记录') && previous[field]?.hash !== value.hash)
      .map(([field, value]) => ({ label: field, before: previous[field]?.display, after: value.display })) : [];
    const business = previous && !legacySources ? businessChanges(item, observed, record.facts) : [];
    return { previous, current: { fields, facts: observed.facts }, changes: [...business, ...changes], business, unknownSources: legacySources || unmatchedFacts, viewedAt: record?.viewedAt };
  }

  function setChangeBadge(badge, state, open) {
    const { previous, changes, business, unknownSources } = state;
    badge.classList.toggle('changed', changes.length > 0);
    const labels = changes.slice(0, 2).map(({ label }) => label).join('、');
    badge.textContent = changes.length ? `${changes.length > 2 ? `共 ${changes.length} 项变化，` : ''}${labels}` : previous ? (unknownSources ? '来源待建立对照' : '无变化') : '尚未查看';
    for (const change of business.slice(0, 2)) {
      const line = elem('small', `${change.before || '—'} → ${change.after || '—'}`, 'worklist-secondary');
      const link = elem('button', '查看来源', 'worklist-open');
      link.type = 'button';
      link.setAttribute('aria-label', `查看来源：${change.label}`);
      link.addEventListener('click', () => open(change.citationIndex));
      line.append(' ', link);
      badge.append(line);
    }
  }

  function acknowledge(item, current) {
    const key = viewId(item);
    views.delete(key);
    views.set(key, { viewedAt: Date.now(), version: viewVersion, ...current });
    while (views.size > viewLimit) views.delete(views.keys().next().value);
    try {
      let serialized = JSON.stringify([...views]);
      while (serialized.length > viewStorageLimit && views.size > 1) {
        views.delete(views.keys().next().value);
        serialized = JSON.stringify([...views]);
      }
      if (serialized.length > viewStorageLimit) return false;
      localStorage.setItem(viewKey, serialized);
      return true;
    } catch {
      return false;
    }
  }

  function detailSection(title) {
    const section = elem('section', undefined, 'worklist-detail-section');
    section.append(elem('h4', title));
    return section;
  }

  function citationRef(index) {
    const link = elem('a', `[${index + 1}]`, 'worklist-citation-ref');
    link.href = `#worklist-citation-${index + 1}`;
    link.setAttribute('aria-label', `查看来源 ${index + 1}`);
    link.addEventListener('click', (event) => {
      event.preventDefault();
      focusCitation(index);
    });
    return link;
  }

  function focusCitation(index) {
    document.getElementById(`worklist-citation-${index + 1}`)?.focus();
  }

  function detailList(title, values, empty, citations) {
    const section = detailSection(title);
    if (!values.length) {
      section.append(elem('p', empty));
      return section;
    }
    const list = elem('ul');
    for (const value of values) {
      const item = elem('li', reasonText(value));
      const ids = [...asList(value?.evidence_ids), ...asList(value?.citationIds), value?.citationId];
      for (const [index, citation] of citations.entries()) {
        if (citation.id != null && ids.includes(citation.id)) item.append(' ', citationRef(index));
      }
      list.append(item);
    }
    section.append(list);
    return section;
  }

  function safeSource(citation) {
    try {
      const url = new URL(citation.url || citation.sourceUrl || citation.source);
      return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password ? url.href : null;
    } catch {
      return null;
    }
  }

  function evidenceSection(citations, item) {
    const section = detailSection('来源记录');
    if (!citations.length) {
      section.append(elem('p', '当前询盘没有关联来源。'));
      return section;
    }
    const list = elem('ol', undefined, 'worklist-citations');
    for (const [index, citation] of citations.entries()) {
      const card = elem('li', undefined, 'worklist-citation');
      card.id = `worklist-citation-${index + 1}`;
      card.tabIndex = -1;
      const url = safeSource(citation);
      const name = citation.source || citation.kind || '来源未知';
      const title = url ? elem('a', name) : elem('strong', name);
      if (url) {
        title.href = url;
        title.target = '_blank';
        title.rel = 'noopener noreferrer';
      }
      card.append(title, elem('p', citation.retrievedAt ? `获取于 ${citation.retrievedAt}` : '获取时间未知'), elem('p', citation.summary || '暂无摘要。'));
      if (citation.isSimulated) card.append(elem('strong', '模拟证据', 'worklist-secondary'));
      if (citation.license || citation.validUntil || citation.collectorVersion) {
        card.append(elem('p', [citation.license && `许可 ${citation.license}`, citation.validUntil && `有效至 ${citation.validUntil}`, citation.collectorVersion && `采集器 ${citation.collectorVersion}`].filter(Boolean).join(' · '), 'worklist-secondary'));
      }
      for (const source of asList(citation.citations)) {
        const sourceDetails = elem('details', undefined, 'worklist-source-citation');
        sourceDetails.append(elem('summary', `${source.publisher || source.sourceUri || '引用来源'}${source.title ? ` · ${source.title}` : ''}`));
        if (source.isSimulated) sourceDetails.append(elem('strong', '模拟引用', 'worklist-secondary'));
        if (source.quote) sourceDetails.append(elem('blockquote', source.quote));
        if (source.retrievedAt) sourceDetails.append(elem('p', `来源时间 ${source.retrievedAt}`));
        if (source.locator) sourceDetails.append(elem('p', `原文定位 ${source.locator}`));
        if (source.license) sourceDetails.append(elem('p', `许可 ${source.license}`));
        const safeUri = (() => {
          try {
            const parsed = new URL(source.sourceUri);
            return ['http:', 'https:'].includes(parsed.protocol) && !parsed.username && !parsed.password ? parsed.href : null;
          } catch { return null; }
        })();
        if (safeUri) {
          const sourceLink = elem('a', '打开原始来源 ↗');
          sourceLink.href = safeUri;
          sourceLink.target = '_blank';
          sourceLink.rel = 'noopener noreferrer';
          sourceDetails.append(sourceLink);
        }
        card.append(sourceDetails);
      }
      for (const version of asList(citation.componentVersions)) {
        card.append(elem('p', `组件 ${version.kind}/${version.name} · ${version.version} · ${version.content_hash || ''}`, 'worklist-secondary'));
      }
      const evidence = window.DeskEvidence?.card?.(item, citation);
      if (evidence) card.append(evidence);
      list.append(card);
    }
    section.append(list);
    return section;
  }

  function renderDetail(item, badge, opener, citationIndex) {
    detailTitle.textContent = `询盘详情 · ${item.caseId || item.id}`;
    const content = role('detail');
    const { previous, current, changes, unknownSources, viewedAt } = compareView(item);
    const citations = citationsFor(item);
    const [task, reason, action] = taskFor(item);
    const lead = elem('div', undefined, 'worklist-detail-lead');
    const heading = elem('div', undefined, 'inquiry-heading');
    heading.append(elem('strong', valueText(item.buyer)), elem('span', valueText(item.country)));
    const decision = elem('div', undefined, 'inquiry-decision');
    decision.append(verdictPill(item), elem('strong', task));
    const figures = elem('dl', undefined, 'inquiry-figures');
    for (const [label, value] of [
      ['询盘金额', Number.isFinite(item.amount) ? currency.format(item.amount) : '未记录'],
      ['付款条款', valueText(item.payment)], ['风险分数', valueText(item.score)],
      ['缺失证据', item.verdict ? asList(item.missing).length + ' 项' : '待判定'],
    ]) {
      const cell = elem('div');
      cell.append(elem('dt', label), elem('dd', value));
      figures.append(cell);
    }
    lead.append(heading, decision, figures);
    const simulated = mode.value === 'sample' || item.dataMode === 'fixture';
    lead.append(elem('p', simulated ? '样例数据，不可作为核验或对外结论' : dataModes.get(item.dataMode) || '数据来源未标记', 'worklist-secondary'));
    lead.append(elem('p', `负责人 ${item.owner || '未分配'} · 截止 ${item.dueAt || '未设置'} · 复核 ${reviewLabel(item.reviewStatus)}`, 'worklist-secondary'));
    const reasons = detailList('规则与判定依据', asList(item.hardStops).length ? item.hardStops : [reason], '暂无记录。', citations);
    const missing = detailList('缺失证据', asList(item.missing), '当前判定没有列出缺失证据。', citations);
    const next = detailList('下一步', [action, ...asList(item.conditions)], '', citations);
    const refs = elem('p', undefined, 'worklist-citation-refs');
    if (citations.length) {
      refs.append('询盘关联来源 ');
      for (const [index] of citations.entries()) refs.append(citationRef(index), ' ');
    }
    const history = detailSection('自上次查看');
    history.classList.add('worklist-changes');
    if (Number.isFinite(viewedAt)) history.append(elem('p', `上次打开详情于 ${localDate.format(viewedAt)}（本地时间）`, 'worklist-secondary'));
    if (!previous) history.append(elem('p', '首次查看，本次记录将作为下次对照。'));
    else if (!changes.length && !unknownSources) history.append(elem('p', '自上次查看以来无变化。'));
    else {
      const list = elem('ul');
      for (const change of changes) {
        const { label, before, after, citationIndex: sourceIndex, context } = change;
        const entry = elem('li');
        entry.append(elem('strong', label), elem('span', `上次 ${before || '—'}`), elem('span', `现在 ${after || '—'}`));
        if (context) entry.append(elem('small', context, 'worklist-secondary'));
        if (before === after) entry.append(elem('small', '变化发生在摘要之外，可查看当前完整记录。'));
        if (sourceIndex !== undefined) entry.append(' 来源 ', citationRef(sourceIndex));
        list.append(entry);
      }
      if (changes.length) history.append(list, elem('p', '已将本次记录作为下次对照。'));
      if (unknownSources) history.append(elem('p', '部分来源事实缺少前后对照，本次记录将作为下次来源对照。'));
    }
    if (!acknowledge(item, current)) history.append(elem('p', '浏览器无法保存查看记录，当前页面内仍可对照。'));
    content.replaceChildren(lead);
    if (changes.length) content.append(history);
    const analysis = elem('section', undefined, 'inquiry-analysis');
    analysis.append(elem('h4', '案例解析'), reasons, missing, next);
    content.append(analysis);
    if (!changes.length) content.append(history);
    if (citations.length) content.append(refs);
    content.append(evidenceSection(citations, item));
    if (asList(item.componentVersions).length || asList(item.evalResults).length) {
      const metadata = detailSection('决策版本与评测');
      for (const version of asList(item.componentVersions)) {
        metadata.append(elem('p', `${version.kind}/${version.name} · ${version.version} · ${version.content_hash || ''}${version.git_commit ? ` · ${version.git_commit}` : ''}`));
      }
      for (const result of asList(item.evalResults)) {
        metadata.append(elem('p', `评测 ${result.component_name} ${result.component_version} · ${result.dataset} · ${result.metric} = ${result.value} · n=${result.n ?? '—'}${result.created_at ? ` · ${result.created_at}` : ''}${result.notes ? ` · ${result.notes}` : ''}`));
      }
      content.append(metadata);
    }
    const back = elem('button', '返回队列');
    back.type = 'button';
    back.addEventListener('click', () => {
      detail.hidden = true;
      opener.focus();
    });
    content.append(back);
    if (mode.value === 'sample' && String(item.id) === String(window.DeskSample.exampleId) && item.reviewStatus !== 'confirmed' && typeof window.DeskSample.advanceExample === 'function') {
      const update = elem('button', '模拟更新此合成样例');
      update.type = 'button';
      update.addEventListener('click', async () => {
        window.DeskSample.advanceExample();
        await load();
        for (const row of body.rows) {
          if (row.dataset.id === String(item.id)) row.querySelector('.worklist-open')?.focus();
        }
      });
      content.append(update);
    }
    setChangeBadge(badge, compareView(item));
    detail.hidden = false;
    if (citationIndex === undefined) detailTitle.focus();
    else focusCitation(citationIndex);
  }

  function appendCell(row, label, ...children) {
    const cell = elem('td');
    cell.dataset.label = label;
    cell.append(...children);
    row.append(cell);
    return cell;
  }

  function renderRows() {
    const fragment = document.createDocumentFragment();
    for (const item of items) {
      const id = String(item.id);
      const row = elem('tr');
      row.dataset.id = id;
      const checkbox = elem('input');
      checkbox.type = 'checkbox';
      checkbox.dataset.id = id;
      checkbox.setAttribute('aria-label', `选择询盘 ${item.caseId || id}`);
      const opener = elem('button', item.caseId || id, 'worklist-open');
      opener.type = 'button';
      opener.setAttribute('aria-label', `查看询盘 ${item.caseId || id} 的详情`);
      const change = elem('div', undefined, 'worklist-change');
      setChangeBadge(change, compareView(item), (citationIndex) => renderDetail(item, change, opener, citationIndex));
      opener.addEventListener('click', () => renderDetail(item, change, opener));
      appendCell(row, '选择', checkbox);
      const amount = Number.isFinite(item.amount) ? currency.format(item.amount) : '金额未知';
      appendCell(row, '询盘 / 买家', opener, elem('small', `${valueText(item.buyer)} · ${valueText(item.country)}`), elem('small', `${amount} · ${valueText(item.payment)}`, 'worklist-secondary'));
      appendCell(row, '收到日期', valueText(item.receivedAt).slice(0, 10));
      const [task, reason] = taskFor(item);
      const decisionCell = appendCell(row, '待办 / 原因', elem('strong', task, 'worklist-task'), elem('small', reason), verdictPill(item), elem('small', `分数 ${valueText(item.score)} · ${reviewLabel(item.reviewStatus)}`, 'worklist-secondary'));
      if (mode.value === 'sqlite' && item.verdict) {
        decisionCell.append(elem('small', dataModes.get(item.dataMode) || '来源未标记'));
      }
      appendCell(row, '自上次查看', change);
      appendCell(row, '负责人 / 截止', item.owner || '未分配', elem('small', `截止 ${item.dueAt || '未设置'}`));
      appendCell(row, '本机标记', markText(id)).dataset.markId = id;
      fragment.append(row);
    }
    body.replaceChildren(fragment);
    role('results').hidden = !items.length;
    syncSelection();
  }

  function syncPagination() {
    role('previous').disabled = page <= 1 || !pages;
    role('next').disabled = page >= pages;
    role('page').textContent = pages ? `第 ${page} / ${pages} 页` : '—';
  }

  function clearResults() {
    items = [];
    pages = 0;
    chosen.clear();
    detail.hidden = true;
    role('retry').hidden = true;
    role('mark-status').hidden = true;
    renderRows();
    syncPagination();
  }

  async function load() {
    clearTimeout(debounce);
    pending?.abort();
    const run = ++generation;
    const source = mode.value;
    role('refresh').hidden = source !== 'sqlite';
    role('export').hidden = source !== 'sqlite';
    role('export-today').hidden = source !== 'sqlite';
    clearResults();
    const from = field('from').value;
    const to = field('to').value;
    const status = role('status');
    field('to').setCustomValidity(from && to && from > to ? '结束日期须等于或晚于起始日期。' : '');
    if (source === 'empty') {
      status.textContent = isServed ? '选择合成样例或本地 SQLite 后可查看询盘。' : '选择合成样例后可查看询盘。本地 SQLite 需通过工作台服务访问。';
      return;
    }
    if (source === 'sqlite' && !isServed) {
      status.innerHTML = '本地 SQLite 需要通过工作台服务访问。请先启动 <code>python demo/dashboard_server.py --db demo/tradedesk.db</code>，再打开 <a href="http://127.0.0.1:8000/">http://127.0.0.1:8000/</a>。';
      return;
    }
    if (!field('to').validity.valid) {
      status.textContent = field('to').validationMessage;
      return;
    }

    const params = Object.fromEntries(['q', 'from', 'to', 'sort', 'filter', 'page_size'].map((key) => [key, field(key).value.trim()]));
    params.page = String(page);
    status.textContent = '正在加载询盘…';
    pending = new AbortController();
    try {
      let result;
      if (source === 'sample') result = await window.DeskSample.query(params);
      else {
        const response = await fetch(`/api/inquiries?${new URLSearchParams(params)}`, { signal: pending.signal });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        result = await response.json();
      }
      if (run !== generation) return;
      if (!Array.isArray(result?.items) || !Number.isSafeInteger(result.total) || result.total < 0) throw new Error('Invalid inquiry response');
      if (source === 'sqlite') {
        if (typeof result.databaseId !== 'string' || !result.databaseId) throw new Error('Missing database identity');
        const scope = `sqlite:${result.databaseId}`;
        if (scope !== storageScope) {
          storageScope = scope;
          savedPage = 1;
          renderSaved();
        }
      }
      items = result.items;
      pages = Math.ceil(result.total / Number(params.page_size));
      page = result.page || page;
      if (pages && page > pages) {
        page = pages;
        await load();
        return;
      }
      renderRows();
      syncPagination();
      const label = source === 'sample' ? '合成样例' : '本地 SQLite';
      status.textContent = result.total ? `${label} · 共 ${number.format(result.total)} 条，本页 ${number.format(items.length)} 条。` : `${label} · 没有符合条件的询盘。`;
    } catch {
      if (run !== generation) return;
      status.textContent = source === 'sqlite' ? '无法加载本地 SQLite 询盘，请确认工作台服务正在运行。' : '无法加载合成样例。';
      role('retry').hidden = false;
    }
  }

  function resetPage() {
    page = 1;
    return load();
  }

  selectAll.addEventListener('change', () => {
    for (const checkbox of body.querySelectorAll('input[type="checkbox"]')) {
      checkbox.checked = selectAll.checked;
      if (checkbox.checked) chosen.add(checkbox.dataset.id);
      else chosen.delete(checkbox.dataset.id);
    }
    syncSelection();
  });
  body.addEventListener('change', ({ target }) => {
    if (!target.matches('input[type="checkbox"]')) return;
    if (target.checked) chosen.add(target.dataset.id);
    else chosen.delete(target.dataset.id);
    syncSelection();
  });
  for (const button of buttons) button.addEventListener('click', () => applyMarks(button.dataset.mark));
  mode.addEventListener('change', () => {
    storageScope = mode.value === 'sample' ? 'sample' : undefined;
    savedPage = 1;
    renderSaved();
    resetPage();
  });
  form.addEventListener('submit', (event) => { event.preventDefault(); resetPage(); });
  form.addEventListener('reset', () => queueMicrotask(resetPage));
  form.addEventListener('change', ({ target }) => { if (target !== field('q')) resetPage(); });
  field('q').addEventListener('input', () => {
    clearTimeout(debounce);
    pending?.abort();
    generation++;
    clearResults();
    role('status').textContent = '正在搜索…';
    debounce = setTimeout(resetPage, 250);
  });
  field('page_size').addEventListener('change', resetPage);
  role('retry').addEventListener('click', load);
  role('refresh').addEventListener('click', load);
  async function downloadExcel(params, button, label) {
    button.disabled = true;
    role('status').textContent = `正在导出${label}…`;
    try {
      const response = await fetch(`/api/inquiries/export.xlsx?${new URLSearchParams(params)}`);
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.error || `HTTP ${response.status}`);
      }
      const url = URL.createObjectURL(await response.blob());
      const anchor = elem('a');
      anchor.href = url;
      anchor.download = 'tradedesk-inquiries.xlsx';
      anchor.click();
      URL.revokeObjectURL(url);
      role('status').textContent = `Excel 已下载，内容为${label}的全部结果。`;
    } catch (error) {
      role('status').textContent = `Excel 导出失败：${error.message}`;
    } finally {
      button.disabled = false;
    }
  }
  role('export').addEventListener('click', () => {
    const params = Object.fromEntries(['q', 'from', 'to', 'sort', 'filter'].map((key) => [key, field(key).value.trim()]));
    downloadExcel(params, role('export'), '当前日期、搜索和筛选范围');
  });
  role('export-today').addEventListener('click', () => {
    const start = new Date();
    start.setHours(0, 0, 0, 0);
    const end = new Date(start);
    end.setDate(end.getDate() + 1);
    const params = Object.fromEntries(['q', 'sort', 'filter'].map((key) => [key, field(key).value.trim()]));
    params.from_at = start.toISOString().replace('.000Z', 'Z');
    params.to_at = end.toISOString().replace('.000Z', 'Z');
    downloadExcel(params, role('export-today'), '今天');
  });
  role('previous').addEventListener('click', () => { page--; load(); });
  role('next').addEventListener('click', () => { page++; load(); });
  role('saved-previous').addEventListener('click', () => { savedPage--; renderSaved(); });
  role('saved-next').addEventListener('click', () => { savedPage++; renderSaved(); });
  renderSaved();
  load();
})();
