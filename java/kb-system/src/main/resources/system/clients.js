(() => {
  'use strict';

  const definitions = {
    web: {
      name: 'Web 浏览器', idle: 480, total: 480,
      path: 'M4 4h16a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1ZM8 21h8m-4-4v4M3 8h18',
    },
    mobile: {
      name: '移动端', idle: 30, total: 480,
      path: 'M8 2h8a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2ZM10 5h4m-3 14h2',
    },
    terminal: {
      name: '终端', idle: 10, total: 120,
      path: 'M4 4h16a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM6 9l3 3-3 3m6 0h5',
    },
  };

  function symbol(definition) {
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('class', 'client-symbol icon');
    svg.setAttribute('aria-hidden', 'true');
    const path = document.createElementNS(ns, 'path');
    path.setAttribute('d', definition.path);
    svg.append(path);
    return svg;
  }

  function limits(security, idle, total) {
    return [Math.min(security.idleMinutes, idle), Math.min(security.sessionMinutes, total)];
  }

  function save(ctx, row, enabled, idleMinutes, sessionMinutes) {
    const body = { id: row.id, enabled, idleMinutes, sessionMinutes };
    ctx.request('/clients/' + row.id, 'PUT', body, definitions[row.id].name + '配置已更新。');
  }

  function edit(ctx, row, current) {
    const { el, field, view } = ctx;
    const fields = ctx.dialogStart('编辑' + definitions[row.id].name, '保存');
    const number = { type: 'number', min: 1, max: 480, step: 1 };
    const idle = field(fields, '空闲时限（分钟）', row.idleMinutes, number, '1 至 480 分钟，不能超过单次登录总时长。');
    const total = field(fields, '单次登录总时长（分钟）', row.sessionMinutes, number, '1 至 480 分钟。缩短时限可能使已有会话下线。');
    const text = el('p', 'client-estimate');
    text.setAttribute('aria-live', 'polite');
    fields.append(text);
    if (current) fields.append(el('p', 'hint', '当前会话使用此客户端，保存后可能需要重新登录。'));
    function update() {
      const minutes = idle.valueAsNumber;
      const duration = total.valueAsNumber;
      const tooLong = minutes > duration;
      idle.setCustomValidity(tooLong ? '空闲时限不能超过单次登录总时长。' : '');
      if (!idle.validity.valid || !total.validity.valid) {
        text.textContent = tooLong ? '空闲时限不能超过单次登录总时长。' : '两项均须填写 1 至 480 的整数。';
        text.classList.add('error');
        return false;
      }
      const [effectiveIdle, effectiveTotal] = limits(view.security, minutes, duration);
      text.classList.remove('error');
      text.textContent = (row.enabled ? '保存' : '启用') + '后生效的空闲时限为 ' + effectiveIdle
        + ' 分钟，单次登录最长 ' + effectiveTotal + ' 分钟。';
      return true;
    }
    idle.oninput = total.oninput = update;
    update();
    ctx.openDialog(() => {
      if (update()) save(ctx, row, row.enabled, idle.valueAsNumber, total.valueAsNumber);
    });
  }

  function confirm(ctx, row, current, restore) {
    const definition = definitions[row.id];
    const action = restore ? '恢复默认' : row.enabled ? '停用' : '启用';
    const fields = ctx.dialogStart(definition.name + ' · ' + action, '确认' + action, !restore && row.enabled);
    const message = restore
      ? '将启用此客户端，并将空闲时限恢复为 ' + definition.idle + ' 分钟，单次登录总时长恢复为 '
        + definition.total + ' 分钟。超时会话将下线。'
      : row.enabled ? '停用后，此客户端的在线会话将下线，也不能使用该类型的凭据登录。'
        : '启用后，可用已绑定此客户端的有效凭据重新登录。';
    fields.append(ctx.el('p', 'confirm', message));
    if (current) fields.append(ctx.el('p', 'hint', '此操作也会影响当前会话。'));
    ctx.openDialog(() => {
      if (restore) ctx.request('/clients/' + row.id, 'DELETE', undefined, definition.name + '已恢复默认配置。');
      else save(ctx, row, !row.enabled, row.idleMinutes, row.sessionMinutes);
    });
  }

  function card(ctx, row) {
    const { el, button, view } = ctx;
    const definition = definitions[row.id];
    const sessions = view.monitor?.sessions?.filter(session => session.client === row.id);
    const current = sessions?.some(session => session.current);
    const article = el('article', 'client-row');
    article.dataset.client = row.id;
    article.setAttribute('aria-label', definition.name);
    const title = el('div', 'client-title');
    title.append(symbol(definition), el('h2', '', definition.name),
      el('span', 'status' + (row.enabled ? ' on' : ''), row.enabled ? '已启用' : '已停用'));
    const summary = el('div', 'client-summary');
    summary.append(el('span', '', '在线会话'), el('strong', 'client-count', String(sessions?.length ?? '—')));
    if (current) summary.append(el('span', 'client-current', '当前登录'));

    const [effectiveIdle, effectiveTotal] = limits(view.security, row.idleMinutes, row.sessionMinutes);
    const times = el('dl', 'client-limits');
    for (const [label, kind, configured, effective] of [
      ['空闲时限', 'idle', row.idleMinutes, effectiveIdle],
      ['单次登录总时长', 'session', row.sessionMinutes, effectiveTotal],
    ]) {
      const block = el('div');
      const duration = el('dd');
      duration.append(el('strong', 'client-' + kind, String(effective)), el('span', '', '分钟'));
      block.append(el('dt', '', label), duration, el('dd', 'hint', '配置 ' + configured + ' 分钟'));
      times.append(block);
    }

    const controls = el('div', 'client-actions');
    controls.append(button('编辑', () => edit(ctx, row, current)));
    if (row.id !== 'web') {
      controls.append(button(row.enabled ? '停用' : '启用', () => confirm(ctx, row, current, false),
        row.enabled ? 'link remove' : 'link'));
    }
    controls.append(button('恢复默认', () => confirm(ctx, row, current, true), 'link'));
    for (const control of controls.children) control.disabled = ctx.stale;
    article.append(title, summary, el('p', 'client-caption', row.enabled ? '生效时限' : '启用后生效的时限'), times, controls);
    return article;
  }

  function render(ctx) {
    const { view, el, button, heading, panel } = ctx;
    if (!view.admin || !view.security || !Array.isArray(view.clients)) return;
    heading.append(button('', ctx.refresh, '', 'refresh', '刷新客户端配置'));
    const info = el('div', 'client-info');
    const intro = el('div');
    intro.append(el('strong', '', '登录安全上限'),
      el('p', '', '空闲 ' + view.security.idleMinutes + ' 分钟，单次登录最长 ' + view.security.sessionMinutes + ' 分钟。'
        + '两项分别取登录安全和客户端配置中较短的时限。'));
    info.append(intro, button('查看登录安全', () => ctx.navigate('security'), 'link', 'security'));
    const grid = el('div', 'client-grid');
    for (const id of Object.keys(definitions)) {
      const row = view.clients.find(item => item.id === id);
      if (row) grid.append(card(ctx, row));
    }
    const note = el('p', 'client-note hint', '客户端由服务端凭据绑定。Web 浏览器始终启用。移动端和终端使用本机独立凭据，'
      + '不探测浏览器或设备，也未接入第三方登录。凭据提前失效时，访问会立即停止。');
    panel.append(info, grid, note);
  }

  window.KbClients = Object.freeze({ render });
})();
