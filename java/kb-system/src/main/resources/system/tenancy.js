(() => {
  'use strict';

  const features = {
    organization: '组织与权限', dictionaries: '字典管理', settings: '系统配置', notices: '通知公告',
    files: '文件管理', applications: '应用管理', tasks: '任务调度', generator: '代码生成',
    sms: '短信配置', mail: '邮件配置',
  };
  const statuses = { active: '已启用', disabled: '已停用', expired: '已过期', blocked: '套餐停用' };
  const day = 86400000;
  const display = value => new Date(value).toLocaleString('zh-CN', { hour12: false });
  const expired = row => Date.parse(row.expiresAt) <= Date.now();
  const describe = ids => ids.map(id => features[id]).join('、');
  const path = (ctx, row) => '/' + ctx.active + (row ? '/' + encodeURIComponent(row.id) : '');
  const filters = {};
  const initial = () => ({ query: '', status: '', plan: '', page: 1 });

  function reset() {
    filters.tenants = initial();
    filters.plans = initial();
  }
  reset();

  function status(row, plan) {
    if (!row.enabled) return 'disabled';
    if (row.expiresAt && expired(row)) return 'expired';
    if (row.planId && !plan?.enabled) return 'blocked';
    return 'active';
  }

  // 快照中的人数由服务端计算。提交编辑、启停和续期时只发送可配置的字段。
  function save(ctx, row, values, message) {
    const body = ctx.active === 'tenants'
      ? { id: values.id, name: values.name, adminId: values.adminId, planId: values.planId, contact: values.contact,
        phone: values.phone, expiresAt: values.expiresAt, enabled: values.enabled }
      : { id: values.id, name: values.name, maxUsers: values.maxUsers, description: values.description,
        features: values.features, enabled: values.enabled };
    if (!row) filters[ctx.active] = initial();
    return ctx.request(path(ctx, row), row ? 'PUT' : 'POST', body, message);
  }

  function identity(ctx, fields, row, kind) {
    const box = ctx.el('div', 'tn-grid');
    fields.append(box);
    const tip = '以小写字母开头，可用小写字母、数字、短横线和下划线，最多 32 位。';
    const name = ctx.field(box, kind + '名称', row?.name);
    const id = ctx.field(box, kind + '标识', row?.id, {
      pattern: '[a-z][a-z0-9_\\-]{0,31}', maxLength: 32, readOnly: Boolean(row), title: tip,
    });
    fields.append(ctx.el('p', 'hint', row ? '创建后不能修改标识。' : tip));
    return { id, name };
  }

  function alert(ctx, fields) {
    const message = ctx.el('p', 'error');
    message.setAttribute('role', 'alert');
    fields.append(message);
    return (control, text) => {
      message.textContent = text;
      control.focus();
      message.scrollIntoView({ block: 'nearest' });
    };
  }

  function editPlan(ctx, row) {
    const { el, field, check } = ctx;
    const fields = ctx.dialogStart(row ? '编辑套餐' : '新增套餐', '保存');
    const { id, name } = identity(ctx, fields, row, '套餐');
    const assigned = row ? ctx.view.tenancy.tenants.filter(t => t.planId === row.id) : [];
    const minimum = Math.max(1, ...assigned.map(t => t.members));
    const grid = el('div', 'tn-grid');
    const quota = field(grid, '人数上限', row?.maxUsers ?? 10, { type: 'number', min: minimum, max: 256, step: 1 });
    const enabled = check(grid, '启用套餐', row?.enabled ?? true);
    fields.append(grid, el('p', 'hint', '每个租户可用 ' + minimum + ' 至 256 个账号，包含管理员和已停用账号。'));
    const group = el('fieldset', 'tn-features');
    group.append(el('legend', '', '套餐功能'));
    const toolbar = el('div', 'tn-tools');
    const choices = el('div', 'choices');
    const selected = row?.features ?? ['organization', 'dictionaries'];
    const checks = Object.entries(features).map(([key, label]) => [key, check(choices, label, selected.includes(key))]);
    const count = el('span', 'hint');
    const impact = el('p', 'tn-impact');
    impact.setAttribute('role', 'status');
    const values = () => checks.filter(([, input]) => input.checked).map(([key]) => key);
    function update() {
      const picked = values();
      count.textContent = '已选 ' + picked.length + ' 项';
      if (!assigned.length) return;
      const removed = selected.filter(key => !picked.includes(key));
      impact.textContent = '此套餐关联 ' + assigned.length + ' 个租户，当前最多已用 ' + minimum + ' 个账号。'
        + (!enabled.checked ? '停用期间，关联租户无法访问。'
          : removed.length ? '保存后将收回' + describe(removed) + '权限。' : '修改将对所有关联租户生效。');
    }
    function toggle(on) {
      for (const [, input] of checks) input.checked = on;
      update();
    }
    choices.onchange = enabled.onchange = update;
    toolbar.append(count, ctx.button('全选', () => toggle(true), 'link'), ctx.button('清空', () => toggle(false), 'link'));
    group.append(toolbar, choices);
    fields.append(group);
    const description = field(fields, '套餐说明', row?.description, { required: false, maxLength: 200, placeholder: '选填' });
    if (assigned.length) fields.append(impact);
    update();
    const error = alert(ctx, fields);
    ctx.openDialog(() => {
      if (!name.value.trim()) return error(name, '请填写套餐名称。');
      const picked = values();
      if (!picked.length) return error(checks[0][1], '请至少选择一项套餐功能。');
      return save(ctx, row, { id: id.value, name: name.value.trim(), maxUsers: quota.valueAsNumber,
        description: description.value.trim(), features: picked, enabled: enabled.checked }, '套餐已保存。');
    });
  }

  function localTime(value) {
    const date = new Date(value);
    return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 19);
  }

  function expiryField(ctx, fields, row, renew) {
    const base = Math.max(Date.now(), Date.parse(row?.expiresAt) || 0);
    const suggested = () => localTime(base + 30 * day);
    const input = ctx.field(fields, '有效期至', row && !renew ? localTime(row.expiresAt) : suggested(),
      { type: 'datetime-local', step: 1, max: '9999-12-31T23:59:59' }, '按本机时区填写，到期后租户将无法访问。');
    const original = input.value;
    if (renew) {
      const tools = ctx.el('div', 'tn-tools');
      tools.append(ctx.el('span', 'hint', expired(row) ? '从现在起延长' : '从原到期时间延长'));
      for (const days of [30, 90, 365]) {
        tools.append(ctx.button(days + ' 天', () => { input.value = localTime(base + days * day); }, 'link'));
      }
      fields.append(tools);
    }
    return {
      input,
      // 只改变套餐或联系人时保持原始精度，不在时区转换中改写已有到期时刻。
      read: () => row && !renew && input.value === original ? row.expiresAt : new Date(input.value).toISOString(),
    };
  }

  function planField(ctx, fields, row, switching) {
    const { plans } = ctx.view.tenancy;
    const available = plans.filter(item => item.enabled || item.id === row?.planId);
    const options = available.map(item => [item.id, item.name + ' · ' + item.maxUsers + ' 人' + (item.enabled ? '' : '（已停用）')]);
    const choice = ctx.select(options, row?.planId || available[0]?.id, '租户套餐');
    choice.required = true;
    const used = row?.members ?? 1;
    for (const [index, item] of available.entries()) {
      if (item.maxUsers < used || (switching && item.id === row.planId)) {
        choice.options[index].disabled = true;
        if (item.maxUsers < used) choice.options[index].text += '（名额不足）';
      }
    }
    if (switching) choice.value = available.find(p => p.enabled && p.id !== row.planId && p.maxUsers >= used)?.id || '';
    ctx.labeled(fields, '租户套餐', choice);
    const info = ctx.el('div', 'tn-impact');
    info.setAttribute('role', 'status');
    fields.append(info);
    function update() {
      const plan = available.find(item => item.id === choice.value);
      if (!plan) {
        info.textContent = '请先创建或启用人数上限不少于 ' + used + ' 人的其他套餐。';
        return;
      }
      const old = plans.find(item => item.id === row?.planId);
      info.replaceChildren(ctx.el('strong', '', '已用 ' + used + ' / ' + plan.maxUsers + ' 人'),
        ctx.el('p', '', '可用功能 · ' + describe(plan.features)));
      if (!plan.enabled) info.append(ctx.el('p', 'tn-warn', '当前套餐已停用，租户暂时无法访问。'));
      if (old && old !== plan) {
        const removed = old.features.filter(key => !plan.features.includes(key));
        const added = plan.features.filter(key => !old.features.includes(key));
        if (removed.length) info.append(ctx.el('p', 'tn-warn', '收回 · ' + describe(removed)));
        if (added.length) info.append(ctx.el('p', '', '新增 · ' + describe(added)));
      }
    }
    choice.onchange = update;
    update();
    return choice;
  }

  function editTenant(ctx, row) {
    const fields = ctx.dialogStart(row ? '编辑租户' : '新增租户', '保存');
    const { id, name } = identity(ctx, fields, row, '租户');
    const adminId = ctx.field(fields, '管理员标识', row?.adminId, {
      pattern: '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',
      maxLength: 36, readOnly: Boolean(row), spellcheck: false, title: '请输入规范小写 UUID',
    }, row ? '创建后不能更换租户管理员。' : '填写本机登记中尚未分配的主体 UUID，请勿填写登录凭据。');
    adminId.dataset.private = '';
    const plan = planField(ctx, fields, row, false);
    const expiry = expiryField(ctx, fields, row, false);
    const contacts = ctx.el('div', 'tn-grid');
    fields.append(contacts);
    const contact = ctx.field(contacts, '联系人', row?.contact, { required: false, placeholder: '选填' });
    const phone = ctx.field(contacts, '联系电话', row?.phone, {
      type: 'tel', required: false, pattern: '\\+?[0-9]{6,20}', maxLength: 21, placeholder: '选填',
      title: '6 至 20 位数字，可带加号前缀',
    });
    phone.dataset.private = contact.dataset.private = '';
    const enabled = ctx.check(fields, '启用租户', row?.enabled ?? true);
    const error = alert(ctx, fields);
    ctx.openDialog(() => {
      if (!name.value.trim()) return error(name, '请填写租户名称。');
      if (!row?.enabled && enabled.checked && !ctx.view.tenancy.plans.find(p => p.id === plan.value)?.enabled) {
        return error(plan, '启用租户前请先选择已启用的套餐。');
      }
      const expiresAt = expiry.read();
      if (Date.parse(expiresAt) <= Date.now()) return error(expiry.input, '请选择晚于当前时间的有效期。');
      return save(ctx, row, {
        id: id.value, name: name.value.trim(), adminId: adminId.value, planId: plan.value, expiresAt,
        contact: contact.value.trim(), phone: phone.value, enabled: enabled.checked,
      }, '租户已保存。');
    });
  }

  function renew(ctx, row) {
    const fields = ctx.dialogStart('租户续期', '确认续期');
    fields.append(ctx.el('strong', '', row.name), ctx.el('p', '', '原有效期至 ' + display(row.expiresAt)));
    const expiry = expiryField(ctx, fields, row, true);
    fields.append(ctx.el('p', 'hint', '续期只更新有效期，保留租户和套餐的启停状态。'));
    const error = alert(ctx, fields);
    ctx.openDialog(() => {
      const expiresAt = expiry.read();
      if (Date.parse(expiresAt) <= Math.max(Date.parse(row.expiresAt), Date.now())) {
        return error(expiry.input, '新有效期须晚于当前时间和原到期时间。');
      }
      return save(ctx, row, { ...row, expiresAt }, '租户已续期。');
    });
  }

  function switchPlan(ctx, row, current) {
    const fields = ctx.dialogStart('变更套餐', '确认变更');
    fields.append(ctx.el('strong', '', row.name), ctx.el('p', '', '当前套餐 · ' + current.name));
    const plan = planField(ctx, fields, row, true);
    ctx.openDialog(() => save(ctx, row, { ...row, planId: plan.value }, '已变更租户套餐。'));
  }

  function confirm(ctx, row, remove, count) {
    const tenant = ctx.active === 'tenants';
    const label = tenant ? '租户' : '套餐';
    const action = remove ? '删除' : row.enabled ? '停用' : '启用';
    const fields = ctx.dialogStart(action + label, '确认' + action, remove || row.enabled);
    let help;
    if (remove) help = tenant ? '仅限已恢复初始配置且无业务数据的租户。已产生任务批次记录的租户只能停用。删除后无法恢复。' : '删除后无法恢复。';
    else if (tenant) help = row.enabled ? '该租户下的所有账号均将失去访问权限。' : '该租户下的有效账号可重新登录。';
    else help = '关联的 ' + count + ' 个租户将同步受影响。' +
      (row.enabled ? '停用期间，这些租户无法访问。' : '仍在有效期内且已启用的租户将恢复访问。');
    fields.append(ctx.el('p', 'confirm', '确定要' + action + label + '「' + row.name + '」吗？' + help));
    ctx.openDialog(() => remove ? ctx.request(path(ctx, row), 'DELETE', undefined, label + '已删除。')
      : save(ctx, row, { ...row, enabled: !row.enabled }, label + '已' + action + '。'));
  }

  function details(ctx, row, plan, assigned) {
    const tenant = ctx.active === 'tenants';
    const fields = ctx.dialogStart(tenant ? '租户详情' : '套餐详情', '关闭');
    const list = ctx.el('dl', 'tn-detail');
    function add(title, value, privateValue = false) {
      const entry = ctx.el('dd', '', value || '—');
      if (privateValue) entry.dataset.private = '';
      list.append(ctx.el('dt', '', title), entry);
    }
    add('名称', row.name);
    add('标识', row.id);
    add('状态', statuses[status(row, plan)]);
    if (tenant) {
      add('管理员标识', row.adminId, true);
      add('联系人', row.contact, true);
      add('联系电话', row.phone, true);
      add('有效期至', display(row.expiresAt));
      add('租户套餐', plan.name + (plan.enabled ? '' : '（已停用）'));
      add('名额使用', row.members + ' / ' + plan.maxUsers + ' 人');
    } else {
      add('人数上限', plan.maxUsers + ' 人');
      add('关联租户', assigned.map(item => item.name).join('、') || '暂无');
      add('套餐说明', row.description);
    }
    add('套餐功能', describe(plan.features));
    fields.append(list);
    ctx.openDialog(ctx.clearDialog);
  }

  function render(ctx) {
    const { el, view, active, button, navigate, select } = ctx;
    if (!view.admin || !view.tenancy) return;
    const { tenants, plans } = view.tenancy;
    const tenant = active === 'tenants';
    const kind = tenant ? '租户' : '套餐';
    const rows = view.tenancy[active];
    const filter = filters[active];
    const byId = new Map(plans.map(plan => [plan.id, plan]));
    const assignments = new Map(plans.map(plan => [plan.id, tenants.filter(item => item.planId === plan.id)]));
    const available = plans.some(plan => plan.enabled);
    const edit = tenant ? editTenant : editPlan;
    const add = button('新增' + kind, () => edit(ctx), 'primary', 'plus');
    add.disabled = ctx.stale || rows.length >= 32 || (tenant && !available);
    if (rows.length >= 32) add.title = kind + '数量已达 32 个上限';
    else if (tenant && !available) add.title = '请先创建并启用一个套餐';
    ctx.heading.append(add);

    const toolbar = el('div', 'toolbar tn-tools');
    const wrap = el('div', 'input-icon');
    const search = el('input');
    search.type = 'search';
    search.placeholder = tenant ? '搜索租户名称、标识或联系人' : '搜索套餐名称、标识或功能';
    search.setAttribute('aria-label', search.placeholder);
    search.value = filter.query;
    if (tenant) search.dataset.private = '';
    wrap.append(ctx.icon('search'), search);
    const options = tenant ? [...Object.entries(statuses), ['soon', '7 天内到期']] : Object.entries(statuses).slice(0, 2);
    const state = select([['', '全部状态'], ...options], filter.status, '筛选' + kind + '状态');
    toolbar.append(wrap, state);
    let planFilter;
    if (tenant) {
      if (!byId.has(filter.plan)) filter.plan = '';
      planFilter = select([['', '全部套餐'], ...plans.map(p => [p.id, p.name])], filter.plan, '筛选租户套餐');
      planFilter.onchange = apply;
      toolbar.append(planFilter);
    }
    toolbar.append(button('重置', clear), button('', ctx.refresh, 'end', 'refresh', '刷新' + kind));
    search.oninput = state.onchange = apply;
    const results = el('div', 'tn-results');
    const count = el('p', 'hint tn-summary');
    count.setAttribute('role', 'status');
    ctx.panel.append(toolbar);
    if (tenant && !available && rows.length) {
      const note = el('div', 'tn-tip', '新增租户需要已启用的套餐。');
      note.append(button('管理套餐', () => navigate('plans'), 'link'));
      ctx.panel.append(note);
    }
    ctx.panel.append(count, results);
    function apply() {
      filter.query = search.value;
      filter.status = state.value;
      filter.plan = planFilter?.value || '';
      filter.page = 1;
      update();
    }
    function clear() {
      search.value = state.value = '';
      if (planFilter) planFilter.value = '';
      apply();
    }
    function entry(row) {
      const plan = tenant ? byId.get(row.planId) : row;
      const assigned = assignments.get(plan.id);
      const wrap = el('article', 'tn-row');
      wrap.setAttribute('aria-label', row.name);
      const core = el('div', 'tn-core');
      const title = el('div', 'tn-title');
      const current = status(row, plan);
      title.append(el('strong', '', row.name), el('span', 'status tn-' + current + (current === 'active' ? ' on' : ''), statuses[current]));
      core.append(title, el('code', 'subtext code', row.id));
      const summary = el('div', 'tn-summary-cell');
      const actions = el('div', 'actions tn-actions');
      function action(label, click, reason = '') {
        const control = button(label, click, label === '删除' ? 'link remove' : 'link');
        control.disabled = ctx.stale || Boolean(reason);
        if (reason) control.title = reason;
        actions.append(control);
      }
      action('详情', () => details(ctx, row, plan, assigned));
      action('编辑', () => edit(ctx, row));
      if (tenant) {
        const used = row.members + ' / ' + plan.maxUsers + ' 人';
        const meter = el('meter');
        meter.max = plan.maxUsers;
        meter.value = row.members;
        meter.setAttribute('aria-label', '名额使用');
        meter.setAttribute('aria-valuetext', used);
        const quota = el('div', 'tn-quota');
        quota.append(meter, el('span', 'hint', used));
        core.append(el('span', 'subtext', plan.name), quota);
        const time = el('time', '', display(row.expiresAt));
        time.dateTime = row.expiresAt;
        summary.append(el('span', 'hint', '有效期至'), time);
        const days = Math.ceil((Date.parse(row.expiresAt) - Date.now()) / day);
        if (days <= 7) summary.append(el('span', 'tn-warn', days <= 0 ? '已到期' : days + ' 天内到期'));
        action('续期', () => renew(ctx, row));
        const other = plans.some(p => p.id !== plan.id && p.enabled && p.maxUsers >= row.members);
        action('变更套餐', () => switchPlan(ctx, row, plan), expired(row) ? '请先续期'
          : other ? '' : '暂无其他已启用且名额充足的套餐');
      } else {
        core.append(el('span', 'subtext', '每租户 ' + row.maxUsers + ' 人 · ' + assigned.length + ' 个关联租户'));
        summary.append(el('span', 'hint', '已选 ' + plan.features.length + ' 项功能'), el('span', '', describe(plan.features)));
        if (assigned.length) action('查看租户', () => {
          filters.tenants = { ...initial(), plan: row.id };
          navigate('tenants');
        });
      }
      action(row.enabled ? '停用' : '启用', () => confirm(ctx, row, false, assigned.length),
        tenant && !row.enabled && (expired(row) || !plan.enabled) ? '请先续期并确认套餐已启用' : '');
      action('删除', () => confirm(ctx, row, true, assigned.length), row.enabled ? '请先停用' + kind
        : !tenant && assigned.length ? '请先变更所有关联租户的套餐' : tenant && row.members > 1 ? '请先移除租户成员' : '');
      wrap.append(core, summary, actions);
      return wrap;
    }
    function update() {
      const needle = filter.query.trim().toLowerCase();
      const matches = rows.filter(row => {
        if (filter.plan && row.planId !== filter.plan) return false;
        if (filter.status === 'soon') {
          const remaining = Date.parse(row.expiresAt) - Date.now();
          if (remaining <= 0 || remaining > 7 * day) return false;
        } else if (filter.status && filter.status !== status(row, byId.get(row.planId))) return false;
        return !needle || [row.name, row.id, tenant ? row.contact : describe(row.features)]
          .some(value => value.toLowerCase().includes(needle));
      });
      results.replaceChildren();
      count.hidden = !rows.length;
      count.textContent = '共 ' + matches.length + ' 个' + kind + (tenant ? ' · 按本机时区显示到期时间' : ' · 人数上限含管理员和已停用账号');
      if (!matches.length) {
        if (rows.length) results.append(ctx.empty('没有匹配的' + kind, '调整搜索内容或筛选条件后再试。', clear, '清空筛选'));
        else if (tenant && !available) results.append(ctx.empty('暂无可用套餐', '请先新增或启用套餐，再分配租户管理员。',
          () => navigate('plans'), '管理套餐'));
        else results.append(ctx.empty('暂无' + kind, tenant ? '新增租户并选择套餐，绑定独立的管理员账号。' : '新增套餐，配置可用功能和每个租户的人数上限。'));
        return;
      }
      const size = view.settings.pageSize;
      const pages = Math.ceil(matches.length / size);
      filter.page = Math.min(filter.page, pages);
      for (const row of matches.slice((filter.page - 1) * size, filter.page * size)) results.append(entry(row));
      if (pages === 1) return;
      const pager = el('div', 'pager');
      const prev = button('', () => { filter.page--; update(); }, '', 'left', '上一页');
      const next = button('', () => { filter.page++; update(); }, '', 'right', '下一页');
      prev.disabled = filter.page === 1;
      next.disabled = filter.page === pages;
      pager.append(el('span', 'total', '每页 ' + size + ' 条'), prev, el('span', '', filter.page + ' / ' + pages), next);
      results.append(pager);
    }
    update();
  }

  window.KbTenancy = Object.freeze({ render, reset });
})();
