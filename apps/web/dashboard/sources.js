(() => {
  const mount = document.querySelector('#sources');
  if (!mount) return;

  const snapshots = new Map([
    ['C1', { country: '德国', hs: '9405', identity: '模拟登记记录可用', identitySource: 'GLEIF LEI 字段示例', values: [132, 147, 151], score: '0.12' }],
    ['C2', { country: '法国', hs: null, identity: '模拟登记记录可用', identitySource: '法国企业登记字段示例', values: null, score: '0.18' }],
    ['C3', { country: '美国', hs: '8516', identity: '登记记录缺失', identitySource: '企业登记字段示例', values: [204, 189, null], score: '0.23' }],
    ['C4', { country: '古巴', hs: '9405', identity: '模拟登记记录可用', identitySource: '企业登记字段示例', values: [7, 5, 6], score: '0.96' }],
  ]);
  const snapshotTime = '2026-12-06 10:42 UTC+08:00（模拟）';

  function facts(entries) {
    return '<dl>' + entries.map(([label, value]) => `<div><dt>${label}</dt><dd>${value}</dd></div>`).join('') + '</dl>';
  }

  function panel(title, status, summary, entries, content = '', tone = '') {
    return `<details class="sources-card">
      <summary>
        <span class="sources-card-title">${title}</span>
        <span class="sources-status ${tone}">${status}</span>
        <span class="sources-summary">${summary}</span>
      </summary>
      <div class="sources-detail">${facts(entries)}${content}</div>
    </details>`;
  }

  function flowChart(values) {
    if (!values) return '';
    const max = Math.max(...values.filter(value => value !== null), 1);
    return `<table class="sources-flows">
      <caption>年度出口额（百万美元，合成示例）</caption>
      <thead><tr><th scope="col">年份</th><th scope="col">金额</th></tr></thead>
      <tbody>${values.map((value, index) => `<tr>
        <th scope="row">${2022 + index}</th>
        <td>${value === null ? '缺失' : `<span class="sources-bar" aria-hidden="true" style="--share:${100 * value / max}%"></span><strong>${value}</strong>`}</td>
      </tr>`).join('')}</tbody>
    </table>`;
  }

  function render({ sample = false, caseId = null } = {}) {
    const data = sample ? snapshots.get(caseId) : undefined;
    const waiting = sample ? '等待选择询盘' : '尚无数据';
    const empty = sample ? '从询盘队列选择案例后可查看快照。' : '开启演示数据并选择询盘后可查看合成快照。';
    mount.innerHTML = `<div class="sources-head">
      <h2>数据来源<span class="period">.</span></h2>
      <p role="status">${data ? `${caseId} · 合成示例 · 离线快照` : empty}</p>
    </div>
    <div class="sources-grid">${data ? [
      panel('客户主体', data.identity, '展开查看名称与注册地核验字段', [
        ['来源口径', data.identitySource],
        ['注册地', `${data.country}（案例申报）`],
        ['登记标识', caseId === 'C3' ? '缺失' : `DEMO-REG-${caseId}（虚构）`],
        ['登记名称', caseId === 'C3' ? '缺失' : `演示买家 ${caseId}（虚构）`],
        ['快照时间', snapshotTime],
      ], '', caseId === 'C3' ? 'sources-attention' : ''),
      panel('海关流向', data.hs ? '模拟年度统计' : '缺少 HS 编码', `中国 → ${data.country}`, [
        ['来源口径', 'UN Comtrade 年度出口字段示例'],
        ['商品口径', data.hs ? `HS ${data.hs}（四位品目示例）` : '待补充商品归类'],
        ['统计时段', data.values ? '2022–2024 年，按自然年' : '无记录'],
        ['快照时间', snapshotTime],
      ], flowChart(data.values), data.hs ? '' : 'sources-attention'),
      panel('制裁名单', caseId === 'C4' ? '模拟候选待复核' : '模拟无候选', '展开查看名单口径和匹配分', [
        ['来源口径', 'OFAC SDN / OpenSanctions 字段示例'],
        ['匹配字段', '名称与别名'],
        ['名称相似度', `${data.score} / 1.00（合成分值）`],
        ['候选标识', caseId === 'C4' ? 'DEMO-TARGET-C4（虚构）' : '无候选'],
        ['快照时间', snapshotTime],
      ], '<p>合成结果仅用于演示名单筛查流程。</p>', caseId === 'C4' ? 'sources-attention' : ''),
    ].join('') : [
      panel('客户主体', waiting, '名称、辖区与登记标识', [['来源口径', '企业登记与主体标识'], ['快照时间', '—']]),
      panel('海关流向', waiting, '贸易方向、HS 品目与年度金额', [['来源口径', '按国家和 HS 品目汇总的年度贸易统计'], ['快照时间', '—']]),
      panel('制裁名单', waiting, '候选匹配与名单快照', [['来源口径', '名单快照与名称相似度'], ['快照时间', '—']]),
    ].join('')}</div>`;
  }

  render();
  window.addEventListener('desk:change', event => render(event.detail));
})();
