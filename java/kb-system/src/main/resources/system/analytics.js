(() => {
  'use strict';

  const reasons = {
    BAD_REQUEST: '请求格式错误', UNAUTHENTICATED: '身份验证失败', FORBIDDEN: '无访问权限', NOT_FOUND: '资源不存在',
    CONFLICT: '数据冲突', REVISION_REQUIRED: '缺少版本号', REVISION_CONFLICT: '版本已变更', PARAM_INVALID: '参数无效',
    UNAVAILABLE: '服务不可用', SESSION_EXPIRED: '会话失效', RATE_LIMITED: '触发限流', CAPACITY_LIMIT: '容量不足',
    PASSWORD_INVALID: '管理密码错误', PASSWORD_EXPIRED: '管理密码待更新', CAPTCHA_REQUIRED: '图形校验未通过',
    TOO_LARGE: '请求过大', INTERNAL_ERROR: '内部错误',
  };
  const periods = [['today', '今天'], ['7', '近 7 天'], ['30', '近 30 天'], ['all', '全部保留记录'], ['custom', '自定义日期']];
  const pad = number => String(number).padStart(2, '0');

  function localDate(instant) {
    const date = new Date(instant);
    return [date.getFullYear(), pad(date.getMonth() + 1), pad(date.getDate())].join('-');
  }

  function metrics(ctx, rows, sessions) {
    const { el } = ctx;
    const cards = el('div', 'an-metrics');
    function add(name, value, help, css = '') {
      const box = el('div', 'an-card');
      box.append(el('span', 'hint', name), el('strong', css, value), el('span', 'hint', help));
      cards.append(box);
    }
    if (rows) {
      const total = rows.length;
      const success = rows.filter(row => row.decision === 'OK').length;
      const latencies = rows.map(row => row.elapsedMs).filter(Number.isFinite).sort((a, b) => a - b);
      // 从本时段有耗时的样本按最近秩取 P95，没有样本时不将延迟或成功率记为零。
      const p95 = latencies[Math.ceil(latencies.length * 0.95) - 1];
      add('管理请求', total, '登录 ' + rows.filter(row => row.resource === 'login').length + ' 次', 'an-total');
      add('请求成功率', total ? (100 * success / total).toFixed(1) + '%' : '—',
        '成功 ' + success + ' · 失败 ' + (total - success));
      add('P95 耗时', p95 == null ? '—' : p95 + ' ms',
        latencies.length ? '最长 ' + latencies.at(-1) + ' ms' : '暂无耗时样本');
    }
    if (sessions) {
      add('当前会话', sessions.length, new Set(sessions.map(row => row.actor)).size + ' 名在线用户');
    }
    return cards;
  }

  function block(ctx, title, css, destination, action) {
    const area = ctx.el('section', 'an-card ' + css);
    const top = ctx.el('div', 'wb-head');
    top.append(ctx.el('h2', '', title));
    if (destination && ctx.available(destination)) {
      top.append(ctx.button(action, () => ctx.navigate(destination), 'link', 'right'));
    }
    area.append(top);
    return area;
  }

  // 只对快照里有记录的时间跨度作图，避免把进程启动前或被截断的历史画成零值。
  function trend(ctx, rows) {
    const { el } = ctx;
    const area = block(ctx, '管理请求趋势', 'an-trend', 'logs', '查看系统日志');
    if (!rows.length) {
      area.append(el('p', 'an-quiet', '所选时段暂无请求记录'));
      return area;
    }
    const times = rows.map(row => Date.parse(row.time));
    const first = Math.min(...times);
    const last = Math.max(...times);
    const span = last - first + 1;
    const count = Math.min(6, Math.ceil(span / 1000));
    const bins = Array.from({ length: count }, () => ({ total: 0, failed: 0 }));
    rows.forEach((row, i) => {
      const bin = bins[Math.floor((times[i] - first) * count / span)];
      bin.total++;
      if (row.decision !== 'OK') bin.failed++;
    });
    const peak = Math.max(...bins.map(item => item.total));
    const legend = el('div', 'an-legend');
    legend.append(el('span', '', '成功'), el('span', '', '失败'), el('span', 'hint', '选择柱形查看时段明细'));
    const chart = el('div', 'an-bars');
    const details = el('p', 'an-readout');
    details.setAttribute('role', 'status');
    const stamp = time => new Date(time).toLocaleString('zh-CN', { hour12: false });
    let peakButton;
    for (const [index, bin] of bins.entries()) {
      const start = first + Math.ceil(index * span / count);
      const end = first + Math.ceil((index + 1) * span / count) - 1;
      const stampStart = stamp(start);
      const interval = stampStart + ' 至 ' + stamp(end);
      const summary = '成功 ' + (bin.total - bin.failed) + ' · 失败 ' + bin.failed;
      const action = ctx.button('', () => {
        for (const bar of chart.children) bar.setAttribute('aria-pressed', String(bar === action));
        details.textContent = interval + '　' + summary;
      }, 'an-column', '', interval + '，' + summary);
      const graphic = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      graphic.setAttribute('viewBox', '0 0 28 100');
      graphic.setAttribute('preserveAspectRatio', 'none');
      graphic.setAttribute('aria-hidden', 'true');
      // 只写入统计值计算出的几何属性，样式由本地 CSS 声明。
      function segment(offset, value, css) {
        const rect = document.createElementNS(graphic.namespaceURI, 'rect');
        rect.setAttribute('class', css);
        rect.setAttribute('width', '28');
        rect.setAttribute('height', String(100 * value / peak));
        rect.setAttribute('y', String(100 * (peak - value - offset) / peak));
        graphic.append(rect);
      }
      segment(0, bin.total - bin.failed, 'an-ok');
      segment(bin.total - bin.failed, bin.failed, 'an-bad');
      const date = new Date(start);
      const clock = pad(date.getHours()) + ':' + pad(date.getMinutes());
      const label = span < 360000 ? clock + ':' + pad(date.getSeconds()) : clock;
      action.append(el('strong', '', bin.total), graphic,
        el('span', 'hint', span > 86400000 ? (date.getMonth() + 1) + '/' + date.getDate() : label));
      chart.append(action);
      if (!peakButton && bin.total === peak) peakButton = action;
    }
    area.append(legend, chart, details);
    peakButton.click();
    return area;
  }

  function errors(ctx, rows) {
    const area = block(ctx, '失败原因', 'an-errors');
    const counts = new Map();
    for (const row of rows) {
      if (row.decision === 'OK') continue;
      const reason = reasons[row.decision] || '其他';
      counts.set(reason, (counts.get(reason) ?? 0) + 1);
    }
    if (!counts.size) {
      area.append(ctx.el('p', 'an-quiet', rows.length ? '所选记录均成功' : '暂无可分析记录'));
      return area;
    }
    const list = ctx.el('div', 'an-reasons');
    for (const [label, number] of [...counts].sort((a, b) => b[1] - a[1])) {
      const entry = ctx.el('div', 'an-reason');
      const bar = ctx.el('progress');
      bar.max = rows.length;
      bar.value = number;
      bar.setAttribute('aria-label', label + '占全部请求比例');
      entry.append(ctx.el('span', '', label), bar, ctx.el('strong', '', number + ' 次'));
      list.append(entry);
    }
    area.append(ctx.el('p', 'hint', '按占全部请求的比例显示。'), list);
    return area;
  }

  function batches(ctx, logs) {
    const area = block(ctx, '任务执行情况', 'an-batches', 'taskLogs', '查看任务日志');
    const list = ctx.el('div', 'an-counts');
    for (const [status, name] of [['SUCCESS', '成功'], ['FAILED', '失败'], ['STOPPED', '已停止'], ['PENDING', '待执行']]) {
      const count = logs.filter(log => log.status === status).length;
      const item = ctx.el('span', status === 'FAILED' && count ? 'an-alert' : '');
      item.append(name + ' ', ctx.el('strong', '', count));
      list.append(item);
    }
    area.append(ctx.el('p', 'hint', '按入队时间筛选最近保留的 200 个批次，展示当前状态。'), list);
    return area;
  }

  function current(ctx, now) {
    const { el, view, available } = ctx;
    const area = block(ctx, '当前资源', 'an-current', 'online', '查看在线用户');
    area.append(el('p', 'hint', '以下为最新快照，不随统计周期变化。'));
    const list = el('div', 'an-resources');
    function add(key, label, value, description, warning = false) {
      const link = ctx.button('', () => ctx.navigate(key), 'an-link');
      link.dataset.target = key;
      link.append(el('span', '', label), el('strong', warning ? 'an-alert' : '', value),
        el('span', 'hint', description), ctx.icon('right'));
      list.append(link);
    }
    const expiring = rows => rows.filter(item => {
      const left = Date.parse(item.expiresAt) - now;
      return item.enabled && left > 0 && left <= 7 * 86400000;
    }).length;
    const enabled = rows => rows.filter(item => item.enabled).length;
    if (available('tenants') && view.tenancy) {
      const { tenants, plans } = view.tenancy;
      const active = new Set(plans.filter(plan => plan.enabled).map(plan => plan.id));
      const valid = tenants.filter(t => t.enabled && active.has(t.planId) && Date.parse(t.expiresAt) > now);
      const soon = expiring(valid);
      add('tenants', '可用租户', valid.length + ' / ' + tenants.length,
        '7 天内到期 ' + soon + ' 个', soon > 0);
    }
    if (available('plans') && view.tenancy) {
      const used = new Set(view.tenancy.tenants.map(t => t.planId));
      add('plans', '已启用套餐', enabled(view.tenancy.plans) + ' / ' + view.tenancy.plans.length, used.size + ' 种套餐已分配');
    }
    if (available('users') && view.users) {
      const tenant = view.tenant;
      if (tenant) add('users', '成员名额', tenant.members + ' / ' + tenant.maxUsers,
        '含管理员及停用账号', tenant.members >= tenant.maxUsers);
      else add('users', '已启用用户', enabled(view.users) + ' / ' + view.users.length, '仅统计平台普通账号');
    }
    if (available('files') && view.files) {
      const files = view.files;
      const ratio = files.quotaBytes > 0 ? Math.ceil(100 * files.usedBytes / files.quotaBytes) + '%' : '—';
      add('files', '个人文件', ratio, Math.ceil(files.usedBytes / 1024) + ' / ' + files.quotaBytes / 1024 + ' KiB',
        files.usedBytes >= files.quotaBytes);
    }
    if (available('applications') && view.applications) {
      const apps = view.applications.items;
      const valid = apps.filter(app => app.enabled && Date.parse(app.expiresAt) > now);
      const soon = expiring(valid);
      add('applications', '可用应用', valid.length + ' / ' + apps.length, '7 天内到期 ' + soon + ' 个', soon > 0);
    }
    if (available('tasks') && view.tasks) {
      add('tasks', '已启用任务', enabled(view.tasks.jobs) + ' / ' + view.tasks.jobs.length,
        view.tasks.logs.filter(item => item.status === 'PENDING').length + ' 个待执行批次');
    }
    for (const [key, title] of [['sms', '短信配置'], ['mail', '邮件配置']]) {
      const rows = view.channels?.[key];
      if (!available(key) || !rows) continue;
      const primary = rows.some(item => item.primary && item.enabled);
      add(key, title, enabled(rows) + ' / ' + rows.length, primary ? '已启用默认配置' : '无可用默认配置',
        !primary && rows.length > 0);
    }
    if (list.childElementCount) area.append(list);
    return area;
  }

  function render(ctx) {
    const { view, el, panel, available } = ctx;
    if (!view.admin || !view.monitor) return;
    const now = Date.now();
    ctx.heading.append(ctx.button('刷新', ctx.refresh, '', 'refresh'));
    const range = ctx.select(periods, 'today', '统计周期');
    const tools = el('div', 'an-tools');
    const dates = el('div', 'an-dates');
    const info = el('p', 'hint');
    const report = el('div', 'an-report');
    info.setAttribute('role', 'status');
    const start = ctx.field(dates, '开始日期', localDate(now), { type: 'date', max: '9999-12-31' });
    const end = ctx.field(dates, '结束日期', localDate(now), { type: 'date', max: '9999-12-31' });
    const controls = el('div', 'an-card an-controls');
    ctx.labeled(tools, '统计周期', range);
    tools.append(dates);
    controls.append(tools, info);
    panel.append(controls, report, current(ctx, now));

    function update() {
      report.replaceChildren();
      const custom = range.value === 'custom';
      dates.hidden = !custom;
      if (!custom) {
        const since = new Date(now);
        since.setDate(since.getDate() - (Number(range.value) || 1) + 1);
        start.value = localDate(since);
        end.value = localDate(now);
      }
      const invalid = custom && (!start.value || !end.value || !start.validity.valid || !end.validity.valid || start.value > end.value);
      info.classList.toggle('an-alert', invalid);
      if (invalid) {
        info.textContent = '请选择有效日期，开始日期不能晚于结束日期。';
        return;
      }
      // 本地日历边界同时包含首尾两天，避免把 UTC 午夜或夏令时偏移当成本地零点。
      function inRange(instant) {
        if (!Number.isFinite(Date.parse(instant))) return false;
        const date = localDate(instant);
        return range.value === 'all' || (date >= start.value && date <= end.value);
      }
      const logs = available('logs') && view.monitor.logs ? view.monitor.logs.filter(row => inRange(row.time)) : null;
      const sessions = available('online') ? view.monitor.sessions : null;
      info.textContent = '按本机日期统计。管理请求仅含本次运行最近 500 条记录。';
      if (logs || sessions) report.append(metrics(ctx, logs, sessions));
      if (logs) {
        const grid = el('div', 'an-grid');
        grid.append(trend(ctx, logs), errors(ctx, logs));
        report.append(grid);
      }
      if (available('taskLogs') && view.tasks) report.append(batches(ctx, view.tasks.logs.filter(row => inRange(row.queuedAt))));
    }
    range.onchange = start.oninput = end.oninput = update;
    update();
  }

  window.KbAnalytics = Object.freeze({ render });
})();
