(() => {
  'use strict';

  let query = '', filter = '', page = 1;

  function reset() {
    query = filter = '';
    page = 1;
  }

  const labels = { active: '已启用', disabled: '已停用', expired: '已过期' };
  const displayTime = value => new Date(value).toLocaleString('zh-CN', { hour12: false });
  const expired = row => Date.parse(row.expiresAt) <= Date.now();
  const status = row => expired(row) ? 'expired' : row.enabled ? 'active' : 'disabled';
  const path = row => '/applications/' + row.id;

  function localTime(value) {
    const date = new Date(value);
    return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 19);
  }

  // 只将密钥放入本次对话框。关闭时共享 clearDialog 会移除全部字段。
  function keyField(ctx, fields, label, value) {
    const box = ctx.el('div', 'appc-credential');
    const code = ctx.el('code', '', value);
    code.tabIndex = 0;
    code.setAttribute('aria-label', label);
    const copy = ctx.button('复制', async () => {
      try {
        await navigator.clipboard.writeText(code.textContent);
        copy.textContent = '已复制';
      } catch {
        code.focus();
        const range = document.createRange();
        range.selectNodeContents(code);
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        copy.textContent = '请手动复制';
      }
    }, 'link', '', '复制' + label);
    box.append(ctx.el('strong', '', label), code, copy);
    fields.append(box);
  }

  async function save(ctx, row, body, message) {
    const data = await ctx.request(row ? path(row) : '/applications', row ? 'PUT' : 'POST', body, message);
    if (!data?.issued) return;
    const fields = ctx.dialogStart('保存应用凭据', '我已保存');
    fields.append(ctx.el('p', 'appc-alert', '访问密钥仅显示一次，请妥善保存。关闭后如有遗失，需重新签发。'));
    keyField(ctx, fields, '访问标识 AK', data.issued.accessKey);
    keyField(ctx, fields, '访问密钥 SK', data.issued.secretKey);
    fields.append(ctx.el('p', 'hint', '调用时分别使用 X-App-Key 和 X-App-Secret 请求头，请勿写入网址或日志。'));
    ctx.openDialog(ctx.clearDialog);
  }

  function edit(ctx, row) {
    const { el, field, check } = ctx;
    const fields = ctx.dialogStart(row ? '编辑应用' : '新增应用', row ? '保存' : '创建并签发密钥');
    const name = field(fields, '应用名称', row?.name, { placeholder: '填写接入系统的名称', maxLength: 48 });
    const local = localTime(row?.expiresAt ?? Date.now() + 30 * 86400000);
    const expiry = field(fields, '有效期至', local, { type: 'datetime-local', step: 1, max: '9999-12-31T23:59:59' },
      '按本机时区显示，到期后调用将被拒绝。');
    const initial = expiry.value;
    const on = check(fields, '启用应用', row?.enabled ?? true);
    const group = el('fieldset', 'appc-scopes');
    group.append(el('legend', '', '只读授权范围'));
    const service = check(group, '读取服务状态', !row || row.scopes.includes('status'));
    const list = el('div', 'choices appc-choices');
    group.append(el('p', 'hint', '选中后可读取该字典的启用项，最多选择 32 个。已停用的字典不提供读取。'), list);
    const choices = ctx.view.dictionaries.map(item => {
      const selected = row?.dictionaryIds.includes(item.id) ?? false;
      const input = check(list, item.name + ' · ' + item.id + (item.enabled ? '' : '（已停用）'), selected);
      input.disabled = !item.enabled && !selected;
      return { id: item.id, input };
    });
    if (!choices.length) list.append(el('span', 'hint', '暂无字典，可在字典管理中新增。'));
    const error = el('p', 'error');
    error.setAttribute('role', 'alert');
    fields.append(group, error);
    ctx.openDialog(() => {
      const dictionaryIds = choices.filter(item => item.input.checked).map(item => item.id);
      const scopes = service.checked ? ['status'] : [];
      if (dictionaryIds.length) scopes.push('dictionaries');
      // 保留服务端的亚秒精度，避免编辑其他字段时改变到期时间。
      const expiresAt = row && expiry.value === initial ? row.expiresAt : new Date(expiry.value).toISOString();
      if (!name.value.trim()) error.textContent = '请填写应用名称。';
      else if (Date.parse(expiresAt) <= Date.now()) error.textContent = '请选择晚于当前时间的有效期。';
      else if (!scopes.length) error.textContent = '请至少选择一项读取权限。';
      else if (dictionaryIds.length > 32) error.textContent = '最多可授权 32 个字典。';
      else save(ctx, row, { name: name.value.trim(), enabled: on.checked, expiresAt, scopes, dictionaryIds },
        row ? '应用已更新。' : '应用已创建。');
    });
  }

  function confirm(ctx, row, action) {
    const remove = action === '删除';
    const fields = ctx.dialogStart(action + '应用' + (remove ? '' : '密钥'), '确认' + action, true);
    fields.append(ctx.el('p', 'confirm', '确定要' + action + '「' + row.name + '」' +
      (remove ? '吗？该应用的所有调用将立即失效，删除后无法恢复。' : '的访问密钥吗？旧密钥将立即失效，访问标识不变。')));
    ctx.openDialog(() => {
      if (remove) ctx.request(path(row), 'DELETE', undefined, '应用已删除。');
      else save(ctx, row, { action: 'rotate' }, '密钥已重置。');
    });
  }

  function details(ctx, row) {
    const fields = ctx.dialogStart('应用详情', '关闭');
    const { el } = ctx;
    const list = el('dl', 'appc-detail');
    for (const [title, value] of [['名称', row.name], ['状态', labels[status(row)]], ['有效期至', displayTime(row.expiresAt)],
      ['创建时间', displayTime(row.createdAt)], ['最近签发', displayTime(row.rotatedAt)]]) {
      list.append(el('dt', '', title), el('dd', '', value));
    }
    fields.append(list);
    keyField(ctx, fields, '访问标识 AK', row.accessKey);
    fields.append(el('p', 'hint', '访问密钥只在签发时显示。如需更换，请使用「重置密钥」。'),
      el('strong', '', '已授权的只读接口'));
    const routes = el('div', 'appc-routes');
    if (row.scopes.includes('status')) routes.append(el('span', '', '服务状态'), el('code', '', 'GET /api/v1/system/open/status'));
    for (const id of row.dictionaryIds) {
      const item = ctx.view.dictionaries.find(dictionary => dictionary.id === id);
      routes.append(el('span', '', (item?.name ?? id) + (item?.enabled ? '' : '（已停用）')),
        el('code', '', 'GET /api/v1/system/open/dictionaries/' + id + '/options'));
    }
    fields.append(routes);
    ctx.openDialog(ctx.clearDialog);
  }

  function render(ctx) {
    const { view, el, button, select, empty, icon } = ctx;
    if (!view.admin || !view.applications) return;
    const rows = view.applications.items;
    const search = el('input');
    search.type = 'search';
    search.placeholder = '搜索应用名称或访问标识';
    search.setAttribute('aria-label', search.placeholder);
    search.value = query;
    const wrap = el('div', 'input-icon');
    wrap.append(icon('search'), search);
    const state = select([['', '全部状态'], ...Object.entries(labels)], filter, '筛选应用状态');
    const create = button('新增应用', () => edit(ctx), 'primary end', 'plus');
    create.disabled = ctx.stale;
    const toolbar = el('div', 'toolbar');
    const results = el('div', 'appc-results');
    function apply() {
      query = search.value;
      filter = state.value;
      page = 1;
      update();
    }
    search.oninput = state.onchange = apply;
    toolbar.append(wrap, state, button('重置', () => { state.value = search.value = ''; apply(); }),
      button('', ctx.refresh, '', 'refresh', '刷新应用'), create);
    ctx.panel.append(toolbar, results);
    const columns = ['应用名称', '只读授权范围', '有效期至', '状态', '操作'];
    let pageSize = view.settings.pageSize;
    function update() {
      results.replaceChildren();
      const text = query.trim().toLowerCase();
      const matched = rows.filter(row => (!filter || status(row) === filter)
        && (!text || row.name.toLowerCase().includes(text) || row.accessKey.toLowerCase().includes(text)));
      if (!matched.length) {
        results.append(rows.length ? empty('没有匹配的应用', '请更换搜索内容或筛选条件。')
          : empty('暂无应用', '新增应用后，可授权本机客户端读取服务状态或指定字典的启用项。'));
        return;
      }
      const pages = Math.ceil(matched.length / pageSize);
      page = Math.min(page, pages);
      const scroll = el('div', 'table-scroll');
      const table = el('table');
      table.setAttribute('aria-label', '应用列表');
      const head = table.createTHead().insertRow();
      for (const label of columns) head.append(el('th', label === '操作' ? 'actions-col' : '', label));
      const body = table.createTBody();
      for (const row of matched.slice((page - 1) * pageSize, page * pageSize)) {
        const tr = body.insertRow();
        const cells = columns.map(label => {
          const cell = tr.insertCell();
          cell.dataset.label = label;
          return cell;
        });
        const identity = el('div', 'appc-name');
        identity.append(el('strong', '', row.name), el('code', 'subtext', row.accessKey));
        cells[0].append(identity);
        const scopes = [];
        if (row.scopes.includes('status')) scopes.push('服务状态');
        if (row.dictionaryIds.length) scopes.push(row.dictionaryIds.length + ' 个字典');
        cells[1].textContent = scopes.join('、');
        cells[2].textContent = displayTime(row.expiresAt);
        const current = status(row);
        cells[3].append(el('span', 'status appc-' + current + (current === 'active' ? ' on' : ''), labels[current]));
        const actions = el('div', 'actions');
        cells[4].className = 'actions-col';
        cells[4].append(actions);
        for (const [label, click] of [['详情', () => details(ctx, row)], ['编辑', () => edit(ctx, row)],
          ['重置密钥', () => confirm(ctx, row, '重置')], ['删除', () => confirm(ctx, row, '删除')]]) {
          const action = button(label, click, label === '删除' ? 'link remove' : 'link');
          action.disabled = ctx.stale || (label === '重置密钥' && expired(row));
          if (label === '重置密钥' && expired(row)) action.title = '请先编辑应用延长有效期';
          actions.append(action);
        }
      }
      scroll.append(table);
      const pager = el('div', 'pager');
      const size = select([10, 20, 50].map(n => [String(n), '每页 ' + n + ' 条']), pageSize, '每页条数');
      size.onchange = () => { pageSize = Number(size.value); page = 1; update(); };
      const previous = button('', () => { page--; update(); }, '', 'left', '上一页');
      const next = button('', () => { page++; update(); }, '', 'right', '下一页');
      previous.disabled = page === 1;
      next.disabled = page === pages;
      pager.append(el('span', 'total', '共 ' + matched.length + ' 条'), size, previous, el('span', '', page + ' / ' + pages), next);
      results.append(scroll, pager);
    }
    update();
  }

  window.KbApplications = Object.freeze({ render, reset });
})();
