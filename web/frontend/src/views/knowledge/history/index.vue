<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useKnowledgeSpace } from '@/hooks/useKnowledgeSpace'
import ErrorPanel from '@/components/ErrorPanel/index.vue'
import LoadingState from '@/components/LoadingState/index.vue'
import ReadRetryButton from '@/components/ReadRetryButton/index.vue'

defineOptions({ name: 'HistoryView' })

const store = useKnowledgeSpace({ onReady: space => void space.loadSessions() })
const selectedId = ref('')
const selected = computed(() => store.sessions.items.find(item => item.sessionId === selectedId.value) ?? store.sessions.items[0])
const openSession = (id: string) => `/spaces/${store.kbId}/chat?sessionId=${id}`
watch(() => store.sessions.items, items => {
  if (!items.length) selectedId.value = ''
}, { flush: 'sync' })
</script>

<template>
  <div class="page-heading">
    <div>
      <div class="breadcrumb">
        <RouterLink to="/spaces">知识库</RouterLink><span>/</span>
        <RouterLink :to="`/spaces/${store.kbId}`">{{ store.space?.name ?? '库详情' }}</RouterLink><span>/</span><span>智能问答</span>
      </div>
      <h1>历史会话</h1>
    </div>
    <div class="heading-actions">
      <button v-if="store.space" :disabled="store.busy.sessions || store.accessBlocked || !!store.errors.sessions" @click="store.loadSessions()">刷新</button>
      <RouterLink v-if="store.space && !store.accessBlocked" class="button" :to="`/spaces/${store.kbId}/chat`">返回智能问答</RouterLink>
    </div>
  </div>
  <LoadingState v-if="store.busy.detail" label="正在核查知识库…" />
  <ErrorPanel v-else-if="store.errors.detail" :error="store.errors.detail"><ReadRetryButton channel="detail" /><RouterLink to="/spaces">返回授权列表</RouterLink></ErrorPanel>
  <ErrorPanel v-else-if="store.accessBlocked && store.errors.sessions" :error="store.errors.sessions"><RouterLink to="/spaces">返回授权列表</RouterLink></ErrorPanel>
  <div v-else-if="store.space" class="v3-split history-layout">
    <section class="v3-primary" aria-label="当前知识库会话" :aria-busy="!!store.busy.sessions">
      <h2>我的历史会话</h2>
      <p class="chat-summary">仅显示当前知识库内由我创建的会话，按创建时间倒序排列。</p>
      <div class="history-tabs"><span>全部记录</span></div>
      <LoadingState v-if="store.busy.sessions" label="正在读取会话历史…" />
      <ErrorPanel v-else-if="store.errors.sessions" :error="store.errors.sessions"><ReadRetryButton channel="sessions" /></ErrorPanel>
      <div v-else-if="!store.sessions.items.length" class="empty-state">
        <h2>暂无历史</h2><p>本次运行中还没有可见会话。</p>
        <RouterLink v-if="store.space.canAsk" :to="`/spaces/${store.kbId}/chat`">开始提问 →</RouterLink>
      </div>
      <template v-else>
        <ol class="history-records">
          <li v-for="item in store.sessions.items" :key="item.sessionId" :class="{ selected: selected?.sessionId === item.sessionId }">
            <button :aria-pressed="selected?.sessionId === item.sessionId" aria-controls="session-details" @click="selectedId = item.sessionId">
              <strong>会话 {{ item.sessionId.slice(-8) }}</strong>
              <time :datetime="item.createdAt">{{ new Date(item.createdAt).toLocaleString('zh-CN') }}</time>
            </button>
            <RouterLink :to="openSession(item.sessionId)" :aria-label="`打开会话 ${item.sessionId}`">打开会话</RouterLink>
          </li>
        </ol>
        <p class="history-count">已加载 {{ store.sessions.items.length }} 条会话记录</p>
      </template>
    </section>
    <aside id="session-details" class="v3-inspector question-inspector" aria-label="恢复会话">
      <h2>恢复会话</h2>
      <dl v-if="selected && !store.errors.sessions && !store.busy.sessions" class="history-meta" aria-live="polite">
        <dt>所选会话</dt><dd>{{ selected.sessionId }}</dd>
        <dt>创建时间</dt><dd>{{ new Date(selected.createdAt).toLocaleString('zh-CN') }}</dd>
        <dt>所属知识库</dt><dd>{{ store.space.name }}</dd>
        <dt>当前权限</dt><dd>打开后重新检查消息与来源权限</dd>
      </dl>
      <p v-else class="muted">选择会话后可查看详情。</p>
      <p class="question-tip">历史记录保留原始回答版本。只有仍获授权的来源可见。服务重启后，本次运行中的会话会清空。</p>
      <div class="question-actions">
        <button v-if="store.sessions.nextCursor && !store.errors.sessions" :disabled="store.busy.sessions || store.accessBlocked" @click="store.loadSessions(true)">加载更多会话</button>
        <RouterLink v-if="selected && !store.errors.sessions && !store.busy.sessions" class="button primary" :to="openSession(selected.sessionId)">打开原会话</RouterLink>
      </div>
    </aside>
  </div>
</template>
