(() => {
  const get = id => document.getElementById(id);
  const preview = get('preview');
  const status = get('status');
  let pages = [];
  let selected = null;
  let busy = false;
  let lastRemoved = [];
  const checked = new Map();

  const versionLabel = page => page.source === 'folder' ? '目录文件' : `v${page.revision}`;
  const pageKey = page => page.source === 'folder' ? `file/${encodeURIComponent(page.filename)}` : page.id;

  function syncUrl(page) {
    if (!page || location.protocol === 'file:') return;
    const url = new URL(location.href);
    url.search = '';
    url.searchParams.set('item', String(page.id));
    history.replaceState(null, '', url);
  }

  function select(page, { sync = true } = {}) {
    selected = page;
    get('page-title').textContent = page ? page.title : '选择页面';
    get('metadata').textContent = page ? `${page.slug} · ${versionLabel(page)} · ${page.created_at}` : '';
    get('actions').hidden = !page;
    get('empty').hidden = !!page;
    preview.hidden = !page;
    if (page) {
      const path = `/sandbox-content/${pageKey(page)}`;
      get('remove').textContent = '从工作台移除';
      get('download').href = path + '/export';
      preview.src = path + '/preview' + (page.modified_ns ? `?mtime=${page.modified_ns}` : '');
    } else {
      preview.removeAttribute('src');
    }
    if (sync) syncUrl(page);
    renderList();
  }

  function visiblePages() {
    const query = get('search').value.trim().toLowerCase();
    return pages.filter(page => `${page.title} ${page.slug}`.toLowerCase().includes(query));
  }

  function syncActions() {
    const visible = visiblePages();
    const all = get('check-visible');
    const count = visible.filter(page => checked.has(String(page.id))).length;
    all.disabled = busy || !visible.length;
    all.checked = visible.length > 0 && count === visible.length;
    all.indeterminate = count > 0 && count < visible.length;
    get('remove-checked').disabled = busy || checked.size === 0 || checked.size > 200;
    get('remove-checked').textContent = checked.size ? `批量移除（${checked.size}）` : '批量移除';
    get('remove-checked').title = checked.size > 200 ? '每次最多移除 200 份，请缩小选择范围' : '';
    const restore = get('restore-last');
    restore.hidden = !lastRemoved.length;
    restore.disabled = busy || !lastRemoved.length;
    restore.textContent = lastRemoved.length ? `撤销移除（${lastRemoved.length}）` : '撤销移除';
  }

  function renderList() {
    const visible = visiblePages();
    get('pages').replaceChildren(...visible.map(page => {
      const row = document.createElement('li');
      const checkbox = document.createElement('input');
      const id = String(page.id);
      checkbox.type = 'checkbox';
      checkbox.setAttribute('aria-label', `选择 ${page.title} ${versionLabel(page)}`);
      checkbox.checked = checked.has(id);
      checkbox.addEventListener('change', () => {
        if (checkbox.checked) checked.set(id, page);
        else checked.delete(id);
        syncActions();
      });
      const button = document.createElement('button');
      const metadata = document.createElement('small');
      button.type = 'button';
      button.textContent = page.title;
      metadata.textContent = `${page.slug} · ${versionLabel(page)}`;
      button.append(metadata);
      button.setAttribute('aria-current', String(id === String(selected?.id)));
      button.addEventListener('click', () => select(page));
      row.append(checkbox, button);
      return row;
    }));
    status.textContent = visible.length ? `${visible.length} 份报告` : get('search').value.trim() ? '没有匹配的页面。' : '暂无报告。';
    syncActions();
  }

  async function refresh(initial = false) {
    const response = await fetch('/api/sandbox/pages', { cache: 'no-store' });
    if (!response.ok) throw new Error('无法读取页面归档');
    pages = (await response.json()).items;
    const current = new Map(pages.map(page => [String(page.id), page.revision_token]));
    for (const [id, page] of checked) {
      if (current.get(id) !== page.revision_token) checked.delete(id);
    }
    const params = new URLSearchParams(location.search);
    const before = selected ? String(selected.id) : '';
    let requested = null;
    if (initial && params.has('item')) {
      requested = pages.find(page => String(page.id) === params.get('item'));
    } else if (initial && params.has('page')) {
      requested = pages.find(page => page.slug === params.get('page'));
    }
    if (!requested && selected) {
      requested = pages.find(page => String(page.id) === String(selected.id));
    }
    const next = requested || pages[0] || null;
    select(next, { sync: false });
    if ((next ? String(next.id) : '') !== before) syncUrl(next);
  }

  async function run(action) {
    if (busy) return;
    busy = true;
    get('refresh').disabled = get('remove').disabled = true;
    syncActions();
    try { await action(); }
    catch (error) { get('operation-status').textContent = error.message; }
    finally {
      busy = false;
      get('refresh').disabled = get('remove').disabled = false;
      syncActions();
    }
  }

  function remove(reports) {
    if (!reports.length) return;
    if (!confirm(`从工作台移除选中的 ${reports.length} 份报告？不会删除源文件。`)) return;
    run(async () => {
      const items = reports.map(page => ({ id: String(page.id), revision_token: page.revision_token }));
      const response = await fetch('/api/sandbox/pages/batch-delete', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ items })
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || '无法移除选中的报告');
      lastRemoved = items;
      checked.clear();
      await refresh();
      get('operation-status').textContent = `已移除 ${result.count} 份报告，可撤销。`;
    });
  }

  function restore() {
    if (!lastRemoved.length) return;
    run(async () => {
      const response = await fetch('/api/sandbox/pages/batch-restore', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ items: lastRemoved })
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || '无法恢复报告');
      lastRemoved = [];
      await refresh();
      get('operation-status').textContent = `已恢复 ${result.count} 份报告。`;
    });
  }

  get('search').addEventListener('input', renderList);
  get('refresh').addEventListener('click', () => run(refresh));
  get('restore-last').addEventListener('click', restore);
  get('check-visible').addEventListener('change', event => {
    for (const page of visiblePages()) {
      if (event.target.checked) checked.set(String(page.id), page);
      else checked.delete(String(page.id));
    }
    renderList();
    get('check-visible').focus();
  });
  get('remove-checked').addEventListener('click', () => remove([...checked.values()]));
  get('remove').addEventListener('click', () => { if (selected) remove([selected]); });
  if (location.protocol === 'file:') {
    get('refresh').disabled = true;
    get('empty').replaceChildren(Object.assign(document.createElement('a'), {
      href: './sandbox/', textContent: '浏览本地 HTML 文件'
    }));
    status.textContent = '通过看板服务打开此页可自动列出并预览报告。';
  } else {
    run(() => refresh(true));
  }
})();
