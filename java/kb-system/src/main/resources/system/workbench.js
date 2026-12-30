(() => {
  'use strict';

  const colors = [['blue', '蓝色'], ['green', '绿色'], ['purple', '紫色'], ['orange', '橙色'], ['red', '红色'], ['gray', '灰色']];
  const palette = { blue: '#205bd2', green: '#007666', purple: '#6740bb' };
  const marks = {
    layers: 'M2 12 20 3 38 12 20 21ZM2 20 7 17.5 20 24 33 17.5 38 20 20 29ZM2 28 7 25.5 20 32 33 25.5 38 28 20 37Z',
    book: 'M3 6Q11 5 18 10V35Q10 30 3 31ZM37 6Q29 5 22 10V35Q30 30 37 31Z',
    cube: 'M20 2 37 11 20 20 3 11ZM3 15 18 23V38L3 30ZM37 15 22 23V38L37 30Z',
  };

  // 图标只使用内置路径和固定色值，管理配置不接受 SVG、外链或脚本。
  function brand(config) {
    const shell = document.getElementById('shell');
    const link = document.getElementById('site-icon');
    link?.remove();
    shell.dataset.theme = config?.theme || 'blue';
    if (!config) return;
    const path = marks[config.logo];
    const symbol = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    symbol.setAttribute('fill', 'white');
    symbol.setAttribute('d', path);
    document.querySelector('#sidebar .brand > svg').replaceChildren(symbol);
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="-4 -4 48 48"><rect x="-4" y="-4" width="48" height="48" rx="10" fill="'
      + palette[config.theme] + '"/><path fill="white" d="' + path + '"/></svg>';
    const icon = document.createElement('link');
    icon.id = 'site-icon';
    icon.rel = 'icon';
    icon.href = 'data:image/svg+xml,' + encodeURIComponent(svg);
    document.head.append(icon);
  }

  function dashboard(ctx) {
    const { view, el, panel, heading, button, navigate, icon } = ctx;
    const { admin, files, notices, monitor } = view;
    const name = view.profile.nickname || view.displayName;
    heading.querySelector('p').textContent = name + '，欢迎回来。';
    heading.append(button('刷新', ctx.refresh, '', 'refresh'));
    const metrics = el('div', 'wb-metrics');
    function metric(key, label, value, detail, tone) {
      const card = button('', () => navigate(key), 'wb-metric');
      const glyph = el('span', 'wb-glyph tone-' + tone);
      glyph.append(icon(key));
      card.append(glyph, el('span', 'wb-caption', label), el('strong', '', value), el('span', 'hint', detail));
      metrics.append(card);
    }
    if (notices) metric('inbox', '未读消息', notices.unread, '共 ' + notices.inbox.length + ' 条站内消息', 'blue');
    if (files) metric('files', '个人文件', files.fileCount, '已用 ' + Math.ceil(files.usedBytes / 1024) + ' KiB', 'green');
    if (admin) {
      if (ctx.available('users')) metric('users', '已启用用户', view.users.filter(row => row.enabled).length, '共 ' + view.users.length + ' 个普通账号', 'purple');
      metric('online', '在线会话', monitor.sessions.length, new Set(monitor.sessions.map(row => row.actor)).size + ' 名用户在线', 'orange');
    } else {
      metric('profile', '已启用角色', view.grantedRoles.length, view.department || '未分配部门', 'purple');
      if (files) metric('files', '回收站', files.trashCount, '含可恢复的文件和文件夹', 'orange');
    }
    if (view.tenant) {
      const tenant = view.tenant;
      const summary = el('section', 'wb-block wb-tenant');
      summary.append(el('h2', '', tenant.name), el('span', 'tag tone-blue', tenant.planName),
        el('span', 'hint', '有效期至 ' + new Date(tenant.expiresAt).toLocaleString('zh-CN')));
      if (admin) summary.append(el('span', 'hint', '成员 ' + tenant.members + ' / ' + tenant.maxUsers));
      panel.append(summary);
    }
    const grid = el('div', 'wb-grid');
    const news = el('section', 'wb-block');
    const top = el('div', 'wb-head');
    top.append(el('h2', '', '最新消息'), button('全部消息', () => navigate('inbox'), 'link', 'inbox'));
    news.append(top);
    for (const message of notices?.inbox.slice(0, 5) || []) {
      const row = button('', () => navigate('inbox'), 'wb-row');
      if (message.pinned) row.append(el('span', 'tag tone-orange', '置顶'));
      const title = el('span', 'wb-cut', message.title);
      if (!message.read) title.classList.add('wb-unread');
      const stamp = new Date(message.publishAt).toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' });
      row.append(title, el('time', 'hint', stamp));
      news.append(row);
    }
    if (notices && !notices.inbox.length) {
      const box = el('div', 'wb-quiet');
      box.append(icon('inbox'), el('strong', '', '暂无消息'));
      if (admin) box.append(button('管理公告', () => navigate('notices'), 'link'));
      news.append(box);
    }
    const quick = el('section', 'wb-block');
    quick.append(el('h2', '', '快捷入口'));
    const shortcuts = el('div', 'wb-shortcuts');
    const entries = admin ? [['tenants', '租户管理'], ['plans', '租户套餐'], ['applications', '应用管理'],
      ['tasks', '任务管理'], ['generator', '代码生成'], ['settings', '系统配置'], ['sms', '短信配置'],
      ['mail', '邮件配置'], ['notices', '通知公告'], ['roles', '角色管理'], ['dictionaries', '字典管理'],
      ['files', '文件管理'], ['profile', '个人中心'], ['logs', '系统日志']]
      : [['files', '文件管理'], ['profile', '个人中心'], ...view.menus.filter(m => m.target).map(m => [m.target, m.name, m.id])];
    for (const [key, label, id] of entries.filter(([key]) => ctx.available(key)).slice(0, 6)) {
      shortcuts.append(button(label, () => navigate(key, id), '', key));
    }
    quick.append(shortcuts);
    if (notices) grid.append(news, quick);
    if (metrics.childElementCount) panel.append(metrics);
    panel.append(notices ? grid : quick);
    if (admin) {
      const stats = el('section', 'wb-block wb-stats');
      const logHeading = el('div', 'wb-head');
      logHeading.append(el('h2', '', '管理请求分布'), button('查看日志', () => navigate('logs'), 'link', 'logs'));
      stats.append(logHeading, el('p', 'hint', '本次运行最近 ' + monitor.logs.length + ' 条记录，按请求结果统计。'));
      const keys = [['GET', '查询'], ['POST', '新增与登录'], ['PUT', '修改'], ['DELETE', '删除与退出']];
      for (const [method, label] of keys) {
        const rows = monitor.logs.filter(row => row.method === method);
        const total = rows.length;
        const failed = rows.filter(row => row.decision !== 'OK').length;
        const line = el('div', 'wb-bar');
        const bar = el('progress');
        bar.value = total;
        bar.max = Math.max(1, monitor.logs.length);
        bar.setAttribute('aria-label', label + '请求占比');
        line.append(el('span', '', label), bar, el('strong', '', total + ' 次'), el('span', failed ? 'wb-issue' : 'hint', failed + ' 次失败'));
        stats.append(line);
      }
      panel.append(stats);
    }
  }

  function preferences(ctx, title, label, path, edit, writable = true) {
    const { el, panel, button, request, dialogStart, openDialog } = ctx;
    const form = el('form', 'wb-form');
    form.autocomplete = 'off';
    form.method = 'post';
    const group = el('fieldset', 'group');
    group.disabled = ctx.stale || !writable;
    group.append(el('h2', '', title));
    const read = edit(group);
    form.append(group);
    if (writable) {
      const actions = el('footer');
      const save = el('button', 'primary', label);
      save.type = 'submit';
      const reset = button('恢复默认', () => {
        const box = dialogStart('恢复默认', '确认恢复', true);
        box.append(el('p', '', '确认恢复“' + title + '”的默认值？当前修改会丢失。'));
        openDialog(() => request(path, 'DELETE', undefined, '已恢复默认值。'));
      });
      save.disabled = reset.disabled = ctx.stale;
      actions.append(save, reset);
      form.append(actions);
    }
    form.addEventListener('submit', event => {
      event.preventDefault();
      if (!ctx.stale && writable) request(path, 'PUT', read(), '已保存' + title + '。');
    });
    panel.append(form);
  }

  function profile(ctx) {
    const { view, el, panel, field, labeled, select } = ctx;
    const who = el('div', 'wb-identity');
    const { profile, displayName } = view;
    who.append(el('span', 'wb-portrait tone-' + profile.avatar, Array.from(profile.nickname || displayName)[0]));
    const meta = el('div');
    meta.append(el('h2', '', displayName), el('p', 'hint', (view.department || '未分配部门') + ' · ' + (view.grantedRoles.join('、') || '暂无角色')));
    who.append(meta);
    panel.append(who);
    preferences(ctx, '个人资料', '保存资料', '/profile', group => {
      const nickname = field(group, '昵称', profile.nickname, { required: false, maxLength: 32, placeholder: displayName });
      const avatar = labeled(group, '头像颜色', select(colors, profile.avatar, '头像颜色'));
      const email = field(group, '联系邮箱', profile.email, { type: 'email', required: false, maxLength: 100 });
      const phone = field(group, '联系电话', profile.phone, { type: 'tel', required: false, maxLength: 21 },
        '仅保存在本机，填写后不会发送验证消息。');
      return () => ({ nickname: nickname.value.trim(), avatar: avatar.value, email: email.value.trim(), phone: phone.value.trim() });
    });
  }

  function appearance(ctx, writable) {
    const { select, labeled, view } = ctx;
    preferences(ctx, '站点外观', '保存外观', '/branding', group => {
      const logo = labeled(group, '标志和浏览器图标', select([['layers', '层叠'], ['book', '书本'], ['cube', '方块']], view.branding.logo, '标志'));
      const theme = labeled(group, '主题颜色', select(colors.slice(0, 3), view.branding.theme, '主题颜色'));
      return () => ({ logo: logo.value, theme: theme.value });
    }, writable);
  }

  function storage(ctx) {
    const { field, check, view } = ctx;
    const settings = view.storage;
    preferences(ctx, '本机存储', '保存存储配置', '/storage', group => {
      const enabled = check(group, '允许上传文件', settings.uploadEnabled);
      const max = field(group, '单文件上限（KiB）', settings.maxFileKiB, { type: 'number', min: 1, max: 320 });
      const quota = field(group, '每人配额（KiB）', settings.quotaKiB, { type: 'number', min: 1, max: 512 },
        '每人最多 512 KiB，所有用户合计最多 1 MiB。回收站占用配额，降低上限不会删除已有文件。');
      return () => ({ uploadEnabled: enabled.checked, maxFileKiB: max.valueAsNumber, quotaKiB: quota.valueAsNumber });
    });
  }

  function exportTable(section, rows) {
    const a = document.createElement('a');
    const url = URL.createObjectURL(new Blob([JSON.stringify({ rows }, null, 2)], { type: 'application/json' }));
    a.href = url;
    a.download = section + '-' + Date.now() + '.json';
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function batch(ctx, toolbar) {
    const { view, button, active, dialogStart, openDialog, el, request, check, labeled, select } = ctx;
    if (active === 'roles') {
      const grant = button('批量授权', () => {
        const fields = dialogStart('批量授权', '应用更改');
        const roles = view.roles.map(role => [role.id, role.name + ' · ' + role.id]);
        const role = labeled(fields, '指定角色', select(roles, roles[0][0], '指定角色'));
        const action = labeled(fields, '操作方式', select([['add', '分配角色'], ['remove', '移除角色']], 'add', '操作方式'));
        const list = el('div', 'choices');
        const choices = view.users.map(user => [user.id, check(list, user.name + ' · ' + user.id.slice(0, 8), false)]);
        fields.append(el('strong', '', '选择用户'), list, el('p', 'hint', '仅更改选中用户的指定角色，其他授权不变。'));
        openDialog(() => {
          const userIds = choices.filter(([, box]) => box.checked).map(([id]) => id);
          if (!userIds.length) { document.getElementById('editor-error').textContent = '请至少选择一名用户。'; return; }
          return request('/grants/' + role.value, 'POST', { userIds, assign: action.value === 'add' }, '角色分配已更新。');
        });
      });
      grant.disabled = ctx.stale || !view.users.length || !view.roles.length;
      toolbar.append(grant);
      return;
    }
    const label = active === 'users' ? '用户' : '部门';
    const rows = view[active];
    const exportButton = button('导出', () => {
      const fields = dialogStart('导出' + label, '下载 JSON');
      fields.append(el('p', '', '将当前全部 ' + rows.length + ' 条' + label + '记录保存到本机。请妥善保管导出文件。'));
      openDialog(() => { exportTable(active, rows); ctx.clearDialog(); });
    });
    exportButton.disabled = ctx.stale || !rows.length;
    const importButton = button('导入', () => {
      const fields = dialogStart('导入' + label, '确认追加');
      const pick = el('input');
      pick.type = 'file';
      pick.accept = 'application/json,.json';
      pick.required = true;
      labeled(fields, '选择 JSON 文件', pick, '仅追加新记录。整批校验成功后一次保存，遇到重复标识会取消整批导入。');
      const sample = active === 'users'
        ? { id: crypto.randomUUID(), name: '示例用户', departmentId: '', roleIds: [], enabled: false }
        : { id: 'workshop', name: '示例车间', parentId: '', sort: 10, enabled: true };
      const example = button('下载导入模板', () => exportTable(active + '-template', [sample]), 'link');
      const preview = el('div', 'wb-import');
      const error = el('p', 'error');
      fields.append(example, preview, error);
      let source = null;
      pick.onchange = async () => {
        source = null;
        preview.replaceChildren();
        error.textContent = '';
        const file = pick.files[0];
        if (!file) return;
        if (!file.size || file.size > 512 * 1024) {
          error.textContent = '请选择 512 KiB 以内的非空文件。';
          return;
        }
        try {
          const raw = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
          if (!pick.isConnected || file !== pick.files[0]) return;
          const { rows } = JSON.parse(raw);
          if (!Array.isArray(rows) || !rows.length || rows.length > 256) throw new Error();
          preview.append(el('strong', '', '即将追加 ' + rows.length + ' 条' + label + '记录'));
          for (const row of rows) {
            if (typeof row?.name !== 'string' || typeof row.id !== 'string') throw new Error();
            const detail = active === 'users' ? ' · ' + (row.enabled ? '启用' : '停用') + ' · ' + (row.roleIds?.join('、') || '无角色') : '';
            preview.append(el('p', 'hint', row.name + ' · ' + row.id + detail));
          }
          // 保留原始 JSON，让服务端严格检测重复字段和类型，不能按客户端解析结果覆盖。
          source = raw;
        } catch {
          preview.replaceChildren();
          error.textContent = '文件格式无效，请按模板提供 1 到 256 条 UTF-8 JSON 记录。';
        }
      };
      openDialog(() => {
        if (source === null) {
          error.textContent = '请先选择并检查导入文件。';
          return;
        }
        return request('/imports/' + active, 'POST', source, '已完成' + label + '导入。');
      });
    });
    importButton.disabled = ctx.stale;
    toolbar.append(importButton, exportButton);
  }

  function render(ctx) {
    if (ctx.active === 'home') return dashboard(ctx);
    ctx.heading.append(ctx.button('', ctx.refresh, '', 'refresh', '刷新'));
    if (ctx.active === 'profile') profile(ctx);
    if (ctx.active === 'storage') storage(ctx);
  }

  window.KbWorkbench = Object.freeze({ colors, brand, render, appearance, batch });
})();
