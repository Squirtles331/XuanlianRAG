(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  let currentId = '', serial = 0;

  function clear() {
    ++serial;
    currentId = '';
    for (const name of ['password', 'replacement', 'answer']) $('guard-' + name).value = '';
    $('guard-renew').hidden = $('guard-challenge').hidden = true;
    $('guard-answer').required = $('guard-replacement').required = false;
    $('guard-png').removeAttribute('src');
  }

  function renew() {
    $('guard-renew').hidden = false;
    $('guard-replacement').required = true;
  }

  async function challenge() {
    const ticket = ++serial;
    $('guard-answer').value = '';
    currentId = '';
    try {
      const result = await fetch('/api/v1/system/captcha', {
        cache: 'no-store', redirect: 'error', mode: 'same-origin', credentials: 'omit',
      });
      const { data } = await result.json();
      if (ticket !== serial || $('login').hidden) return;
      if (!result.ok) throw new Error();
      $('guard-challenge').hidden = !data.enabled;
      $('guard-answer').required = data.enabled;
      if (data.enabled) {
        currentId = data.id;
        $('guard-png').src = 'data:image/png;base64,' + data.png;
      }
    } catch {
      if (ticket === serial) $('login-error').textContent = '无法加载登录配置，请刷新重试。';
    }
  }
  $('guard-reload').onclick = challenge;

  function login() {
    const body = {};
    if ($('guard-password').value) body.password = $('guard-password').value;
    if (!$('guard-renew').hidden) body.replacement = $('guard-replacement').value;
    if (currentId) {
      body.captchaId = currentId;
      body.captcha = $('guard-answer').value;
    }
    clear();
    return body;
  }

  function password(ctx, user) {
    const { el, field, dialogStart, openDialog, view, request } = ctx;
    const fields = dialogStart(user ? '重置密码' : '设置管理密码', user ? '确认重置' : '保存密码');
    fields.append(el('p', 'hint', user
      ? '将结束「' + user.name + '」的全部会话。该成员下次登录需同时输入访问凭据、临时密码并设置新密码。'
      : '设置后需使用访问凭据和管理密码登录。保存会让当前账号退出全部会话。请妥善保管管理员密码。'));
    const options = { type: 'password', maxLength: 128, autocomplete: 'off' };
    const old = !user && view.account.configured ? field(fields, '当前管理密码', '', options) : null;
    const next = field(fields, user ? '临时密码' : '新管理密码', '',
      { ...options, minLength: view.account.minLength, autocomplete: 'new-password' },
      '至少 ' + view.account.minLength + ' 位，同时包含字母和数字，不含空白。不能复用最近 ' + view.account.history + ' 次密码。');
    const again = field(fields, '再次输入密码', '', { ...options, autocomplete: 'new-password' });
    next.oninput = again.oninput = () => again.setCustomValidity(
      next.value === again.value ? '' : '两次输入的密码不一致。');
    openDialog(() => {
      const body = { replacement: next.value };
      if (!user) body.current = old?.value || '';
      for (const input of [old, next, again]) if (input) input.value = '';
      request(user ? '/resets/' + user.id : '/password', 'PUT', body, user ? '密码已重置。' : '管理密码已保存。');
    });
  }

  function resetButton(ctx, user) {
    const reset = ctx.button('重置密码', () => password(ctx, user), 'link');
    reset.disabled = ctx.stale;
    return reset;
  }

  function profile(ctx) {
    const { el, button, request, view } = ctx;
    const area = el('section', 'wb-form ac-account');
    const expiry = view.account.configured ? '有效期至 ' + new Date(view.account.expiresAt).toLocaleString('zh-CN')
      : '尚未设置，登录仅需登记凭据和平台要求的图形校验。';
    area.append(el('h2', '', '账号安全'), el('p', 'hint', expiry));
    const configure = button(view.account.configured ? '修改管理密码' : '设置管理密码', () => password(ctx));
    const rotate = button('刷新会话', () => request('/refresh', 'POST', {}, '会话凭据已轮换。'));
    configure.disabled = rotate.disabled = ctx.stale;
    const controls = el('div', 'ac-options');
    controls.append(configure, rotate);
    area.append(controls, el('p', 'hint', '刷新会话会同时更换访问和刷新令牌。首次登录的总时长上限保持不变。'));
    ctx.panel.append(area);
  }

  function policy(ctx) {
    const { el, view, check, button, field, panel, heading, request, stale, dialogStart, openDialog } = ctx;
    const values = view.account.policy;
    heading.append(button('', ctx.refresh, '', 'refresh', '刷新登录配置'));
    const form = el('form', 'ac-policy');
    const fields = el('fieldset');
    fields.disabled = stale;
    fields.append(el('h2', '', '管理密码'),
      el('p', 'hint', '仅影响本空间已设置管理密码的账号。所有用户仍需持有有效的登记凭据。'));
    const inputs = {};
    function numeric(area, key, name, min, max, help) {
      inputs[key] = field(area, name, values[key], { type: 'number', step: 1, min, max }, min + '–' + max + '。' + help);
    }
    const rules = el('div', 'ac-grid');
    numeric(rules, 'minLength', '最短密码长度', 10, 64, '新密码必须含字母和数字。');
    numeric(rules, 'validityDays', '密码有效期（天）', 1, 365, '缩短有效期后，过期用户须重新登录并修改密码。');
    numeric(rules, 'history', '禁止重复次数', 1, 5, '包括当前密码。');
    fields.append(rules, el('h2', '', '密码错误锁定'));
    const attempts = el('div', 'ac-grid');
    numeric(attempts, 'maxFailures', '连续密码错误次数', 3, 10, '只锁定连续输错密码的账号。');
    numeric(attempts, 'lockSeconds', '账号锁定时长（秒）', 10, 900, '不影响其他账号的登录。');
    fields.append(attempts);
    let captcha;
    if (!view.tenant) {
      fields.append(el('h2', '', '图形校验'));
      captcha = check(fields, '登录时启用图形验证码', values.captcha);
      fields.append(el('p', 'hint', '对平台及所有租户的新登录生效。验证码两分钟内有效，核验后立即失效。'));
    }
    const footer = el('footer');
    const save = el('button', 'primary', '保存登录配置');
    save.type = 'submit';
    const reset = button('恢复默认配置', () => {
      const body = dialogStart('恢复默认配置', '确认恢复');
      body.append(el('p', '', '恢复本空间的默认密码策略' + (view.tenant ? '。' : '并关闭图形验证码。') + '保留已设置的密码。'));
      openDialog(() => request('/accountPolicy', 'DELETE', undefined, '已恢复默认登录配置。'));
    });
    footer.append(save, reset);
    fields.append(footer);
    form.append(fields);
    form.onsubmit = event => {
      event.preventDefault();
      const body = Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.valueAsNumber]));
      body.captcha = !!captcha?.checked;
      request('/accountPolicy', 'PUT', body, '已保存登录配置。');
    };
    panel.append(form);
  }

  function role(ctx, fields, row, ids) {
    const { view, el, labeled, check, select } = ctx;
    const rule = view.roleAccess[row?.id];
    const area = el('section', 'ac-role');
    const scope = labeled(area, '数据范围', select([
      ['ALL', '全部数据'], ['SELF', '仅本人'], ['DEPARTMENT', '本部门'], ['TREE', '本部门及下级'],
      ['CUSTOM', '自定义部门'],
    ], rule?.scope || 'ALL', '数据范围'), '仅限制该角色获准查看的用户和部门。自定义部门不自动包含下级。');
    const choices = el('div', 'choices');
    const departments = view.departments.map(item => [item.id, check(choices, item.name + ' · ' + item.id,
      rule?.departments.includes(item.id) || false)]);
    if (!departments.length) choices.append(el('p', 'hint', '请先创建部门。'));
    scope.onchange = () => { choices.hidden = scope.value !== 'CUSTOM'; };
    scope.onchange();
    area.append(choices);
    const actions = [];
    const update = [];
    for (const [target, label, items] of [
      ['dictionaries', '字典操作', [['dictionaries.create', '新增字典'], ['dictionaries.edit', '编辑字典'], ['dictionaries.delete', '删除字典']]],
      ['settings', '站点操作', [['settings.edit', '编辑配置'], ['settings.reset', '恢复配置'], ['branding.edit', '编辑外观'], ['branding.reset', '恢复外观']]],
    ]) {
      const section = el('section');
      const boxes = el('div', 'choices');
      const entries = ids.filter(entry => entry.target === target);
      const sync = () => { section.hidden = !entries.some(entry => entry.read.checked && entry.write?.checked); };
      for (const entry of entries) {
        entry.read.addEventListener('change', sync);
        entry.write?.addEventListener('change', sync);
      }
      for (const [key, name] of items) {
        const item = check(boxes, name, !rule || rule.actions.includes(key));
        actions.push([key, item, section]);
      }
      section.append(el('div', 'section-head', label), boxes);
      area.append(section);
      update.push(sync);
      sync();
    }
    fields.append(area);
    return () => {
      update.forEach(sync => sync());
      return { scope: scope.value, departments: departments.filter(([, c]) => !choices.hidden && c.checked).map(([id]) => id),
        actions: actions.filter(([, c, section]) => !section.hidden && c.checked).map(([id]) => id) };
    };
  }

  window.KbAccess = Object.freeze({ challenge, login, renew, clear, profile, policy, role, resetButton });
})();
