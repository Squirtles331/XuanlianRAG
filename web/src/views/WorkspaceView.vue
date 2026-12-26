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
const textarea = ref<HTMLTextAreaElement | null>(null)
const fieldError = ref('')
const canAsk = computed(() => store.canAskQuestion)
const canEdit = computed(() => store.authenticated && !store.accessBlocked && store.space?.canAsk && store.sessionId && !store.busy.write && !store.busy.messages && !store.pending && !store.questionWriteUnresolved && !store.validatingWrite)
const accessWriteError = computed(() => store.accessBlocked && store.errors.write
  && ['FORBIDDEN', 'NOT_FOUND'].includes(store.errors.write.code) ? store.errors.write : null)
const pendingReadChannel = computed(() => store.pending?.kind === 'session' ? 'sessions' : 'messages')
const questionLength = computed(() => codePoints(store.question.trim()))
async function initialize() {
  store.context(String(route.params.kbId), String(route.query.sessionId ?? route.params.sessionId ?? ''))
  const started = store.epoch
  await store.loadDetail()
  if (started !== store.epoch) return
}
watch(() => store.space?.kbId, value => { if (value === store.kbId && store.sessionId) void store.loadMessages() })
onMounted(() => { void initialize() })
onBeforeUnmount(() => store.context())
function confirmLeaving() { return !store.authenticated || (!store.question.trim() && !store.pending && !store.questionWriteUnresolved && !store.validatingWrite) || window.confirm('离开将清空未提交内容及本次恢复信息。已提交请求可能仍完成，之后请核查历史。继续离开？') }
onBeforeRouteLeave(confirmLeaving)
onBeforeRouteUpdate(confirmLeaving)
watch([() => store.messages, () => store.epoch, () => store.accessBlocked], () => { selectedSegment.value = null }, { flush: 'sync' })
async function source(segment: Segment, index: number) {
  const started = store.epoch
  selectedSegment.value = segment; selectedIndex.value = index
  await nextTick()
  if (started === store.epoch && selectedSegment.value === segment) await sourceDialog.value?.open()
}
async function newSession() {
  if (store.question.trim() && !window.confirm('开始新会话将清空当前未提交内容，是否继续？')) return
  const started = store.epoch
  const ok = await store.createSession()
  if (started !== store.epoch) return
  if (ok) await router.push(`/spaces/${store.kbId}/chat?sessionId=${store.sessionId}`)
  else await checkUnknownWrite()
}
async function checkUnknownWrite() {
  if (store.pending && ['NETWORK_ERROR', 'UPSTREAM_TIMEOUT', 'REQUEST_IN_PROGRESS'].includes(store.errors.write?.code ?? '')) await store.checkPendingHistory()
}
async function ask() {
  fieldError.value = ''
  if (!store.question.trim()) fieldError.value = '请输入问题'
  else if (questionLength.value > 2000) fieldError.value = '问题不能超过 2000 个字符'
  if (fieldError.value) { textarea.value?.focus(); return }
  const list = document.querySelector('.message-list')
  const follow = !list || list.scrollHeight - list.scrollTop - list.clientHeight < 80
  const scrollTop = list?.scrollTop ?? 0
  const scrollHeight = list?.scrollHeight ?? 0
  const started = store.epoch
  const ok = await store.ask()
  if (started !== store.epoch) return
  if (!ok) await checkUnknownWrite()
  if (ok) {
    await nextTick()
    if (follow) document.querySelector('.answer-record')?.scrollIntoView({ block: 'nearest', behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
    else if (list) list.scrollTop = scrollTop + list.scrollHeight - scrollHeight
  }
}
function keydown(event: KeyboardEvent) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); if (canAsk.value) void ask() }
}
function dismissPending() { if (window.confirm('原请求可能已保存。结束本次恢复后，请核查历史再开始新的操作。')) store.dismissPending() }
</script>
<template>
  <div class="breadcrumb"><RouterLink to="/spaces">知识库</RouterLink><span>/</span><span>{{ store.space?.name ?? '详情' }}</span></div>
  <LoadingState v-if="store.busy.detail" label="正在核查知识库及权限…" />
  <ErrorPanel v-else-if="store.errors.detail" :error="store.errors.detail"><RouterLink to="/spaces">返回知识库列表</RouterLink><ReadRetryButton channel="detail" /></ErrorPanel>
  <template v-else-if="store.space || store.accessBlocked">
    <div v-if="store.accessBlocked" class="warning-panel" role="alert">
      当前会话或资源访问已失效，已停止写入并清除旧内容。
      <ErrorPanel v-if="accessWriteError" :error="accessWriteError" />
      <RouterLink to="/spaces">返回授权列表</RouterLink>
    </div>
    <div class="page-heading"><div><h1>{{ store.space?.name ?? '资源不可访问' }}</h1><code class="resource-id">{{ store.kbId }}</code><div class="inline-status"><span class="badge" :class="store.space?.status === 'AVAILABLE' ? 'success' : 'warning'">{{ store.space?.status === 'AVAILABLE' ? '可用' : '不可用' }}</span><span class="muted small">{{ store.space?.canAsk ? '问答可用' : '当前仅可查看已授权历史' }}</span></div></div><div class="heading-actions"><RouterLink class="button" :to="`/spaces/${store.kbId}/settings`">检索设置</RouterLink><button class="primary" :disabled="!store.canCreateSession" @click="newSession">＋ 新建会话</button></div></div>
    <div v-if="!store.space?.canAsk" class="warning-panel">此知识库当前不可问，或当前账号缺少提问权限。已授权历史仍可查看。</div>
    <div v-if="!store.accessBlocked && (store.questionWriteUnresolved || store.sessionWriteUnresolved)" class="warning-panel" role="status">{{ store.writePauseMessage }}{{ store.questionWriteUnresolved && !store.questionWaiting ? '当前会话暂停提交新问题。' : '' }}{{ store.sessionWriteUnresolved ? '当前知识库暂停创建会话。' : '' }}可查看已授权历史；切页或重新获权不会解除待核实保护。</div>
    <div class="workbench-grid" :class="{ 'has-source': selectedSegment }">
      <section class="conversation panel" aria-label="问答工作区" :aria-busy="!!store.busy.messages || !!store.busy.write">
        <header class="conversation-heading"><div><h2>{{ store.sessionId ? '问答与历史' : '开始知识检索' }}</h2><span class="small muted">原文片段 · 逐段来源 · 本地授权资料</span></div><RouterLink :to="`/spaces/${store.kbId}/history`">会话历史 →</RouterLink><button v-if="store.sessionId" class="text-button" :disabled="store.busy.messages || store.busy.write || store.accessBlocked || !!store.errors.messages" @click="store.loadMessages()">刷新历史</button></header>
        <div class="message-list" aria-live="polite" aria-relevant="additions text">
          <div v-if="store.notice" class="info-panel" role="status">{{ store.notice }}</div>
          <LoadingState v-if="store.busy.messages" label="正在重新核查历史与来源权限…" :rows="3" />
          <ErrorPanel v-else-if="store.errors.messages" :error="store.errors.messages"><ReadRetryButton channel="messages" /></ErrorPanel>
          <div v-else-if="!store.messages.items.length && !store.busy.write && !store.pending" class="empty-state conversation-empty"><span class="empty-symbol">⌕</span><h2>{{ store.sessionId ? '本会话还没有可见问答' : '让资料成为回答的依据' }}</h2><p>{{ store.sessionId ? '输入问题，检索当前知识库中的相关原文。' : '先创建会话，再从授权资料中查找答案。' }}</p><p class="small muted">抽取式检索，不调用模型生成内容。</p></div>
          <template v-else-if="!store.busy.messages && !store.errors.messages"><AnswerRecord v-for="message in store.messages.items" :key="message.messageId" :message="message" @source="source" /></template>
          <div v-if="!store.errors.messages && !store.busy.write" class="button-row"><button v-if="store.messageBack.length" :disabled="store.busy.messages" @click="store.previousMessages()">上一页记录</button><button v-if="store.messages.nextCursor" :disabled="store.busy.messages" @click="store.loadMessages(true)">加载更早记录</button></div>
          <LoadingState v-if="store.busy.write" label="正在检索或保存，请稍候…" :rows="2" />
          <div v-if="store.pending && store.errors.write" class="write-recovery">
            <ErrorPanel :error="store.errors.write" />
            <p v-if="store.pendingWriteState === 'rejected'">本次请求已明确拒绝。结束本次恢复后，可修正输入并按当前权限提交新请求。</p>
            <p v-else-if="store.pendingWriteState === 'temporary'">本次请求因临时拥塞被拒绝。结束本次恢复并等到指定等待期结束后，可输入确实不同的新问题；原问题禁止换键补发。</p>
            <p v-else-if="store.pendingWriteState === 'capacity'">本轮容量已满，服务端没有提供等待期。请查看授权历史，禁止循环提交或换键补发。</p>
            <p v-else-if="store.pendingWriteState === 'in-progress'">原请求仍在处理中。请核查历史，不能将等待完成或空页作为未提交证明。</p>
            <p v-else-if="store.pendingWriteState === 'invalid'">写入响应异常，不能确认安全恢复条件。请使用追踪 ID 核查，当前范围保持保护。</p>
            <p v-else-if="store.pendingWriteState === 'temporary-protected'">已返回临时拒绝，但暂不能安全区分新的独立提交。当前范围保持保护，原意图禁止换键补发。</p>
            <p v-else>结果尚未确认，请先核查历史。空页不证明未提交；无法确认运行期或提交结果时不得重发。</p>
            <div class="button-row"><button :disabled="store.busy.messages || store.busy.sessions || !!store.errors[pendingReadChannel]" @click="store.checkPendingHistory()">先核查{{ store.pending.kind === 'question' ? '问答' : '会话' }}历史</button><button @click="dismissPending">结束本次恢复</button></div>
            <p v-if="store.pendingWriteState !== 'rejected'" class="small muted">现有接口无法独立核实运行实例和原请求未提交，当前禁止重发。历史空页不是未提交证明。</p>
            <LoadingState v-if="store.pending.kind === 'session' && store.busy.sessions" label="正在核查会话历史…" />
            <ErrorPanel v-else-if="store.pending.kind === 'session' && store.errors.sessions" :error="store.errors.sessions"><ReadRetryButton channel="sessions" /></ErrorPanel>
            <section v-if="store.pending.kind === 'session' && store.pending.historyChecked && !store.busy.sessions && !store.errors.sessions" aria-label="已核查的会话">
              <h3>本次核查返回的会话</h3><p v-if="!store.sessions.items.length">没有可见会话，原创建结果仍待核实。</p>
              <RouterLink v-for="item in store.sessions.items" :key="item.sessionId" class="session-link" :to="`/spaces/${store.kbId}/chat?sessionId=${item.sessionId}`">会话 {{ item.sessionId }} · {{ item.createdAt }}</RouterLink>
              <RouterLink :to="`/spaces/${store.kbId}/history`">查看完整授权会话列表 →</RouterLink>
            </section>
          </div>
        </div>
        <form class="question-form" @submit.prevent="ask"><label for="question">在当前知识库中提问</label><textarea id="question" ref="textarea" v-model="store.question" rows="3" placeholder="输入需要从资料中核查的问题…" :disabled="!canEdit" :aria-invalid="!!fieldError" aria-describedby="question-help question-error" @keydown="keydown" @input="fieldError = ''"></textarea><p id="question-error" class="field-error" role="alert">{{ fieldError }}</p><div class="composer-footer"><span id="question-help" class="small muted">{{ questionLength }}/2000 · Enter 提交，Shift+Enter 换行</span><button class="primary" :disabled="!canAsk">{{ store.busy.write ? '检索中…' : '提交问题 →' }}</button></div></form>
      </section>
      <SourceDialog ref="sourceDialog" :segment="selectedSegment" :index="selectedIndex" :kb-name="store.space?.name ?? '资源不可访问'" @close="selectedSegment = null" />
    </div>

    <p class="page-note">当前运行期保存会话与设置；刷新后重新认证可继续查看。<span v-if="store.traceId">追踪 ID：<code>{{ store.traceId }}</code></span></p>
  </template>
</template>
