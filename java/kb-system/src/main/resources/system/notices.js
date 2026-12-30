(() => {
  'use strict';

  const dateFormat = new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
  });

  function phase(row) {
    if (!row.published) return '草稿';
    return Date.parse(row.publishAt) > Date.now() ? '待发布' : '已发布';
  }

  function timeLabel(instant) {
    return instant ? dateFormat.format(new Date(instant)) : '未设置';
  }

  // 浏览器只负责本地时区输入和展示。是否投递由服务端按当前时间和接收人判定。
  function localTime(instant) {
    if (!instant) return '';
    const date = new Date(instant);
    return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  }

  function formData(row, changes) {
    const { title, content, allUsers, userIds, published, publishAt, pinned, popup } = row;
    return { title, content, allUsers, userIds, published, publishAt, pinned, popup, ...changes };
  }

  function manage(ctx, row) {
    const { el, field, labeled, select, check, view, dialogStart, openDialog, request } = ctx;
    const form = dialogStart(row ? '编辑公告' : '新增公告', '保存');
    const title = field(form, '公告标题', row?.title, { maxLength: 100, placeholder: '输入标题，最多 100 字' });
    const content = el('textarea', 'notice-content');
    content.required = true;
    content.maxLength = 4000;
    content.rows = 6;
    content.placeholder = '输入纯文本，最多 4000 字';
    content.value = row?.content || '';
    labeled(form, '公告正文', content);

    const audience = select([['all', '全部用户'], ['chosen', '指定用户']],
      row && !row.allUsers ? 'chosen' : 'all', '接收范围');
    labeled(form, '接收范围', audience);
    const people = el('div', 'notice-people');
    const recipients = view.users.map(user => {
      const label = user.name + (user.enabled ? '' : '（已停用）') + ' · ' + user.id;
      return { id: user.id, control: check(people, label, row?.userIds.includes(user.id) || false) };
    });
    if (!recipients.length) people.append(el('p', 'hint', '请先在用户管理中添加接收人。'));
    form.append(people);
    const syncPeople = () => { people.hidden = audience.value === 'all'; };
    syncPeople();
    audience.addEventListener('change', syncPeople);

    const previous = row ? phase(row) : '草稿';
    const mode = select([['draft', '保存草稿'], ['now', '立即发布'], ['later', '定时发布']],
      previous === '草稿' ? 'draft' : previous === '待发布' ? 'later' : 'now', '发布方式');
    labeled(form, '发布方式', mode);
    const planned = field(form, '发布时间', '', { type: 'datetime-local', required: false }, '使用当前设备的本地时间。');
    const original = localTime(row?.publishAt);
    planned.value = original;
    const syncTime = () => {
      planned.parentElement.hidden = mode.value !== 'later';
      planned.required = mode.value === 'later';
      planned.disabled = !planned.required;
      planned.setCustomValidity('');
    };
    syncTime();
    mode.addEventListener('change', syncTime);
    planned.addEventListener('input', () => planned.setCustomValidity(''));
    const options = el('div', 'notice-options');
    const pinned = check(options, '置顶', row?.pinned || false);
    const popup = check(options, '登录时弹窗提醒', row?.popup || false);
    form.append(options);

    openDialog(() => {
      const allUsers = audience.value === 'all';
      const userIds = allUsers ? [] : recipients.filter(item => item.control.checked).map(item => item.id);
      let publishAt = '';
      // 保留原来的精确时刻，修改置顶时不会因浏览器只显示到分钟而误清已读状态。
      if (mode.value === 'later') {
        const instant = new Date(planned.value);
        if (Number.isNaN(instant.getTime()) || instant.getTime() <= Date.now()) {
          planned.setCustomValidity('定时发布请选择未来时间。');
          planned.reportValidity();
          return;
        }
        publishAt = planned.value === original ? row.publishAt : instant.toISOString();
      } else if (mode.value === 'now' && previous === '已发布') publishAt = row.publishAt;
      const input = {
        title: title.value.trim(), content: content.value.trim(), allUsers, userIds,
        published: mode.value !== 'draft', publishAt, pinned: pinned.checked, popup: popup.checked,
      };
      request(row ? '/notices/' + row.id : '/notices', row ? 'PUT' : 'POST', input,
        { draft: '已保存草稿。', now: '公告已发布。', later: '已设置定时发布。' }[mode.value]);
    });
  }

  function markRead(ctx, id) {
    ctx.request('/inbox' + (id ? '/' + id : ''), 'PUT', {}, id ? '消息已读。' : '全部消息已读。');
  }

  function detail(ctx, row, admin, count = 0) {
    const { el, dialogStart, openDialog, clearDialog } = ctx;
    const mark = !admin && !row.read && !ctx.stale;
    const form = dialogStart(count ? '登录提醒' : '公告详情', mark ? '标记已读' : '关闭');
    form.append(el('h2', '', row.title));
    const summary = admin ? phase(row) : (row.read ? '已读' : '未读');
    form.append(el('p', 'hint', summary + ' · ' + timeLabel(row.publishAt)));
    form.append(el('article', 'notice-article', row.content));
    if (count > 1) form.append(el('p', 'hint', '还有 ' + (count - 1) + ' 条未读提醒，请前往消息中心查看。'));
    openDialog(() => mark ? markRead(ctx, row.id) : clearDialog());
  }

  function confirm(ctx, row, admin, remove) {
    const { el, dialogStart, openDialog, request } = ctx;
    const action = remove ? '删除' : row.published ? '撤回' : '发布';
    const form = dialogStart(action + (admin ? '公告' : '消息'), '确认' + action, action !== '发布');
    const audience = !admin || row.allUsers ? '全部用户' : row.userIds.length + ' 名指定用户';
    const explanation = !admin ? '只从你的消息中心移除。'
      : remove ? '同时删除所有收件人的消息和阅读记录，此操作不可恢复。'
      : row.published ? '消息将从收件箱撤回，公告保留为草稿。' : '现在发送给' + audience + '。';
    form.append(el('strong', '', row.title), el('p', 'confirm', explanation));
    const path = (admin ? '/notices/' : '/inbox/') + row.id;
    openDialog(() => {
      if (remove) request(path, 'DELETE', undefined, '已删除。');
      else request(path, 'PUT', formData(row, { published: !row.published, publishAt: '' }), '已' + action + '公告。');
    });
  }

  function render(ctx) {
    const { view, el, panel, heading, button, select, icon, empty, refresh, stale } = ctx;
    const admin = ctx.active === 'notices' && view.admin;
    const rows = admin ? view.notices.notices : view.notices.inbox;
    const size = view.settings.pageSize;
    let page = 1;
    const primary = admin ? button('新增公告', () => manage(ctx), 'primary', 'plus')
      : button('全部已读', () => markRead(ctx), 'primary');
    primary.disabled = stale || (!admin && !view.notices.unread);
    heading.append(primary);

    const toolbar = el('div', 'toolbar');
    const search = el('input');
    search.type = 'search';
    search.placeholder = '搜索标题或正文';
    search.setAttribute('aria-label', search.placeholder);
    const wrap = el('div', 'input-icon');
    wrap.append(icon('search'), search);
    const states = admin ? ['草稿', '待发布', '已发布'] : ['未读', '已读'];
    const status = select([['', '全部状态'], ...states.map(name => [name, name])], '', '筛选状态');
    toolbar.append(wrap, status);
    if (!admin) toolbar.append(el('span', 'hint', view.notices.unread + ' 条未读'));
    toolbar.append(button('', refresh, 'end', 'refresh', '刷新'));
    const list = el('div', 'notice-list');
    panel.append(toolbar, list);

    function rowNode(row) {
      const article = el('article', 'notice-line');
      const text = el('div', 'notice-summary');
      const title = button(row.title, () => detail(ctx, row, admin), 'plain notice-title');
      const info = el('div', 'notice-info');
      if (row.pinned) info.append(el('span', 'notice-pin', '置顶'));
      const label = admin ? phase(row) : row.read ? '已读' : '未读';
      info.append(el('span', label === '未读' || label === '已发布' ? 'status on' : 'status', label));
      if (admin) {
        info.append(el('span', '', row.allUsers ? '全部用户' : '指定 ' + row.userIds.length + ' 人'));
        if (row.popup) info.append(el('span', '', '登录弹窗'));
      }
      if (row.publishAt) info.append(el('span', '', timeLabel(row.publishAt)));
      text.append(title, info);
      const actions = el('div', 'actions');
      if (admin) {
        actions.append(button('编辑', () => manage(ctx, row), 'link'));
        const publish = button(row.published ? '撤回' : '发布', () => confirm(ctx, row, true, false), 'link');
        if (!row.allUsers && row.userIds.length === 0) {
          publish.disabled = true;
          publish.title = '原接收人已移除，请编辑公告重新选择。';
        }
        actions.append(publish);
      } else if (!row.read) actions.append(button('标记已读', () => markRead(ctx, row.id), 'link'));
      actions.append(button('删除', () => confirm(ctx, row, admin, true), 'link remove'));
      if (stale) for (const action of actions.children) action.disabled = true;
      article.append(text, actions);
      return article;
    }

    function update() {
      const needle = search.value.trim().toLowerCase();
      const filtered = rows.filter(row => {
        const state = admin ? phase(row) : row.read ? '已读' : '未读';
        return (!status.value || state === status.value)
          && (row.title.toLowerCase().includes(needle) || row.content.toLowerCase().includes(needle));
      });
      list.replaceChildren();
      if (!filtered.length) {
        if (rows.length) list.append(empty('没有匹配的记录', '调整关键词或筛选状态后再试。', () => {
          search.value = status.value = '';
          update();
        }, '清空筛选'));
        else list.append(empty(admin ? '暂无公告' : '暂无消息',
          admin ? '新增公告后，可以保存草稿或指定发布时间。' : '已发布给你的公告会显示在这里。'));
        return;
      }
      const pages = Math.ceil(filtered.length / size);
      for (const row of filtered.slice((page - 1) * size, page * size)) list.append(rowNode(row));
      const pager = el('div', 'pager');
      const prev = button('', () => { page--; update(); }, '', 'left', '上一页');
      const next = button('', () => { page++; update(); }, '', 'right', '下一页');
      prev.disabled = page === 1;
      next.disabled = page === pages;
      pager.append(el('span', 'total', '共 ' + filtered.length + ' 条'), prev, el('span', '', page + ' / ' + pages), next);
      list.append(pager);
    }
    search.addEventListener('input', () => { page = 1; update(); });
    status.addEventListener('change', () => { page = 1; update(); });
    update();
  }

  function onLogin(ctx) {
    const alerts = ctx.view.notices.inbox.filter(row => row.popup && !row.read);
    if (alerts.length) detail(ctx, alerts[0], false, alerts.length);
  }

  window.KbNotices = { render, onLogin };
})();
