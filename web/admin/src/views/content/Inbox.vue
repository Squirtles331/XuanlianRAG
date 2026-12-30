<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useAdmin } from '@/stores/admin'
import { formatTime, type InboxMessage } from './model'

defineOptions({ name: 'ContentInbox' })
const admin = useAdmin()
const filter = ref('all')
const keyword = ref('')
const current = ref(1)
const pageSize = computed(() => admin.view.settings.pageSize)
const items = computed(() => (admin.view.notices?.inbox ?? []) as InboxMessage[])
const unread = computed(() => admin.view.notices?.unread ?? 0)
const filtered = computed(() => {
  const term = keyword.value.trim().toLowerCase()
  return items.value.filter(row => (filter.value === 'all' || row.read === (filter.value === 'read'))
    && (row.title + '\n' + row.content).toLowerCase().includes(term))
})
const page = computed(() => filtered.value.slice((current.value - 1) * pageSize.value, current.value * pageSize.value))
const selected = ref('')
const detail = computed(() => items.value.find(row => row.id === selected.value))
const disabled = computed(() => admin.busy || admin.stale)
watch([keyword, filter], () => { current.value = 1 })
watch(filtered, rows => { current.value = Math.max(1, Math.min(current.value, Math.ceil(rows.length / pageSize.value))) })

function mark(id?: string) {
  return admin.write(id ? '/inbox/' + id : '/inbox', 'PUT', {}, id ? '已标记为已读' : '全部消息已读')
}
function remove(id: string) {
  return admin.write('/inbox/' + id, 'DELETE', undefined, '消息已删除')
}
</script>

<template>
  <section class="panel stack">
    <div class="toolbar">
      <a-radio-group v-model="filter" type="button">
        <a-radio value="all">全部消息</a-radio>
        <a-radio value="unread">未读 ({{ unread }})</a-radio>
        <a-radio value="read">已读</a-radio>
      </a-radio-group>
      <div class="spacer" />
      <a-input v-model="keyword" class="search" placeholder="搜索标题或正文" allow-clear>
        <template #prefix><icon-search /></template>
      </a-input>
      <a-button :disabled="disabled || !unread" @click="mark()">
        <template #icon><icon-check-circle /></template>全部已读
      </a-button>
      <a-button aria-label="刷新消息" :loading="admin.busy" @click="admin.refresh()"><icon-refresh /></a-button>
    </div>
    <div v-if="page.length">
      <article v-for="item in page" :key="item.id" class="item">
        <a-badge :count="item.read ? 0 : 1" dot>
          <a-avatar :size="40" :class="{ read: item.read }"><icon-notification /></a-avatar>
        </a-badge>
        <button class="summary" @click="selected = item.id">
          <span class="headline">
            <a-tag v-if="item.pinned" color="orange" size="small">置顶</a-tag>
            <span :class="{ unread: !item.read }">{{ item.title }}</span>
          </span>
          <span class="excerpt muted">{{ item.content }}</span>
        </button>
        <div class="actions">
          <time class="muted">{{ formatTime(item.publishAt) }}</time>
          <a-link v-if="!item.read" :disabled="disabled" @click="mark(item.id)">标记已读</a-link>
          <a-popconfirm content="从你的消息中心删除此消息？" type="warning" @ok="remove(item.id)">
            <a-link status="danger" :disabled="disabled">删除</a-link>
          </a-popconfirm>
        </div>
      </article>
    </div>
    <a-empty v-else :description="items.length ? '未找到符合条件的消息' : '暂无消息'" />
    <a-pagination v-if="filtered.length" v-model:current="current" :page-size="pageSize" :total="filtered.length"
      class="pager" simple show-total />
    <a-drawer :visible="!!detail" title="消息详情" width="min(510px, 100vw)" @cancel="selected = ''">
      <article v-if="detail" class="body">
        <h2>{{ detail.title }}</h2>
        <a-space wrap>
          <a-tag :color="detail.read ? 'gray' : 'arcoblue'">{{ detail.read ? '已读' : '未读' }}</a-tag>
          <time class="muted">{{ formatTime(detail.publishAt) }}</time>
        </a-space>
        <a-divider />
        <p>{{ detail.content }}</p>
      </article>
      <template #footer>
        <a-space>
          <a-button @click="selected = ''">关闭</a-button>
          <a-button v-if="detail && !detail.read" type="primary" :disabled="disabled" @click="mark(detail.id)">标记已读</a-button>
        </a-space>
      </template>
    </a-drawer>
  </section>
</template>

<style scoped>
.search { width: min(250px,100%); }
.item { display: flex; align-items: center; gap: 16px; padding: 18px 10px; border-bottom: 1px solid var(--color-border-2); }
.item:hover { background: var(--color-fill-1); }
.arco-avatar { color: rgb(var(--primary-6)); background: var(--color-primary-light-1); }
.arco-avatar.read { color: var(--color-text-3); background: var(--color-fill-2); }
.summary { flex: 1; min-width: 0; cursor: pointer; border: 0; background: none; padding: 0; font: inherit; text-align: left; color: var(--color-text-1); }
.summary:hover { color: rgb(var(--primary-6)); }
.headline, .excerpt { display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.excerpt { margin-top: 8px; }
.headline .arco-tag { margin-right: 6px; }
.unread { font-weight: 600; }
.actions { display: flex; gap: 12px; flex-wrap: wrap; align-items: center; }
.actions time { font-size: 13px; }
.pager { align-self: end; }
.body { overflow-wrap: anywhere; }
.body p { white-space: pre-wrap; line-height: 1.9; }
@media (max-width: 850px) {
  .item { flex-wrap: wrap; gap: 10px; }
  .actions { width: 100%; justify-content: flex-end; }
  .actions time { margin-right: auto; }
}
</style>
