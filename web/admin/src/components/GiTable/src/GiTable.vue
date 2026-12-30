<!-- ContiNew Admin UI v4.2.0 · Apache-2.0 · 适配原生 CSS、Arco 属性透传、动态授权列和窄屏。 -->
<template>
  <div ref="root" class="gi-table" @keydown.esc="isFullscreen = false" :class="{ 'gi-table--fullscreen': isFullscreen }">
    <a-row v-if="props.title" justify="space-between" align="center" class="gi-table__header">
      <a-space wrap>
        <slot name="custom-title">
          <div class="gi-table__header-title">{{ props.title }}</div>
        </slot>
      </a-space>
    </a-row>
    <a-row v-if="$slots.top">
      <slot name="top"></slot>
    </a-row>
    <a-row justify="space-between" align="center" class="gi-table__toolbar">
      <a-space wrap class="gi-table__toolbar-left" :size="[8, 8]">
        <slot name="toolbar-left"></slot>
      </a-space>
      <a-space wrap class="gi-table__toolbar-right" :size="[8, 8]">
        <slot name="toolbar-right"></slot>
        <a-tooltip content="刷新">
          <a-button v-if="showRefreshBtn" aria-label="刷新表格" :disabled="loading" @click="emit('refresh')">
            <template #icon><icon-refresh /></template>
          </a-button>
        </a-tooltip>
        <a-dropdown v-if="showSizeBtn" trigger="click" @select="handleSizeChange">
          <a-tooltip content="尺寸">
            <a-button aria-label="表格密度">
              <template #icon><icon-table-size style="width: 14px; height: 14px" /></template>
            </a-button>
          </a-tooltip>
          <template #content>
            <a-doption v-for="item in TABLE_SIZE_OPTIONS" :key="item.value" :value="item.value" :active="item.value === size">
              {{ item.label }}
            </a-doption>
          </template>
        </a-dropdown>
        <ColumnSetting
          v-if="showSettingColumnBtn"
          v-model="settings"
          :columns="columns"
          :disabled-keys="disabledColumnKeys"
          :table-id="tableId"
        />
        <a-tooltip :content="isFullscreen ? '退出全屏' : '全屏'">
          <a-button v-if="showFullscreenBtn" :aria-label="isFullscreen ? '退出表格全屏' : '表格全屏'" @click="toggleFullscreen">
            <template #icon>
              <icon-fullscreen v-if="!isFullscreen" />
              <icon-fullscreen-exit v-else />
            </template>
          </a-button>
        </a-tooltip>
      </a-space>
    </a-row>
    <a-row v-if="$slots['toolbar-bottom']" class="gi-table__toolbar-bottom">
      <slot name="toolbar-bottom"></slot>
    </a-row>
    <div class="gi-table__body">
      <div class="gi-table__container">
        <a-table
          v-bind="$attrs"
          :loading="loading"
          :scroll="{ x: scrollWidth }"
          :size="size"
          :bordered="{ cell: false }"
          :columns="visibleColumns"
          :scrollbar="true"
          :data="data"
          column-resizable
        >
          <template v-for="key in cellSlots()" :key="key" #[key]="scope">
            <slot :key="key" :name="key" v-bind="scope" />
          </template>
        </a-table>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, useSlots, useTemplateRef } from 'vue'
import { Row as ARow, type DropdownInstance, type TableColumnData, type TableData, type TableInstance } from '@arco-design/web-vue'
import { IconFullscreenExit } from '@arco-design/web-vue/es/icon'
import IconTableSize from '../../icons/IconTableSize.vue'
import ColumnSetting from './components/ColumnSetting.vue'
import { visibleColumnsFor, type ColumnPreference } from './columns'

defineOptions({ name: 'GiTable', inheritAttrs: false })
const props = withDefaults(defineProps<{
  title?: string
  disabledColumnKeys?: string[]
  disabledTools?: string[]
  data: TableData[]
  columns: TableColumnData[]
  loading?: boolean
  tableId?: string
}>(), {
  title: '',
  disabledColumnKeys: () => [],
  disabledTools: () => [],
})
const emit = defineEmits<{ refresh: [] }>()
const slots = useSlots()
const cellSlots = () => Object.keys(slots).filter(key => !key.startsWith('toolbar-') && key !== 'custom-title' && key !== 'top')
const size = ref<TableInstance['size']>('medium')
const isFullscreen = ref(false)

/** 表格尺寸选项 */
const TABLE_SIZE_OPTIONS = [
  { label: '迷你', value: 'mini' },
  { label: '小型', value: 'small' },
  { label: '中等', value: 'medium' },
  { label: '大型', value: 'large' },
] as const

/** 处理表格尺寸变更 */
const handleSizeChange: DropdownInstance['onSelect'] = (value) => {
  if (value) {
    size.value = value as TableInstance['size']
  }
}

/** 切换全屏状态 */
const toggleFullscreen = () => {
  isFullscreen.value = !isFullscreen.value
}

const showRefreshBtn = computed(() => !props.disabledTools?.includes('refresh'))
const showSizeBtn = computed(() => !props.disabledTools?.includes('size'))
const showFullscreenBtn = computed(() => !props.disabledTools?.includes('fullscreen'))
/** 列设置相关逻辑 */
const showSettingColumnBtn = computed(() => !props.disabledTools.includes('setting') && props.columns.length > 0)

const settings = ref<ColumnPreference[]>([])
const root = useTemplateRef('root')
const available = ref(0)
let observer: ResizeObserver | undefined
onMounted(() => {
  observer = new ResizeObserver(([entry]) => { available.value = entry.contentRect.width })
  observer.observe(root.value!)
})
onUnmounted(() => observer?.disconnect())

const visibleColumns = computed(() => visibleColumnsFor(
  props.columns, settings.value, props.disabledColumnKeys, available.value,
))
const scrollWidth = computed(() => visibleColumns.value.reduce((sum, col) => sum + (col.width || col.minWidth || 150), 0))
</script>

<style scoped>
.gi-table {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  gap: 12px;
  background: var(--color-bg-1);
  position: relative;
}
.gi-table--fullscreen {
  padding: 16px;
  position: fixed;
  inset: 0;
  z-index: 30;
  overflow: auto;
}
.gi-table__header-title { color: var(--color-text-1); font-size: 18px; font-weight: 500; }
.gi-table__toolbar { gap: 8px; }
.gi-table__toolbar-left { max-width: 100%; }
.gi-table__toolbar-left :deep(.arco-space-item) { max-width: 100%; }
.gi-table__toolbar-right { margin-left: auto; }
.gi-table__body { min-width: 0; }
.gi-table__body :deep(.arco-pagination) { flex-wrap: wrap; justify-content: end; row-gap: 8px; }
.gi-table__body :deep(.arco-table-pagination) { margin-top: 12px; }
@media(min-width:881px) {
  .gi-table__body :deep(.arco-table-empty .arco-empty) { padding-block: clamp(65px,15vh,140px); }
}
</style>
