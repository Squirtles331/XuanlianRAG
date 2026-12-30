(() => {
  'use strict';

  const handlers = {
    inventory: ['管理对象统计', '统计用户、部门、角色、字典与公告数量。'],
    storage: ['存储容量巡检', '统计文件及回收站大小，检查单文件上限和个人配额。超限时报告失败。'],
    audit: ['数据关联校验', '核对当前管理数据关联和可访问账号数。'],
  };
  const triggers = { SCHEDULED: '计划执行', MANUAL: '手动执行', RETRY: '重试' };
  const statuses = { PENDING: '待执行', SUCCESS: '成功', FAILED: '失败', STOPPED: '已停止' };
  const logPage = { key: 'taskLogs', id: '@taskLogs' };
  const dates = new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  });
  let timer;
  let filters;

  function reset() {
    clearTimeout(timer);
    filters = {};
  }
  reset();

  function display(instant) {
    return instant ? dates.format(new Date(instant)) : '—';
  }

  function frequency(job) {
    return job.schedule === 'fixed' ? '每 ' + job.expression + ' 秒' : 'Cron · ' + job.expression + ' UTC';
  }

  function edit(ctx, job) {
    const { el, select, field, labeled, check, dialogStart, openDialog, request } = ctx;
    const fields = dialogStart(job ? '编辑任务' : '新增任务', '保存');
    const name = field(fields, '任务名称', job?.name, { placeholder: '输入任务名称，最多 48 字' });
    const handler = select(Object.entries(handlers).map(([id, [title]]) => [id, title]),
      job?.handler || 'inventory', '内置处理器');
    labeled(fields, '内置处理器', handler);
    const description = el('p', 'hint tc-help');
    fields.append(description);
    const describe = () => { description.textContent = handlers[handler.value][1]; };
    handler.addEventListener('change', describe);
    describe();

    const mode = select([['fixed', '固定频率'], ['cron', 'Cron 表达式']], job?.schedule || 'fixed', '调度方式');
    labeled(fields, '调度方式', mode);
    const interval = field(fields, '间隔秒数', job?.schedule === 'fixed' ? job.expression : '60',
      { type: 'number', min: 10, max: 86400, step: 1 }, '10 至 86400 秒。错过多个周期只补一次。');
    const cronBox = el('div', 'tc-cron');
    fields.append(cronBox);
    const generator = select([['custom', '手动输入'], ['hour', '每小时'], ['day', '每天'],
      ['week', '每周一'], ['work', '周一至周五']], 'custom', '生成 Cron');
    labeled(cronBox, '生成 Cron', generator);
    const hour = field(cronBox, '小时（UTC）', '8', { type: 'number', min: 0, max: 23, step: 1 });
    const minute = field(cronBox, '分钟', '0', { type: 'number', min: 0, max: 59, step: 1 });
    const cron = field(cronBox, 'Cron 表达式', job?.schedule === 'cron' ? job.expression : '0 0 8 * * *',
      { maxLength: 100, spellcheck: false }, '按 UTC 计算，依次填写秒、分、时、日、月、星期。');
    function sync() {
      const fixed = mode.value === 'fixed';
      const manual = generator.value === 'custom';
      const hourly = generator.value === 'hour';
      interval.parentElement.hidden = interval.disabled = !fixed;
      cronBox.hidden = cron.disabled = fixed;
      hour.parentElement.hidden = hour.disabled = fixed || manual || hourly;
      minute.parentElement.hidden = minute.disabled = fixed || manual;
      cron.readOnly = !manual;
      if (!manual) {
        const weekdays = { work: 'MON-FRI', week: 'MON' };
        cron.value = ['0', minute.value, hourly ? '*' : hour.value, '*', '*', weekdays[generator.value] || '*'].join(' ');
      }
    }
    mode.addEventListener('change', sync);
    generator.addEventListener('change', sync);
    hour.addEventListener('input', sync);
    minute.addEventListener('input', sync);
    sync();
    const enabled = check(fields, '启用任务', job?.enabled ?? true);
    openDialog(() => {
      const form = { name: name.value.trim(), handler: handler.value, schedule: mode.value,
        expression: mode.value === 'fixed' ? interval.value : cron.value.trim(), enabled: enabled.checked };
      if (job) request('/tasks/' + job.id, 'PUT', { action: 'edit', ...form }, '已更新任务，计划从本次保存起重新计算。');
      else {
        filters.tasks = null;
        request('/tasks', 'POST', form, '已新增任务。');
      }
    });
  }

  function detail(ctx, batch) {
    const { el, dialogStart, openDialog, clearDialog } = ctx;
    const fields = dialogStart('批次详情', '关闭');
    const details = el('dl', 'tc-details');
    for (const [name, value] of [
      ['任务名称', batch.name], ['批次标识', batch.id], ['任务标识', batch.taskId],
      ['处理器', handlers[batch.handler][0]], ['触发方式', triggers[batch.trigger]],
      ['重试来源', batch.retryOf || '—'], ['执行状态', statuses[batch.status]],
      ['入队时间', display(batch.queuedAt)], ['计划开始', display(batch.runAt)],
      ['结束时间', display(batch.finishedAt)], ['结果', batch.summary],
    ]) details.append(el('dt', '', name), el('dd', '', value));
    fields.append(details);
    openDialog(clearDialog);
  }

  function confirm(ctx, job, action, batch) {
    const { el, dialogStart, openDialog, request } = ctx;
    const messages = {
      delete: ['删除任务', '将停止此任务的待执行批次，保留历史日志。删除后无法恢复。'],
      disable: ['停用任务', '将停止此任务的待执行批次。再次启用时从当前时间重新计算计划。'],
      stop: ['停止批次', '仅停止此批次，后续计划不变。'],
      retry: ['重试批次', '将使用同一处理器重新巡检当前数据。每个失败或停止批次只能重试一次。'],
    };
    const [title, message] = messages[action];
    const fields = dialogStart(title, '确认' + title.slice(0, 2), action !== 'retry');
    fields.append(el('strong', '', job.name), el('p', 'confirm', message));
    if (batch) fields.append(el('span', 'hint', '批次 ' + batch.id));
    openDialog(() => {
      const path = '/tasks/' + job.id;
      if (action === 'delete') request(path, 'DELETE', undefined, '已删除任务。');
      else {
        if (action === 'retry') filters.taskLogs = null;
        request(path, 'PUT', batch ? { action, logId: batch.id } : { action },
          { retry: '重试已排队，8 秒后执行。', stop: '已停止该批次。', disable: '已停用任务。' }[action]);
      }
    });
  }

  function render(ctx) {
    clearTimeout(timer);
    const { view, panel, heading, el, button, select, icon, empty, request, refresh, navigate } = ctx;
    if (!view.admin || !view.tasks) {
      panel.replaceChildren(el('p', 'tc-hint', '无任务管理权限。'));
      return;
    }
    const { jobs, logs } = view.tasks;
    const history = ctx.active === 'taskLogs';
    const filter = filters[ctx.active] ||= { query: '', status: '', trigger: '', page: 1 };
    const size = view.settings.pageSize;
    const pending = new Set(logs.filter(log => log.status === 'PENDING').map(log => log.taskId));
    const retried = new Set(logs.map(log => log.retryOf));
    const jobMap = new Map(jobs.map(job => [job.id, job]));
    const section = el('div', 'tc');
    panel.append(section);

    function action(text, onClick, cls = 'link', disabled = false, glyph = '') {
      const control = button(text, onClick, cls, glyph);
      control.disabled = disabled || ctx.stale;
      return control;
    }

    function goToLogs() {
      filters.taskLogs = null;
      navigate('taskLogs');
    }
    if (history) heading.append(button('查看任务', () => navigate('tasks')));
    else heading.append(action('新增任务', () => edit(ctx), 'primary', jobs.length >= 32, 'plus'));

    const toolbar = el('div', 'toolbar');
    const wrap = el('div', 'input-icon');
    const search = el('input');
    search.type = 'search';
    search.placeholder = history ? '搜索任务、批次或结果' : '搜索任务名称或处理器';
    search.setAttribute('aria-label', search.placeholder);
    search.value = filter.query;
    wrap.append(icon('search'), search);
    const states = history ? Object.entries(statuses) : [['true', '已启用'], ['false', '已停用']];
    const status = select([['', '全部状态'], ...states], filter.status, '筛选状态');
    const trigger = select([['', '全部来源'], ...Object.entries(triggers)], filter.trigger, '触发方式');
    toolbar.append(wrap, status);
    if (history) toolbar.append(trigger);
    else toolbar.append(button('查看日志', goToLogs));
    toolbar.append(button('', refresh, 'end', 'refresh', '刷新'));
    const help = el('p', 'tc-hint', history ? '保留最近 200 条批次，待执行项优先保留。时间按本地时区显示。'
      : '最多 32 项本机巡检。Cron 使用 UTC，列表按本地时区显示。');
    const list = el('div');
    section.append(toolbar, help, list);

    function run(job) {
      filters.taskLogs = null;
      request('/tasks/' + job.id, 'PUT', { action: 'run' }, '已排队，8 秒后执行。', logPage);
    }

    function operationRow(item) {
      const row = el('article', 'tc-row');
      const main = el('div', 'tc-main');
      const name = el('strong', 'tc-title', item.name);
      const info = el('div', 'tc-info');
      const extra = el('div', 'tc-result');
      const actions = el('div', 'actions tc-actions');
      if (!history) {
        const busy = pending.has(item.id);
        info.append(el('span', item.enabled ? 'status on' : 'status', item.enabled ? '已启用' : '已停用'),
          el('span', '', handlers[item.handler][0]), el('span', 'tc-frequency', frequency(item)));
        if (busy) info.append(el('span', 'status tc-pending', '待执行'));
        extra.append(el('span', '', '下次执行'), el('time', '', display(item.nextRunAt)));
        actions.append(action('执行一次', () => run(item), 'link', !item.enabled || busy),
          action('编辑', () => edit(ctx, item), 'link', busy),
          item.enabled ? action('停用', () => confirm(ctx, item, 'disable'))
            : action('启用', () => request('/tasks/' + item.id, 'PUT', { action: 'enable' }, '已启用任务。')),
          action('删除', () => confirm(ctx, item, 'delete'), 'link remove'));
      } else {
        const job = jobMap.get(item.taskId);
        const statusClass = { SUCCESS: 'on', PENDING: 'tc-pending', FAILED: 'tc-failed', STOPPED: '' };
        info.append(el('span', 'status ' + statusClass[item.status], statuses[item.status]),
          el('span', '', triggers[item.trigger]), el('time', '', display(item.queuedAt)));
        extra.append(el('span', '', '批次 ' + item.id.slice(0, 8)), el('span', '', item.summary));
        actions.append(button('详情', () => detail(ctx, item), 'link'));
        if (job && item.status === 'PENDING') actions.append(action('停止', () => confirm(ctx, job, 'stop', item), 'link remove'));
        if (job && ['STOPPED', 'FAILED'].includes(item.status) && !retried.has(item.id)) {
          const retry = action('重试', () => confirm(ctx, job, 'retry', item), 'link',
            !job.enabled || pending.has(job.id) || job.handler !== item.handler);
          if (retry.disabled) retry.title = '请核对任务已启用、处理器未变更且没有待执行批次。';
          actions.append(retry);
        }
      }
      main.append(name, info);
      row.append(main, extra, actions);
      return row;
    }

    function update() {
      const needle = filter.query.trim().toLowerCase();
      const matches = (history ? logs : jobs).filter(item => {
        const state = history ? item.status : String(item.enabled);
        return (!filter.status || filter.status === state) && (!filter.trigger || filter.trigger === item.trigger)
          && [item.name, item.id, handlers[item.handler][0], item.summary || '', item.taskId || '']
            .some(text => text.toLowerCase().includes(needle));
      });
      list.replaceChildren();
      if (!matches.length) {
        if (needle || filter.status || filter.trigger) {
          list.append(empty('没有匹配的记录', '调整查询条件后重试。', () => {
            search.value = filter.query = status.value = filter.status = trigger.value = filter.trigger = '';
            update();
          }, '清空筛选'));
        } else list.append(history ? empty('暂无任务日志', '执行任务后，可在这里查看结果。')
          : empty('暂无任务', '选择内置处理器，设置巡检频率。'));
        return;
      }
      const pages = Math.ceil(matches.length / size);
      filter.page = Math.min(filter.page, pages);
      list.append(...matches.slice((filter.page - 1) * size, filter.page * size).map(operationRow));
      const pager = el('div', 'pager');
      const prev = button('', () => { filter.page--; update(); }, '', 'left', '上一页');
      const next = button('', () => { filter.page++; update(); }, '', 'right', '下一页');
      prev.disabled = filter.page === 1;
      next.disabled = filter.page === pages;
      pager.append(el('span', 'total', '共 ' + matches.length + ' 条'), prev, el('span', '', filter.page + ' / ' + pages), next);
      list.append(pager);
    }
    search.addEventListener('input', () => { filter.query = search.value; filter.page = 1; update(); });
    status.addEventListener('change', () => { filter.status = status.value; filter.page = 1; update(); });
    trigger.addEventListener('change', () => { filter.trigger = trigger.value; filter.page = 1; update(); });
    update();

    // 只在手动批次预计完成时刷新一次。页面切换、退出、编辑或筛选期间不打断用户操作。
    const next = logs.filter(log => log.status === 'PENDING' && log.trigger !== 'SCHEDULED')
      .map(log => Date.parse(log.runAt) + 1600 - Date.now()).filter(ms => ms > 0 && ms < 15000);
    if (next.length) timer = setTimeout(() => {
      if (section.isConnected && !document.hidden && !document.querySelector('dialog[open]')
          && !toolbar.contains(document.activeElement)) refresh();
    }, Math.min(...next));
  }

  window.KbTasks = { render, reset };
})();
