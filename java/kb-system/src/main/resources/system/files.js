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

  function category(item) {
    if (item.folder) return '文件夹';
    const ext = item.name.toLowerCase().split('.').at(-1);
    if (['png', 'jpeg', 'jpg', 'gif', 'webp'].includes(ext)) return '图片';
    if (['wav', 'mp3', 'mp4', 'webm'].includes(ext)) return '音视频';
    if (['txt', 'md', 'csv', 'tsv', 'pdf', 'log', 'json', 'yaml', 'yml', 'docx', 'xlsx', 'pptx'].includes(ext)) return '文档';
    return '其他';
  }

  async function digest(bytes) {
    const hash = await crypto.subtle.digest('SHA-256', bytes);
    return Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, '0')).join('');
  }

  const directLimit = 12288;

  // 固定同源脚本只接收下载接口返回的字节，不把 PDF 作为活动文档、表单或外部 URL 打开。
  // 预览窗口关闭、跳页渲染超时及登出时，停止绘制并释放工作线程和画布。
  function pdfPreview(fields, bytes, el, button) {
    const root = el('section', 'fc-pdf');
    const status = el('span', 'fc-pdf-status', '正在读取 PDF…');
    status.setAttribute('role', 'status');
    const canvas = el('canvas');
    canvas.hidden = true;
    const previous = button('上一页', () => draw(current - 1));
    const next = button('下一页', () => draw(current + 1));
    const controls = el('div', 'fc-pdf-nav');
    controls.append(previous, status, next);
    previous.disabled = next.disabled = true;
    root.append(controls, canvas, el('p', 'hint', '本机只读预览，最多 50 页。字体、图像和批注可能与原件有差异。'));
    fields.append(root);
    let job, pdf, rendering, current = 0, closed = false;
    const observer = new MutationObserver(() => { if (!root.isConnected) stop(); });
    observer.observe(fields, { childList: true });
    let timeout = setTimeout(failed, 12000);

    function stop() {
      if (closed) return;
      closed = true;
      observer.disconnect();
      clearTimeout(timeout);
      rendering?.cancel();
      job?.destroy().catch(() => {});
      canvas.width = canvas.height = 0;
    }

    function failed() {
      stop();
      if (root.isConnected) root.replaceChildren(el('p', 'hint', '无法预览此 PDF，请下载原件。'));
    }

    async function draw(index) {
      if (closed || !pdf || index < 1 || index > pdf.numPages) return;
      previous.disabled = next.disabled = true;
      canvas.hidden = true;
      status.textContent = '正在绘制第 ' + index + ' 页…';
      clearTimeout(timeout);
      timeout = setTimeout(failed, 12000);
      try {
        const page = await pdf.getPage(index);
        if (closed) return;
        const size = page.getViewport({ scale: 1 });
        const scale = Math.min(2, 1300 / size.width, 1600 / size.height);
        const viewport = page.getViewport({ scale });
        if (!(viewport.width >= 1 && viewport.width <= 1301 && viewport.height >= 1 && viewport.height <= 1601)) {
          return failed();
        }
        canvas.width = Math.ceil(viewport.width);
        canvas.height = Math.ceil(viewport.height);
        rendering = page.render({ canvas, viewport, annotationMode: 0 });
        await rendering.promise;
        if (closed) return;
        rendering = null;
        page.cleanup();
        clearTimeout(timeout);
        current = index;
        status.textContent = '第 ' + current + ' / ' + pdf.numPages + ' 页';
        canvas.setAttribute('aria-label', status.textContent);
        canvas.hidden = false;
        previous.disabled = current === 1;
        next.disabled = current === pdf.numPages;
      } catch {
        failed();
      }
    }

    import('/system/pdf.mjs').then(async lib => {
      if (closed) return;
      lib.GlobalWorkerOptions.workerSrc = '/system/pdf.worker.mjs';
      job = lib.getDocument({
        data: bytes, stopAtErrors: true, verbosity: 0, enableXfa: false, useWorkerFetch: false,
        disableFontFace: true, useSystemFonts: true, useWasm: false, disableWorkerRendering: true,
        maxImageSize: 4194304, canvasMaxAreaInBytes: 16777216,
      });
      pdf = await job.promise;
      if (!closed && pdf.numPages >= 1 && pdf.numPages <= 50) await draw(1);
      else failed();
    }).catch(failed);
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
      const submit = document.getElementById('submit-editor');
      const progress = el('legend', 'fc-transfer');
      const heading = el('strong');
      const note = el('p', 'hint');
      const meter = el('progress');
      meter.setAttribute('aria-label', '上传进度');
      const state = el('span');
      state.setAttribute('role', 'status');
      let intent = '';
      const pause = button('暂停上传', () => interrupt('pause'), '');
      const cancel = button('取消上传', () => interrupt('cancel'), 'link remove');
      const actions = el('div', 'actions');
      actions.append(pause, cancel);
      // 首个 legend 中的控制在表单请求期间仍可点击。操作只在分片边界执行，不与正在发送的请求并发。
      progress.append(heading, meter, state, note, actions);
      progress.hidden = true;
      fields.append(progress);
      const input = el('input');
      input.type = 'file';
      input.required = true;
      labeled(fields, '选择文件', input, '单文件上限 ' + size(files.maxFileBytes) + '，剩余容量 ' + size(remaining)
        + '。仅使用虚构或已获授权的文件。超过 12 KiB 自动分片，15 分钟内可在同一登录会话重选原文件续传。');
      const error = el('p', 'error');
      error.setAttribute('role', 'alert');
      fields.append(error);
      input.onchange = () => { error.textContent = ''; };
      let reading = false;
      let transfer = null;
      const connected = () => alive() && input.isConnected;
      const path = () => '/uploads/' + transfer.id;
      const send = (url, method, body) => request(url, method, body, '', null, true);

      function interrupt(next) {
        intent = next;
        pause.disabled = true;
        cancel.disabled = intent === 'cancel';
        state.textContent = intent === 'cancel' ? '正在取消上传…' : '当前分片完成后暂停…';
        if (!reading && intent === 'cancel') cancelTransfer();
      }

      async function cancelTransfer() {
        const result = await send(path(), 'DELETE');
        if (!connected()) return;
        if (result?.cancelled) {
          ctx.clearDialog();
          ctx.notify('已取消上传并清除暂存。');
        } else {
          state.textContent = '未能确认取消，请核对进度。';
          cancel.disabled = false;
        }
      }

      function showProgress(info, file) {
        transfer = info;
        heading.textContent = file.name;
        meter.max = file.size;
        meter.value = info.receivedBytes;
        state.textContent = size(info.receivedBytes) + ' / ' + size(file.size)
          + ' · 已收 ' + info.received.length + ' / ' + info.totalParts + ' 片';
        note.textContent = '暂存至 ' + new Date(info.expiresAt).toLocaleTimeString('zh-CN')
          + '。关闭窗口保留已收分片，取消上传会清除暂存。';
        progress.hidden = false;
      }

      async function chunked(file, bytes) {
        let info;
        if (transfer) {
          info = await load(path());
        } else {
          const sha256 = await digest(bytes);
          if (!connected()) return;
          info = await send('/uploads', 'POST', { name: file.name, parentId: folder, size: file.size, sha256 });
        }
        if (!connected() || !info) return;
        showProgress(info, file);
        pause.disabled = cancel.disabled = false;
        for (let index = 0; index < transfer.totalParts; index++) {
          if (intent) break;
          if (transfer.received.includes(index)) continue;
          const offset = index * transfer.partSize;
          const content = btoa(String.fromCharCode(...bytes.subarray(offset, offset + transfer.partSize)));
          const next = await send(path(), 'PUT', { action: 'part', index, content });
          if (!connected() || !next) return;
          showProgress(next, file);
        }
        if (intent === 'cancel') return cancelTransfer();
        if (intent === 'pause') {
          state.textContent = '已暂停 · ' + state.textContent;
          return;
        }
        pause.disabled = cancel.disabled = true;
        state.textContent = '正在校验并保存…';
        await request(path(), 'PUT', { action: 'complete' }, '已校验并保存文件。');
      }

      openDialog(async () => {
        if (reading || !input.files.length) return;
        const file = input.files[0];
        if (!file.size || file.size > files.maxFileBytes || file.size > remaining) {
          error.textContent = '请选择非空文件，并检查单文件上限和剩余容量。';
          return;
        }
        reading = input.disabled = true;
        intent = '';
        error.textContent = '';
        try {
          const bytes = new Uint8Array(await file.arrayBuffer());
          // 文件读取不能延续到其他对话框、页面或登录会话。
          if (!connected()) return;
          if (bytes.length > directLimit) {
            await chunked(file, bytes);
          } else {
            const content = btoa(String.fromCharCode(...bytes));
            await request('/files', 'POST', { parentId: folder, name: file.name, folder: false, content }, '已上传文件。');
          }
        } catch {
          error.textContent = '无法读取文件，请重新选择。';
        } finally {
          reading = false;
          input.disabled = !!transfer;
          if (connected() && transfer) {
            submit.textContent = '继续上传';
            pause.disabled = true;
            cancel.disabled = false;
          }
        }
      });
    }

    function statistics(item) {
      const fields = dialogStart('文件夹统计', '打开文件夹');
      const children = new Map();
      for (const row of files.items) {
        if (row.deleted) continue;
        if (!children.has(row.parentId)) children.set(row.parentId, []);
        children.get(row.parentId).push(row);
      }
      const stats = new Map();
      const visit = id => {
        for (const row of children.get(id) || []) {
          const key = category(row);
          const group = stats.get(key) || { count: 0, bytes: 0 };
          group.count++;
          if (!row.folder) group.bytes += row.size;
          stats.set(key, group);
          if (row.folder) visit(row.id);
        }
      };
      visit(item.id);
      fields.append(el('strong', 'fc-name', item.name), el('p', 'hint', '共占用 ' + size(item.size) + '，包含下级目录，不含回收站。'));
      const summary = el('dl', 'fc-stats');
      for (const name of ['文件夹', '文档', '图片', '音视频', '其他']) {
        const group = stats.get(name) || { count: 0, bytes: 0 };
        summary.append(el('dt', '', name), el('dd', '', group.count + ' 项' + (name === '文件夹' ? '' : ' · ' + size(group.bytes))));
      }
      fields.append(summary);
      openDialog(() => { ctx.clearDialog(); navigate(item.id); });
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
      } else if (data.preview === 'pdf') {
        pdfPreview(fields, bytes, el, button);
      } else if (data.preview === 'office') {
        fields.append(el('p', 'hint', '仅提取正文和已保存的单元格值，不计算公式或还原版式，请下载原件核对。'),
          el('pre', 'fc-preview', data.officeText));
      } else if (data.preview === 'png' || data.preview === 'jpeg') {
        const image = el('img', 'fc-image');
        image.alt = data.name;
        image.src = 'data:image/' + data.preview + ';base64,' + data.content;
        fields.append(image);
      } else if (data.preview === 'wav' || data.preview === 'mp4') {
        const video = data.preview === 'mp4';
        const player = el(video ? 'video' : 'audio', 'fc-media');
        const url = URL.createObjectURL(new Blob([bytes], { type: video ? 'video/mp4' : 'audio/wav' }));
        player.controls = true;
        player.preload = 'metadata';
        player.onerror = () => {
          if (player.isConnected) player.replaceWith(el('p', 'hint', '浏览器无法解码此媒体，请下载原件。'));
        };
        player.src = url;
        fields.append(player);
        const observer = new MutationObserver(() => {
          if (player.isConnected) return;
          player.pause();
          URL.revokeObjectURL(url);
          observer.disconnect();
        });
        observer.observe(fields, { childList: true });
      } else {
        fields.append(el('p', 'hint', '此文件仅支持下载。可预览 UTF-8 纯文本、50 页以内的 PDF、小型 DOCX / XLSX / PPTX 文本、宽高不超过 1024 像素的 PNG 或 JPEG 图片、标准 PCM WAV 音频及自包含 MP4 视频。'));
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
    const filter = ctx.select(['全部类型', '文件夹', '图片', '文档', '音视频', '其他'].map(name => [name, name]), '全部类型', '筛选文件类型');
    toolbar.append(wrap, filter);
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
      const type = category(item);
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
        } else actions.append(button('统计', () => statistics(item), 'link'));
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
          && (filter.value === '全部类型' || category(row) === filter.value)
          && row.name.toLowerCase().includes(needle))
        .sort((a, b) => Number(b.folder) - Number(a.folder) || a.name.localeCompare(b.name, 'zh-CN', { numeric: true }));
      if (!items.length) {
        results.replaceChildren((needle || filter.value !== '全部类型') ? empty('没有匹配的文件', '请调整搜索词或类型。', () => {
          search = query.value = '';
          filter.value = '全部类型';
          update();
        }, '清空筛选') : trash ? empty('回收站为空', '移入回收站的文件和文件夹会显示在这里。')
          : empty('当前目录为空', '可在此创建文件夹，或上传本机小文件。'));
        return;
      }
      const list = el('ul', grid ? 'fc-list fc-grid' : 'fc-list');
      list.setAttribute('aria-label', trash ? '回收站条目' : '目录内容');
      list.append(...items.map(tile));
      results.replaceChildren(list);
    }
    query.oninput = () => { search = query.value; update(); };
    filter.onchange = update;
    update();
  }

  window.KbFiles = { render, reset };
})();
