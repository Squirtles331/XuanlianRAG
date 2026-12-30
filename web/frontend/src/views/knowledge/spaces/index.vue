<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref } from 'vue'
import { useWorkspace } from '@/stores/modules/workspace'
import ErrorPanel from '@/components/ErrorPanel/index.vue'
import LoadingState from '@/components/LoadingState/index.vue'
import ReadRetryButton from '@/components/ReadRetryButton/index.vue'
import SpaceInspector from '../detail/SpaceInspector.vue'

defineOptions({ name: 'SpacesView' })

const findFeatures = inject<(domain: string) => void>('findFeatures', () => {})
const store = useWorkspace()
const search = ref('')
const status = ref('')
const selectedId = ref('')
const filtered = computed(() => {
  const query = search.value.trim().toLowerCase()
  return store.spaces.items.filter(item => (!status.value || item.status === status.value)
    && `${item.name} ${item.kbId}`.toLowerCase().includes(query))
})
// 侧栏只引用当前已获权且命中筛选的条目，刷新、撤权、空结果时都不能复用上次的内容。
const selected = computed(() => {
  if (store.busy.spaces || store.errors.spaces || store.accessBlocked) return null
  return filtered.value.find(item => item.kbId === selectedId.value) ?? filtered.value[0] ?? null
})
onMounted(() => { if (!store.spacesLoaded) { store.context(); void store.loadSpaces() } })
onBeforeUnmount(() => store.context())
</script>

<template>
  <header class="page-heading">
    <div><div class="breadcrumb">知识中心 <span>/</span> 知识库</div><h1>知识库目录</h1></div>
    <div class="kb-actions">
      <button class="text-button" @click="findFeatures('B04')">知识管理</button>
      <button class="button" :disabled="store.busy.spaces || store.accessBlocked || !!store.errors.spaces" @click="store.loadSpaces()">刷新目录</button>
    </div>
  </header>
  <div class="v3-split">
    <section class="v3-primary kb-catalog" aria-label="知识库列表" :aria-busy="!!store.busy.spaces">
      <div class="kb-catalog-heading">
        <h2>知识库目录</h2>
        <div class="kb-filters">
          <label><span class="sr-only">搜索已加载知识库</span>
            <input v-model="search" type="search" placeholder="仅筛选已加载库：名称或 ID" :disabled="store.busy.spaces || store.accessBlocked" />
          </label>
          <label><span class="sr-only">状态筛选</span>
            <select v-model="status" :disabled="store.busy.spaces || store.accessBlocked">
              <option value="">全部状态</option><option value="AVAILABLE">可用</option><option value="UNAVAILABLE">不可用</option>
            </select>
          </label>
        </div>
      </div>
      <p class="kb-intro" role="status">仅显示当前账号可访问的知识库。当前已加载 {{ store.spaces.items.length }} 个 · 匹配 {{ filtered.length }} 个</p>
      <LoadingState v-if="store.busy.spaces" label="正在读取授权知识库…" :rows="5" />
      <ErrorPanel v-else-if="store.errors.spaces" :error="store.errors.spaces">
        <ReadRetryButton channel="spaces" />
        <button v-if="store.accessBlocked" @click="store.logout()">重新认证</button>
      </ErrorPanel>
      <div v-else-if="!store.spaces.items.length" class="empty-state">
        <h3>当前没有可访问的知识库</h3><p>请确认账号权限，或稍后刷新。</p>
        <button @click="store.loadSpaces()">刷新列表</button>
      </div>
      <div v-else-if="!filtered.length" class="empty-state">
        <h3>没有符合筛选条件的知识库</h3><button @click="search = ''; status = ''">清除筛选</button>
      </div>
      <div v-else class="kb-cards">
        <article v-for="item in filtered" :key="item.kbId" class="kb-card">
          <div>
            <h3>
              <button class="kb-choice" aria-controls="kb-preview" :aria-pressed="item.kbId === selected?.kbId" @click="selectedId = item.kbId">{{ item.name }}</button>
            </h3>
            <span class="badge" :class="item.status === 'AVAILABLE' ? 'success' : 'warning'">{{ item.status === 'AVAILABLE' ? '可用' : '不可用' }}</span>
          </div>
          <p>{{ item.canAsk ? '可提问' : '仅查看已授权历史' }} · {{ item.canConfigure ? '可配置' : '设置只读' }}</p>
          <RouterLink :to="`/spaces/${item.kbId}`" :aria-label="`查看详情：${item.name}`">查看详情</RouterLink>
        </article>
      </div>
      <button v-if="store.spaces.nextCursor && !store.errors.spaces" class="kb-more" :disabled="store.busy.spaces || store.accessBlocked" @click="store.loadSpaces(true)">加载更多知识库</button>
    </section>

    <SpaceInspector :space="selected" preview />
  </div>
</template>
