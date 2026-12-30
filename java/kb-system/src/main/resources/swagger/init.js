(() => {
  'use strict';

  const kb = location.pathname === '/swagger-ui/knowledge.html';
  const url = kb ? '/v3/api-docs/knowledge.yaml' : '/v3/api-docs';
  const byId = id => document.getElementById(id);
  byId(kb ? 'knowledge-docs' : 'system-docs').setAttribute('aria-current', 'page');
  byId('source').href = url;

  const button = byId('load-code');
  const image = byId('code-image');
  const status = byId('code-status');
  const captcha = '/api/v1/system/captcha';
  function showCode(data) {
    image.hidden = true;
    image.removeAttribute('src');
    if (data?.enabled === false) {
      status.textContent = '当前未启用图形校验，可省略 captchaId 和 captcha。';
    } else if (data?.enabled && data.id && data.png) {
      image.src = 'data:image/png;base64,' + data.png;
      image.hidden = false;
      status.textContent = 'captchaId = ' + data.id + '　两分钟内有效，使用一次后请重新获取。';
    } else {
      status.textContent = '读取验证码失败，请重试。';
    }
  }
  if (!kb) {
    byId('challenge').hidden = false;
    button.addEventListener('click', async () => {
      button.disabled = true;
      try {
        const response = await fetch(captcha, {
          mode: 'same-origin', credentials: 'omit', cache: 'no-store', redirect: 'error',
        });
        showCode(response.ok ? (await response.json()).data : null);
      } catch {
        showCode(null);
      } finally {
        button.disabled = false;
      }
    });
  }

  // 文档来源固定，不接收网址参数或外部校验器。知识库契约单独只读展示。
  SwaggerUIBundle({
    url, dom_id: '#swagger-ui', validatorUrl: null, queryConfigEnabled: false,
    persistAuthorization: false, withCredentials: false, deepLinking: false,
    defaultModelsExpandDepth: -1, docExpansion: 'list', displayRequestDuration: true,
    syntaxHighlight: { activated: false }, filter: true, showMutatedRequest: false,
    supportedSubmitMethods: kb ? [] : ['get', 'post', 'put', 'delete'],
    requestInterceptor(request) {
      const target = new URL(request.url, location.href);
      const allowed = target.pathname === url || (!kb && /^\/api\/v1\/system(?:\/|$)/.test(target.pathname));
      if (!allowed || target.origin !== location.origin || target.search || target.hash || target.username || target.password) {
        throw new Error('只允许当前接口文档和本机管理接口。');
      }
      request.credentials = 'omit';
      request.mode = 'same-origin';
      request.redirect = 'error';
      request.cache = 'no-store';
      return request;
    },
    responseInterceptor(response) {
      if (!kb && response.url && new URL(response.url, location.href).pathname === captcha) {
        showCode(response.body?.data);
      }
      return response;
    },
  });
})();
