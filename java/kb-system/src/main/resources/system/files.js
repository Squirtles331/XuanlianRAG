(() => {
  'use strict';

  let folder = '', search = '', trash = false, grid = false, generation = 0;

  function reset() {
    generation++;
    folder = search = '';
    trash = grid = false;
  }

  function size(bytes) {
    if (bytes < 1024) return bytes + ' B';
    return (bytes / 1024).toLocaleString('zh-CN', { maximumFractionDigits: 2 }) + ' KiB';
  }

  function render(ctx) {
    const { view, panel, el, button, field, labeled, dialogStart, openDialog, request, load, empty, icon } = ctx;
    const files = view.files;
    const folders = new Map(files.items.filter(row => row.folder && !row.deleted).map(row => [row.id, row]));
    if (!folders.has(folder)) folder = '';
    const current = ++generation;
    const section = el('div', 'fc');
    const alive = () => generation === current && section.isConnected;
    panel.append(section);
    const remaining = files.quotaBytes - files.usedBytes;

    function navigate(id, deleted = false) {
      folder = id;
      trash = deleted;
      search = '';
      section.remove();
      render(ctx);
    }

    function action(text, click, cls = 'link', glyph = '') {
      const control = button(text, click, cls, glyph);
      control.disabled = ctx.stale;
      return control;
    }

    function edit(item) {
      const fields = dialogStart(item ? '重命名' : '新建文件夹', '保存');
      const name = field(fields, item ? '新名称' : '文件夹名称', item?.name, { maxLength: 120 },
        '同一目录不能重名，请勿输入路径。');
      openDialog(() => {
        if (item) request('/files/' + item.id, 'PUT', { action: 'rename', name: name.value.trim() }, '已重命名。');
        else request('/files', 'POST', { name: name.value.trim(), parentId: folder, folder: true, content: '' }, '已创建文件夹。');
      });
    }

    function upload() {
      const fields = dialogStart('上传文件', '上传');
      const input = el('input');
      input.type = 'file';
      input.required = true;
      labeled(fields, '选择文件', input, '单文件上限 ' + size(files.maxFileBytes) + '，剩余容量 ' + size(remaining) + '。仅使用虚构或已获授权的文件。');
      const error = el('p', 'error');
      error.setAttribute('role', 'alert');
      fields.append(error);
      input.onchange = () => { error.textContent = ''; };
      let reading = false;
      openDialog(async () => {
        if (reading || !input.files.length) return;
        const file = input.files[0];
        if (!file.size || file.size > files.maxFileBytes || file.size > remaining) {
          error.textContent = '请选择非空文件，并检查单文件上限和剩余容量。';
          return;
        }
        reading = input.disabled = true;
        try {
          const bytes = new Uint8Array(await file.arrayBuffer());
          // 文件读取不能延续到其他对话框、页面或登录会话。整块大小取 3 的倍数，只有末块可以有填充。
          if (!alive() || !input.isConnected) return;
          let content = '';
          for (let start = 0; start < bytes.length; start += 12288) {
            content += btoa(String.fromCharCode(...bytes.subarray(start, start + 12288)));
          }
          await request('/files', 'POST', { parentId: folder, name: file.name, folder: false, content }, '已上传文件。');
        } catch {
          error.textContent = '无法读取文件，请重新选择。';
        } finally {
          reading = input.disabled = false;
        }
      });
    }

    function confirm(item) {
      const purge = item.deleted;
      const fields = dialogStart(purge ? '彻底删除' : '移入回收站', purge ? '彻底删除' : '确认移入', true);
      const target = '“' + item.name + '”' + (item.folder ? '及其全部内容' : '');
      fields.append(el('p', 'confirm', purge ? '将永久删除' + target + '，此操作无法撤销。'
        : '将' + target + '移入回收站？回收站中的文件仍占用空间。'));
      const name = purge ? field(fields, '输入完整名称确认删除', '', { maxLength: 120 }) : null;
      openDialog(() => {
        const path = '/files/' + item.id;
        if (purge) request(path, 'PUT', { action: 'purge', confirmName: name.value }, '已彻底删除。');
        else request(path, 'DELETE', undefined, '已移入回收站。');
      });
    }

    async function content(item, preview) {
      const data = await load('/files/' + item.id + '/content');
      if (!alive() || !data) return;
      const bytes = Uint8Array.from(atob(data.content), ch => ch.charCodeAt(0));
      if (!preview) {
        const link = el('a');
        link.download = data.name;
        link.href = URL.createObjectURL(new Blob([bytes], { type: 'application/octet-stream' }));
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
        return;
      }
      const fields = dialogStart('文件预览', '下载文件');
      fields.append(el('strong', 'fc-name', data.name), el('p', 'hint', size(bytes.length)));
      if (data.preview === 'text') {
        fields.append(el('pre', 'fc-preview', new TextDecoder().decode(bytes)));
      } else if (data.preview === 'png') {
        const image = el('img', 'fc-image');
        image.alt = data.name;
        image.src = 'data:image/png;base64,' + data.content;
        fields.append(image);
      } else {
        fields.append(el('p', 'hint', '此文件仅支持下载。可预览 UTF-8 纯文本和宽高不超过 1024 像素的 PNG 图片。'));
      }
      // 从预览发起下载也要重新校验当前权限，不能直接重用上次响应。
      openDialog(() => content(item, false));
    }

    const summary = el('div', 'fc-summary');
    const quota = el('div', 'fc-quota');
    const meter = el('progress');
    meter.max = files.quotaBytes;
    meter.value = files.usedBytes;
    meter.setAttribute('aria-label', '已用容量');
    quota.append(el('strong', '', size(files.usedBytes) + ' / ' + size(files.quotaBytes)), meter);
    summary.append(quota, el('span', 'hint', files.folderCount + ' 个文件夹 · ' + files.fileCount + ' 个文件'));
    const bin = button('回收站 (' + files.trashCount + ')', () => navigate('', !trash));
    bin.setAttribute('aria-pressed', String(trash));
    summary.append(bin);
    section.append(summary);
    if (!files.uploadEnabled || remaining <= 0) {
      section.append(el('p', 'fc-info', files.uploadEnabled ? '容量已用完，请先清理回收站。' : '管理员已暂停上传，现有文件仍可下载。'));
    }

    const toolbar = el('div', 'toolbar');
    const wrap = el('div', 'input-icon');
    const query = el('input');
    query.type = 'search';
    query.placeholder = trash ? '搜索回收站' : '搜索当前目录';
    query.setAttribute('aria-label', query.placeholder);
    query.value = search;
    wrap.append(icon('search'), query);
    toolbar.append(wrap);
    if (!trash) {
      const uploadButton = action('上传文件', upload, 'primary');
      uploadButton.disabled ||= !files.uploadEnabled || remaining <= 0;
      toolbar.append(uploadButton, action('新建文件夹', () => edit(), '', 'plus'));
    }
    const modes = el('div', 'fc-modes end');
    const listButton = button('列表', () => { grid = false; update(); });
    const gridButton = button('网格', () => { grid = true; update(); });
    modes.append(listButton, gridButton);
    toolbar.append(modes, button('', ctx.refresh, '', 'refresh', '刷新'));
    const path = el('div', 'fc-path');
    path.append(button('我的文件', () => navigate(''), 'link'));
    const parents = [];
    for (let row = folders.get(folder); row; row = folders.get(row.parentId)) parents.unshift(row);
    for (const row of parents) path.append(icon('right'), button(row.name, () => navigate(row.id), 'link'));
    if (trash) path.append(icon('right'), el('span', '', '回收站'));
    const results = el('div');
    section.append(toolbar, path, results);

    function tile(item) {
      const entry = el('li', 'fc-item');
      const type = item.folder ? '文件夹' : '文件';
      const title = el('div', 'fc-title');
      const name = item.deleted ? el('strong', 'fc-name', item.name)
        : button(item.name, () => item.folder ? navigate(item.id) : content(item, true), 'link fc-name');
      const mark = el('span', item.folder ? 'fc-folder' : 'fc-file');
      mark.setAttribute('aria-hidden', 'true');
      title.append(mark, name);
      const actions = el('div', 'actions');
      const info = el('div', 'fc-info-row');
      info.append(el('span', '', type + ' · ' + size(item.size)), el('time', '', new Date(item.updatedAt).toLocaleString('zh-CN')));
      if (item.deleted) {
        info.append(el('span', '', '恢复到 ' + (folders.get(item.parentId)?.name || '我的文件')));
        actions.append(action('恢复', () => request('/files/' + item.id, 'PUT', { action: 'restore' }, '已恢复。')),
          action('彻底删除', () => confirm(item), 'link remove'));
      } else {
        if (!item.folder) {
          actions.append(button('预览', () => content(item, true), 'link'), button('下载', () => content(item, false), 'link'));
        }
        actions.append(action('重命名', () => edit(item)), action('删除', () => confirm(item), 'link remove'));
      }
      entry.append(title, info, actions);
      return entry;
    }

    function update() {
      gridButton.setAttribute('aria-pressed', String(grid));
      listButton.setAttribute('aria-pressed', String(!grid));
      const needle = search.trim().toLowerCase();
      const items = files.items.filter(row => row.deleted === trash && (trash || row.parentId === folder)
          && row.name.toLowerCase().includes(needle))
        .sort((a, b) => Number(b.folder) - Number(a.folder) || a.name.localeCompare(b.name, 'zh-CN', { numeric: true }));
      if (!items.length) {
        results.replaceChildren(needle ? empty('没有匹配的文件', '请调整搜索词。', () => {
          search = query.value = '';
          update();
        }, '清空搜索') : trash ? empty('回收站为空', '移入回收站的文件和文件夹会显示在这里。')
          : empty('当前目录为空', '可在此创建文件夹，或上传本机小文件。'));
        return;
      }
      const list = el('ul', grid ? 'fc-list fc-grid' : 'fc-list');
      list.setAttribute('aria-label', trash ? '回收站条目' : '目录内容');
      list.append(...items.map(tile));
      results.replaceChildren(list);
    }
    query.oninput = () => { search = query.value; update(); };
    update();
  }

  window.KbFiles = { render, reset };
})();
