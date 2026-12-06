(() => {
  const get = id => document.getElementById(id);
  const preview = get('preview');
  const status = get('status');
  let pages = [];
  let selected = null;
  let busy = false;

  function select(page) {
    selected = page;
    get('page-title').textContent = page ? page.title : '选择页面';
    get('metadata').textContent = page ? `${page.slug} · v${page.revision} · ${page.created_at}` : '';
    get('actions').hidden = !page;
    get('empty').hidden = !!page;
    preview.hidden = !page;
    if (page) {
      const path = `/sandbox-content/${page.id}`;
      get('download').href = path + '/export';
      preview.src = path + '/preview';
    } else {
      preview.removeAttribute('src');
    }
    renderList();
  }

  function renderList() {
    const query = get('search').value.trim().toLowerCase();
    const visible = pages.filter(page => `${page.title} ${page.slug}`.toLowerCase().includes(query));
    get('pages').replaceChildren(...visible.map(page => {
      const row = document.createElement('li');
      const button = document.createElement('button');
      const metadata = document.createElement('small');
      button.type = 'button';
      button.textContent = page.title;
      metadata.textContent = `${page.slug} · v${page.revision}`;
      button.append(metadata);
      button.setAttribute('aria-current', String(page.id === selected?.id));
      button.addEventListener('click', () => select(page));
      row.append(button);
      return row;
    }));
    status.textContent = visible.length ? `${visible.length} 个版本` : query ? '没有匹配的页面。' : '还没有已发布页面。';
  }

  async function refresh() {
    const response = await fetch('/api/sandbox/pages');
    if (!response.ok) throw new Error('无法读取页面归档');
    pages = (await response.json()).items;
    const slug = selected?.slug || new URLSearchParams(location.search).get('page');
    const latest = pages.find(page => page.slug === slug);
    select(latest || pages[0] || null);
  }

  async function run(action) {
    if (busy) return;
    busy = true;
    get('refresh').disabled = get('remove').disabled = true;
    try { await action(); }
    catch (error) { status.textContent = error.message; }
    finally {
      busy = false;
      get('refresh').disabled = get('remove').disabled = false;
    }
  }

  get('search').addEventListener('input', renderList);
  get('refresh').addEventListener('click', () => run(refresh));
  get('remove').addEventListener('click', () => {
    const page = selected;
    if (!page || !confirm(`删除「${page.title}」v${page.revision}？`)) return;
    run(async () => {
      const response = await fetch(`/api/sandbox/pages/${page.id}`, { method: 'DELETE' });
      if (!response.ok && response.status !== 404) throw new Error('无法删除此版本');
      await refresh();
    });
  });
  if (location.protocol === 'file:') {
    get('refresh').disabled = true;
    status.textContent = '请通过本地 TradeDesk 看板服务打开 Sandbox。';
  } else {
    run(refresh);
  }
})();
