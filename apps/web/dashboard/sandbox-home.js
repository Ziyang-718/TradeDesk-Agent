(() => {
  const status = document.getElementById('sandbox-latest');
  const remove = document.getElementById('sandbox-remove-latest');
  if (location.protocol === 'file:') {
    const archive = document.getElementById('sandbox-all');
    archive.href = './sandbox/';
    archive.textContent = '浏览本地 HTML 文件';
    status.textContent = '通过看板服务打开首页可自动显示最新报告。';
    return;
  }

  let generation = 0;
  let latest;
  let lastRemoved = null;

  function undoLink() {
    const undo = document.createElement('button');
    undo.type = 'button';
    undo.textContent = '撤销';
    undo.addEventListener('click', async () => {
      if (!lastRemoved) return;
      undo.disabled = true;
      try {
        const response = await fetch('/api/sandbox/pages/batch-restore', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ items: lastRemoved })
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || '无法恢复报告');
        lastRemoved = null;
        await refresh();
      } catch (error) {
        status.textContent = error.message;
      } finally {
        undo.disabled = false;
      }
    });
    return undo;
  }

  async function refresh() {
    const request = ++generation;
    try {
      const response = await fetch('/api/sandbox/pages', { cache: 'no-store' });
      if (!response.ok) throw new Error('Sandbox unavailable');
      const { items } = await response.json();
      if (request !== generation) return;
      latest = items[0];
      remove.hidden = !latest;
      if (!items.length) {
        status.textContent = '暂无报告。';
        return;
      }
      const link = document.createElement('a');
      link.href = './sandbox.html?' + new URLSearchParams({ item: latest.id });
      link.textContent = latest.title;
      status.replaceChildren('最新报告 · ', link, ` · 共 ${items.length} 份`);
    } catch {
      if (request === generation) {
        latest = null;
        remove.hidden = true;
        status.textContent = '报告目录暂不可用，请刷新首页。';
      }
    }
  }

  window.addEventListener('pageshow', refresh);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) refresh();
  });
  remove.addEventListener('click', async () => {
    const page = latest;
    if (!page || !confirm(`从工作台移除「${page.title}」？不会删除源文件。`)) return;
    const items = [{ id: String(page.id), revision_token: page.revision_token }];
    remove.disabled = true;
    try {
      const response = await fetch('/api/sandbox/pages/batch-delete', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ items })
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || '无法移除报告');
      lastRemoved = items;
      await refresh();
      status.replaceChildren('已从工作台移除。', undoLink());
    } catch (error) {
      status.textContent = error.message;
    } finally {
      remove.disabled = false;
    }
  });
})();
