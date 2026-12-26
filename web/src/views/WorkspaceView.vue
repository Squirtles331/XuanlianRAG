<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { useWorkspace } from '../stores/workspace'
import { codePoints } from '../api/contracts'
import type { Segment } from '../api/contracts'
import AnswerRecord from '../components/AnswerRecord.vue'
import ErrorPanel from '../components/ErrorPanel.vue'
import LoadingState from '../components/LoadingState.vue'
import SourceDialog from '../components/SourceDialog.vue'
import ReadRetryButton from '../components/ReadRetryButton.vue'
const store = useWorkspace()
const route = useRoute()
const router = useRouter()
const selectedSegment = ref<Segment | null>(null)
const selectedIndex = ref(0)
const sourceDialog = ref<InstanceType<typeof SourceDialog> | null>(null)
const historyDialog = ref<HTMLDialogElement | null>(null)
const historyButton = ref<HTMLButtonElement | null>(null)
const historyOpen = ref(false)
const textarea = ref<HTMLTextAreaElement | null>(null)
const fieldError = ref('')
const sameRun = ref(false)
const clock = ref(Date.now())
let timer: ReturnType<typeof setInterval> | undefined
const canAsk = computed(() => store.canAskQuestion)
const accessWriteError = computed(() => store.accessBlocked && store.errors.write
  && ['FORBIDDEN', 'NOT_FOUND'].includes(store.errors.write.code) ? store.errors.write : null)
const questionLength = computed(() => codePoints(store.question.trim()))
async function initialize() {
  store.context(String(route.params.kbId), String(route.params.sessionId ?? ''))
  const started = store.epoch
  if (await store.loadDetail() && started === store.epoch) {
    await Promise.all([store.loadSessions(), ...(store.sessionId ? [store.loadMessages()] : [])])
  }
}
async function retryDetail(success: boolean) {
  const started = store.epoch
  if (success && started === store.epoch) {
    await Promise.all([store.loadSessions(), ...(store.sessionId ? [store.loadMessages()] : [])])
  }
}
onMounted(() => { void initialize(); timer = setInterval(() => { clock.value = Date.now() }, 1000) })
onBeforeUnmount(() => { clearInterval(timer); store.context() })
function confirmLeaving() { return (!store.question.trim() && !store.pending) || window.confirm('离开将清空未提交内容及本次恢复信息。已提交请求可能仍完成，之后请核查历史。继续离开？') }
onBeforeRouteLeave(confirmLeaving)
onBeforeRouteUpdate(confirmLeaving)
watch(() => store.messages, () => { selectedSegment.value = null })
async function source(segment: Segment, index: number) { selectedSegment.value = segment; selectedIndex.value = index; await nextTick(); await sourceDialog.value?.open() }
async function newSession() {
  if (store.question.trim() && !window.confirm('开始新会话将清空当前未提交内容，是否继续？')) return
  if (await store.createSession()) await router.push(`/knowledge/${store.kbId}/sessions/${store.sessionId}`)
}
async function ask() {
  fieldError.value = ''
  if (!store.question.trim()) fieldError.value = '请输入问题'
  else if (questionLength.value > 2000) fieldError.value = '问题不能超过 2000 个字符'
  if (fieldError.value) { textarea.value?.focus(); return }
  if (await store.ask()) { await nextTick(); document.querySelector('.answer-record')?.scrollIntoView({ block: 'start', behavior: 'smooth' }) }
}
function keydown(event: KeyboardEvent) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); if (canAsk.value) void ask() }
}
async function retryWrite() {
  const wasSession = store.pending?.kind === 'session'
  const ok = await store.retryWrite(sameRun.value)
  sameRun.value = false
  if (ok && wasSession) await router.push(`/knowledge/${store.kbId}/sessions/${store.sessionId}`)
}
function dismissPending() { if (window.confirm('原请求可能已保存。结束本次恢复后，请核查历史再开始新的操作。')) store.dismissPending() }
function openHistory() { historyOpen.value = true; historyDialog.value?.showModal() }
function closeHistory() { historyDialog.value?.close(); historyOpen.value = false; historyButton.value?.focus() }
</script>
<template>
  <div class="breadcrumb"><RouterLink to="/knowledge">知识库</RouterLink><span>/</span><span>{{ store.space?.name ?? '详情' }}</span></div>
  <LoadingState v-if="store.busy.detail" label="正在核查知识库及权限…" />
  <ErrorPanel v-else-if="store.errors.detail" :error="store.errors.detail"><RouterLink to="/knowledge">返回知识库列表</RouterLink><ReadRetryButton channel="detail" @retried="retryDetail" /></ErrorPanel>
  <template v-else-if="store.space">
    <div v-if="store.accessBlocked" class="warning-panel" role="alert">
      当前会话或资源访问已失效，已停止写入并清除旧内容。
      <ErrorPanel v-if="accessWriteError" :error="accessWriteError" />
      <RouterLink to="/knowledge">返回授权列表</RouterLink>
    </div>
    <div class="page-heading"><div><h1>{{ store.space.name }}</h1><code class="resource-id">{{ store.kbId }}</code><div class="inline-status"><span class="badge" :class="store.space.status === 'AVAILABLE' ? 'success' : 'warning'">{{ store.space.status === 'AVAILABLE' ? '可用' : '不可用' }}</span><span class="muted small">{{ store.space.canAsk ? '问答可用' : '当前仅可查看已授权历史' }}</span></div></div><div class="heading-actions"><RouterLink class="button" :to="`/settings/${store.kbId}`">检索设置</RouterLink><button class="primary" :disabled="!store.canCreateSession" @click="newSession">＋ 新建会话</button></div></div>
    <div v-if="!store.space.canAsk" class="warning-panel">此知识库当前不可问，或当前账号缺少提问权限。已授权历史仍可查看。</div>
    <div class="workbench-grid" :class="{ 'has-source': selectedSegment }">
      <aside class="history-column panel">
        <Teleport to="#history-content" :disabled="!historyOpen" defer>
        <div class="history-list">
          <header class="section-heading"><h2>会话</h2><button class="text-button" :disabled="store.busy.sessions || store.busy.write || store.accessBlocked" @click="store.loadSessions()">刷新</button></header>
          <LoadingState v-if="store.busy.sessions" label="正在读取会话…" />
          <ErrorPanel v-else-if="store.errors.sessions" :error="store.errors.sessions"><ReadRetryButton channel="sessions" /></ErrorPanel>
          <p v-else-if="!store.sessions.items.length" class="history-empty">还没有会话。创建新会话后开始提问。</p>
          <nav v-else aria-label="会话历史"><RouterLink v-for="item in store.sessions.items" :key="item.sessionId" :to="`/knowledge/${store.kbId}/sessions/${item.sessionId}`" class="session-link" :aria-current="item.sessionId === store.sessionId ? 'page' : undefined" @click="closeHistory"><strong>会话 {{ item.sessionId.slice(0, 8) }}</strong><time :datetime="item.createdAt">{{ new Date(item.createdAt).toLocaleString('zh-CN') }}</time></RouterLink></nav>
          <button v-if="store.sessions.nextCursor" :disabled="store.busy.sessions || store.busy.write || store.accessBlocked" @click="store.loadSessions(true)">加载更多会话</button>
          <p class="small muted history-foot">仅当前身份与本库的会话。服务重启后清空。</p>
        </div>
        </Teleport>
      </aside>
      <section class="conversation panel" aria-label="问答工作区" :aria-busy="!!store.busy.messages || !!store.busy.write">
        <header class="conversation-heading"><div><h2>{{ store.sessionId ? '问答与历史' : '开始知识检索' }}</h2><span class="small muted">原文片段 · 逐段来源 · 本地授权资料</span></div><button ref="historyButton" class="mobile-history" @click="openHistory">会话历史</button><button v-if="store.sessionId" class="text-button" :disabled="store.busy.messages || store.busy.write || store.accessBlocked" @click="store.loadMessages()">刷新历史</button></header>
        <div class="message-list">
          <div v-if="store.notice" class="info-panel" role="status">{{ store.notice }}</div>
          <LoadingState v-if="store.busy.messages" label="正在重新核查历史与来源权限…" :rows="3" />
          <ErrorPanel v-else-if="store.errors.messages" :error="store.errors.messages"><ReadRetryButton channel="messages" /></ErrorPanel>
          <div v-else-if="!store.messages.items.length && !store.busy.write && !store.pending" class="empty-state conversation-empty"><span class="empty-symbol">⌕</span><h2>{{ store.sessionId ? '本会话还没有可见问答' : '让资料成为回答的依据' }}</h2><p>{{ store.sessionId ? '输入问题，检索当前知识库中的相关原文。' : '先创建会话，再从授权资料中查找答案。' }}</p><p class="small muted">抽取式检索，不调用模型生成内容。</p></div>
          <template v-else-if="!store.busy.messages && !store.errors.messages"><AnswerRecord v-for="message in store.messages.items" :key="message.messageId" :message="message" @source="source" /></template>
          <button v-if="store.messages.nextCursor && !store.busy.write" :disabled="store.busy.messages" @click="store.loadMessages(true)">加载更早记录</button>
          <LoadingState v-if="store.busy.write" label="正在检索或保存，请稍候…" :rows="2" />
          <div v-if="store.pending && store.errors.write" class="write-recovery">
            <ErrorPanel :error="store.errors.write" />
            <p>结果尚未确认，请先核查历史。服务若已重启，请结束本次恢复，不要重放未知写入。</p>
            <div class="button-row"><button :disabled="store.busy.messages || store.busy.sessions" @click="store.checkPendingHistory()">先核查{{ store.pending.kind === 'question' ? '问答' : '会话' }}历史</button><button @click="dismissPending">结束本次恢复</button></div>
            <label class="checkbox-label"><input v-model="sameRun" type="checkbox" />已核查历史，确认仍为同一身份、同一服务运行期</label>
            <button :disabled="!sameRun || !store.canRetryWrite(clock) || store.busy.write" @click="retryWrite">同键重试一次</button><p class="small muted">已重试 {{ store.pending.retries }}/1 次；授权或配置故障需先由操作者排查。</p>
          </div>
        </div>
        <form class="question-form" @submit.prevent="ask"><label for="question">在当前知识库中提问</label><textarea id="question" ref="textarea" v-model="store.question" rows="3" placeholder="输入需要从资料中核查的问题…" :disabled="!canAsk" :aria-invalid="!!fieldError" aria-describedby="question-help question-error" @keydown="keydown" @input="fieldError = ''"></textarea><p id="question-error" class="field-error" role="alert">{{ fieldError }}</p><div class="composer-footer"><span id="question-help" class="small muted">{{ questionLength }}/2000 · Enter 提交，Shift+Enter 换行</span><button class="primary" :disabled="!canAsk">{{ store.busy.write ? '检索中…' : '提交问题 →' }}</button></div></form>
      </section>
      <SourceDialog ref="sourceDialog" :segment="selectedSegment" :index="selectedIndex" :kb-name="store.space.name" @close="selectedSegment = null" />
    </div>
    <dialog ref="historyDialog" class="history-dialog" aria-label="会话历史" @cancel.prevent="closeHistory"><button @click="closeHistory">关闭会话历史</button><div id="history-content"></div></dialog>
    <p class="page-note">当前运行期保存会话与设置；刷新后重新认证可继续查看。<span v-if="store.traceId">追踪 ID：<code>{{ store.traceId }}</code></span></p>
  </template>
</template>
