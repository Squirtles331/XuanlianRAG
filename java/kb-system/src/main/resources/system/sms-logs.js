(() => {
  'use strict';

  const providers = { ALIYUN: '阿里云', TENCENT: '腾讯云' };
  const statuses = { SENT: '已发送', DELIVERED: '已送达', FAILED: '失败' };
  const reasons = { NONE: '无', INVALID_NUMBER: '号码无效', REJECTED: '拒收', RATE_LIMIT: '达到频率上限',
    EXPIRED: '已过期', UNKNOWN: '未知原因' };
  const sample = { provider: 'ALIYUN', reference: 'SMS-0123ABCD', recipient: '*******1234',
    status: 'DELIVERED', reason: 'NONE', eventAt: '2026-01-01T00:00:00Z' };
  let filters;
  function reset() {
    filters = { query: '', provider: '', status: '', from: '', to: '', page: 1 };
  }
  reset();

  function download(filename, text, type) {
    const link = document.createElement('a');
    const url = URL.createObjectURL(new Blob([text], { type }));
    link.href = url;
    link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // 仅将本机已核对的固定字段发送到管理台。拒绝重复键、原始号码、正文、未知字段及自由文本。
  function validate(raw) {
    const input = JSON.parse(raw);
    const rows = input?.rows;
    if (!Array.isArray(rows) || !rows.length || rows.length > 100 || Object.keys(input).length !== 1
        || raw.includes('\\') || raw.match(/"[^"]*"\s*:/g)?.length !== 1 + 6 * rows.length) return null;
    for (const row of rows) {
      if (!row || Object.keys(row).length !== 6 || Object.keys(sample).some(key => typeof row[key] !== 'string')
          || !Object.hasOwn(providers, row.provider) || !Object.hasOwn(statuses, row.status)
          || !Object.hasOwn(reasons, row.reason) || (row.status === 'FAILED') === (row.reason === 'NONE')
          || !/^SMS-[A-Z0-9]{8}$/.test(row.reference) || !/^\*{7}\d{4}$/.test(row.recipient)
          || !/^20\d\d-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(row.eventAt)
          || new Date(row.eventAt).toISOString() !== row.eventAt.replace('Z', '.000Z')) return null;
    }
    return input;
  }

  function importLogs(ctx) {
    const { el, button } = ctx;
    const fields = ctx.dialogStart('导入短信日志', '确认导入');
    const picker = el('input');
    Object.assign(picker, { type: 'file', accept: '.json,application/json', required: true });
    ctx.labeled(fields, '选择脱敏日志', picker, 'UTF-8 JSON 文件，最大 64 KiB，每次 1 至 100 条。');
    const help = el('details', 'sl-help');
    help.append(el('summary', '', '查看字段规范'));
    for (const tip of [
      'provider 为 ALIYUN 或 TENCENT。reference 使用 SMS- 加 8 位大写字母或数字的本地引用。',
      'recipient 只保留 7 个星号与 4 位尾号。eventAt 使用 UTC 秒，年份为 2000 至 2099。',
      'status 为 SENT 或 DELIVERED 时，reason 填 NONE。FAILED 时填写 INVALID_NUMBER、REJECTED、RATE_LIMIT、EXPIRED 或 UNKNOWN。',
      '每个厂商的同一引用最多一条发送记录和一条最终回执，尾号需一致，回执时间不能早于发送时间。',
    ]) help.append(el('p', 'hint', tip));
    const preview = el('div', 'sl-preview');
    preview.setAttribute('aria-live', 'polite');
    const error = el('p', 'error');
    error.setAttribute('role', 'alert');
    fields.append(el('p', 'hint', '仅导入已脱敏的发送记录和回执。请勿填写原始号码、短信正文、密钥或验证码。'),
      button('下载 JSON 模板', () => download('sms-logs-template.json',
        JSON.stringify({ rows: [sample] }, null, 2), 'application/json'), 'link'), help, preview, error);
    let source;
    picker.onchange = async () => {
      source = null;
      preview.replaceChildren();
      error.textContent = '';
      const file = picker.files[0];
      if (!file) return;
      if (!file.size || file.size > 65536) {
        error.textContent = '请提供 64 KiB 以内的非空文件。';
        return;
      }
      try {
        const data = validate(new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer()));
        if (!picker.isConnected || picker.files[0] !== file) return;
        if (!data) throw new Error();
        source = data;
        preview.append(el('strong', '', '将导入 ' + data.rows.length + ' 条记录'));
        for (const row of data.rows) {
          preview.append(el('p', 'hint', [row.reference, providers[row.provider], row.recipient, statuses[row.status]].join(' · ')));
        }
      } catch {
        if (picker.files[0] === file) error.textContent = '请检查脱敏号码、时间、状态和字段格式，按模板重新选择文件。';
      }
    };
    ctx.openDialog(() => {
      if (!source) {
        error.textContent = '请先选择并检查脱敏日志。';
        return;
      }
      reset();
      ctx.request('/smsLogs', 'POST', source, '已导入 ' + source.rows.length + ' 条短信日志。');
    });
  }

  function detail(ctx, row) {
    const fields = ctx.dialogStart('短信日志详情', '关闭');
    const list = ctx.el('dl', 'sl-detail');
    for (const [key, value] of describe(row)) {
      list.append(ctx.el('dt', 'hint', key), ctx.el('dd', '', value));
    }
    fields.append(list, ctx.el('p', 'hint', '状态来自导入文件，管理台未向服务商核实。'));
    ctx.openDialog(ctx.clearDialog);
  }

  function describe(row) {
    return [['厂商', providers[row.provider]], ['引用编号', row.reference], ['脱敏号码', row.recipient],
      ['状态', statuses[row.status]], ['失败类型', reasons[row.reason]], ['事件时间（UTC）', row.eventAt], ['来源', '手动导入']];
  }

  function remove(ctx, entries) {
    const single = entries.length === 1;
    const fields = ctx.dialogStart('删除短信日志', '确认删除', true);
    fields.append(ctx.el('p', 'confirm', '将永久删除' + (single ? '「' + entries[0].reference + '」的这条记录'
      : '选中的 ' + entries.length + ' 条记录') + '。此操作无法恢复。'));
    ctx.openDialog(() => single
      ? ctx.request('/smsLogs/' + entries[0].id, 'DELETE', undefined, '已删除短信日志。')
      : ctx.request('/smsLogs', 'POST', { deleteIds: entries.map(row => row.id) }, '已删除选中的短信日志。'));
  }

  function exportLogs(ctx, entries) {
    const fields = ctx.dialogStart('导出短信日志', '下载 CSV');
    const error = ctx.el('p', 'error');
    fields.append(ctx.el('p', '', '导出当前筛选范围内全部 ' + entries.length + ' 条脱敏记录，含其他分页。'), error);
    ctx.openDialog(async () => {
      // 下载前重查本空间权限和版本，不允许在套餐撤销、会话过期或数据已变更时导出旧快照。
      const fresh = await ctx.load('');
      if (!fresh || !error.isConnected) return;
      if (!fresh.smsLogs || fresh.revision !== ctx.view.revision) {
        error.textContent = '权限或数据已更新，请关闭此窗口并刷新。';
        return;
      }
      const lines = [describe(entries[0]).map(([label]) => label)];
      for (const row of entries) lines.push(describe(row).map(([, value]) => value));
      const csv = lines.map(cells => cells.map(cell => '"' + cell.replaceAll('"', '""') + '"').join(',')).join('\r\n');
      download('短信日志.csv', '\uFEFF' + csv + '\r\n', 'text/csv;charset=utf-8');
      ctx.clearDialog();
    });
  }

  function render(ctx) {
    const { view, el, select, button, panel } = ctx;
    if (!view.admin || !view.smsLogs) return;
    const rows = view.smsLogs.rows.slice().sort((a, b) => b.eventAt.localeCompare(a.eventAt));
    const tools = el('div', 'toolbar sl-tools');
    const box = el('div', 'input-icon');
    const search = el('input');
    Object.assign(search, { type: 'search', placeholder: '搜索引用编号或号码尾号', maxLength: 12, value: filters.query });
    search.setAttribute('aria-label', search.placeholder);
    box.append(ctx.icon('search'), search);
    const provider = select([['', '全部厂商'], ...Object.entries(providers)], filters.provider, '筛选短信厂商');
    const status = select([['', '全部状态'], ...Object.entries(statuses)], filters.status, '筛选短信状态');
    const from = el('input'), to = el('input');
    for (const [input, label, value] of [[from, '事件开始日期', filters.from], [to, '事件结束日期', filters.to]]) {
      Object.assign(input, { type: 'date', value, min: '2000-01-01', max: '2099-12-31' });
      input.setAttribute('aria-label', label);
    }
    const dates = el('div', 'sl-dates');
    dates.append(el('span', 'hint', 'UTC'), from, el('span', 'hint', '至'), to);
    tools.append(box, provider, status, dates, button('重置', () => {
      search.value = provider.value = status.value = from.value = to.value = '';
      apply();
    }), button('', ctx.refresh, '', 'refresh', '刷新短信日志'));
    const actions = el('div', 'sl-controls');
    const selectAll = ctx.check(actions, '全选本页', false);
    const selected = new Set();
    const batch = button('批量删除', () => remove(ctx, [...selected]), 'remove');
    const total = el('span', 'hint sl-count');
    total.setAttribute('aria-live', 'polite');
    const exporting = button('导出', () => exportLogs(ctx, matched));
    const adding = button('导入日志', () => importLogs(ctx), 'primary', 'plus');
    adding.disabled = ctx.stale || rows.length >= 500;
    actions.append(batch, total, exporting, adding);
    const results = el('div', 'sl-results');
    panel.append(tools, el('p', 'sl-note hint', '来源为手动导入，仅展示脱敏记录。短信预览不会产生发送记录。'), actions, results);
    let matched;
    function apply() {
      filters = { query: search.value, provider: provider.value, status: status.value, from: from.value, to: to.value, page: 1 };
      update();
    }
    function update() {
      selected.clear();
      results.replaceChildren();
      const term = filters.query.trim().toUpperCase();
      const invalid = !from.validity.valid || !to.validity.valid || filters.from && filters.to && filters.from > filters.to;
      matched = invalid ? [] : rows.filter(row => {
        const date = row.eventAt.slice(0, 10);
        return (!filters.provider || row.provider === filters.provider) && (!filters.status || row.status === filters.status)
          && (!filters.from || date >= filters.from) && (!filters.to || date <= filters.to)
          && (row.reference.includes(term) || row.recipient.slice(-4).includes(term));
      });
      exporting.disabled = ctx.stale || !matched.length;
      selectAll.disabled = ctx.stale || !matched.length;
      const size = view.settings.pageSize;
      const pages = Math.max(1, Math.ceil(matched.length / size));
      filters.page = Math.min(filters.page, pages);
      const pageRows = matched.slice((filters.page - 1) * size, filters.page * size);
      const checks = [];
      function selection() {
        selectAll.checked = !!selected.size && selected.size === pageRows.length;
        selectAll.indeterminate = !!selected.size && !selectAll.checked;
        batch.disabled = ctx.stale || !selected.size;
        total.textContent = selected.size ? '已选 ' + selected.size + ' 条' : '已使用 ' + rows.length + ' / 500 条';
      }
      selection();
      if (!matched.length) {
        results.append(invalid ? ctx.empty('日期范围无效', '请选择 2000 至 2099 年间的日期，开始日期不能晚于结束日期。')
          : rows.length ? ctx.empty('没有匹配的记录', '请调整搜索或筛选条件。')
            : ctx.empty('暂无短信日志', '可通过「导入日志」下载模板并导入脱敏的发送记录和回执。'));
        return;
      }
      for (const row of pageRows) {
        const line = el('article', 'sl-row');
        const check = el('input');
        check.type = 'checkbox';
        check.disabled = ctx.stale;
        check.setAttribute('aria-label', '选择 ' + row.reference + ' ' + statuses[row.status]);
        checks.push(check);
        check.onchange = () => {
          if (check.checked) selected.add(row);
          else selected.delete(row);
          selection();
        };
        const identity = el('div');
        identity.append(el('strong', '', row.reference), el('span', 'subtext', providers[row.provider] + ' · ' + row.recipient));
        const time = el('div');
        time.append(el('span', '', row.eventAt.replace('T', ' ').slice(0, 19)), el('span', 'subtext', 'UTC · 手动导入'));
        const state = el('div');
        state.append(el('span', 'status ' + (row.status === 'DELIVERED' ? 'on' : row.status === 'FAILED' ? 'sl-failed' : ''),
          statuses[row.status]));
        if (row.status === 'FAILED') state.append(el('span', 'subtext', reasons[row.reason]));
        const controls = el('div', 'actions');
        const erase = button('删除', () => remove(ctx, [row]), 'link remove');
        erase.disabled = ctx.stale;
        controls.append(button('详情', () => detail(ctx, row), 'link'), erase);
        line.append(check, identity, time, state, controls);
        results.append(line);
      }
      selectAll.onchange = () => {
        selected.clear();
        checks.forEach((control, index) => {
          control.checked = selectAll.checked;
          if (control.checked) selected.add(pageRows[index]);
        });
        selection();
      };
      const prev = button('', () => { filters.page--; update(); }, '', 'left', '上一页');
      const next = button('', () => { filters.page++; update(); }, '', 'right', '下一页');
      prev.disabled = filters.page === 1;
      next.disabled = filters.page >= pages;
      const pager = el('div', 'pager');
      pager.append(el('span', 'total', '共 ' + matched.length + ' 条'), prev, el('span', '', filters.page + ' / ' + pages), next);
      results.append(pager);
    }
    search.oninput = provider.onchange = status.onchange = from.onchange = to.onchange = apply;
    update();
  }

  window.KbSmsLogs = Object.freeze({ render, reset });
})();
