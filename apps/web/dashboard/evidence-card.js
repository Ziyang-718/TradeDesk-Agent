(() => {
  const amounts = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 15 });
  const labels = {
    primaryValue: '贸易额', value_in_euros: '贸易额', quantity_in_100kg: '数量',
    netWgt: '净重', value_cny: '贸易额', value_usd: '贸易额',
    M: '月度', A: '年度', X: '出口', monthly: '月度', annual: '年度',
    import: '进口', export: '出口', trade_value: '贸易额',
  };
  function node(tag, text, className) {
    const result = document.createElement(tag);
    if (text != null) result.textContent = text;
    if (className) result.className = className;
    return result;
  }
  function display(value) {
    if (Array.isArray(value)) return value.join('、') || '未提供';
    return value == null || value === '' ? '未提供' : String(value);
  }
  function fields(entries) {
    const dl = node('dl', null, 'evidence-fields');
    for (const [label, value] of entries) dl.append(node('dt', label), node('dd', display(value)));
    return dl;
  }
  function candidate(item, entity) {
    const section = node('section', null, 'evidence-compare');
    section.append(node('h5', '名单候选核对'));
    const table = node('table');
    const heading = table.createTHead().insertRow();
    for (const text of ['比对项', '询盘主体', '名单候选']) heading.append(node('th', text));
    const body = table.createTBody();
    for (const values of [
      ['名称', item.buyer, entity.name], ['国家或辖区', item.country, entity.countries],
    ]) {
      const row = body.insertRow();
      row.append(node('th', values[0]), ...values.slice(1).map(value => node('td', display(value))));
    }
    section.append(table, fields([
      ['候选别名', entity.aliases], ['实体标识 / 类型', [entity.id, entity.type].filter(Boolean)],
      ['制裁项目', entity.programs], ['收录数据集', entity.datasets],
      ['关键词命中（检索依据）', entity.keywords], ['来源修订时间', entity.lastChange],
    ]));
    try {
      const url = new URL(entity.url);
      if (['http:', 'https:'].includes(url.protocol) && !url.username && !url.password) {
        const link = node('a', '查看名单实体原页 ↗');
        link.href = url.href;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        section.append(link);
      }
    } catch { /* A citation can identify a local or offline record. */ }
    return section;
  }
  function statistics(trade) {
    const section = node('section', null, 'evidence-series');
    section.append(node('h5', '贸易统计 · 市场背景'), fields([
      ['申报方 / 伙伴方', [display(trade.reporter), display(trade.partner)].join(' / ')],
      ['流向', trade.flow === 'M' ? '进口' : labels[trade.flow] || trade.flow],
      ['商品编码', trade.hs], ['统计频率', labels[trade.frequency] || trade.frequency],
    ]));
    const points = Array.isArray(trade.points) ? trade.points.slice() : [];
    points.sort((a, b) => String(a.period).localeCompare(String(b.period)));
    if (points.length) {
      const table = node('table');
      table.append(node('caption', [display(labels[trade.metric] || trade.metric), display(trade.unit)].join(' · ')));
      const body = table.createTBody();
      const numeric = value => typeof value === 'number' && Number.isFinite(value);
      const max = points.reduce((v, point) => numeric(point.value) ? Math.max(v, Math.abs(point.value)) : v, 0);
      for (const point of points) {
        const row = body.insertRow();
        const cell = row.insertCell();
        cell.append(node('strong', display(point.period)));
        const amount = row.insertCell();
        if (numeric(point.value) && max) {
          const bar = node('span', null, 'evidence-bar');
          bar.style.width = (Math.abs(point.value) / max * 100) + '%';
          bar.setAttribute('aria-hidden', 'true');
          amount.append(bar);
        }
        amount.append(node('span', numeric(point.value) ? amounts.format(point.value) : point.value == null ? '缺失' : display(point.value)));
      }
      section.append(table);
    } else section.append(node('p', '该引用尚无分期统计值。'));
    return section;
  }
  function card(item, citation) {
    const { entity, trade, provenance } = citation;
    if (!entity && !trade && !provenance) return null;
    const container = node('div', null, 'evidence-context');
    if (entity) container.append(candidate(item, entity));
    if (trade) container.append(statistics(trade));
    const p = provenance || {};
    container.append(fields([
      ['采集方式', p.method], ['覆盖范围', trade?.coverage || p.coverage || '覆盖待确认'],
      ['批次', p.batchId], ['原始记录定位', p.locator],
      ['来源更新时间', p.sourceUpdatedAt || entity?.lastChange],
    ]));
    return container;
  }
  window.DeskEvidence = { card };
})();
