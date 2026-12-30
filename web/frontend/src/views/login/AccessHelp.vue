<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { pageAt } from '@/config/workbench'
import BrandPanel from '@/components/BrandPanel.vue'
const route = useRoute()
const page = computed(() => pageAt.get(route.path)!)
const help: Record<string, string> = {
  invite: '请联系企业管理员获取有效邀请并在企业身份服务完成注册。',
  'verify-email': '请在企业身份服务完成工作邮箱验证。',
  registration: '注册结果由企业身份服务提供。当前没有可核对的注册结果。',
  recover: '请联系企业管理员，或通过企业身份服务发起密码重设。',
  'reset-password': '新密码只能在企业身份服务中设置。',
  challenge: '请在企业身份服务完成二次验证，再使用本次运行的凭据登录。',
  invitation: '请向邀请人核对有效期，必要时申请重新邀请。',
  limits: '请联系账号管理员核实限制原因和恢复时间。',
  'reset-result': '本工作台无法读取企业密码重设结果。',
  'code-error': '请在验证码有效期内返回企业身份服务重新验证。',
}
</script>
<template>
  <div class="login-layout">
    <BrandPanel />
    <main id="main" class="login-card" tabindex="-1">
      <p class="login-kicker">企业账号</p>
      <h1>{{ page.title }}</h1>
      <p class="muted">{{ help[page.slug] }}</p>
      <fieldset v-if="page.fields.length" disabled>
        <label v-for="label in page.fields" :key="label">{{ label }}
          <input disabled :type="/密码|验证码/.test(label) ? 'password' : 'text'" autocomplete="off" placeholder="请在企业身份服务中填写">
        </label>
      </fieldset>
      <RouterLink to="/login" class="button primary login-submit">返回登录</RouterLink>
      <details class="login-boundary">
        <summary>其他账号问题</summary>
        <RouterLink v-for="(_, slug) in help" :key="slug" :to="'/login/' + slug">{{ pageAt.get('/login/' + slug)?.title }}</RouterLink>
      </details>
    </main>
  </div>
</template>
<style scoped>
fieldset{padding:0;border:0;margin:28px 0 0}
.login-boundary a{display:inline-block;margin:12px 18px 0 0}
</style>
