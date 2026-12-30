<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import BrandIcon from '@/components/BrandIcon.vue'
import KnowledgeArt from '@/components/KnowledgeArt.vue'
import { loginChallenge, type Challenge } from '@/api/system'
import { useAdmin } from '@/stores/admin'

defineOptions({ name: 'AdminLogin' })
const admin = useAdmin()
const router = useRouter()
const modes = { platform: '平台账号', tenant: '租户账号', credential: '凭据登录' }
const mode = ref<keyof typeof modes>('platform')
const credential = ref('')
const tenantId = ref('')
const username = ref('admin')
const password = ref('')
const renewing = ref(false)
const replacement = ref('')
const confirmation = ref('')
const challenge = ref<Challenge>()
const captcha = ref('')
const challengeFailed = ref(false)
let pending: AbortController | undefined
let disposed = false

const byToken = computed(() => mode.value === 'credential')
const mismatch = computed(() => renewing.value && !!confirmation.value && replacement.value !== confirmation.value)
const ready = computed(() => {
  if (admin.busy || !challenge.value || (challenge.value.enabled && !/^\d{5}$/.test(captcha.value))) return false
  if (renewing.value && (!replacement.value || !password.value || mismatch.value || !confirmation.value)) return false
  if (byToken.value) return !!credential.value.trim()
  return !!username.value.trim() && !!password.value && (mode.value !== 'tenant' || !!tenantId.value.trim())
})

function clearSecrets() {
  password.value = credential.value = replacement.value = confirmation.value = captcha.value = ''
}
function selectMode(next: keyof typeof modes) {
  if (admin.busy || mode.value === next) return
  mode.value = next
  clearSecrets()
  tenantId.value = ''
  username.value = 'admin'
  admin.error = ''
  renewing.value = false
}

async function reloadChallenge() {
  if (admin.busy || disposed) return
  pending?.abort()
  const request = new AbortController()
  pending = request
  challenge.value = undefined
  challengeFailed.value = false
  captcha.value = ''
  const timeout = setTimeout(() => request.abort(), 10000)
  try {
    const image = await loginChallenge(request.signal)
    if (pending === request) challenge.value = image
  } catch {
    if (pending === request) challengeFailed.value = true
  } finally {
    clearTimeout(timeout)
    if (pending === request) pending = undefined
  }
}

async function submit() {
  if (!ready.value) return
  const security = {
    password: password.value,
    ...(renewing.value && { replacement: replacement.value }),
    ...(challenge.value?.enabled && { captcha: captcha.value, captchaId: challenge.value.id }),
  }
  const attempt = admin.login(byToken.value ? { token: credential.value, ...security } : {
    username: username.value, tenantId: mode.value === 'tenant' ? tenantId.value : '', ...security,
  })
  clearSecrets()
  if (await attempt) {
    await router.replace('/home')
    return
  }
  // 同一张验证码不能重复提交。密码重设未通过策略检查时继续保留新密码输入框。
  renewing.value ||= admin.passwordExpired
  await reloadChallenge()
}

onMounted(reloadChallenge)
onBeforeUnmount(() => {
  disposed = true
  pending?.abort()
  pending = undefined
  clearSecrets()
})
</script>
<template>
  <main class="login">
    <header>
      <div><BrandIcon />玄链知库</div>
      <a href="/swagger-ui/index.html" target="_blank" rel="noopener noreferrer"><icon-book />接口文档</a>
    </header>
    <section class="login-card">
      <div class="illustration">
        <KnowledgeArt />
        <h2>玄链知库管理中心</h2><p>组织权限 · 内容管理 · 系统运维</p>
      </div>
      <form autocomplete="off" @submit.prevent="submit">
        <h1>后台登录</h1>
        <div class="modes" role="group" aria-label="登录方式">
          <button v-for="(label,key) in modes" :key="key" type="button" :disabled="admin.busy"
            :aria-pressed="mode === key" @click="selectMode(key)">{{ label }}</button>
        </div>
        <p v-if="renewing" class="hint">请输入临时密码或已过期的密码，并设置新密码。</p>
        <p v-else-if="byToken" class="hint">使用本轮私有登记中的浏览器凭据。首次登录后，请在「个人中心」设置用户名和密码。</p>
        <p v-else-if="mode === 'tenant'" class="hint">请填写管理员提供的租户编码，使用该租户下的账号登录。</p>
        <p v-else class="hint">首次使用请选择「凭据登录」，然后在「个人中心」设置用户名和密码。</p>

        <fieldset :disabled="admin.busy">
          <template v-if="byToken">
            <label for="access">管理凭据</label>
            <div class="field"><icon-safe /><input id="access" v-model="credential" type="password" autocomplete="off" placeholder="请输入浏览器凭据" required></div>
          </template>
          <template v-else>
            <template v-if="mode === 'tenant'">
              <label for="tenant-id">租户编码</label>
              <div class="field"><icon-branch /><input id="tenant-id" v-model="tenantId" autocomplete="off" spellcheck="false" placeholder="请输入租户编码" required></div>
            </template>
            <label for="username">用户名</label>
            <div class="field"><icon-user /><input id="username" v-model="username" autocomplete="off" spellcheck="false" placeholder="请输入用户名" required></div>
          </template>
          <label for="password">{{ renewing ? '当前密码' : '密码' }}<span v-if="byToken && !renewing">已设置时填写</span></label>
          <div class="field"><icon-lock /><input id="password" v-model="password" type="password" autocomplete="off" maxlength="128"
            :placeholder="renewing ? '请输入临时密码或原密码' : '请输入管理密码'" :required="!byToken || renewing"></div>

          <template v-if="renewing">
            <label for="replacement">新密码</label>
            <div class="field"><icon-lock /><input id="replacement" v-model="replacement" type="password" autocomplete="new-password" maxlength="128"
              placeholder="须包含字母和数字" required></div>
            <label for="confirmation">确认新密码</label>
            <div class="field"><icon-lock /><input id="confirmation" v-model="confirmation" type="password" autocomplete="new-password" maxlength="128"
              placeholder="请再次输入新密码" :aria-invalid="mismatch" required></div>
          </template>
          <template v-if="challenge?.enabled">
            <label for="captcha">图形验证码</label>
            <div class="verification">
              <div class="field"><input id="captcha" v-model="captcha" maxlength="5" inputmode="numeric" pattern="[0-9]{5}" required placeholder="5 位数字" autocomplete="off"></div>
              <button type="button" class="image" aria-label="更换验证码" title="点击更换验证码" @click="reloadChallenge">
                <img :src="'data:image/png;base64,'+challenge.png" alt="图形验证码" @error="challengeFailed = true; challenge = undefined">
              </button>
            </div>
          </template>
          <button v-if="challengeFailed" type="button" class="retry" @click="reloadChallenge"><icon-refresh /> 登录配置加载失败，点击重试</button>
        </fieldset>
        <div role="alert">{{ mismatch ? '两次输入的新密码不一致。' : admin.error }}</div>
        <a-button type="primary" html-type="submit" size="large" long :disabled="!ready" :loading="admin.busy">
          {{ renewing ? '修改密码并登录' : '登录' }}
        </a-button>
        <small><icon-safe />会话仅在当前页面有效，刷新后需重新登录</small>
      </form>
    </section>
    <footer>玄链知库 · 系统管理</footer>
  </main>
</template>
<style scoped>
.login{min-height:100dvh;display:grid;grid-template-rows:auto 1fr auto;grid-template-columns:minmax(0,1fr);align-items:center;padding:28px 4vw;background:radial-gradient(ellipse at 10% 0,#deebff,transparent 56%),radial-gradient(ellipse at 100% 98%,#e0edff,transparent 54%),#f6f9ff;color:#1d2c46}
header,header div,header a{display:flex;align-items:center;gap:10px}
header{font-size:22px;font-weight:650;color:#173566;justify-content:space-between}
header a{font-size:14px;color:#2657af;text-decoration:none;font-weight:500;gap:6px}
header a:hover{text-decoration:underline}
.login-card{margin:32px auto;display:grid;grid-template-columns:50% 50%;width:min(100%,1000px);min-height:560px;background:#fff;border-radius:20px;box-shadow:0 16px 60px #16366512;overflow:hidden}
.illustration{background:linear-gradient(138deg,#f3f9ff,#dceaff);display:flex;flex-direction:column;align-items:center;justify-content:center;color:#1e4494}
.knowledge-art{width:86%}
.illustration h2{font-size:22px;letter-spacing:1px;margin:15px 0 9px}
.illustration p{color:#526e98;margin:0}
form{align-self:center;padding:38px 12%;min-width:0}
h1{margin:0 0 21px;font-size:27px;letter-spacing:1px}
button,input{font:inherit;color:inherit}
button{border:none;cursor:pointer;padding:0;background:none}
button:disabled{cursor:default}
.modes{display:grid;grid-template-columns:repeat(3,1fr);gap:4px;background:#f2f5fa;border-radius:8px;padding:4px}
.modes button{height:36px;border-radius:6px;color:#4e6079;font-weight:500}
.modes button[aria-pressed=true]{background:white;color:#165dff;box-shadow:0 2px 7px #15386412;font-weight:600}
.hint,small,footer{color:#5a6d89}
.hint{margin:12px 0 20px;font-size:13px;line-height:1.7}
fieldset{min-width:0;border:none;padding:0;margin:0}
label{display:block;margin:15px 0 7px;font-weight:500}
label:first-child{margin-top:0}
label span{font-weight:400;margin-left:8px;color:#64778d;font-size:12px}
.field{display:flex;align-items:center;gap:10px;height:44px;border:1px solid #dce3ef;border-radius:7px;padding:0 13px;color:#7385a1;background:#fcfdff;min-width:0}
.field:focus-within{border-color:#165dff;box-shadow:0 0 0 3px #165dff12}
.field input{outline:0;border:none;background:none;color:#1d2c46;flex:1;min-width:0;width:100%;height:100%;padding:0}
.field input::placeholder{color:#8493a7}
.verification{display:grid;align-items:center;grid-template-columns:1fr min(50%,144px);gap:12px}
.image img{width:100%;display:block;border-radius:6px}
.retry{margin-top:14px;color:#165dff}
form [role=alert]{min-height:31px;font-size:13px;padding:7px 0;color:#bd2639;overflow-wrap:anywhere}
form :deep(.arco-btn){height:44px;border-radius:7px}
small{display:flex;align-items:center;gap:6px;margin-top:16px;font-size:12px;line-height:1.6}
footer{text-align:center;font-size:12px}
@media(max-width:900px){.login-card{grid-template-columns:1fr;max-width:460px;min-height:420px}.illustration{display:none}form{padding:32px 7%}}
@media(max-width:420px){.login{padding:20px 4vw}header{font-size:19px}.login-card{margin:24px auto}form{padding:26px 6%}.modes button{font-size:13px}}
</style>
