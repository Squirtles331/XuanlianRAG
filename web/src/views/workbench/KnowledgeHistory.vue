<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useWorkspace } from '@/stores/modules/workspace'
import ErrorPanel from '@/components/ErrorPanel/index.vue'
import ReadRetryButton from '@/components/ReadRetryButton/index.vue'
import type { Space } from '@/types/knowledge'

const props = defineProps<{ conversation: boolean; selected?: Space; ready: boolean }>()
const store = useWorkspace()
const router = useRouter()
const reading = ref(false)
const search = ref('')
const selectedId = ref('')
const busy = computed(() => store.busy.detail || store.busy.sessions || store.busy.spaces)
const channel = computed(() => store.errors.detail ? 'detail' : store.errors.sessions ? 'sessions' : 'spaces')
const problem = computed(() => store.errors[channel.value])
const records = computed(() => reading.value && !store.accessBlocked && !problem.value
  ? store.sessions.items.filter(item => item.sessionId.includes(search.value.trim())
    || new Date(item.createdAt).toLocaleString('zh-CN').includes(search.value.trim())) : [])
const current = computed(() => records.value.find(item => item.sessionId === selectedId.value) ?? records.value[0])
const space = computed(() => reading.value ? store.space : props.selected)
const allowed = computed(() => space.value?.status === 'AVAILABLE' && !store.accessBlocked &&
  store.authenticated && !busy.value && !store.errors[channel.value])
const openPath = computed(() => allowed.value && current.value && reading.value
  ? '/spaces/' + store.kbId + '/chat?sessionId=' + current.value.sessionId : '')
// 在用户选择知识库并请求历史后，重新核对详情。切库时由 store 清空全部旧结果。
// 记录只保存会话标识，正文和来源通过原会话页面重新授权读取。
watch(() => store.space, value => {
  if (reading.value && value?.kbId === store.kbId && value.status === 'AVAILABLE' && !store.accessBlocked) {
    void store.loadSessions()
  }
})
function read() {
  if (!props.selected || !props.ready || reading.value) return
  const id = props.selected.kbId
  reading.value = true
  store.context(id)
  void store.loadDetail()
}
function change() {
  if (store.accessBlocked || !store.authenticated) return
  reading.value = false
  selectedId.value = search.value = ''
  store.context()
  void store.loadSpaces()
}
function open() {
  if (openPath.value) void router.push(openPath.value)
}
</script>

<template>
  <div :class="conversation ? 'chat-workspace' : 'v3-split history-layout'"
    :data-source="conversation" :data-history="conversation">
    <section :class="conversation ? 'recent-sessions' : 'v3-primary'" :aria-busy="!!busy">
      <h2>{{ conversation ? '最近会话' : '我的历史会话' }}</h2>
      <p v-if="!conversation" class="chat-summary">仅显示当前知识库内由我创建的会话，按创建时间倒序排列。</p>
      <div class="history-tools">
        <button v-if="reading" class="space-toggle" @click="change">切换知识库</button>
        <slot v-else />
        <input v-if="reading" v-model="search" maxlength="80" type="search" placeholder="搜索编号或时间" aria-label="搜索历史会话">
      </div>
      <p v-if="busy" role="status" class="bench-note">正在核对访问权限…</p>
      <ErrorPanel v-else-if="problem" :error="problem"><ReadRetryButton :channel="channel" /></ErrorPanel>
      <p v-else-if="!space" class="bench-note">暂无可选知识库。</p>
      <p v-else-if="!allowed" class="bench-note">当前知识库暂不可用。</p>
      <template v-else-if="reading">
        <ol :class="conversation ? 'sessions-list' : 'history-records'">
          <li v-for="item in records" :key="item.sessionId" :class="{ selected: current === item }">
            <button :aria-pressed="current === item" @click="selectedId = item.sessionId">
              <strong>会话 {{ item.sessionId.slice(-8) }}</strong>
              <time :datetime="item.createdAt">{{ new Date(item.createdAt).toLocaleString('zh-CN') }}</time>
            </button>
          </li>
        </ol>
        <p v-if="!records.length" class="bench-note">{{ search.trim() ? '没有匹配的会话。' : '暂无可见会话。' }}</p>
        <button v-if="store.sessions.nextCursor" @click="store.loadSessions(true)">加载更多会话</button>
      </template>
      <template v-else>
        <button @click="read" class="history-load">读取历史会话</button>
        <RouterLink v-if="!conversation" class="button" to="/workspace/questions/new">新建问答</RouterLink>
      </template>
    </section>
    <section v-if="conversation" class="chat-center history-center">
      <div class="history-welcome">
        <div class="answer-meta"><span class="answer-icon"></span><h2>知库助手</h2></div>
        <h3>{{ current ? '会话 ' + current.sessionId.slice(-8) : '选择会话，继续追问' }}</h3>
        <p>{{ current ? '打开原会话后可查看已授权的回答，并核对引用片段。' : '读取历史会话后，从列表选择需要核实的问答。也可以新建会话。' }}</p>
        <div class="bench-actions">
          <RouterLink to="/workspace/questions/sources">核对原文</RouterLink>
          <RouterLink to="/workspace/questions/feedback">反馈纠错</RouterLink>
          <RouterLink to="/workspace/questions/settings">检索设置</RouterLink>
        </div>
      </div>
      <div class="question-form">
        <slot name="question" :space="space" :allowed="allowed" />
      </div>
      <p class="chat-note">原会话可继续追问，新问题将在下一页确认后发送。</p>
    </section>
    <aside :class="conversation ? 'source-preview' : 'v3-inspector question-inspector'">
      <h2>{{ conversation ? '核对原文' : '恢复会话' }}</h2>
      <dl :class="conversation ? 'source-paper' : 'history-meta'" aria-live="polite">
        <dt>所属知识库</dt><dd>{{ space?.name || '未选择' }}</dd>
        <dt>所选会话</dt><dd>{{ current?.sessionId || '未选择' }}</dd>
        <dt>创建时间</dt><dd>{{ current ? new Date(current.createdAt).toLocaleString('zh-CN') : '选择会话后显示' }}</dd>
        <dt>当前权限</dt><dd>打开后重新检查消息与来源权限</dd>
      </dl>
      <p class="question-tip">历史记录保留原始回答版本。只能查看当前有权访问的来源。</p>
      <div class="question-actions">
        <button v-if="current" class="primary" :disabled="!openPath" @click="open">打开原会话</button>
        <button v-else-if="!reading" class="primary" :disabled="!ready" @click="read">打开历史会话</button>
        <button v-else :disabled="!!busy" @click="change">重新选择知识库</button>
      </div>
    </aside>
  </div>
</template>
<style scoped>
.history-tools{display:flex;flex-wrap:wrap;gap:12px;margin-bottom:clamp(20px,2.3vw,60px)}
.history-tools>*{max-width:100%;min-width:0}
.history-load{margin:0 14px 16px 0}
.sessions-list button{width:100%;border:0;background:none;text-align:left;display:grid;justify-content:start;padding:16px}
.sessions-list [aria-pressed=true]{background:var(--surface)}
.sessions-list time{font-size:var(--chat-muted);color:var(--muted)}
.history-center{justify-content:space-between}
.history-welcome{padding-top:clamp(46px,9.76vw,250px);flex:1}
.history-welcome h3{margin:clamp(22px,1.95vw,50px) 0}
.history-welcome .bench-actions{margin-top:clamp(24px,3.9vw,100px);font-size:var(--chat-small)}
.source-preview{display:flex;flex-direction:column;background:var(--bg);padding:clamp(22px,1.8vw,46px);--source-gap:clamp(20px,1.8vw,46px)}
.source-preview .source-paper{margin:clamp(24px,2.34vw,60px) 0}
.source-preview dt,.question-tip{color:var(--muted);font-size:var(--chat-small)}
.source-preview dd{margin:10px 0 clamp(24px,2.7vw,70px)}
.source-preview .question-tip{margin-top:auto}
@media(max-width:1199px){.chat-workspace .history-center{height:auto}.history-welcome{padding-bottom:28px}}
</style>
