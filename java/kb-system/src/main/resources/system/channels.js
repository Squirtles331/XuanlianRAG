(() => {
  'use strict';

  const vendors = { ALIYUN: '阿里云', TENCENT: '腾讯云' };
  const modes = { SSL: 'TLS 直连', STARTTLS: '强制 STARTTLS' };
  const titles = { sms: '短信配置', mail: '邮件配置' };
  const actions = { default: '设为默认', disable: '停用', enable: '启用', delete: '删除' };
  const filters = {};
  function reset() {
    for (const key of Object.keys(titles)) filters[key] = { query: '', status: '', page: 1 };
  }
  reset();

  function reference(ctx, fields, label, value, example) {
    return ctx.field(fields, label, value, {
      maxLength: 64, placeholder: example, spellcheck: false,
      pattern: 'KB_' + ctx.active.toUpperCase() + '_[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*',
      title: '请输入环境变量名，格式如 ' + example,
    });
  }

  function smsForm(ctx, fields, row) {
    const { field, labeled, select } = ctx;
    const provider = labeled(fields, '短信厂商', select(Object.entries(vendors), row?.provider || 'ALIYUN', '短信厂商'));
    const signature = field(fields, '短信签名', row?.signature, { maxLength: 30, placeholder: '填写签名，不含【】' });
    const template = field(fields, '模板编号', row?.templateId, { maxLength: 36 });
    const app = field(fields, '应用编号', row?.appId, {
      maxLength: 32, pattern: '[1-9][0-9]*', inputMode: 'numeric', placeholder: '腾讯云 SDK AppID',
    });
    function choose() {
      const aliyun = provider.value === 'ALIYUN';
      app.closest('label').hidden = app.disabled = aliyun;
      template.pattern = aliyun ? 'SMS_[0-9]{1,32}' : '[1-9][0-9]{0,31}';
      template.placeholder = aliyun ? 'SMS_10001' : '10001';
      template.title = aliyun ? '请填写 SMS_ 加数字' : '请填写正整数';
    }
    provider.onchange = choose;
    choose();
    const key = reference(ctx, fields, '访问标识引用', row?.accessKeyRef, 'KB_SMS_DEVICE_ID');
    const secret = reference(ctx, fields, '密钥引用', row?.secretRef, 'KB_SMS_DEVICE_SECRET');
    return () => ({
      provider: provider.value, signature: signature.value.trim(), templateId: template.value.trim(),
      appId: app.disabled ? '' : app.value.trim(), accessKeyRef: key.value, secretRef: secret.value,
    });
  }

  function mailForm(ctx, fields, row) {
    const { field, labeled, select } = ctx;
    const host = field(fields, 'SMTP 服务器', row?.host, { maxLength: 253, placeholder: 'smtp.example.com' });
    const port = field(fields, '端口', row?.port ?? 465, { type: 'number', min: 1, max: 65535, step: 1 });
    const tls = labeled(fields, '加密方式', select(Object.entries(modes), row?.tls || 'SSL', '加密方式'));
    tls.onchange = () => {
      if (['465', '587'].includes(port.value)) port.value = tls.value === 'SSL' ? '465' : '587';
    };
    const sender = field(fields, '发件人名称', row?.sender, { placeholder: '设备服务' });
    const from = field(fields, '发件邮箱', row?.from, {
      type: 'email', placeholder: 'notice@example.com', maxLength: 254,
    });
    const username = reference(ctx, fields, '账号引用', row?.usernameRef, 'KB_MAIL_DEVICE_USER');
    const password = reference(ctx, fields, '授权码引用', row?.passwordRef, 'KB_MAIL_DEVICE_PASSWORD');
    return () => ({
      host: host.value.trim(), port: port.valueAsNumber, tls: tls.value,
      sender: sender.value.trim(), from: from.value.trim(), usernameRef: username.value, passwordRef: password.value,
    });
  }

  const samples = {
    sms: { name: '巡检提醒', provider: 'ALIYUN', signature: '示例工厂', templateId: 'SMS_10001', appId: '',
      accessKeyRef: 'KB_SMS_DEVICE_ID', secretRef: 'KB_SMS_DEVICE_SECRET', enabled: false, primary: false },
    mail: { name: '通知邮箱', host: 'smtp.example.invalid', port: 465, tls: 'SSL', from: 'notify@example.invalid',
      sender: '示例工厂', usernameRef: 'KB_MAIL_USER', passwordRef: 'KB_MAIL_PASSWORD', enabled: false, primary: false },
  };

  function template(active) {
    const file = new Blob([JSON.stringify(samples[active], null, 2)], { type: 'application/json' });
    const link = document.createElement('a');
    const url = URL.createObjectURL(file);
    link.href = url;
    link.download = active + '-template.json';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // 只接受一个扁平配置对象，解析后逐项确认类型。单独数键，拒绝 JSON.parse 会折叠的重名字段。
  function parseConfig(active, raw) {
    const data = JSON.parse(raw);
    const fields = Object.keys(samples[active]);
    const keys = [...raw.matchAll(/"(?:[^"\\]|\\.)*"\s*(:)?/g)].filter(match => match[1]);
    if (!data || Array.isArray(data) || Object.keys(data).length !== fields.length || keys.length !== fields.length
        || fields.some(key => !Object.hasOwn(data, key) || typeof data[key] !== typeof samples[active][key])
        || Object.values(data).some(value => typeof value === 'string' && /[\p{Cc}\p{Cf}\u2028\u2029]/u.test(value))
        || (!data.enabled && data.primary)) throw new Error();
    const sms = active === 'sms';
    const refs = sms ? [data.accessKeyRef, data.secretRef] : [data.usernameRef, data.passwordRef];
    const pattern = sms ? /^KB_SMS_[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$/ : /^KB_MAIL_[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$/;
    if (refs[0] === refs[1] || refs.some(value => value.length > 64 || !pattern.test(value))) throw new Error();
    if (sms) {
      if (!Object.hasOwn(vendors, data.provider) || (data.provider === 'ALIYUN' && data.appId !== '')) throw new Error();
    } else if (!Object.hasOwn(modes, data.tls) || !Number.isInteger(data.port)) throw new Error();
    return data;
  }

  function importConfig(ctx, rows) {
    const { el, active } = ctx;
    const fields = ctx.dialogStart('导入' + titles[active], '预览并编辑');
    const picker = el('input');
    Object.assign(picker, { type: 'file', accept: '.json,application/json', required: true });
    ctx.labeled(fields, '选择配置文件', picker, '仅支持单条 UTF-8 JSON 配置，最大 16 KiB。');
    const help = el('p', 'channel-note', '请按模板填写，不含标识或其他额外字段。凭据只能填写两个不同的 KB_'
      + active.toUpperCase() + '_ 环境变量名。请勿导入真实密钥、账号和授权码。');
    const feedback = el('p', 'hint');
    feedback.setAttribute('role', 'status');
    fields.append(help, ctx.button('下载 JSON 模板', () => template(active), 'link'), feedback);
    let candidate = null;
    picker.onchange = async () => {
      candidate = null;
      feedback.className = 'hint';
      const file = picker.files[0];
      feedback.textContent = file ? '正在本机检查文件…' : '';
      if (!file) return;
      // 关闭弹窗、切换文件或退出登录后，迟到的读取结果不能更改新表单，更不能发出保存请求。
      const current = () => picker.isConnected && picker.closest('dialog')?.open && file === picker.files[0];
      try {
        if (!file.size || file.size > 16 * 1024) throw new Error();
        const bytes = await file.arrayBuffer();
        if (!current()) return;
        candidate = parseConfig(active, new TextDecoder('utf-8', { fatal: true }).decode(bytes));
        feedback.textContent = '已读取 1 条配置。请预览并确认后再保存。';
      } catch {
        if (!current()) return;
        feedback.className = 'error';
        feedback.textContent = '无法导入，请检查文件大小、模板字段和凭据引用。';
      }
    };
    ctx.openDialog(() => {
      if (candidate && picker.isConnected && !ctx.stale) edit(ctx, rows, null, candidate);
    });
  }

  function edit(ctx, rows, row, imported = null) {
    const { active, el, field, check } = ctx;
    const prefix = active === 'sms' ? 'KB_SMS_' : 'KB_MAIL_';
    const initial = imported || row;
    const fields = ctx.dialogStart((imported ? '导入预览 · ' : row ? '编辑' : '新增') + titles[active],
      imported ? '确认保存' : '保存');
    if (imported) fields.append(el('p', 'hint', '可在此修改导入值，确认保存后将新增一条配置。'));
    fields.append(el('p', 'channel-note', '凭据只填写以 ' + prefix + ' 开头的环境变量名。请勿填写真实账号、密钥或授权码。'));
    const grid = el('div', 'channel-grid');
    const name = field(grid, '配置名称', initial?.name, { placeholder: '填写便于识别的名称' });
    const read = active === 'sms' ? smsForm(ctx, grid, initial) : mailForm(ctx, grid, initial);
    const checks = el('div', 'channel-checks');
    const enabled = check(checks, '启用配置', initial?.enabled ?? true);
    const primary = check(checks, '设为默认', initial?.primary ?? false);
    const forced = !rows.some(item => item.primary && item.id !== row?.id);
    function setDefault() {
      primary.disabled = !enabled.checked || forced;
      if (primary.disabled) primary.checked = enabled.checked && forced;
    }
    enabled.onchange = setDefault;
    setDefault();
    fields.append(grid, checks, el('p', 'hint', '首个启用项自动成为默认配置。若停用默认项，最早创建的其他启用项将接替。'));
    ctx.openDialog(() => {
      const body = { name: name.value.trim(), ...read(), enabled: enabled.checked, primary: primary.checked };
      ctx.request('/' + active + (row ? '/' + row.id : ''), row ? 'PUT' : 'POST', body, titles[active] + '已保存。');
    });
  }

  function confirm(ctx, rows, row, action) {
    const label = actions[action];
    const remove = action === 'delete';
    const fields = ctx.dialogStart(label + titles[ctx.active], '确认' + label, remove);
    const parts = ['确定要' + (action === 'default' ? '将「' + row.name + '」设为默认' : label + '「' + row.name + '」') + '吗？'];
    if (row.primary && (remove || action === 'disable')) {
      const replacement = rows.find(item => item.enabled && item.id !== row.id);
      parts.push(replacement ? '「' + replacement.name + '」将成为默认配置。' : '操作后将没有可用的默认配置。');
    }
    if (remove) parts.push('删除后无法恢复。');
    fields.append(ctx.el('p', 'confirm', parts.join('')));
    ctx.openDialog(() => ctx.request('/' + ctx.active + '/' + row.id, remove ? 'DELETE' : 'PUT',
      remove ? undefined : { action }, '已' + label + '。'));
  }

  // 模板、参数与正文仅存在于当前弹窗。只替换一次文本，不解析 HTML、脚本或表达式。
  function preview(ctx, row) {
    const { el, field, labeled } = ctx;
    const sms = ctx.active === 'sms';
    const fields = ctx.dialogStart((sms ? '短信' : '邮件') + '预览', '关闭');
    const summary = el('div', 'channel-note');
    summary.append(el('strong', '', row.name + ' · ' + (sms
      ? vendors[row.provider] + ' · ' + row.templateId : row.host + ':' + row.port + ' · ' + modes[row.tls])),
      el('p', '', '配置格式已校验。仅预览虚构示例，不读取凭据、不连接服务商或发送消息。关闭后清除预览内容。'));
    fields.append(summary);
    const subject = sms ? null : field(fields, '示例主题', '设备巡检提醒', { required: false, maxLength: 100 });
    const named = row.provider === 'ALIYUN';
    const body = el('textarea', 'channel-message');
    body.maxLength = sms ? 500 : 2000;
    body.rows = 3;
    body.spellcheck = false;
    body.value = !sms ? '示例设备 A01 的巡检已完成。'
      : named ? '设备 \${device} 的巡检已完成。' : '设备 {1} 的巡检已完成。';
    labeled(fields, sms ? '示例模板' : '示例正文', body, sms ?
      (named ? '使用 \${device} 格式的命名参数。' : '使用从 {1} 开始的连续编号。') + '最多 8 个参数。' : '');
    const inputs = el('div', 'channel-grid');
    const output = el('div', 'channel-preview');
    output.setAttribute('aria-live', 'polite');
    fields.append(inputs, output);

    function renderMessage() {
      const text = body.value;
      if (!sms) {
        output.textContent = row.sender + ' <' + row.from + '>\n' + subject.value + '\n\n' + text;
        return;
      }
      const pattern = named ? /\$\{([A-Za-z][A-Za-z0-9_]{0,31})\}/g : /\{([1-8])\}/g;
      const keys = [...new Set(Array.from(text.matchAll(pattern), match => match[1]))];
      if (!named) keys.sort();
      const invalid = /[{}]/.test(text.replace(pattern, '')) || keys.length > 8
        || (!named && (text.includes('\${') || keys.some((key, index) => Number(key) !== index + 1)));
      inputs.replaceChildren();
      inputs.hidden = invalid || !keys.length;
      output.classList.toggle('error', invalid);
      if (invalid) {
        output.textContent = '模板参数格式有误，请按上方示例检查参数和数量。';
        return;
      }
      const update = () => {
        output.textContent = '【' + row.signature + '】' + text.replace(pattern, (_, name) => parameters.get(name).value);
      };
      const parameters = new Map();
      for (const key of keys) {
        const input = field(inputs, '参数 ' + key, parametersBefore.get(key)?.value ?? 'A01',
          { required: false, maxLength: 64 });
        input.oninput = update;
        parameters.set(key, input);
      }
      parametersBefore = parameters;
      update();
    }
    let parametersBefore = new Map();
    if (subject) subject.oninput = renderMessage;
    body.oninput = renderMessage;
    renderMessage();
    ctx.openDialog(ctx.clearDialog);
  }

  function render(ctx) {
    const { active, view, el, button, select } = ctx;
    const rows = view.channels?.[active];
    if (!view.admin || !rows) return;
    const sms = active === 'sms';
    const filter = filters[active];
    const search = el('input');
    search.type = 'search';
    search.placeholder = sms ? '搜索配置、签名或模板编号' : '搜索配置、服务器或发件邮箱';
    search.setAttribute('aria-label', search.placeholder);
    search.value = filter.query;
    const wrap = el('div', 'input-icon');
    wrap.append(ctx.icon('search'), search);
    const state = select([['', '全部状态'], ['enabled', '已启用'], ['disabled', '已停用'], ['default', '默认配置']],
      filter.status, '筛选配置状态');
    const load = button('导入配置', () => importConfig(ctx, rows), 'end');
    const add = button('新增' + titles[active], () => edit(ctx, rows), 'primary', 'plus');
    add.disabled = load.disabled = ctx.stale || rows.length >= 32;
    if (rows.length >= 32) add.title = load.title = '已达到 32 条上限';
    const toolbar = el('div', 'toolbar');
    const results = el('div', 'channel-results');
    function apply() {
      filter.query = search.value;
      filter.status = state.value;
      filter.page = 1;
      update();
    }
    search.oninput = state.onchange = apply;
    toolbar.append(wrap, state, button('重置', () => { state.value = search.value = ''; apply(); }),
      button('', ctx.refresh, '', 'refresh', '刷新' + titles[active]), load, add);
    ctx.panel.append(toolbar, el('p', 'channel-hint hint', '本机仅保存参数和凭据引用名。启用配置不会连接外部服务或发送消息。'), results);
    const size = view.settings.pageSize;
    function update() {
      results.replaceChildren();
      const text = filter.query.trim().toLowerCase();
      const matched = rows.filter(row => {
        const values = sms ? [row.name, row.signature, row.templateId, vendors[row.provider]]
          : [row.name, row.host, row.from, row.sender];
        const status = filter.status === 'default' ? row.primary : !filter.status || row.enabled === (filter.status === 'enabled');
        return status && values.some(value => value.toLowerCase().includes(text));
      });
      if (!matched.length) {
        results.append(rows.length ? ctx.empty('没有匹配的配置', '请更换搜索内容或筛选条件。')
          : ctx.empty('暂无' + titles[active], sms ? '新增短信配置，维护签名和模板编号。' : '新增邮件配置，维护发件邮箱和加密方式。'));
        return;
      }
      const pages = Math.ceil(matched.length / size);
      filter.page = Math.min(filter.page, pages);
      for (const row of matched.slice((filter.page - 1) * size, filter.page * size)) {
        const line = el('article', 'channel-row');
        const identity = el('div', 'channel-label');
        identity.append(el('strong', '', row.name));
        if (row.primary) identity.append(el('span', 'channel-default', '默认'));
        const info = el('div');
        info.append(identity, el('span', 'subtext', sms ? vendors[row.provider] + ' · ' + row.signature : row.sender + ' · ' + row.from));
        const detail = el('div');
        detail.append(el('span', '', sms ? row.templateId : row.host + ':' + row.port),
          el('span', 'subtext', sms ? (row.appId ? '应用 ' + row.appId : '模板编号') : modes[row.tls]));
        const status = el('span', 'status' + (row.enabled ? ' on' : ''), row.enabled ? '已启用' : '已停用');
        const buttons = el('div', 'actions');
        buttons.append(button('预览', () => preview(ctx, row), 'link'), button('编辑', () => edit(ctx, rows, row), 'link'));
        for (const action of [row.enabled ? 'disable' : 'enable', 'default', 'delete']) {
          if (action === 'default' && (!row.enabled || row.primary)) continue;
          buttons.append(button(actions[action], () => confirm(ctx, rows, row, action), action === 'delete' ? 'link remove' : 'link'));
        }
        if (ctx.stale) for (const control of buttons.children) control.disabled = true;
        line.append(info, detail, status, buttons);
        results.append(line);
      }
      const prev = button('', () => { filter.page--; update(); }, '', 'left', '上一页');
      const next = button('', () => { filter.page++; update(); }, '', 'right', '下一页');
      prev.disabled = filter.page === 1;
      next.disabled = filter.page === pages;
      const pager = el('div', 'pager');
      pager.append(el('span', 'total', '共 ' + matched.length + ' 条'), prev, el('span', '', filter.page + ' / ' + pages), next);
      results.append(pager);
    }
    update();
  }

  window.KbChannels = Object.freeze({ render, reset });
})();
