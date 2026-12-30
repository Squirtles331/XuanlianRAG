(() => {
  'use strict';

  // 示例地址始终作为文本渲染。编辑和预览不会请求服务端点，也不会读取凭据。
  function address(config) {
    const key = (config.prefix ? config.prefix + '/' : '') + 'sample.pdf';
    return config.pathStyle ? config.endpoint + '/' + config.bucket + '/' + key
      : 'https://' + config.bucket + '.' + config.endpoint.slice(8) + '/' + key;
  }

  function edit(ctx, saved) {
    const { el, field, check } = ctx;
    const form = ctx.dialogStart(saved ? '编辑对象存储' : '配置对象存储', '保存配置');
    const grid = el('div', 'os-fields');
    const endpoint = field(form, '服务端点', saved?.endpoint, { type: 'url', maxLength: 261, placeholder: 'https://s3.example.com' },
      '只填 HTTPS 域名，不含端口、路径或结尾斜线。');
    const region = field(grid, '区域', saved?.region, { placeholder: 'cn-north-1' });
    const bucket = field(grid, '存储桶', saved?.bucket, { maxLength: 63, placeholder: 'demo-assets' });
    const prefix = field(grid, '目录前缀', saved?.prefix, { required: false, maxLength: 160, placeholder: 'plant/docs（可选）' });
    const pathStyle = check(grid, '使用路径式访问', saved?.pathStyle ?? true);
    form.append(grid, el('p', 'hint', '仅填写以 KB_S3_ 开头的环境变量名，请勿输入真实访问密钥。'));
    const refs = el('div', 'os-fields');
    const accessKeyRef = field(refs, '访问标识引用', saved?.accessKeyRef, { maxLength: 64, placeholder: 'KB_S3_ACCESS_ID' });
    const secretRef = field(refs, '密钥引用', saved?.secretRef, { maxLength: 64, placeholder: 'KB_S3_SECRET' });
    const preview = el('output', 'os-address');
    preview.setAttribute('aria-label', '对象地址预览');
    form.append(refs, el('strong', '', '对象地址预览'), preview);

    function read() {
      const config = { pathStyle: pathStyle.checked };
      for (const [name, control] of Object.entries({ endpoint, region, bucket, prefix, accessKeyRef, secretRef })) {
        config[name] = control.value.trim();
        control.setCustomValidity('');
      }
      if (!/^https:\/\/(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/.test(config.endpoint)) {
        endpoint.setCustomValidity('请输入 HTTPS 域名，不含端口和路径。');
      }
      if (!/^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/.test(config.region)) region.setCustomValidity('区域仅支持小写字母、数字和短横线，首尾为字母或数字。');
      if (!/^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$/.test(config.bucket) || /\.\.|-\.|\.-/.test(config.bucket)
          || /^\d+(?:\.\d+){3}$/.test(config.bucket) || !config.pathStyle && config.bucket.includes('.')) {
        bucket.setCustomValidity('存储桶由 3 至 63 位小写字母、数字、短横线和点组成。含点号时需要路径式访问。');
      }
      if (config.prefix && config.prefix.split('/').some(part => !/^[a-zA-Z0-9_-][a-zA-Z0-9._-]{0,62}$/.test(part))) {
        prefix.setCustomValidity('每段 1 至 63 个字符，由字母、数字、下划线、短横线和点组成，不能以点开头。');
      }
      for (const ref of [accessKeyRef, secretRef]) {
        if (!/^KB_S3_[A-Z][A-Z0-9_]*$/.test(ref.value.trim())) ref.setCustomValidity('请填写 KB_S3_ 开头的变量名。');
      }
      if (config.accessKeyRef && config.secretRef === config.accessKeyRef) secretRef.setCustomValidity('请使用两个不同的引用名。');
      preview.textContent = [endpoint, bucket, prefix].every(item => item.validity.valid)
        ? address(config) : '请填写有效的服务端点、存储桶和目录。';
      return config;
    }
    for (const input of [endpoint, region, bucket, prefix, pathStyle, accessKeyRef, secretRef]) input.oninput = read;
    read();
    ctx.openDialog(() => {
      const config = read();
      if (form.closest('form').reportValidity()) return ctx.request('/objectStore', 'PUT', config, '已保存对象存储参数。');
    });
  }

  function download(saved) {
    const { endpoint, region, bucket, prefix, pathStyle } = saved;
    const content = JSON.stringify({ endpoint, region, bucket, prefix, pathStyle }, null, 2);
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([content], { type: 'application/json' }));
    link.download = 'object-store.json';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  function render(ctx) {
    const { view, el, button, panel } = ctx;
    if (!view.admin || !view.storage) return;
    const saved = view.objectStore;
    const section = el('section', 'os-panel');
    const title = el('div', 'os-title');
    title.append(el('h2', '', 'S3 兼容对象存储'), el('span', 'status', saved ? '已保存参数' : '未配置'));
    section.append(title, el('p', 'hint', '仅保存参数和预览示例路径。文件仍保存在本机，不连接服务商、不迁移或外发文件。'));
    const controls = el('div', 'os-actions');
    controls.append(button(saved ? '编辑对象存储' : '配置对象存储', () => edit(ctx, saved)));
    if (saved) {
      section.append(el('strong', '', saved.bucket + ' · ' + saved.region + ' · ' + (saved.pathStyle ? '路径式' : '虚拟主机式')),
        el('code', 'os-address', address(saved)));
      controls.append(button('导出无密钥配置', () => download(saved)), button('清除配置', () => {
        const box = ctx.dialogStart('清除对象存储配置', '确认清除', true);
        box.append(el('p', '', '移除对象存储参数和凭据引用名。本机文件不会被删除。'));
        ctx.openDialog(() => ctx.request('/objectStore', 'DELETE', undefined, '已清除对象存储配置。'));
      }, 'link remove'));
    }
    for (const control of controls.children) control.disabled = ctx.stale;
    section.append(controls);
    panel.append(section);
  }

  window.KbObjectStore = Object.freeze({ render });
})();
