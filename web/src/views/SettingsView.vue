<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { useWorkspace } from '../stores/workspace'
import { parseTopK } from '../api/contracts'
import ErrorPanel from '../components/ErrorPanel.vue'
import LoadingState from '../components/LoadingState.vue'
import ReadRetryButton from '../components/ReadRetryButton.vue'
const store = useWorkspace()
const route = useRoute()
const router = useRouter()
const touched = ref(false)
const valid = computed(() => parseTopK(store.draftTopK) !== null)
watch(() => store.space?.kbId, value => { if (value === store.kbId) void store.loadSettings() })
onMounted(async () => {
  store.context(String(route.params.kbId ?? ''))
  await store.loadDetail()
})
onBeforeUnmount(() => store.context())
function confirmLeaving() { return !store.authenticated || !store.dirtySettings || window.confirm('放弃本页未保存修改并离开？') }
onBeforeRouteLeave(confirmLeaving)
onBeforeRouteUpdate(confirmLeaving)
async function reread() {
  if (store.dirtySettings || store.settingsNeedsRead) {
    if (!window.confirm('重新读取服务端当前值，并保留本页草稿供比较？')) return
  }
  if (store.errors.settings) await store.retryRead('settings')
  else await store.loadSettings(true)
}
function restore() {
  if (store.settings && (!store.dirtySettings || window.confirm('放弃本页未保存修改并恢复已读取值？'))) store.draftTopK = String(store.settings.topK)
}
async function save() {
  touched.value = true
  if (!valid.value) return
  const started = store.epoch
  const saved = await store.saveSettings()
  if (started !== store.epoch || !store.authenticated || store.accessBlocked) return
  if (saved) { await router.push(`/spaces/${store.kbId}`); return }
  const error = store.errors.settings
  if (store.settingsWriteFailed && error && ['REVISION_CONFLICT', 'UPSTREAM_TIMEOUT', 'NETWORK_ERROR', 'FORBIDDEN'].includes(error.code)) {
    await store.loadSettings(true)
    if (started === store.epoch) store.notice = `本次保存未确认成功。${store.notice}`
  }
}
</script>
<template>
  <div class="breadcrumb"><RouterLink to="/spaces">检索设置</RouterLink><template v-if="store.kbId"><span>/</span><span>{{ store.space?.name ?? '当前知识库' }}</span></template></div>
  <div class="page-heading"><div><p class="eyebrow">RETRIEVAL SETTINGS</p><h1>检索设置</h1><p class="muted">设置仅对当前账号在所选知识库生效。</p></div><RouterLink v-if="store.kbId" :to="`/spaces/${store.kbId}`">返回库详情 →</RouterLink></div>
  <div class="settings-content">
    <LoadingState v-if="store.busy.detail" label="正在核查知识库…" />
    <ErrorPanel v-else-if="store.errors.detail" :error="store.errors.detail"><ReadRetryButton channel="detail" /><RouterLink to="/spaces">返回知识库列表</RouterLink></ErrorPanel>
    <ErrorPanel v-else-if="store.accessBlocked && store.errors.settings" :error="store.errors.settings"><RouterLink to="/spaces">返回授权列表</RouterLink></ErrorPanel>
    <template v-else-if="store.space">
      <div v-if="store.accessBlocked" class="warning-panel" role="alert">当前资源访问已失效，请重新选择有权资源。<RouterLink to="/spaces">返回授权列表</RouterLink></div>
      <section class="panel scope-card"><span class="eyebrow">当前作用域</span><div class="section-heading"><h2>{{ store.space.name }}</h2><span class="badge" :class="store.space.status === 'AVAILABLE' ? 'success' : 'warning'">{{ store.space.status === 'AVAILABLE' ? '可用' : '不可用' }}</span></div><code class="resource-id">{{ store.kbId }}</code></section>
      <div v-if="!store.space.canConfigure" class="warning-panel">当前知识库不可配置，或账号缺少配置权限。仅可查看已保存值。</div>
      <form class="panel settings-form" :aria-busy="!!store.busy.settings" @submit.prevent="save">
        <h2>检索参数</h2><p class="muted">控制每次问答返回的相关原文片段数量。</p>
        <LoadingState v-if="store.busy.settings" label="正在读取或保存设置…" :rows="2" />
        <ErrorPanel v-if="store.errors.settings" :error="store.errors.settings" />
        <div v-if="store.notice" class="info-panel" role="status">{{ store.notice }}</div>
        <label for="top-k">Top K <span class="muted">（返回片段数）</span></label><input id="top-k" v-model="store.draftTopK" type="text" inputmode="numeric" class="number-input" :disabled="store.accessBlocked || store.busy.settings || !store.space.canConfigure || store.space.status !== 'AVAILABLE' || (!store.settings && !store.settingsNeedsRead)" :aria-invalid="touched && !valid" aria-describedby="top-k-help top-k-error" @input="touched = true" />
        <p id="top-k-help" class="muted small">范围 1–20，仅接受整数；数值越大，可能返回更多检索片段。</p><p id="top-k-error" class="field-error" role="alert">{{ touched && !valid ? '请输入 1–20 的整数，不接受小数、指数或空值。' : '' }}</p>
        <div class="saved-value"><template v-if="store.settings">当前已读取：<strong>{{ store.settings.topK }}</strong><span>设置版本 {{ store.settings.revision }}</span></template><span v-else>尚未读取到已保存值</span></div>
        <div class="button-row"><button class="primary" :disabled="store.accessBlocked || !valid || !store.dirtySettings || store.space.status !== 'AVAILABLE' || !store.space.canConfigure || store.settingsNeedsRead || store.busy.settings">{{ store.busy.settings ? '处理中…' : '保存设置' }}</button><button type="button" :disabled="!store.settings || store.busy.settings" @click="restore">恢复已保存值</button><button type="button" :disabled="store.busy.settings || store.accessBlocked || (!!store.errors.settings && !store.canRetryRead('settings'))" @click="reread">重新读取当前值</button></div>
      </form>
      <div class="settings-explainer"><h3>如何核查设置生效？</h3><p>保存后会重新读取服务端设置。在该库提交新的问题，结果中将显示本次实际使用的 Top K、设置版本和片段数。历史结果仍保留原设置快照。</p></div>
    </template>
  </div>
</template>
