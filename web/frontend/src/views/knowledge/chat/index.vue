<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRouter } from 'vue-router'
import { useDrafts } from '@/stores/modules/drafts'
import { useKnowledgeSpace } from '@/hooks/useKnowledgeSpace'
import { codePoints } from '@/utils/validation'
import AnswerRecord from './components/AnswerRecord.vue'
import ErrorPanel from '@/components/ErrorPanel/index.vue'
import LoadingState from '@/components/LoadingState/index.vue'
import SourceDialog from './components/SourceDialog.vue'
import ReadRetryButton from '@/components/ReadRetryButton/index.vue'

defineOptions({ name: 'WorkspaceView' })

const drafts = useDrafts()
const store = useKnowledgeSpace({
  includeSession: true,
  onReady(space) {
    if (space.sessionId) void space.loadMessages()
    const transfer = drafts.handoff
    drafts.handoff = undefined
    // 重新取得目标库的提问权后才接收一次性输入。不能通过链接填入问题或自动创建会话。
    if (transfer && transfer.kb === space.kbId && !space.sessionId && space.canCreateSession) {
      preview.value = transfer.question
    }
  },
})
const router = useRouter()
const selectedMessageId = ref('')
const selectedIndex = ref(0)
const selectedMessage = computed(() => store.messages.items.find(item => item.messageId === selectedMessageId.value))
const sourceDialog = ref<InstanceType<typeof SourceDialog> | null>(null)
const textarea = ref<HTMLTextAreaElement | null>(null)
const fieldError = ref('')
const showHistory = ref(false)
const historyRequested = ref(false)
const canAsk = computed(() => store.canAskQuestion)
const accessWriteError = computed(() => store.accessBlocked && store.errors.write
  && ['FORBIDDEN', 'NOT_FOUND'].includes(store.errors.write.code) ? store.errors.write : null)
const pendingReadChannel = computed(() => store.pending?.kind === 'session' ? 'sessions' : 'messages')
const preview = ref('')
const questionLength = computed(() => codePoints((store.sessionId ? store.question : preview.value).trim()))
const welcome = computed(() => !store.accessBlocked && !store.messages.items.length && !store.busy.messages
  && !store.busy.write && !store.errors.messages && !store.pending && !store.messageBack.length && !store.messages.nextCursor)
const noResults = computed(() => store.messages.items[0]?.resultStatus === 'NO_RESULTS' && !selectedMessage.value)
const title = computed(() => welcome.value ? '新建问答' : noResults.value ? '没有找到足够的依据' : '知识问答 · 追问与引用')
const examples = [
  { name: '设备运行', topic: '运行月报', text: '本月 A-102 运行了多少小时？' },
  { name: '接入情况', topic: '设备清单', text: '哪些设备尚未接入采集系统？' },
  { name: '政策条款', topic: '制度资料', text: '哪些条款要求保留原始记录？' },
  { name: '对照分析', topic: '对照资料', text: '两份周报的统计范围有何差异？' },
]
function fillQuestion(text: string) {
  if (!store.sessionId) {
    preview.value = text
    return
  }
  if (!canAsk.value) return
  if (store.question.trim() && store.question !== text && !window.confirm('填入问题将覆盖当前草稿，是否继续？')) return
  store.question = text
  fieldError.value = ''
  textarea.value?.focus?.()
}
function confirmLeaving() {
  return !store.authenticated || (!store.question.trim() && !store.pending && !store.questionWriteUnresolved && !store.validatingWrite)
    || window.confirm('离开将清空未提交内容及本次恢复信息。已提交请求可能仍完成，之后请核查历史。继续离开？')
}
onBeforeRouteLeave(confirmLeaving)
onBeforeRouteUpdate(confirmLeaving)

function clearSource() {
  selectedMessageId.value = ''
  selectedIndex.value = 0
}
watch([() => store.epoch, () => store.accessBlocked, () => store.sessionId], () => {
  clearSource()
  fieldError.value = ''
  preview.value = ''
  historyRequested.value = false
}, { flush: 'sync' })
watch(() => store.messages, page => {
  clearSource()
  // 大屏只默认展示本次已获权的第一处原文。窄屏弹窗必须由用户主动打开。
  const first = page.items[0]
  if (first?.segments.length && !store.accessBlocked && window.matchMedia('(min-width: 1200px)').matches) {
    selectedMessageId.value = first.messageId
  }
}, { flush: 'sync' })
async function source(messageId: string, index: number) {
  const started = store.epoch
  selectedMessageId.value = messageId
  selectedIndex.value = index
  await nextTick()
  if (started === store.epoch && selectedMessage.value?.segments[index]) await sourceDialog.value?.open()
}
async function newSession() {
  if (!store.canCreateSession) return
  if (store.question.trim() && !window.confirm('开始新会话将清空当前未提交内容，是否继续？')) return
  const started = store.epoch
  const example = preview.value
  const ok = await store.createSession()
  if (started !== store.epoch) return
  if (!ok) { await checkUnknownWrite(); return }
  const { kbId, sessionId } = store
  await router.push(`/spaces/${kbId}/chat?sessionId=${sessionId}`)
  await nextTick()
  // 仅带入当前用户确认的问题，不在地址中传递草稿，也不自动提交。
  if (example && store.authenticated && !store.accessBlocked && !store.question && store.kbId === kbId && store.sessionId === sessionId) {
    store.question = example
  }
}
function readHistory() {
  historyRequested.value = true
  void store.loadSessions(!!store.sessions.nextCursor)
}
async function checkUnknownWrite() {
  if (store.pending && ['NETWORK_ERROR', 'UPSTREAM_TIMEOUT', 'REQUEST_IN_PROGRESS'].includes(store.errors.write?.code ?? '')) await store.checkPendingHistory()
}
async function ask() {
  fieldError.value = ''
  if (!store.question.trim()) fieldError.value = '请输入问题'
  else if (questionLength.value > 2000) fieldError.value = '问题不能超过 2000 个字符'
  if (fieldError.value) { textarea.value?.focus?.(); return }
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
    // 新答案位于列表首部，滚动消息容器即可同时保留顶部的提交回执与问题。
    if (follow) document.querySelector('.message-list')?.scrollTo({ top: 0, behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
    else if (list) list.scrollTop = scrollTop + list.scrollHeight - scrollHeight
  }
}
function keydown(event: KeyboardEvent) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); if (canAsk.value) void ask() }
}
function dismissPending() { if (window.confirm('原请求可能已保存。结束本次恢复后，请核查历史再开始新的操作。')) store.dismissPending() }
</script>

<template>
  <div class="page-heading">
    <div>
      <div class="breadcrumb">
        <RouterLink to="/spaces">知识库</RouterLink><span>/</span>
        <RouterLink :to="`/spaces/${store.kbId}`">{{ store.space?.name ?? '库详情' }}</RouterLink>
        <span>/</span><span>智能问答</span>
      </div>
      <h1>{{ title }}</h1>
    </div>
    <div v-if="store.space || store.accessBlocked" class="heading-actions">
      <RouterLink class="button" :to="`/spaces/${store.kbId}/history`">{{ noResults ? '返回会话列表' : '历史会话' }}</RouterLink>
      <RouterLink class="button" :to="`/spaces/${store.kbId}/settings`">检索设置</RouterLink>
      <button v-if="!welcome || store.sessionId" class="primary" :disabled="!store.canCreateSession" @click="newSession">新建会话</button>
    </div>
  </div>
  <LoadingState v-if="store.busy.detail" label="正在核查知识库及权限…" />
  <ErrorPanel v-else-if="store.errors.detail" :error="store.errors.detail"><RouterLink to="/spaces">返回知识库列表</RouterLink><ReadRetryButton channel="detail" /></ErrorPanel>
  <template v-else-if="store.space || store.accessBlocked">
    <div v-if="store.accessBlocked" class="warning-panel" role="alert">
      当前会话或资源访问已失效，已停止写入并清除旧内容。
      <ErrorPanel v-if="accessWriteError" :error="accessWriteError" />
      <ErrorPanel v-if="store.errors.sessions" :error="store.errors.sessions" />
      <RouterLink to="/spaces">返回授权列表</RouterLink>
    </div>
    <div v-else-if="!store.space?.canAsk" class="warning-panel">此知识库当前不可问，或当前账号缺少提问权限。已授权历史仍可查看。</div>
    <div v-if="!store.accessBlocked && !store.busy.write && (store.questionWriteUnresolved || store.sessionWriteUnresolved)" class="warning-panel" role="status">{{ store.writePauseMessage }}{{ store.questionWriteUnresolved && !store.questionWaiting ? '当前会话暂停提交新问题。' : '' }}{{ store.sessionWriteUnresolved ? '当前知识库暂停创建会话。' : '' }}可查看已授权历史；切页或重新获权不会解除待核实保护。</div>
    <div :class="welcome ? 'v3-split chat-welcome' : 'chat-workspace'" :data-source="!!selectedMessage" :data-history="showHistory" :data-empty="noResults">
      <section v-if="welcome" class="v3-primary">
        <h2>想先核实什么？</h2>
        <p class="chat-summary">从授权资料中查找原文和数据。以下是提问示例。</p>
        <div class="question-examples">
          <button
            v-for="item in examples" :key="item.name" class="question-example"
            :aria-pressed="(store.sessionId ? store.question : preview) === item.text"
            :disabled="store.sessionId ? !canAsk : !store.canCreateSession" @click="fillQuestion(item.text)"
          >
            <strong>{{ item.name }}</strong><span>{{ item.topic }}</span>
            <span>{{ item.text }}</span><span>{{ store.sessionId ? '填入问题' : '选用示例' }}</span>
          </button>
        </div>
      </section>
      <aside v-else-if="!noResults && store.space" id="recent-sessions" class="recent-sessions" aria-label="最近会话">
        <h2>最近会话</h2>
        <RouterLink class="button" :to="`/spaces/${store.kbId}/history`">查看全部历史会话</RouterLink>
        <ol v-if="store.sessionId || store.sessions.items.length">
          <li v-if="store.sessionId && !store.sessions.items.some(item => item.sessionId === store.sessionId)">
            <div class="recent-session current">
              <strong>{{ store.messages.items[0]?.question || '当前会话' }}</strong>
              <span>会话 {{ store.sessionId.slice(-8) }}</span>
            </div>
          </li>
          <li v-for="item in store.sessions.items" :key="item.sessionId">
            <RouterLink class="recent-session" :class="{ current: item.sessionId === store.sessionId }" :to="`/spaces/${store.kbId}/chat?sessionId=${item.sessionId}`">
              <strong>{{ item.sessionId === store.sessionId && store.messages.items[0] ? store.messages.items[0].question : '会话 ' + item.sessionId.slice(-8) }}</strong>
              <time :datetime="item.createdAt">{{ new Date(item.createdAt).toLocaleString('zh-CN') }}</time>
            </RouterLink>
          </li>
        </ol>
        <template v-if="store.pending?.kind !== 'session'">
          <LoadingState v-if="store.busy.sessions" label="正在读取会话历史…" />
          <ErrorPanel v-else-if="store.errors.sessions" :error="store.errors.sessions"><ReadRetryButton channel="sessions" /></ErrorPanel>
          <button v-else-if="!historyRequested || store.sessions.nextCursor" :disabled="store.busy.write || store.accessBlocked" @click="readHistory">
            {{ historyRequested ? '加载更早的会话' : '加载会话历史' }}
          </button>
          <p v-else class="muted">已显示本次返回的会话</p>
        </template>
      </aside>
      <section class="chat-center" :class="{ 'v3-inspector question-inspector': welcome }" aria-label="问答工作区" :aria-busy="!!store.busy.messages || !!store.busy.write">
        <h2 v-if="welcome">新建问答</h2>
        <div v-else-if="store.space" class="chat-toolbar">
          <button v-if="!noResults" class="text-button history-toggle" :aria-expanded="showHistory" aria-controls="recent-sessions" @click="showHistory = !showHistory">
            {{ showHistory ? '收起会话' : '最近会话' }}
          </button>
          <button v-if="store.sessionId" class="text-button" :disabled="store.busy.messages || store.busy.write || store.accessBlocked || !!store.errors.messages" @click="store.loadMessages()">刷新历史</button>
        </div>
        <div v-if="!welcome || store.notice" class="message-list" aria-live="polite" aria-relevant="additions text">
          <div v-if="store.notice" class="info-panel" role="status">{{ store.notice }}</div>
          <LoadingState v-if="store.busy.messages" label="正在重新核查历史与来源权限…" :rows="3" />
          <ErrorPanel v-else-if="store.errors.messages" :error="store.errors.messages"><ReadRetryButton channel="messages" /></ErrorPanel>
          <template v-else>
            <AnswerRecord
              v-for="message in store.messages.items" :key="message.messageId" :message="message"
              :selected-index="selectedMessageId === message.messageId ? selectedIndex : undefined"
              @source="source(message.messageId, $event)"
            />
          </template>
          <div v-if="!store.errors.messages && !store.busy.write" class="button-row">
            <button v-if="store.messageBack.length" :disabled="store.busy.messages" @click="store.previousMessages()">上一页记录</button>
            <button v-if="store.messages.nextCursor" :disabled="store.busy.messages" @click="store.loadMessages(true)">加载更早记录</button>
          </div>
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
        <form :class="welcome ? 'new-question-form' : 'question-form'" @submit.prevent="ask">
          <dl v-if="welcome" class="new-question-fields">
            <dt>知识库</dt><dd>{{ store.space?.name }}</dd>
            <dt>问答方式</dt><dd>授权原文检索</dd>
            <dt>检索范围</dt><dd>当前知识库中可阅读的资料</dd>
          </dl>
          <label for="question" :class="{ 'sr-only': !welcome }">输入问题</label>
          <textarea
            id="question" ref="textarea" :value="store.sessionId ? store.question : preview" :rows="welcome ? 2 : 3"
            :placeholder="!store.sessionId ? '先新建会话，再输入问题' : noResults ? '修改问题后重新提问…' : '输入需要从资料中核查的问题…'"
            :disabled="!canAsk" :aria-invalid="!!fieldError" aria-describedby="question-help question-error"
            @keydown="keydown" @input="store.question = ($event.target as HTMLTextAreaElement).value; fieldError = ''"
          ></textarea>
          <p id="question-error" class="field-error" role="alert">{{ fieldError }}</p>
          <p v-if="welcome" class="question-tip">
            {{ store.sessionId ? '仅检索已有阅读权限的资料。提交前可以修改问题。' : '新建会话后可编辑并提交问题。选用示例不会自动发送。' }}
          </p>
          <div :class="welcome ? 'question-actions' : 'composer-footer'">
            <span id="question-help" class="muted">{{ questionLength }}/2000 · Enter 提交，Shift+Enter 换行</span>
            <button v-if="welcome && !store.sessionId" type="button" class="primary" :disabled="!store.canCreateSession" @click="newSession">新建会话</button>
            <button v-else type="submit" class="primary" :disabled="!canAsk">{{ store.busy.write ? '检索中…' : '提交问题 →' }}</button>
          </div>
        </form>
        <p v-if="!welcome" class="chat-note">助手回答需核对来源，确认后才可作为事实使用。</p>
      </section>
      <aside v-if="noResults" class="empty-advice">
        <h2>补充依据或修改问题</h2>
        <p>试试更明确的设备名称、时间范围或文档中的关键词。</p>
        <dl>
          <dt>已检索</dt><dd>{{ store.space?.name }}</dd>
          <dt>匹配内容</dt><dd>0 个片段</dd>
          <dt>引用</dt><dd>0 条</dd>
          <dt>当前结论</dt><dd>没有找到足够的依据</dd>
        </dl>
        <button class="primary" :disabled="!canAsk" @click="fillQuestion(store.messages.items[0].question)">修改原问题</button>
      </aside>
      <SourceDialog
        ref="sourceDialog" :segments="selectedMessage?.segments ?? []" :index="selectedIndex" :kb-name="store.space?.name ?? ''"
        @close="clearSource" @select="selectedIndex = $event"
      />
    </div>
    <p v-if="store.traceId && (store.pending || store.errors.messages || store.errors.sessions)" class="page-note">追踪 ID：<code>{{ store.traceId }}</code></p>
  </template>
</template>
