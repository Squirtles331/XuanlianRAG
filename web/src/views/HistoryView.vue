<script setup lang="ts">
import { onBeforeUnmount, onMounted, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useWorkspace } from '../stores/workspace'
import ErrorPanel from '../components/ErrorPanel.vue'
import LoadingState from '../components/LoadingState.vue'
import ReadRetryButton from '../components/ReadRetryButton.vue'
const store = useWorkspace()
const route = useRoute()
async function load() {
  store.context(String(route.params.kbId))
  await store.loadDetail()
}
watch(() => store.space?.kbId, value => { if (value === store.kbId) void store.loadSessions() })
onMounted(() => { void load() })
onBeforeUnmount(() => store.context())
</script>
<template>
  <div class="breadcrumb"><RouterLink to="/spaces">知识库</RouterLink><span>/</span><RouterLink :to="`/spaces/${store.kbId}`">{{ store.space?.name ?? '库详情' }}</RouterLink><span>/</span><span>历史</span></div>
  <div class="page-heading"><div><p class="eyebrow">CONVERSATION HISTORY</p><h1>会话历史</h1><p class="muted">本人在当前知识库的会话，按创建时间倒序排列。</p></div><RouterLink v-if="store.space?.canAsk && !store.accessBlocked" class="button" :to="`/spaces/${store.kbId}/chat`">开始提问 →</RouterLink></div>
  <LoadingState v-if="store.busy.detail" label="正在核查知识库…" />
  <ErrorPanel v-else-if="store.errors.detail" :error="store.errors.detail"><ReadRetryButton channel="detail" /><RouterLink to="/spaces">返回授权列表</RouterLink></ErrorPanel>
  <ErrorPanel v-else-if="store.accessBlocked && store.errors.sessions" :error="store.errors.sessions"><RouterLink to="/spaces">返回授权列表</RouterLink></ErrorPanel>
  <section v-else-if="store.space" class="panel history-page" aria-label="当前知识库会话" :aria-busy="!!store.busy.sessions">
    <div class="section-heading"><h2>{{ store.space.name }}</h2><button :disabled="store.busy.sessions || store.accessBlocked || !!store.errors.sessions" @click="store.loadSessions()">刷新</button></div>
    <LoadingState v-if="store.busy.sessions" label="正在读取会话历史…" />
    <ErrorPanel v-else-if="store.errors.sessions" :error="store.errors.sessions"><ReadRetryButton channel="sessions" /><RouterLink v-if="store.accessBlocked" to="/spaces">返回授权列表</RouterLink></ErrorPanel>
    <div v-else-if="!store.sessions.items.length" class="empty-state"><span class="empty-symbol">◷</span><h2>暂无历史</h2><p>本次运行中还没有可见会话。</p><RouterLink v-if="store.space.canAsk" :to="`/spaces/${store.kbId}/chat`">开始提问 →</RouterLink></div>
    <ol v-else class="history-rows"><li v-for="item in store.sessions.items" :key="item.sessionId"><RouterLink class="history-row" :to="`/spaces/${store.kbId}/chat?sessionId=${item.sessionId}`"><span><strong>会话 {{ item.sessionId.slice(0, 8) }}</strong><code class="resource-id">{{ item.sessionId }}</code></span><time :datetime="item.createdAt">{{ new Date(item.createdAt).toLocaleString('zh-CN') }}</time><span>继续会话 →</span></RouterLink></li></ol>
    <button v-if="store.sessions.nextCursor && !store.errors.sessions" :disabled="store.busy.sessions || store.accessBlocked" @click="store.loadSessions(true)">加载更多会话</button>
  </section>
  <p class="page-note">仅展示当前授权返回的会话。服务重启后历史清空；打开会话时重新核查消息与来源权限。</p>
</template>
