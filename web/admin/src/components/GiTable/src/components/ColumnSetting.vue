<!-- ContiNew Admin UI v4.2.0 · Apache-2.0 · 适配 Arco 弹层、键盘操作与仅保存列偏好的存储。 -->
<template>
  <a-popover
    v-model:popup-visible="popoverVisible"
    trigger="click"
    position="br"
    :content-style="{ minWidth: '240px', padding: '6px 8px 10px' }"
    content-class="tools-popup"
  >
    <a-button aria-label="显示列">
      <template #icon><icon-settings /></template>
    </a-button>
    <template #content>
      <!-- 顶部控制区域 -->
      <div class="gi-table__setting-header">
        <div class="gi-table__setting-select-all">
          <a-checkbox
            :model-value="isAllSelected"
            :indeterminate="isIndeterminate"
            @change="handleSelectAll"
          >
            全选
          </a-checkbox>
        </div>
        <div class="gi-table__setting-reset">
          <a-link @click="handleReset">恢复默认</a-link>
        </div>
      </div>

      <a-divider :margin="6" />

      <!-- 列拖拽排序区域 -->
      <div class="gi-table__draggable">
        <VueDraggable
          v-model="localColumns"
          :animation="150"
          handle=".gi-table__draggable-item-move"
          draggable=".gi-table__draggable-item:not(.gi-table__draggable-item--fixed)"
        >
          <div
            v-for="(item, index) in localColumns"
            :key="item.key"
            class="gi-table__draggable-item"
            :class="{ 'gi-table__draggable-item--fixed': !!item.fixed }"
          >
            <button
              type="button" class="gi-table__draggable-item-move" :disabled="!!item.fixed"
              :aria-label="'调整' + item.title + '顺序'" title="拖动或用上下方向键排序"
              @keydown.up.prevent="move(index, -1)" @keydown.down.prevent="move(index, 1)"
            >
              <icon-drag-dot-vertical />
            </button>
            <a-checkbox
              :model-value="item.show" :disabled="item.disabled || (item.show && visibleCount === 1)"
              @change="handleColumnChange(index)"
            >
              {{ item.title }}
            </a-checkbox>
            <div class="gi-table__draggable-item-fixed">
              <a-tooltip v-for="side in sides" :key="side.position" :content="side.title">
                <button
                  type="button" class="gi-table__fixed-icon" :disabled="!item.show || item.disabled"
                  :aria-pressed="item.fixed === side.position" :aria-label="side.title + item.title"
                  @click="handleFixedColumn(index, side.position)"
                >
                  <icon-pushpin :rotate="side.position === 'left' ? 0 : 270" />
                </button>
              </a-tooltip>
            </div>
          </div>
        </VueDraggable>
      </div>
      <a-divider :margin="6" />

      <!-- 底部保存按钮 -->
      <a-row justify="center">
        <a-button type="primary" long @click="handleSave">
          保存
        </a-button>
      </a-row>
    </template>
  </a-popover>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { VueDraggable } from 'vue-draggable-plus'
import { Message, Row as ARow, type TableColumnData } from '@arco-design/web-vue'
import { IconDragDotVertical, IconPushpin } from '@arco-design/web-vue/es/icon'
import { transformColumns, type ColumnPreference } from '../columns'

const props = defineProps<{
  columns: TableColumnData[]
  disabledKeys: string[]
  tableId?: string
}>()
const preferences = defineModel<ColumnPreference[]>({ required: true })
const popoverVisible = ref(false)
const storageKey = computed(() => props.tableId && 'xuanlian.admin.columns.' + props.tableId)
const sides = [{ position: 'left', title: '左固定' }, { position: 'right', title: '右固定' }] as const

const localColumns = computed({
  get: () => transformColumns(props.columns, preferences.value, props.disabledKeys),
  set: (items) => { preferences.value = items.map(({ key, show, fixed }) => ({ key, show, fixed })) },
})
const visibleCount = computed(() => localColumns.value.filter(item => item.show).length)

// 缓存可选列
const selectableColumns = computed(() => {
  return localColumns.value.filter((col) => !col.disabled)
})

// 计算全选状态
const isAllSelected = computed(() => {
  if (selectableColumns.value.length === 0) return false
  return selectableColumns.value.every((col) => col.show)
})

// 计算半选状态
const isIndeterminate = computed(() => {
  if (selectableColumns.value.length === 0) return false
  const selectedCount = selectableColumns.value.filter((col) => col.show).length
  return selectedCount > 0 && selectedCount < selectableColumns.value.length
})


function handleSelectAll(checked: boolean | (string | number | boolean)[]) {
  localColumns.value = localColumns.value.map(item => item.disabled
    ? item : { ...item, show: checked === true, fixed: checked ? item.fixed : undefined })
}

function handleColumnChange(index: number) {
  localColumns.value = localColumns.value.map((item, i) => i === index
    ? { ...item, show: !item.show, fixed: undefined } : item)
}

function handleFixedColumn(index: number, position: 'left' | 'right') {
  localColumns.value = localColumns.value.map((item, i) => i === index
    ? { ...item, fixed: item.fixed === position ? undefined : position } : item)
}

function move(index: number, delta: number) {
  const items = localColumns.value.slice()
  const target = index + delta
  if (!items[target] || items[target].fixed || items[index].fixed) return
  items.splice(target, 0, ...items.splice(index, 1))
  localColumns.value = items
}

watch(storageKey, (key) => {
  preferences.value = []
  if (!key || typeof window === 'undefined') return
  try {
    const saved = JSON.parse(localStorage.getItem(key) ?? '[]')
    localColumns.value = transformColumns(props.columns, saved, props.disabledKeys)
  } catch {
    Message.warning('无法读取列设置，已使用默认布局')
  }
}, { immediate: true })

function handleReset() {
  preferences.value = []
  try {
    if (storageKey.value) localStorage.removeItem(storageKey.value)
    Message.success('已重置表格列')
  } catch {
    Message.warning('当前页面已重置，浏览器未能清除列设置')
  }
}

function handleSave() {
  try {
    if (storageKey.value) localStorage.setItem(storageKey.value, JSON.stringify(preferences.value))
    popoverVisible.value = false
    Message.success('已保存列设置')
  } catch {
    Message.error('浏览器未能保存列设置')
  }
}
</script>

<style scoped>
.gi-table__setting-header { display: flex; justify-content: space-between; align-items: center; }
.gi-table__draggable { max-height: min(250px, 46vh); overflow: hidden auto; }
.gi-table__draggable-item { display: flex; align-items: center; padding: 4px 0; }
.gi-table__draggable-item:hover { background-color: var(--color-fill-2); }
.gi-table__draggable-item-fixed { display: flex; margin-left: auto; }
button {
  border: 0;
  background: transparent;
  padding: 4px;
  font-size: 16px;
  color: var(--color-text-3);
  cursor: pointer;
  display: inline-flex;
}
.gi-table__draggable-item-move { cursor: move; touch-action: none; }
button:disabled { opacity: .5; cursor: not-allowed; }
button:hover:not(:disabled), button[aria-pressed=true] { color: rgb(var(--primary-6)); }
</style>
