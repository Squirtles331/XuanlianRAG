(() => {
  'use strict';

  const types = { BIGINT: 'Long', INTEGER: 'Integer', VARCHAR: 'String (255)', TEXT: 'String',
    BOOLEAN: 'Boolean', DECIMAL: 'BigDecimal (18,4)', TIMESTAMP: 'LocalDateTime' };
  const primary = { name: 'id', property: 'id', type: 'BIGINT', nullable: false };
  const samples = [
    { name: '设备台账', table: 'asset_device', className: 'Device', columns: [
      primary, { name: 'device_name', property: 'deviceName', type: 'VARCHAR', nullable: false },
      { name: 'enabled', property: 'enabled', type: 'BOOLEAN', nullable: false },
      { name: 'checked_at', property: 'checkedAt', type: 'TIMESTAMP', nullable: true },
    ] },
    { name: '备件库存', table: 'stock_part', className: 'Part', columns: [
      primary, { name: 'part_code', property: 'partCode', type: 'VARCHAR', nullable: false },
      { name: 'quantity', property: 'quantity', type: 'INTEGER', nullable: false },
      { name: 'unit_price', property: 'unitPrice', type: 'DECIMAL', nullable: true },
    ] },
    { name: '', table: '', className: '', columns: [
      primary, { name: '', property: '', type: 'VARCHAR', nullable: false },
    ] },
  ];
  const downloads = new Set();
  function reset() {
    for (const url of downloads) URL.revokeObjectURL(url);
    downloads.clear();
  }

  function camel(name) {
    return name.replace(/_([a-z0-9])/g, (_, next) => next.toUpperCase());
  }

  function structure(table, columns) {
    return JSON.stringify({ table, columns: columns.map(({ name, type, nullable }) => ({ name, type, nullable })) }, null, 2);
  }

  // 仅接收结构元数据。离线 JSON 的其他键、默认值表达式和 SQL 片段均不参与生成。
  function synchronize(value, previous) {
    const data = JSON.parse(value);
    const validName = name => typeof name === 'string' && name.length <= 48 && /^[a-z][a-z0-9]*(_[a-z0-9]+)*$/.test(name);
    const hasKeys = (obj, keys) => obj && Object.keys(obj).sort().join(',') === keys;
    if (!hasKeys(data, 'columns,table') || !validName(data.table) || !Array.isArray(data.columns)
        || data.columns.length < 2 || data.columns.length > 32) throw new Error();
    const mapped = new Map(previous.map(col => [col.name, col.property]));
    const seen = new Set();
    const columns = data.columns.map((col, i) => {
      if (!hasKeys(col, 'name,nullable,type') || !validName(col.name) || seen.has(col.name)
          || typeof col.type !== 'string' || !Object.hasOwn(types, col.type) || typeof col.nullable !== 'boolean'
          || (!i && (col.name !== 'id' || col.type !== 'BIGINT' || col.nullable))) throw new Error();
      seen.add(col.name);
      return { ...col, property: mapped.get(col.name) || camel(col.name) };
    });
    return { table: data.table, columns };
  }

  function edit(ctx, plan) {
    const { el, field, labeled, check, button, select, dialogStart, openDialog, request } = ctx;
    const fields = dialogStart(plan ? '编辑方案' : '新增方案', '保存方案');
    const root = el('div', 'cg-editor');
    fields.append(root);
    const initial = plan || samples[0];
    const settings = el('div', 'cg-settings');
    const name = field(settings, '方案名称', initial.name);
    const table = field(settings, '表名', initial.table);
    const packageName = field(settings, 'Java 包名', initial.packageName || 'com.example.asset', { maxLength: 90 });
    const className = field(settings, '实体类名', initial.className, { maxLength: 40 });
    const options = el('div', 'cg-options');
    const client = check(options, '生成 Vue 3 页面与 TypeScript 客户端', initial.client ?? true);
    options.append(el('span', 'hint', 'Java 17 · Spring Web · PostgreSQL'));
    const head = el('div', 'section-head');
    const list = el('div', 'cg-fields');
    const json = el('textarea', 'cg-json');
    json.spellcheck = false;
    json.maxLength = 16384;
    json.rows = 7;
    const message = el('p', 'hint');
    message.setAttribute('role', 'status');
    let readers = [];
    const read = () => readers.map(reader => reader());
    const add = button('添加字段', () => {
      renderColumns([...read(), { name: '', property: '', type: 'VARCHAR', nullable: false }]);
      list.lastElementChild.querySelector('input').focus();
    }, '', 'plus');
    head.append(el('strong', '', '字段绑定'), add);

    function renderColumns(columns) {
      list.replaceChildren();
      add.disabled = columns.length >= 32;
      readers = columns.map((col, i) => {
        const row = el('div', 'cg-field');
        const label = '字段 ' + (i + 1) + ' ';
        const column = field(row, '列名', col.name, { readOnly: !i });
        const property = field(row, '属性名', col.property, { readOnly: !i });
        const type = select(Object.entries(types).map(([key, java]) => [key, key + ' → ' + java]), col.type, label + '类型');
        labeled(row, '列类型与 Java 类型', type);
        type.disabled = !i;
        const nullable = check(row, '可空', col.nullable);
        nullable.disabled = !i;
        for (const [control, text] of [[column, '列名'], [property, '属性名'], [type, '类型'], [nullable, '可空']]) {
          control.setAttribute('aria-label', label + text);
        }
        let auto = !property.value || property.value === camel(column.value);
        column.oninput = () => { if (auto) property.value = camel(column.value.trim()); };
        property.oninput = () => { auto = !property.value; };
        if (i) {
          const remove = button('移除', () => renderColumns(read().filter((_, index) => index !== i)), 'link remove');
          remove.disabled = columns.length === 2;
          row.append(remove);
        } else row.append(el('span', 'status on', '主键'));
        list.append(row);
        return () => ({ name: column.value.trim(), property: property.value.trim(), type: type.value, nullable: nullable.checked });
      });
    }

    if (!plan) {
      const source = el('div', 'cg-options');
      const selection = select(samples.map((s, i) => [String(i), s.name || '手工定义']), '0', '本地样例');
      source.append(selection, button('应用样例', () => {
        const item = samples[Number(selection.value)];
        name.value = item.name;
        table.value = item.table;
        className.value = item.className;
        renderColumns(item.columns);
        json.value = structure(item.table, item.columns);
        message.textContent = '';
      }));
      root.append(source);
    }
    root.append(settings, options, head, list);
    renderColumns(initial.columns);
    json.value = structure(initial.table, initial.columns);
    labeled(root, '表结构 JSON', json, '可直接修改示例，或粘贴 java/scripts/Export-KbTable.sql 导出的离线 JSON。同步后保留同名列的属性绑定，移除缺失列。保存方案后生效。');
    const actions = el('div', 'cg-options');
    actions.append(button('同步结构', () => {
      try {
        const before = read();
        const result = synchronize(json.value, before);
        const kept = result.columns.filter(col => before.some(old => old.name === col.name)).length;
        renderColumns(result.columns);
        table.value = result.table;
        message.className = 'hint';
        message.textContent = '已同步 ' + result.columns.length + ' 列，新增 ' + (result.columns.length - kept)
          + ' 列，移除 ' + (before.length - kept) + ' 列。';
      } catch {
        message.className = 'error';
        message.textContent = '请参照样例核对表名与列定义，共 2 至 32 列，首列须为不可空的 id BIGINT。';
      }
    }), button('从字段填入', () => {
      json.value = structure(table.value.trim(), read());
      message.textContent = '';
    }), message);
    root.append(actions);
    openDialog(() => request(plan ? '/generator/' + plan.id : '/generator', plan ? 'PUT' : 'POST', {
      name: name.value.trim(), table: table.value.trim(), packageName: packageName.value.trim(),
      className: className.value.trim(), client: client.checked, columns: read(),
    }, '已保存生成方案。'));
  }

  async function download(ctx, plan, row) {
    const data = await ctx.load('/generator/' + plan.id + '/archive');
    if (!data || !row.isConnected) return;
    const bytes = Uint8Array.from(atob(data.content), c => c.charCodeAt(0));
    const link = ctx.el('a');
    link.download = data.name;
    const url = URL.createObjectURL(new Blob([bytes], { type: 'application/zip' }));
    downloads.add(url);
    link.href = url;
    link.click();
    setTimeout(() => { URL.revokeObjectURL(url); downloads.delete(url); }, 2000);
  }

  async function preview(ctx, plan, row) {
    const data = await ctx.load('/generator/' + plan.id + '/preview');
    if (!data || !row.isConnected) return;
    const body = ctx.dialogStart('代码预览', '下载 ZIP');
    const wrap = ctx.el('div', 'cg-preview');
    const file = ctx.select(data.files.map((entry, i) => [String(i), entry.path]), '0', '预览文件');
    const code = ctx.el('pre', '', data.files[0].content);
    code.tabIndex = 0;
    file.onchange = () => { code.textContent = data.files[Number(file.value)].content; code.scrollTo(0, 0); };
    ctx.labeled(wrap, '预览文件', file);
    wrap.append(code);
    body.append(wrap);
    ctx.openDialog(() => { ctx.clearDialog(); download(ctx, plan, row); });
  }

  function render(ctx) {
    const { el, view, button, panel, heading, refresh, empty } = ctx;
    if (!view.admin || !view.generator) return;
    const plans = view.generator.plans;
    const create = button('新增方案', () => edit(ctx), 'primary', 'plus');
    create.disabled = ctx.stale || plans.length >= 32;
    heading.append(create);
    const toolbar = el('div', 'toolbar');
    toolbar.append(el('strong', '', '本机方案 ' + plans.length + ' / 32'),
      el('span', 'hint', '离线定义表结构，仅预览和下载，不连接数据库。'), button('', refresh, 'end', 'refresh', '刷新'));
    panel.append(toolbar);
    for (const plan of plans) {
      const row = el('article', 'cg-row');
      const text = el('div');
      text.append(el('strong', 'row-title', plan.name), el('span', 'code', plan.table + ' → ' + plan.className),
        el('p', 'hint', plan.columns.length + ' 个字段 · Java + SQL' + (plan.client ? ' + Vue 3 + TypeScript' : '')));
      const actions = el('div', 'actions');
      actions.append(button('预览', () => preview(ctx, plan, row), 'link'),
        button('下载 ZIP', () => download(ctx, plan, row), 'link'),
        button('编辑', () => edit(ctx, plan), 'link'), button('删除', () => {
          const fields = ctx.dialogStart('删除方案', '确认删除', true);
          fields.append(el('p', 'confirm', '确认删除“' + plan.name + '”的生成配置？已下载的文件不受影响。'));
          ctx.openDialog(() => ctx.request('/generator/' + plan.id, 'DELETE', undefined, '已删除生成方案。'));
        }, 'link remove'));
      if (ctx.stale) for (const control of actions.children) control.disabled = true;
      row.append(text, actions);
      panel.append(row);
    }
    if (!plans.length) panel.append(empty('暂无生成方案', '点击新增方案，使用本地样例、手工添加字段或同步离线 JSON。'));
  }

  window.KbGenerator = { render, reset };
})();
