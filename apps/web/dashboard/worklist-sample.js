(() => {
  const range = Object.freeze({ from: '2026-11-01', to: '2026-12-06' });
  const dayMs = 86_400_000;
  const firstDay = Date.parse(range.from);
  const lastDay = Date.parse(range.to);
  const rowsPerDay = 540;
  const exampleNumber = ((lastDay - firstDay) / dayMs + 1) * rowsPerDay;
  const exampleId = `inq_sample${String(exampleNumber).padStart(6, '0')}`;
  const exampleStorageKey = `tradedesk:sample-advanced:${exampleId}`;
  const countries = ['DE', 'FR', 'US', 'CA', 'JP', 'AU', 'GB', 'SG', 'BR', 'MX', 'NL', 'IT'];
  const names = ['北辰', '云帆', '青杉', '星港', '远桥', '海棠', '松石', '白榆', '晨湾'];
  const sectors = ['机电', '家居', '照明', '包装', '纺织', '园艺', '五金'];
  const payments = ['T/T', 'NET30', 'L/C', '30% 预付款'];
  const empty = Object.freeze([]);
  const issues = Object.freeze({
    manual_review: Object.freeze([Object.freeze({ rule_id: 'HS-07', severity: 'high', message: '样例缺少主体登记证据' })]),
    decline: Object.freeze([Object.freeze({ rule_id: 'HS-01', severity: 'critical', message: '模拟名单匹配达到硬停阈值' })]),
  });
  const reviewEvidence = Object.freeze(['identity:company_registry']);
  const exampleConditions = Object.freeze([Object.freeze({ code: 'COND_ADVANCE_PAYMENT', description: '30% T/T 预付款，余款见提单副本' })]);
  const citationFixtures = {
    proceed: ['registry', 'company_registry', '模拟企业登记', '主体名称与登记记录一致，登记状态为存续。'],
    proceed_with_conditions: ['terms', 'payment_terms', '模拟付款条款', '买家申请账期，样例规则要求预付款以降低首单信用风险。'],
    manual_review: ['registry-gap', 'company_registry', '模拟企业登记', '未找到与询盘名称一致的主体记录，需人工核验登记号。'],
    decline: ['screen', 'sanctions_screen', '模拟名单筛查', '样例匹配得分达到硬停阈值。'],
  };

  const indexes = new Map();
  const queryCache = new Map();
  const sortNames = new Set(['newest', 'oldest', 'score_desc', 'score_asc']);
  const filterNames = new Set(['all', 'attention', 'complete']);
  let records;
  let exampleAdvanced = loadExampleState();

  function loadExampleState() {
    try {
      return window.localStorage.getItem(exampleStorageKey) === 'true';
    } catch {
      return false;
    }
  }

  function advancedExample(row) {
    return Object.freeze({
      ...row,
      verdict: 'proceed_with_conditions',
      score: 12,
      hardStops: empty,
      missing: empty,
      conditions: exampleConditions,
      reviewStatus: 'confirmed',
      dueAt: null,
    });
  }

  function generateRecords() {
    const rows = [];
    for (let day = firstDay; day <= lastDay; day += dayMs) {
      for (let slot = 0; slot < rowsPerDay; slot += 1) {
        const number = rows.length + 1;
        const serial = String(number).padStart(6, '0');
        const seed = Math.imul(number, 2654435761) >>> 0;
        const bucket = seed % 100;
        let verdict = null;
        let score = null;
        if (bucket < 48) {
          verdict = 'proceed';
          score = ((seed >>> 8) % 80) / 10;
        } else if (bucket < 74) {
          verdict = 'proceed_with_conditions';
          score = 8 + ((seed >>> 8) % 120) / 10;
        } else if (bucket < 88) {
          verdict = 'manual_review';
          score = 20 + ((seed >>> 8) % 190) / 10;
        } else if (bucket < 95) {
          verdict = 'decline';
          score = 39 + ((seed >>> 8) % 610) / 10;
        }
        const isExample = number === exampleNumber;
        if (isExample) {
          verdict = 'manual_review';
          score = 33;
        }
        let row = Object.freeze({
          id: `inq_sample${serial}`,
          caseId: `TD-SAMPLE-${serial}`,
          buyer: `样例${names[(seed >>> 6) % names.length]}${sectors[(seed >>> 12) % sectors.length]} ${serial}`,
          country: countries[(seed >>> 16) % countries.length],
          receivedAt: new Date(day + Math.floor(slot * dayMs / rowsPerDay)).toISOString(),
          amount: 500 + ((seed >>> 4) % 2400) * 50,
          payment: isExample || verdict === 'proceed_with_conditions' ? 'NET30' : payments[(seed >>> 2) % payments.length],
          verdict,
          score,
          hardStops: issues[verdict] || empty,
          missing: verdict === 'manual_review' ? reviewEvidence : empty,
          conditions: verdict === 'proceed_with_conditions' ? exampleConditions : empty,
          reviewStatus: verdict === null ? null : 'auto_proposed',
          owner: isExample ? '样例复核员' : null,
          dueAt: isExample ? '2026-12-08T09:00:00.000Z' : null,
        });
        if (isExample && exampleAdvanced) row = advancedExample(row);
        rows.push({
          row,
          day: row.receivedAt.slice(0, 10),
          search: [row.id, row.caseId, row.buyer, row.country].map((value) => value.toLowerCase()),
        });
      }
    }
    return rows;
  }

  function withCitations(row) {
    const advanced = row.id === exampleId && row.reviewStatus === 'confirmed';
    const fixture = citationFixtures[row.verdict];
    if (!fixture) return { ...row, citations: empty };
    const [suffix, kind, source, summary] = fixture;
    const id = `fixture:${row.caseId}:${suffix}`;
    const citation = {
      id, kind, source,
      retrievedAt: advanced ? '2026-12-07T09:00:00.000Z' : row.receivedAt,
      summary: `${row.buyer}（${row.caseId}）${summary}`,
    };
    const citations = [citation];
    if (advanced) {
      citations.unshift({
        id: `fixture:${row.caseId}:registry-confirmed`,
        kind: 'company_registry',
        source: '模拟企业登记',
        retrievedAt: citation.retrievedAt,
        summary: `${row.buyer}（${row.caseId}）复核时取得登记号，核对主体名称与存续状态。`,
      });
    }
    if (row.id === exampleId) citations.push(...contextCitations(row, advanced));
    return {
      ...row,
      citations,
      hardStops: row.hardStops.map((rule) => ({ ...rule, evidence_ids: [id] })),
      conditions: row.conditions.map((condition) => ({ ...condition, evidence_ids: [id] })),
    };
  }

  function contextCitations(row, advanced) {
    const retrievedAt = advanced ? '2026-12-07T09:00:00.000Z' : row.receivedAt;
    const batchId = advanced ? 'fixture-import-002' : 'fixture-import-001';
    const provenance = { batchId, sourceUpdatedAt: retrievedAt };
    return [
      {
        id: `fixture:${row.caseId}:entity`,
        kind: 'sanctions_screen',
        source: '模拟名单导入',
        retrievedAt,
        summary: advanced ? '虚构实体新增的别名与样例买家名称相同，需核对主体标识。' : '虚构实体的原有别名与样例买家名称不同。',
        entity: {
          id: 'fixture-entity-001',
          name: '虚构名单实体 001',
          aliases: advanced ? ['虚构别名 001', row.buyer] : ['虚构别名 001'],
          countries: [row.country],
          type: 'organization',
          programs: ['示例项目'],
          datasets: ['示例名单'],
          keywords: ['模拟筛查'],
          url: null,
          lastChange: retrievedAt,
        },
        provenance: {
          ...provenance,
          locator: 'fixtures/sanctions/entity-001',
          coverage: '仅含虚构名单实体 001',
          method: '离线样例批次导入',
        },
      },
      {
        id: `fixture:${row.caseId}:trade`,
        kind: 'trade_flow',
        source: '模拟 Comtrade 月度数据',
        retrievedAt,
        summary: advanced ? '样例 10 月进口额由 1,240,000 美元修订为 1,310,000 美元。11 月数据缺失。' : '样例覆盖 9、10 月。11 月数据缺失。',
        trade: {
          reporter: row.country,
          partner: 'CN',
          flow: 'import',
          hs: '9405',
          frequency: 'monthly',
          metric: 'trade_value',
          unit: 'USD',
          points: [
            { period: '2026-09', value: 1_180_000 },
            { period: '2026-10', value: advanced ? 1_310_000 : 1_240_000 },
            { period: '2026-11', value: null },
          ],
          coverage: '2026-09 至 2026-11，2026-11 缺失',
        },
        provenance: {
          ...provenance,
          locator: `fixtures/comtrade/${row.country}/CN/9405`,
          coverage: '2026-09 至 2026-11，2026-11 缺失',
          method: '使用 Comtrade 字段的离线模拟统计',
        },
      },
    ];
  }

  function advanceExample() {
    if (!exampleAdvanced) {
      exampleAdvanced = true;
      if (records) {
        const record = records.at(-1);
        record.row = advancedExample(record.row);
      }
      try {
        window.localStorage.setItem(exampleStorageKey, 'true');
      } catch {
        // Offline files may run with browser storage disabled.
      }
      indexes.clear();
      queryCache.clear();
    }
    records ||= generateRecords();
    return withCitations(records.at(-1).row);
  }

  function sortedRecords(sort) {
    if (indexes.has(sort)) return indexes.get(sort);
    records ||= generateRecords();
    let sorted = records;
    if (sort === 'newest') sorted = records.slice().reverse();
    if (sort.startsWith('score_')) {
      const direction = sort === 'score_asc' ? 1 : -1;
      sorted = sortedRecords('newest').slice().sort((a, b) => {
        if (a.row.score === b.row.score) return 0;
        if (a.row.score === null) return 1;
        if (b.row.score === null) return -1;
        return (a.row.score - b.row.score) * direction;
      });
    }
    indexes.set(sort, sorted);
    return sorted;
  }

  function matchesFilter(row, filter) {
    if (filter === 'attention') return row.verdict === 'manual_review' || row.verdict === 'decline';
    if (filter === 'complete') return row.verdict === 'proceed' || row.verdict === 'proceed_with_conditions';
    return true;
  }

  function query(params = {}) {
    const q = String(params.q || '').trim().toLowerCase();
    const from = params.from || '';
    const to = params.to || '';
    const sort = sortNames.has(params.sort) ? params.sort : 'newest';
    const filter = filterNames.has(params.filter) ? params.filter : 'all';
    const key = JSON.stringify([q, from, to, sort, filter]);
    let results = queryCache.get(key);
    if (!results) {
      results = sortedRecords(sort);
      if (q || from || to || filter !== 'all') {
        results = results.filter(({ row, day, search }) => (
          (!from || day >= from) && (!to || day <= to) && matchesFilter(row, filter)
          && (!q || search.some((value) => value.includes(q)))
        ));
      }
      if (queryCache.size >= 12) queryCache.delete(queryCache.keys().next().value);
      queryCache.set(key, results);
    }
    const requestedSize = Number(params.page_size);
    const pageSize = Number.isSafeInteger(requestedSize) && requestedSize > 0 ? Math.min(requestedSize, 100) : 25;
    const total = results.length;
    const requestedPage = Number(params.page);
    const lastPage = Math.max(1, Math.ceil(total / pageSize));
    const page = Number.isSafeInteger(requestedPage) ? Math.min(lastPage, Math.max(1, requestedPage)) : 1;
    const start = (page - 1) * pageSize;
    return { items: results.slice(start, start + pageSize).map(({ row }) => withCitations(row)), total, page, pageSize };
  }

  window.DeskSample = Object.freeze({ query, range, exampleId, advanceExample });
})();
