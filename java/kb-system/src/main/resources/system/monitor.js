(() => {
  'use strict';

  const resources = {
    accountPolicy: '密码与登录配置', password: '管理密码', resets: '重置密码', refresh: '刷新会话',
    objectStore: '对象存储', smsLogs: '短信日志', uploads: '文件分片', avatar: '头像', brandImages: '站点图片',
    clients: '客户端配置', tenants: '租户管理', plans: '租户套餐', sms: '短信配置', mail: '邮件配置',
    applications: '应用管理', open: '应用调用', tasks: '任务管理', generator: '代码生成',
    preview: '代码预览', archive: '代码下载',
    login: '登录', logout: '退出', snapshot: '读取概览', online: '在线用户', logs: '系统日志', security: '登录策略',
    profile: '个人中心', inbox: '消息中心', notices: '通知公告', files: '文件管理', storage: '存储配置',
    imports: '批量导入', grants: '授权管理', branding: '站点外观', users: '用户管理', roles: '角色管理',
    departments: '部门管理', menus: '菜单管理', dictionaries: '字典管理', settings: '系统配置', options: '字典选项', unknown: '其他',
  };
  const actions = { GET: '查看', POST: '新增', PUT: '更新', DELETE: '删除' };
  const auth = resource => ['login', 'logout', 'refresh'].includes(resource);
  const resourceName = resource => resources[resource] || '其他';
  const actionName = row => auth(row.resource) ? resourceName(row.resource)
    : row.resource === 'online' && row.method === 'DELETE' ? '强制下线'
      : actions[row.method] || '其他';
  const resultName = row => row.decision === 'OK' ? '成功' : '失败';
  const dateTime = new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
    hourCycle: 'h23',
  });
  const local = time => dateTime.format(new Date(time));
  const blank = () => ({ search: '', result: '', module: '', start: '', end: '', page: 1 });
  let filters, download;

  function releaseDownload() {
    if (download) URL.revokeObjectURL(download);
    download = '';
  }

  // 跨刷新仅保留筛选条件，不能把管理视图、回调或用户输入带到另一登录身份。
  function reset() {
    releaseDownload();
    filters = { online: blank(), logs: blank(), login: true };
  }
  reset();

  function render(ctx) {
    const { active, panel, heading, button, refresh, view } = ctx;
    if (!view.admin || !view.monitor || !view.security) return;
    heading.append(button('', refresh, '', 'refresh', '刷新'));
    const area = ctx.el('div', 'mon-area');
    panel.append(area);
    if (active === 'security') policy(ctx, area);
    else if (active === 'online' || active === 'logs') list(ctx, area, active === 'logs');
  }

  function policy(ctx, area) {
    const { el, field, view, button, stale, dialogStart, openDialog, request } = ctx;
    const form = el('form', 'mon-policy');
    form.autocomplete = 'off';
    const fields = el('fieldset');
    fields.disabled = stale;
    const controls = {};
    function number(key, label, min, max, hint) {
      controls[key] = field(fields, label, view.security[key], { type: 'number', min, max, step: 1 },
        min + '–' + max + '。' + hint);
    }
    fields.append(el('h2', '', '会话有效期'));
    number('idleMinutes', '空闲时限（分钟）', 1, 480, '超过此时间未发起管理请求，需重新登录。');
    number('sessionMinutes', '单次登录总时长（分钟）', 5, 480, '达到时限后必须重新登录，凭据提前失效时立即停止访问。');
    number('maxSessions', '每人最多在线会话数', 1, 10, '超过上限时，最早登录的会话会下线。');
    fields.append(el('h2', '', '连续登录失败保护'));
    if (view.tenant) {
      fields.append(el('p', 'hint', '登录前尚未确定租户，连续失败次数和暂停登录时长由平台统一管理。'));
    } else {
      number('failureLimit', '连续失败次数', 3, 10, '达到上限时，暂停整个本机管理台的新登录。');
      number('lockSeconds', '暂停登录时长（秒）', 10, 300, '已登录的会话和知识库访问不受影响。');
    }
    const footer = el('footer');
    const submit = el('button', 'primary', '保存策略');
    submit.type = 'submit';
    const restore = button('恢复默认策略', () => {
      const body = dialogStart('恢复默认策略', '确认恢复', true);
      body.append(el('p', 'confirm', '将恢复默认时限和登录限制。超过新时限或并发上限的会话会立即下线。'));
      openDialog(() => request('/security', 'DELETE', undefined, '已恢复默认登录策略。'));
    });
    submit.disabled = restore.disabled = stale;
    footer.append(submit, restore);
    form.append(fields, footer);
    const validate = () => controls.idleMinutes.setCustomValidity(
      controls.idleMinutes.valueAsNumber > controls.sessionMinutes.valueAsNumber ? '空闲时限不能超过单次登录总时长。' : '');
    form.addEventListener('input', validate);
    form.addEventListener('submit', event => {
      event.preventDefault();
      validate();
      if (stale || !form.reportValidity()) return;
      const value = Object.fromEntries(Object.entries(controls).map(([key, input]) => [key, input.valueAsNumber]));
      request('/security', 'PUT', value, '已保存登录策略。');
    });
    area.append(form);
  }

  function list(ctx, area, logging) {
    const { el, button, select, icon, view, empty } = ctx;
    const state = filters[ctx.active];
    const rows = logging ? view.monitor.logs : view.monitor.sessions;
    const toolbar = el('div', 'toolbar mon-tools');
    const wrap = el('div', 'input-icon');
    const query = el('input');
    query.type = 'search';
    query.placeholder = logging ? '搜索用户别名、结果码或追踪号' : '搜索用户别名';
    query.setAttribute('aria-label', query.placeholder);
    query.value = state.search;
    wrap.append(icon('search'), query);
    toolbar.append(wrap);
    const target = el('div');
    let perPage = view.settings.pageSize;
    let results = [];
    const controls = { search: query };
    const exportButton = button('导出 CSV', () => exportLogs(results, filters.login));
    if (logging) {
      const tabs = el('div', 'mon-tabs');
      tabs.setAttribute('role', 'group');
      tabs.setAttribute('aria-label', '日志类型');
      for (const [login, name] of [[true, '登录日志'], [false, '操作日志']]) {
        const tab = button(name, () => {
          if (filters.login === login) return;
          filters.login = login;
          filters.logs = blank();
          area.replaceChildren();
          list(ctx, area, true);
          area.querySelector('[aria-pressed=true]').focus();
        });
        tab.setAttribute('aria-pressed', String(filters.login === login));
        tabs.append(tab);
      }
      area.append(tabs);
      controls.result = select([['', '全部结果'], ['成功', '成功'], ['失败', '失败']], state.result, '筛选结果');
      const modules = Object.entries(resources).filter(([key]) => auth(key) === filters.login);
      controls.module = select([['', filters.login ? '全部动作' : '全部模块'], ...modules], state.module, '筛选模块');
      toolbar.append(controls.result, controls.module);
      for (const [key, name] of [['start', '从'], ['end', '至']]) {
        const label = el('label', 'mon-date', name);
        const input = el('input');
        input.type = 'date';
        input.setAttribute('aria-label', key === 'start' ? '开始日期' : '结束日期');
        input.value = state[key];
        controls[key] = input;
        label.append(input);
        toolbar.append(label);
      }
    }
    for (const [key, input] of Object.entries(controls)) {
      input.addEventListener('input', () => {
        state[key] = input.value;
        state.page = 1;
        update();
      });
    }
    function clear() {
      Object.assign(state, blank());
      for (const field of Object.values(controls)) field.value = '';
      update();
    }
    toolbar.append(button('重置', clear));
    if (logging) toolbar.append(exportButton);
    area.append(toolbar, target, el('p', 'hint mon-caption', logging
      ? '仅显示本次运行最近 500 条记录中的匹配项。时间按本机时区显示，导出包含全部匹配项。'
      : '每行代表一次登录。同一用户在本次运行中使用同一别名。刷新可核对最新会话。'));

    function update() {
      target.replaceChildren();
      if (logging && state.start && state.end && state.start > state.end) {
        exportButton.disabled = true;
        target.append(empty('日期范围有误', '结束日期不能早于开始日期。', clear, '重置'));
        return;
      }
      const needle = state.search.trim().toLowerCase();
      results = rows.filter(row => {
        if (!logging) return row.actor.toLowerCase().includes(needle);
        if (auth(row.resource) !== filters.login || state.result && resultName(row) !== state.result
            || state.module && row.resource !== state.module) return false;
        // 日期控件按访问者本地自然日选择，不能用 UTC 字符串直接截取日期。
        const date = new Date(row.time);
        const day = [date.getFullYear(), String(date.getMonth() + 1).padStart(2, '0'),
          String(date.getDate()).padStart(2, '0')].join('-');
        if (state.start && day < state.start || state.end && day > state.end) return false;
        return [row.actor, row.decision, row.traceId].some(value => value.toLowerCase().includes(needle));
      });
      exportButton.disabled = !results.length || ctx.stale;
      if (!results.length) {
        target.append(empty('暂无匹配记录', '调整筛选条件或刷新列表。', clear, '重置'));
        return;
      }
      const pages = Math.ceil(results.length / perPage);
      state.page = Math.min(state.page, pages);
      const start = (state.page - 1) * perPage;
      const scroll = el('div', 'table-scroll');
      const table = el('table');
      table.setAttribute('aria-label', logging ? (filters.login ? '登录日志' : '操作日志') : '在线用户');
      const labels = logging ? ['用户别名', '时间', '模块', '操作', '结果', '耗时', '详情']
        : ['用户别名', '客户端', '登录时间', '最后活动', '到期时间', '操作'];
      const head = table.createTHead().insertRow();
      for (const name of labels) {
        const th = el('th', '', name);
        th.scope = 'col';
        head.append(th);
      }
      const body = table.createTBody();
      for (const item of results.slice(start, start + perPage)) {
        const row = body.insertRow();
        function cell(content) {
          const td = row.insertCell();
          td.dataset.label = labels[td.cellIndex];
          td.append(content);
        }
        cell(item.actor);
        if (!logging) cell(({web: 'Web 浏览器', mobile: '移动端', terminal: '终端'})[item.client] || '未知');
        if (logging) {
          cell(local(item.time));
          cell(resourceName(item.resource));
          cell(actionName(item));
          cell(el('span', item.decision === 'OK' ? 'status on' : 'status mon-fail', resultName(item)));
          cell(item.elapsedMs + ' ms');
          cell(button('查看详情', () => details(ctx, item), 'link'));
        } else {
          cell(local(item.loginAt));
          cell(local(item.lastActiveAt));
          cell(local(item.expiresAt));
          if (item.current) cell(el('span', 'status on', '当前会话'));
          else {
            const remove = button('强制下线', () => kick(ctx, item), 'link remove');
            remove.disabled = ctx.stale;
            cell(remove);
          }
        }
      }
      scroll.append(table);
      const pager = el('div', 'pager');
      const size = select([10, 20, 50].map(n => [String(n), '每页 ' + n + ' 条']), perPage, '每页条数');
      size.addEventListener('change', () => { perPage = Number(size.value); state.page = 1; update(); });
      const previous = button('', () => { state.page--; update(); }, '', 'left', '上一页');
      const next = button('', () => { state.page++; update(); }, '', 'right', '下一页');
      previous.disabled = state.page <= 1;
      next.disabled = state.page >= pages;
      pager.append(el('span', 'total', '共 ' + results.length + ' 条'), size, previous,
        el('span', '', state.page + ' / ' + pages), next);
      target.append(scroll, pager);
    }
    update();
  }

  function kick(ctx, row) {
    if (ctx.stale || row.current) return;
    const body = ctx.dialogStart('强制下线', '确认下线', true);
    body.append(ctx.el('p', 'confirm', '要结束“' + row.actor + '”于 ' + local(row.loginAt)
      + ' 登录的会话吗？再次访问时需要重新登录。'));
    ctx.openDialog(() => ctx.request('/online/' + encodeURIComponent(row.publicId), 'DELETE', undefined, '该会话已下线。'));
  }

  function details(ctx, row) {
    const body = ctx.dialogStart('日志详情', '关闭');
    const dl = ctx.el('dl', 'mon-details');
    for (const [label, value] of Object.entries(columns(row))) {
      dl.append(ctx.el('dt', '', label), ctx.el('dd', '', String(value)));
    }
    body.append(dl);
    ctx.openDialog(ctx.clearDialog);
  }

  function columns(row) {
    return {
      序号: row.sequence, 时间: local(row.time), 用户别名: row.actor, 模块: resourceName(row.resource),
      操作: actionName(row), 请求方法: row.method, 结果: resultName(row), 结果码: row.decision,
      HTTP状态码: row.http?.status || '无', 请求类型: row.http?.json ? 'application/json' : '未指定或其他',
      版本校验头: row.http?.versioned ? '已提供' : '未提供',
      响应缓存控制: row.http?.noStore ? 'no-store' : '无', 响应类型保护: row.http?.nosniff ? 'nosniff' : '无',
      耗时毫秒: row.elapsedMs, 追踪号: row.traceId || '无',
    };
  }

  function exportLogs(rows, login) {
    if (!rows.length) return;
    // 导出严格复用详情字段，剔除其他属性。转义分隔符并阻止表格软件将单元格作为公式解析。
    function quote(value) {
      const text = String(value);
      return '"' + (/^\s*[=+@-]/.test(text) ? "'" : '') + text.replaceAll('"', '""') + '"';
    }
    const lines = [Object.keys(columns(rows[0])), ...rows.map(row => Object.values(columns(row)))];
    const csv = '\uFEFF' + lines.map(line => line.map(quote).join(',')).join('\r\n') + '\r\n';
    releaseDownload();
    download = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = download;
    link.download = login ? '登录日志.csv' : '操作日志.csv';
    link.click();
    const current = download;
    setTimeout(() => { if (download === current) releaseDownload(); }, 1000);
  }

  window.KbMonitor = Object.freeze({ render, reset });
})();
