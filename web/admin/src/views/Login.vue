<script setup lang="ts">
defineOptions({ name: 'AdminLogin' })
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { systemRequest } from '@/api/system'
import { useRouter } from 'vue-router'
import BrandIcon from '@/components/BrandIcon.vue'
import KnowledgeArt from '@/components/KnowledgeArt.vue'
import { useAdmin } from '@/stores/admin'
const credential = ref('')
const admin = useAdmin()
const router = useRouter()
const password = ref('')
const replacement = ref('')
const answer = ref('')
const challenge = ref<{ id: string; png: string }>()
const loading = ref(true)
const failed = ref(false)
let pending: AbortController | undefined
onMounted(reload)
onBeforeUnmount(() => pending?.abort())
async function reload() {
  pending?.abort()
  const controller = pending = new AbortController()
  const timer = setTimeout(() => controller.abort(), 10000)
  loading.value = true
  failed.value = false
  challenge.value = undefined
  answer.value = ''
  try {
    const { data } = await systemRequest('/captcha', 'GET', undefined, {token:'', session:''}, controller.signal)
    if (pending === controller && data.enabled) challenge.value = { id: data.id, png: data.png }
  } catch {
    if (pending === controller) failed.value = true
  } finally {
    clearTimeout(timer)
    if (pending === controller) loading.value = false
  }
}
async function submit() {
  if (!credential.value.trim() || admin.busy || loading.value || failed.value) return
  const attempt = admin.login(credential.value, {
    ...(password.value ? { password: password.value } : {}),
    ...(admin.needsRenewal ? { replacement: replacement.value } : {}),
    ...(challenge.value ? { captchaId: challenge.value.id, captcha: answer.value.trim() } : {}),
  })
  credential.value = password.value = replacement.value = answer.value = ''
  if (await attempt) await router.replace('/home')
  else await reload()
}
function cancelRenewal() {
  admin.needsRenewal = false
  admin.error = ''
  credential.value = password.value = replacement.value = ''
  void reload()
}
</script>
<template>
  <main class="login">
    <header><BrandIcon />玄链知库</header>
    <section class="login-card">
      <div class="illustration">
        <KnowledgeArt />
        <h2>玄链知库管理中心</h2><p>组织权限 · 内容管理 · 系统运维</p>
      </div>
      <form autocomplete="off" @submit.prevent="submit">
        <h1>后台登录</h1>
        <p>使用本机管理台的浏览器凭据登录</p>
        <label for="access">管理凭据</label>
        <a-input-password v-model="credential" input-id="access" autocomplete="off" :visibility-button="false" :disabled="admin.busy" size="large" placeholder="请输入浏览器凭据">
          <template #prefix><icon-lock /></template>
        </a-input-password>
        <label for="password">管理密码</label>
        <a-input-password v-model="password" input-id="password" autocomplete="off" :max-length="128"
          :visibility-button="false" :disabled="admin.busy" size="large" placeholder="未设置管理密码时留空" />
        <template v-if="admin.needsRenewal">
          <label for="replacement">新管理密码 <a-link @click="cancelRenewal">返回普通登录</a-link></label>
          <a-input-password v-model="replacement" input-id="replacement" autocomplete="new-password" :max-length="128"
            :visibility-button="false" :disabled="admin.busy" size="large" placeholder="请输入新密码，须包含字母和数字" />
        </template>
        <div v-if="challenge" class="challenge">
          <a-input v-model="answer" placeholder="图形验证码" aria-label="图形验证码" :disabled="admin.busy" :max-length="12" />
          <button type="button" aria-label="更换验证码" :disabled="admin.busy" @click="reload">
            <img :src="'data:image/png;base64,'+challenge.png" alt="验证码" />
          </button>
        </div>
        <div role="alert">
          <template v-if="failed">无法加载登录配置，<a-link @click="reload">点击重试</a-link></template>
          <template v-else>{{ admin.error }}</template>
        </div>
        <a-button type="primary" html-type="submit" size="large" long :disabled="!credential.trim() || loading || failed || (!!challenge && !answer.trim()) || (admin.needsRenewal && (!password || !replacement))" :loading="admin.busy">登录</a-button>
        <small><icon-safe /> 凭据仅在当前页面有效，刷新后需重新登录</small>
      </form>
    </section>
    <footer>玄链知库 · 系统管理</footer>
  </main>
</template>
<style scoped>
.login{min-height:100dvh;display:grid;grid-template-rows:auto 1fr auto;align-items:center;padding:28px 4vw;background:radial-gradient(ellipse at 10% 0,#deebff,transparent 56%),radial-gradient(ellipse at 100% 98%,#e0edff,transparent 54%),#f6f9ff}
header{display:flex;align-items:center;gap:10px;font-size:22px;font-weight:650;color:#173566}
.login-card{margin:32px auto;display:grid;grid-template-columns:52% 48%;width:min(100%,1000px);min-height:540px;background:#fff;border-radius:20px;box-shadow:0 16px 60px #16366512;overflow:hidden}
.illustration{background:linear-gradient(138deg,#f3f9ff,#dceaff);display:flex;flex-direction:column;align-items:center;justify-content:center;color:#1e4494}
.knowledge-art{width:86%}
.illustration h2{font-size:22px;letter-spacing:1px;margin:15px 0 9px}
.illustration p{color:#617fae;margin:0}
form{align-self:center;min-width:0;padding:44px 14%}
h1{margin:0 0 12px;font-size:27px;letter-spacing:1px}
form p,small,footer{color:#748196}
form p{margin:0 0 24px}
form :deep(.arco-input-wrapper)+label,.challenge{margin-top:16px}
.challenge{display:flex;align-items:center;gap:10px}
.challenge button{padding:0;border:0;background:none;cursor:pointer}
.challenge img{display:block;max-width:120px;height:44px}
label .arco-link{float:right;font-size:12px}
form label{display:block;margin-bottom:10px;font-weight:500}
form [role=alert]{min-height:37px;font-size:13px;padding:8px 0;color:#cb263d}
form :deep(.arco-input-wrapper),form :deep(.arco-btn){height:44px;border-radius:7px}
small{display:flex;align-items:center;gap:6px;margin-top:18px;font-size:12px;line-height:1.6}
footer{text-align:center;font-size:12px}
@media(max-width:768px){.login-card{grid-template-columns:1fr;max-width:450px;min-height:420px}.illustration{display:none}form{padding:32px 7%}}
</style>
