<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useWorkspace } from '@/stores/modules/workspace'
import ErrorPanel from '@/components/ErrorPanel/index.vue'
import LoadingState from '@/components/LoadingState/index.vue'
import ReadRetryButton from '@/components/ReadRetryButton/index.vue'

defineOptions({ name: 'SpacesView' })

const store = useWorkspace()
const search = ref('')
const status = ref('')
const filtered = computed(() => store.spaces.items.filter(item => (!status.value || item.status === status.value) && `${item.name} ${item.kbId}`.toLowerCase().includes(search.value.toLowerCase())))
onMounted(() => { if (!store.spacesLoaded) { store.context(); void store.loadSpaces() } })
onBeforeUnmount(() => store.context())
</script>
<template>
  <div class="page-heading"><div><p class="eyebrow">KNOWLEDGE SPACES</p><h1>知识库</h1><p class="muted">仅显示当前账号有权访问的知识库。选择可用库后开始问答。</p></div><button :disabled="store.busy.spaces || store.accessBlocked || !!store.errors.spaces" @click="store.loadSpaces()">↻ 刷新</button></div>
  <section class="panel" aria-label="知识库列表" :aria-busy="!!store.busy.spaces">
    <div class="table-toolbar"><label class="search-label"><span class="sr-only">搜索已加载知识库</span><input v-model="search" type="search" placeholder="仅筛选已加载库：名称或 ID" :disabled="store.busy.spaces" /></label><label><span class="sr-only">状态筛选</span><select v-model="status" :disabled="store.busy.spaces"><option value="">全部状态</option><option value="AVAILABLE">可用</option><option value="UNAVAILABLE">不可用</option></select></label><span class="muted small result-count">当前已加载 {{ store.spaces.items.length }} 个 · 匹配 {{ filtered.length }} 个</span></div>
    <LoadingState v-if="store.busy.spaces" label="正在读取授权知识库…" :rows="5" />
    <ErrorPanel v-else-if="store.errors.spaces" :error="store.errors.spaces"><ReadRetryButton channel="spaces" /><RouterLink v-if="store.accessBlocked" to="/spaces">返回授权库选择</RouterLink></ErrorPanel>
    <div v-else-if="!store.spaces.items.length" class="empty-state"><span class="empty-symbol">▤</span><h2>当前没有可访问的知识库</h2><p>请确认账号权限，或稍后刷新。</p><button @click="store.loadSpaces()">刷新列表</button></div>
    <div v-else-if="!filtered.length" class="empty-state"><h2>没有符合筛选条件的知识库</h2><button @click="search = ''; status = ''">清除筛选</button></div>
    <div v-else class="table-scroll"><table><thead><tr><th scope="col">知识库</th><th scope="col">状态</th><th scope="col">当前能力</th><th scope="col">操作</th></tr></thead><tbody><tr v-for="item in filtered" :key="item.kbId"><td><RouterLink class="space-name" :to="`/spaces/${item.kbId}`">{{ item.name }}</RouterLink><code class="resource-id">{{ item.kbId }}</code></td><td><span class="badge" :class="item.status === 'AVAILABLE' ? 'success' : 'warning'">{{ item.status === 'AVAILABLE' ? '可用' : '不可用' }}</span></td><td class="muted">{{ item.canAsk ? '可提问' : '仅查看已授权历史' }}<span v-if="item.canConfigure"> · 可配置</span></td><td><RouterLink :to="`/spaces/${item.kbId}`">查看详情 →</RouterLink></td></tr></tbody></table></div>
    <div v-if="store.spaces.nextCursor && !store.errors.spaces" class="panel-footer"><button :disabled="store.busy.spaces" @click="store.loadSpaces(true)">加载更多知识库</button><span class="muted small">筛选仅作用于已加载的授权数据</span></div>
  </section>
  <p class="page-note">所有问答均基于授权资料的原文片段。库状态和访问权限由服务端实时校验。</p>
</template>
