(() => {
  'use strict';

  const api = '/api/v1/system';
  const sections = {
    users: ['用户管理', '用户', '维护用户所属部门和角色。'],
    roles: ['角色管理', '角色', '按角色分配页面和编辑权限。'],
    departments: ['部门管理', '部门', '维护组织层级和部门顺序。'],
    menus: ['菜单管理', '菜单', '组织导航目录和可授权页面。'],
    dictionaries: ['字典管理', '字典', '维护选项的名称、编码和顺序。'],
    settings: ['系统配置', '配置', '设置系统名称、版权信息和默认分页。'],
  };
  const pages = {
    ...sections,
    smsLogs: ['短信日志', '', '导入并查询脱敏的服务商发送记录和回执。'],
    accountPolicy: ['密码与登录配置', '', '设置本机管理密码的有效期、重复限制和失败保护。'],
    analytics: ['分析页', '', '按时间范围查看当前空间的访问趋势、操作结果和资源使用。'],
    clients: ['客户端配置', '', '管理不同类型客户端的登录开关和会话有效期。'],
    tenants: ['租户管理', '', '管理独立空间、管理员、套餐和有效期。'],
    plans: ['租户套餐', '', '配置功能范围和包含管理员的成员上限。'],
    sms: ['短信配置', '', '管理短信服务商、签名、模板和默认配置。'],
    mail: ['邮件配置', '', '管理 SMTP 发件账户、安全连接和默认配置。'],
    home: ['工作台', '', '查看最新消息、常用入口和本机运行情况。'],
    inbox: ['消息中心', '', '查看发给你的站内通知和公告。'],
    files: ['文件管理', '', '管理本机个人文件和回收站。'],
    profile: ['个人中心', '', '维护个人资料，查看部门、角色与授权。'],
    notices: ['通知公告', '', '编辑公告，选择接收人和发布时间。'],
    online: ['在线用户', '', '查看活动会话，可结束其他会话。'],
    logs: ['系统日志', '', '检索本次运行期间的登录和管理操作。'],
    security: ['登录安全', '', '配置会话时限、并发登录和失败保护。'],
    storage: ['存储配置', '', '设置本机文件上传上限与个人配额。'],
    applications: ['应用管理', '', '为本机应用分配只读接口、有效期和访问密钥。'],
    tasks: ['任务管理', '', '配置定时任务，或手动执行一次本机检查。'],
    taskLogs: ['任务日志', '', '查看每次运行结果，停止待执行批次或重试。'],
    generator: ['代码生成', '', '根据表结构配置字段、预览源码并下载项目文件。'],
  };
  const keyPattern = '[a-z][a-z0-9_\\-]{0,31}';
  const userPattern = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}';
  const keyTip = '以小写字母开头，可用小写字母、数字、短横线和下划线，最多 32 位。';
  const sizes = [10, 20, 50].map(size => [String(size), '每页 ' + size + ' 条']);
  const $ = id => document.getElementById(id);
  const dialog = $('editor');
  const mobile = matchMedia('(max-width: 820px)');
  let bearer = '', session = '', rotation = '';
  let pending = null;
  let view = null;
  let active = '';
  let activeMenu = '';
  let submitAction = null;
  let stale = false;
  let page, pageSize, search, status, folded;

  // 注册事件和图标引用均由程序控制，服务端内容始终作为纯文本或表单值处理。
  function el(tag, className = '', text = '') {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== '') element.textContent = text;
    return element;
  }

  function icon(name) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    const use = document.createElementNS(svg.namespaceURI, 'use');
    svg.setAttribute('class', 'icon');
    svg.setAttribute('aria-hidden', 'true');
    use.setAttribute('href', '#' + name);
    svg.append(use);
    return svg;
  }

  function button(text, click, cls = '', glyph = '', label = '') {
    const control = el('button', cls, text);
    control.type = 'button';
    control.addEventListener('click', click);
    if (glyph) control.prepend(icon(glyph));
    if (label) {
      control.setAttribute('aria-label', label);
      control.title = label;
    }
    return control;
  }

  function select(options, value, label) {
    const field = el('select');
    field.setAttribute('aria-label', label);
    for (const [id, name] of options) field.add(new Option(name, id));
    field.value = String(value);
    return field;
  }

  function resetFilters() {
    page = 1;
    pageSize = view?.settings.pageSize || 10;
    search = '';
    status = '';
    folded = new Set();
  }

  function setDrawer(open) {
    $('shell').classList.toggle('open', open);
    $('show-menu').setAttribute('aria-expanded', String(open));
    $('shade').hidden = !open;
    $('content').inert = open;
    if (open) $('hide-menu').focus();
    else if (mobile.matches && !$('shell').hidden) $('show-menu').focus();
  }

  function clearDialog() {
    dialog.close();
    submitAction = null;
    $('fields').replaceChildren();
    $('dialog-title').textContent = '';
    $('editor-error').replaceChildren();
  }

  function dismissDialog() {
    if (pending) return;
    clearDialog();
    if (stale && view) render();
  }

  function signOut(reason = '') {
    pending?.abort();
    pending = null;
    bearer = session = rotation = '';
    view = null;
    KbFiles.reset();
    KbMonitor.reset();
    KbApplications.reset();
    KbTasks.reset();
    KbGenerator.reset();
    KbTenancy.reset();
    KbChannels.reset();
    KbSmsLogs.reset();
    KbAccess.clear();
    $('workspace-name').textContent = '系统管理';
    $('workspace-name').removeAttribute('title');
    KbWorkbench.brand(null);
    $('avatar').className = '';
    active = activeMenu = '';
    stale = false;
    resetFilters();
    clearDialog();
    $('shell').hidden = true;
    setDrawer(false);
    for (const id of ['brand-title', 'avatar', 'display-name', 'navigation', 'copyright', 'heading', 'notice', 'panel']) {
      $(id).replaceChildren();
    }
    $('brand-title').removeAttribute('title');
    document.title = '系统管理';
    $('login').hidden = false;
    $('login-error').textContent = reason;
    if (document.visibilityState !== 'hidden') KbAccess.challenge();
    $('token').value = '';
    setBusy(false);
    $('token').focus();
  }

  function setBusy(busy) {
    $('login-button').disabled = busy;
    $('token').disabled = busy;
    $('login-button').firstChild.textContent = busy ? '登录中…' : '登录';
    $('workspace').inert = busy;
    $('workspace').setAttribute('aria-busy', String(busy));
    $('navigation').inert = busy;
    $('account').disabled = busy;
    $('fields').disabled = busy;
    $('cancel-editor').disabled = busy;
    $('close-editor').disabled = busy;
    $('submit-editor').disabled = busy || stale;
  }

  function notify(text, error = false, reload = false) {
    const area = $('notice');
    area.className = error ? 'error' : '';
    area.replaceChildren(text);
    if (reload) area.append(button('重新读取', refresh, 'link', 'refresh'));
  }

  function reportError(message, reload) {
    if (dialog.open) {
      $('editor-error').replaceChildren(message);
      if (reload) $('editor-error').append(button('放弃更改并刷新', refresh, 'link', 'refresh'));
      $('editor-error').scrollIntoView({ block: 'nearest' });
    } else {
      notify(message, true, reload);
    }
  }

  // 一次只允许一个请求。退出会取消请求并使其回执失效，写入超时或版本冲突后禁止盲重发。
  async function request(path = '', method = 'GET', body, success = '', destination = null, content = false) {
    if (pending || !bearer) return null;
    const login = path === '/login';
    const rotating = path === '/refresh';
    const writing = method !== 'GET' && !login && !rotating && !path.startsWith('/online/');
    if (writing && stale) return null;
    const owner = new AbortController();
    let showPopup = false;
    pending = owner;
    const timeout = setTimeout(() => owner.abort(), 15000);
    setBusy(true);
    $('login-error').textContent = '';
    $('editor-error').replaceChildren();
    $('notice').replaceChildren();
    try {
      const headers = { Authorization: 'Bearer ' + bearer };
      if (rotating) headers['X-System-Refresh'] = rotation;
      else if (!login) headers['X-System-Session'] = session;
      if (writing) headers['If-Match'] = '"' + view.revision + '"';
      if (body !== undefined) headers['Content-Type'] = 'application/json';
      const response = await fetch(api + path, {
        method, headers, body: typeof body === 'string' ? body : JSON.stringify(body), signal: owner.signal,
        redirect: 'error', cache: 'no-store', credentials: 'omit', mode: 'same-origin',
      });
      const result = await response.json().catch(() => null);
      if (owner !== pending) return null;
      if (response.status === 401 || response.status === 403) {
        signOut(result?.message || '访问凭据无效或没有管理权限，请重新登录。');
        if (result?.code === 'PASSWORD_EXPIRED') KbAccess.renew();
        return null;
      }
      if (!response.ok || result?.code !== 'OK') {
        if (!view) {
          signOut(result?.message || '登录失败，请检查服务状态。');
          if (result?.code === 'PASSWORD_EXPIRED' || body?.replacement) KbAccess.renew();
          return null;
        }
        stale = stale || response.status === 412 || (writing && (response.status >= 500 || !result?.code));
        reportError(result?.message || '操作未完成，请检查服务状态。', stale || !writing);
        return null;
      }
      if (content) return result.data;
      const data = result.data;
      if (writing && data?.signedOut && data.revision === view.revision + 1) {
        signOut('修改已保存，当前会话已结束，请重新登录。');
        return null;
      }
      if (login || rotating) {
        session = response.headers.get('X-System-Session');
        rotation = response.headers.get('X-System-Refresh');
        if (!session || !rotation) throw new Error();
        KbAccess.clear();
      }
      if (!data?.settings || !Array.isArray(data.writable) || !Number.isSafeInteger(data.revision)
          || (writing && data.revision !== view.revision + 1)) throw new Error();
      const reset = !view || destination || data.settings.pageSize !== view.settings.pageSize || method === 'POST';
      // 仅调用方能在签发成功后展示一次密钥。页面快照与后续重绘都不保留该字段。
      const { issued, ...snapshot } = data;
      view = snapshot;
      stale = false;
      clearDialog();
      $('login').hidden = true;
      $('shell').hidden = false;
      if (destination) {
        active = destination.key;
        activeMenu = destination.id;
      }
      if (reset) resetFilters();
      render();
      if (destination) window.scrollTo(0, 0);
      if (success) notify(success);
      showPopup = login;
      return issued ? data : null;
    } catch {
      if (owner !== pending) return null;
      if (!view || login || rotating) signOut('无法连接本机管理服务，请稍后重试。');
      else {
        if (writing) stale = true;
        reportError(writing ? '无法确认写入结果，请先刷新核对。' : '读取失败，请检查服务后重试。', true);
      }
    } finally {
      clearTimeout(timeout);
      if (owner === pending) {
        pending = null;
        setBusy(false);
        if (showPopup && view.notices) KbNotices.onLogin(context());
      }
    }
  }

  function logout() {
    if (session && bearer) {
      // 退出时立即丢弃页面数据。若网络中断，服务端仍按登录策略到期清理。
      fetch(api + '/logout', {
        method: 'DELETE', headers: { Authorization: 'Bearer ' + bearer, 'X-System-Session': session },
        credentials: 'omit', redirect: 'error', cache: 'no-store', mode: 'same-origin', keepalive: true,
      }).catch(() => {});
    }
    signOut();
  }

  function refresh() {
    if (pending) return;
    clearDialog();
    request();
  }

  function byParent(rows) {
    const tree = new Map();
    for (const item of rows) {
      if (!tree.has(item.parentId)) tree.set(item.parentId, []);
      tree.get(item.parentId).push(item);
    }
    return tree;
  }

  function navigate(key, id = '@' + key) {
    if (pending || !view) return;
    setDrawer(false);
    // 切页重新获取授权快照。角色已收回时，render 会自动回到一个仍有权的入口。
    request('', 'GET', undefined, '', { key, id });
  }

  const can = action => view.actions.includes(action);

  function context() {
    return {
      active, view, available, can, panel: $('panel'), heading: $('heading'), el, button, field, select, labeled, check,
      dialogStart, openDialog, clearDialog, request, refresh, notify, stale, empty, icon, navigate,
      load: path => request(path, 'GET', undefined, '', null, true),
    };
  }

  function available(key) {
    if (!view) return false;
    if (['plans', 'tenants'].includes(key)) return !!view.tenancy;
    if (['sms', 'mail'].includes(key)) return !!view.channels?.[key];
    if (key === 'accountPolicy') return !!view.account?.policy;
    if (key === 'inbox') return !!view.notices;
    if (key === 'files') return !!view.files;
    if (Object.hasOwn(sections, key)) {
      return view.admin ? view.writable.includes(key) : view.menus.some(menu => menu.target === key);
    }
    if (['profile', 'home'].includes(key)) return true;
    if (!view.admin) return false;
    if (['online', 'logs', 'security', 'clients', 'analytics'].includes(key)) return true;
    return !!view[key === 'taskLogs' ? 'tasks' : key];
  }

  function render() {
    const { settings, displayName, admin } = view;
    const area = view.tenant ? view.tenant.name + ' · ' + view.tenant.planName : '系统管理';
    $('workspace-name').textContent = area;
    $('workspace-name').title = area;
    document.title = area + ' · ' + settings.title;
    $('brand-title').textContent = settings.title;
    $('brand-title').title = settings.title;
    $('display-name').textContent = view.profile.nickname || displayName;
    $('avatar').textContent = Array.from(view.profile.nickname || displayName)[0];
    $('avatar').className = 'tone-' + view.profile.avatar;
    $('copyright').textContent = settings.copyright;
    KbWorkbench.brand(view.branding, view.images);
    const links = [];
    const nav = $('navigation');
    const scrollTop = nav.scrollTop;
    nav.replaceChildren();

    function addPage(container, key, label, id = '@' + key) {
      if (!Object.hasOwn(pages, key) || !available(key)) return;
      const link = button(label, () => navigate(key, id), '', key);
      if (key === 'inbox' && view.notices.unread) {
        const badge = el('span', 'nav-count', view.notices.unread);
        badge.setAttribute('aria-hidden', 'true');
        link.append(badge);
      }
      links.push({ key, id, link, label });
      container.append(link);
    }
    for (const key of ['home', 'analytics', 'inbox', 'files', 'profile']) addPage(nav, key, pages[key][0]);
    if (admin) {
      function group(name, keys) {
        const enabled = keys.filter(available);
        if (!enabled.length) return;
        nav.append(el('div', 'nav-title', name));
        for (const key of enabled) addPage(nav, key, pages[key][0]);
      }
      group('租户中心', ['tenants', 'plans']);
      group('组织与权限', ['users', 'roles', 'departments', 'menus']);
      group('内容与配置', ['notices', 'dictionaries', 'settings', 'storage', 'sms', 'mail']);
      group('开发与调度', ['applications', 'tasks', 'taskLogs', 'generator']);
      group('安全与监控', ['security', 'accountPolicy', 'clients', 'online', 'logs', 'smsLogs']);
    } else {
      const tree = byParent(view.menus);
      if (view.menus.length) nav.append(el('div', 'nav-title', '已授权菜单'));
      function addGroup(container, parent) {
        for (const menu of tree.get(parent) || []) {
          if (!menu.enabled) continue;
          if (menu.target) addPage(container, menu.target, menu.name, menu.id);
          else {
            const details = el('details');
            details.open = true;
            details.append(el('summary', '', menu.name));
            addGroup(details, menu.id);
            container.append(details);
          }
        }
      }
      addGroup(nav, '');
    }

    const current = links.find(entry => entry.id === activeMenu && entry.key === active) || links[0];
    const heading = $('heading');
    const panel = $('panel');
    heading.replaceChildren();
    panel.replaceChildren();
    if (current.key !== active) resetFilters();
    active = current.key;
    activeMenu = current.id;
    panel.dataset.page = active;
    current.link.setAttribute('aria-current', 'page');
    nav.scrollTop = scrollTop;
    const title = el('div');
    title.append(el('h1', '', current.label), el('p', '', pages[active][2]));
    heading.append(title);
    if (stale) reportError('数据已变更，请重新读取后再操作。', true);
    if (active === 'smsLogs') return KbSmsLogs.render(context());
    if (active === 'accountPolicy') return KbAccess.policy(context());
    if (active === 'profile') {
      KbWorkbench.render(context());
      return KbAccess.profile(context());
    }
    if (active === 'analytics') return KbAnalytics.render(context());
    if (active === 'clients') return KbClients.render(context());
    if (['tenants', 'plans'].includes(active)) return KbTenancy.render(context());
    if (['sms', 'mail'].includes(active)) return KbChannels.render(context());
    if (active === 'files') return KbFiles.render(context());
    if (active === 'applications') return KbApplications.render(context());
    if (['tasks', 'taskLogs'].includes(active)) return KbTasks.render(context());
    if (active === 'generator') return KbGenerator.render(context());
    if (['notices', 'inbox'].includes(active)) return KbNotices.render(context());
    if (['security', 'online', 'logs'].includes(active)) return KbMonitor.render(context());
    if (active === 'storage') {
      KbWorkbench.render(context());
      return KbObjectStore.render(context());
    }
    if (active === 'home') return KbWorkbench.render(context());

    const writable = view.writable.includes(active);
    if (!writable) heading.append(el('span', 'status', '只读'));
    if (active === 'settings') {
      renderSettings(panel, writable);
      KbWorkbench.appearance(context(), writable);
    } else renderList(panel, writable);
  }

  function empty(title, detail, action, label) {
    const area = el('div', 'empty');
    area.append(icon('empty'), el('h2', '', title), el('p', '', detail));
    if (action) area.append(button(label, action));
    return area;
  }

  function lookup(collection, id) {
    if (!id) return '未分配';
    return view[collection].find(row => row.id === id)?.name || id;
  }

  function columns(item) {
    switch (active) {
      case 'users': return { 部门: lookup('departments', item.departmentId), 角色: item.roleIds.map(id => lookup('roles', id)).join('、') || '未分配' };
      case 'roles': return { 可查看页面: item.menuIds.map(id => lookup('menus', id)).join('、') || '无', 可编辑页面: item.writeMenuIds.map(id => lookup('menus', id)).join('、') || '无' };
      case 'departments': return { 上级部门: item.parentId ? lookup('departments', item.parentId) : '顶级部门', 排序: item.sort };
      case 'menus': return { 关联页面: item.target ? sections[item.target][0] : '目录', 排序: item.sort };
      case 'dictionaries': return { 字典项: item.items.length + ' 项', 选项: [...item.items].sort((a, b) => a.sort - b.sort).map(entry => entry.label + ' (' + entry.value + ')' + (entry.enabled ? '' : ' · 停用')).join('、') || '暂无选项' };
    }
  }

  function renderList(panel, writable) {
    const rows = view[active];
    const name = sections[active][1];
    const tree = ['departments', 'menus'].includes(active) ? byParent(rows) : null;
    const toolbar = el('div', 'toolbar');
    const inputWrap = el('div', 'input-icon');
    const query = el('input');
    query.type = 'search';
    query.placeholder = '搜索' + name + '名称或标识';
    query.setAttribute('aria-label', query.placeholder);
    query.value = search;
    inputWrap.append(icon('search'), query);
    const filter = select([['', '全部状态'], ['true', '已启用'], ['false', '已停用']], status, '筛选状态');
    const refreshButton = button('', refresh, 'end', 'refresh', '刷新');
    toolbar.append(inputWrap, filter);
    const toggle = button('', () => {
      folded = folded.size ? new Set() : new Set(tree.keys());
      page = 1;
      update();
    });
    if (tree) toolbar.append(toggle);
    if (view.admin && ['users', 'departments', 'roles'].includes(active)) KbWorkbench.batch(context(), toolbar);
    toolbar.append(refreshButton);
    const list = el('div');
    panel.append(toolbar, list);

    if (writable && (active !== 'dictionaries' || can('dictionaries.create'))) {
      const create = button('新增' + name, () => edit(), 'primary', 'plus');
      create.disabled = stale;
      $('heading').append(create);
    }
    function update() {
      const needle = search.trim().toLowerCase();
      const filtered = Boolean(needle || status);
      const results = [];
      const matches = item => (!status || String(item.enabled) === status)
        && [item.id, item.name, ...Object.values(columns(item))].some(value => String(value).toLowerCase().includes(needle));
      function walk(items, depth) {
        for (const item of items) {
          const children = tree?.get(item.id);
          if (matches(item)) results.push({ item, depth: filtered ? 0 : depth, expandable: children && !filtered });
          if (children && (filtered || !folded.has(item.id))) walk(children, depth + 1);
        }
      }
      walk(tree ? tree.get('') || [] : rows, 0);
      toggle.hidden = filtered || !tree || tree.size < 2;
      toggle.textContent = folded.size ? '全部展开' : '全部收起';
      list.replaceChildren();
      if (!results.length) {
        list.append(filtered ? empty('没有匹配的' + name, '调整关键词或状态后再试。', () => {
          query.value = search = filter.value = status = '';
          page = 1;
          update();
        }, '清空筛选') : empty('暂无' + name, writable ? '点击右上方的“新增' + name + '”开始配置。' : '当前没有可显示的记录。'));
        return;
      }
      const pages = Math.ceil(results.length / pageSize);
      page = Math.min(page, pages);
      const scroll = el('div', 'table-scroll');
      const table = el('table');
      table.setAttribute('aria-label', sections[active][0]);
      const head = table.createTHead().insertRow();
      const labels = [name + '名称', ...Object.keys(columns(results[0].item)), '状态'];
      if (writable) labels.push('操作');
      for (const label of labels) {
        const th = el('th', label === '操作' ? 'actions-col' : '', label);
        th.scope = 'col';
        head.append(th);
      }
      const body = table.createTBody();
      for (const { item, depth, expandable } of results.slice((page - 1) * pageSize, page * pageSize)) {
        const row = body.insertRow();
        const title = el('div', 'row-title');
        for (let i = 0; i < Math.min(depth, 4); i++) title.append(el('span', 'indent'));
        if (expandable) {
          const closed = folded.has(item.id);
          const expand = button('', () => {
            if (closed) folded.delete(item.id);
            else folded.add(item.id);
            update();
          }, 'plain', closed ? 'right' : 'down', (closed ? '展开' : '收起') + item.name);
          expand.setAttribute('aria-expanded', String(!closed));
          title.append(expand);
        }
        const identity = el('div', '', item.name);
        identity.append(el('span', 'subtext code', item.id));
        title.append(identity);
        row.insertCell().append(title);
        for (const [label, value] of Object.entries(columns(item))) {
          const td = row.insertCell();
          td.dataset.label = label;
          if (active === 'dictionaries' && label === '选项' && item.items.length) {
            for (const entry of [...item.items].sort((a, b) => a.sort - b.sort)) {
              const tag = el('span', 'tag tone-' + (entry.enabled ? entry.color : 'gray'),
                entry.label + ' · ' + entry.value + (entry.enabled ? '' : '（停用）'));
              td.append(tag);
            }
          } else td.append(el('span', '', String(value)));
        }
        const state = row.insertCell();
        state.dataset.label = '状态';
        state.append(el('span', item.enabled ? 'status on' : 'status', item.enabled ? '已启用' : '已停用'));
        if (writable) {
          const cell = row.insertCell();
          cell.className = 'actions-col';
          const actions = el('div', 'actions');
          const modify = button('编辑', () => edit(item), 'link');
          const remove = button('删除', () => confirmRemoval(item), 'link remove');
          modify.disabled = remove.disabled = stale;
          if (active !== 'dictionaries' || can('dictionaries.edit')) actions.append(modify);
          if (active === 'users' && view.admin) actions.append(KbAccess.resetButton(context(), item));
          if (active !== 'dictionaries' || can('dictionaries.delete')) actions.append(remove);
          cell.append(actions);
        }
      }
      scroll.append(table);
      const pager = el('div', 'pager');
      const perPage = select(sizes, pageSize, '每页条数');
      perPage.addEventListener('change', () => { pageSize = Number(perPage.value); page = 1; update(); });
      const prev = button('', () => { page--; update(); }, '', 'left', '上一页');
      const next = button('', () => { page++; update(); }, '', 'right', '下一页');
      prev.disabled = page === 1;
      next.disabled = page === pages;
      pager.append(el('span', 'total', '共 ' + results.length + ' 条'), perPage, prev, el('span', '', page + ' / ' + pages), next);
      list.append(scroll, pager);
    }
    query.addEventListener('input', () => { search = query.value; page = 1; update(); });
    filter.addEventListener('change', () => { status = filter.value; page = 1; update(); });
    update();
  }

  function labeled(parent, label, input, hint = '') {
    const wrapper = el('label', 'field', label);
    input.setAttribute('aria-label', label);
    wrapper.append(input);
    if (hint) wrapper.append(el('span', 'hint', hint));
    parent.append(wrapper);
    return input;
  }

  function field(parent, label, value, options = {}, hint = '') {
    const input = el('input');
    Object.assign(input, { type: 'text', required: true, value: value ?? '', maxLength: 48 }, options);
    return labeled(parent, label, input, hint);
  }

  function numberField(parent, value) {
    return field(parent, '排序', value ?? 10, { type: 'number', min: 0, max: 9999, step: 1 });
  }

  function check(parent, name, selected) {
    const label = el('label', 'check');
    const input = el('input');
    input.type = 'checkbox';
    input.checked = selected;
    label.append(input, el('span', '', name));
    parent.append(label);
    return input;
  }

  function dialogStart(title, action, danger = false) {
    clearDialog();
    $('dialog-title').textContent = title;
    $('submit-editor').textContent = action;
    $('submit-editor').className = danger ? 'danger' : 'primary';
    return $('fields');
  }

  function openDialog(onSubmit) {
    submitAction = onSubmit;
    dialog.showModal();
    const first = $('fields').querySelector('input:not([readonly]),select');
    (first || $('cancel-editor')).focus();
    dialog.querySelector('.dialog-body').scrollTop = 0;
  }

  function confirmRemoval(item) {
    if (stale || pending) return;
    const title = item ? '删除' + sections[active][1] : '恢复默认配置';
    const fields = dialogStart(title, item ? '确认删除' : '确认恢复', true);
    fields.append(el('p', 'confirm', item ? '要删除“' + item.name + '”吗？删除后无法恢复。'
      : '系统名称、版权信息和每页条数都将恢复为默认值，当前修改会丢失。'));
    if (item && active === 'users') {
      fields.append(el('p', 'hint', '个人资料、全部私有文件（含回收站）和消息记录会一并清除。临时限制访问请改用停用。'));
    }
    const path = item ? '/' + active + '/' + encodeURIComponent(item.id) : '/settings';
    openDialog(() => request(path, 'DELETE', undefined, item ? '已删除' + sections[active][1] + '。' : '已恢复默认配置。'));
  }

  function userFields(fields, row) {
    const options = [['', '未分配'], ...view.departments.map(item => [item.id, caption(item)])];
    const department = labeled(fields, '所属部门', select(options, row?.departmentId || '', '所属部门'));
    const group = el('section');
    group.append(el('div', 'section-head', '分配角色'));
    const choices = el('div', 'choices');
    const roles = view.roles.map(role => [role.id, check(choices, caption(role), row?.roleIds.includes(role.id) || false)]);
    if (roles.length) group.append(choices);
    else group.append(el('p', 'hint', '暂无角色，可在角色管理中新增。'));
    fields.append(group);
    return () => ({
      departmentId: department.value,
      roleIds: roles.filter(([, input]) => input.checked).map(([id]) => id),
    });
  }

  function caption(row) {
    return row.name + (row.enabled ? '' : '（已停用）');
  }

  function roleFields(fields, row) {
    const group = el('section');
    group.append(el('div', 'section-head', '页面权限'));
    const list = el('div', 'permission-box');
    const ids = [];
    const tree = byParent(view.menus);
    function addChildren(parent, prefix) {
      for (const menu of tree.get(parent) || []) {
        if (!menu.target) {
          addChildren(menu.id, prefix + caption(menu) + ' / ');
          continue;
        }
        const line = el('div', 'permissions');
        const read = check(line, prefix + caption(menu), row?.menuIds.includes(menu.id) || false);
        let write = null;
        if (['settings', 'dictionaries'].includes(menu.target)) {
          write = check(line, '允许编辑', row?.writeMenuIds.includes(menu.id) || false);
          write.setAttribute('aria-label', '允许编辑' + menu.name);
          write.disabled = !read.checked;
          read.addEventListener('change', () => {
            write.disabled = !read.checked;
            if (!read.checked) write.checked = false;
          });
        }
        ids.push({ id: menu.id, target: menu.target, read, write });
        list.append(line);
      }
    }
    addChildren('', '');
    if (ids.length) group.append(list, el('p', 'hint', '勾选页面授予查看权限。字典和系统配置可单独授权编辑。'));
    else group.append(el('p', 'hint', '暂无可分配页面，请先在菜单管理中添加页面。'));
    fields.append(group);
    const access = KbAccess.role(context(), fields, row, ids);
    return () => ({
      access: access(),
      menuIds: ids.filter(entry => entry.read.checked).map(entry => entry.id),
      writeMenuIds: ids.filter(entry => entry.read.checked && entry.write?.checked).map(entry => entry.id),
    });
  }

  function treeFields(fields, row) {
    const tree = byParent(view[active]);
    const isMenu = active === 'menus';
    const options = [['', isMenu ? '顶级菜单' : '顶级部门']];
    // 编辑时跳过自身整棵子树，菜单只允许放在目录中。
    function addChildren(parentId, prefix) {
      for (const item of tree.get(parentId) || []) {
        if (item.id === row?.id || item.target) continue;
        const path = prefix + caption(item);
        options.push([item.id, path]);
        addChildren(item.id, path + ' / ');
      }
    }
    addChildren('', '');
    const parent = labeled(fields, isMenu ? '上级目录' : '上级部门', select(options, row?.parentId || '', '上级'));
    let target;
    if (isMenu) {
      const pages = [['', '目录'], ...Object.entries(sections).map(([id, [title]]) => [id, title])];
      target = labeled(fields, '关联页面', select(pages, row?.target || '', '关联页面'), '选择目录可继续添加下级菜单。');
    }
    const sort = numberField(fields, row?.sort);
    return () => ({ parentId: parent.value, sort: sort.valueAsNumber, ...(isMenu ? { target: target.value } : {}) });
  }

  function dictionaryFields(fields, row) {
    const group = el('section');
    const header = el('div', 'section-head', '字典项');
    const items = el('div');
    const readers = new Map();
    const add = button('添加选项', () => append(), 'link', 'plus');
    header.append(add);
    group.append(header, items, el('p', 'hint', '编码在同一字典内不能重复。' + keyTip));
    fields.append(group);
    function append(entry) {
      const box = el('div', 'entry');
      const grid = el('div', 'group');
      const label = field(grid, '选项名称', entry?.label);
      const value = field(grid, '选项编码', entry?.value, { pattern: keyPattern, title: keyTip, maxLength: 32 });
      const color = labeled(grid, '标签颜色', select(KbWorkbench.colors, entry?.color ?? 'blue', '标签颜色'));
      const sort = numberField(grid, entry?.sort ?? (readers.size + 1) * 10);
      const actions = el('div', 'actions');
      const enabled = check(actions, '启用选项', entry?.enabled ?? true);
      actions.append(button('移除选项', () => {
        box.remove();
        readers.delete(box);
        add.disabled = false;
      }, 'link remove'));
      box.append(grid, actions);
      readers.set(box, () => ({ label: label.value.trim(), value: value.value, color: color.value, sort: sort.valueAsNumber, enabled: enabled.checked }));
      items.append(box);
      add.disabled = readers.size >= 100;
      if (!entry) label.focus();
    }
    row?.items.forEach(append);
    return () => ({ items: [...readers.values()].map(read => read()) });
  }

  function edit(row) {
    if (stale || pending || !view.writable.includes(active)) return;
    const kind = sections[active][1];
    const fields = dialogStart((row ? '编辑' : '新增') + kind, '保存');
    const user = active === 'users';
    const hint = user ? '填写开发登记中的小写 UUID。本机管理员无需添加。' : keyTip;
    const id = field(fields, user ? '用户标识' : kind + '标识', row?.id, {
      pattern: user ? userPattern : keyPattern, maxLength: user ? 36 : 32,
      readOnly: Boolean(row), title: hint,
    }, row ? '创建后不可修改。' : hint);
    const name = field(fields, user ? '用户姓名' : kind + '名称', row?.name);
    const extra = {
      users: userFields, roles: roleFields, departments: treeFields,
      menus: treeFields, dictionaries: dictionaryFields,
    }[active](fields, row);
    const enabled = check(fields, '启用' + kind, row?.enabled ?? true);
    const path = '/' + active + (row ? '/' + encodeURIComponent(row.id) : '');
    openDialog(() => request(path, row ? 'PUT' : 'POST', {
      id: id.value, name: name.value.trim(), ...extra(), enabled: enabled.checked,
    }, '已保存' + kind + '。'));
  }

  function renderSettings(panel, writable) {
    const { settings } = view;
    $('heading').append(button('', refresh, '', 'refresh', '刷新'));
    const form = el('form');
    form.id = 'settings-form';
    form.method = 'post';
    form.autocomplete = 'off';
    const fields = el('fieldset');
    const title = field(fields, '系统名称', settings.title);
    const copyright = field(fields, '版权信息', settings.copyright, { required: false, maxLength: 100, placeholder: '选填' });
    const size = labeled(fields, '默认每页条数', select(sizes, settings.pageSize, '默认每页条数'));
    fields.disabled = !can('settings.edit') || stale;
    form.append(fields);
    if (writable) {
      const actions = el('footer');
      const save = el('button', 'primary', '保存配置');
      save.type = 'submit';
      const restore = button('恢复默认配置', () => confirmRemoval());
      save.disabled = restore.disabled = stale;
      if (can('settings.edit')) actions.append(save);
      if (can('settings.reset')) actions.append(restore);
      form.append(actions);
    }
    form.addEventListener('submit', event => {
      event.preventDefault();
      if (!can('settings.edit') || stale || pending) return;
      request('/settings', 'PUT', {
        title: title.value.trim(), copyright: copyright.value.trim(), pageSize: Number(size.value),
      }, '已保存系统配置。');
    });
    panel.append(form);
  }

  $('login-form').addEventListener('submit', event => {
    event.preventDefault();
    if (pending) return;
    bearer = $('token').value.trim().replace(/^Bearer\s+/i, '');
    $('token').value = '';
    if (!bearer) signOut('请输入访问凭据。');
    else request('/login', 'POST', KbAccess.login());
  });
  KbAccess.challenge();
  $('logout').addEventListener('click', logout);
  $('account').addEventListener('click', () => navigate('profile'));
  $('edit-form').addEventListener('submit', event => {
    event.preventDefault();
    if (!pending && !stale && dialog.open) submitAction?.();
  });
  $('close-editor').addEventListener('click', dismissDialog);
  $('cancel-editor').addEventListener('click', dismissDialog);
  dialog.addEventListener('cancel', event => {
    event.preventDefault();
    dismissDialog();
  });
  $('show-menu').addEventListener('click', () => setDrawer(true));
  $('hide-menu').addEventListener('click', () => setDrawer(false));
  $('shade').addEventListener('click', () => setDrawer(false));
  mobile.addEventListener('change', () => setDrawer(false));
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && $('shell').classList.contains('open')) setDrawer(false);
  });
  window.addEventListener('pagehide', logout);
})();
