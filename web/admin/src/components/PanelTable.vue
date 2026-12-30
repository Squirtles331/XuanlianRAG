<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { TableColumnData, TableData } from '@arco-design/web-vue'
import { useAdmin } from '@/stores/admin'

const props = withDefaults(defineProps<{ rows: TableData[]; columns: TableColumnData[]; rowKey?: string }>(), { rowKey: 'id' })
const admin = useAdmin()
const page = ref(1)
const size = ref(admin.view.settings.pageSize)
const density = ref<'small'|'medium'|'large'>('medium')
const hidden = ref<number[]>([])
const visible = computed(() => props.columns.filter((_, i) => !hidden.value.includes(i)))
const width = computed(() => visible.value.reduce((sum, col) => sum + (Number(col.width) || 150), 0))
watch(() => props.rows, () => { page.value = 1 })
function toggle(i: number) {
  hidden.value = hidden.value.includes(i) ? hidden.value.filter(id => id !== i) : [...hidden.value, i]
}
</script>
<template>
  <div class="table-shell">
    <div class="toolbar">
      <slot name="toolbar" />
      <span class="spacer" />
      <a-space :size="4">
        <a-tooltip content="刷新"><a-button aria-label="刷新表格" type="text" @click="admin.refresh"><template #icon><icon-refresh /></template></a-button></a-tooltip>
        <a-trigger trigger="click" position="br">
          <a-button type="text" aria-label="表格密度"><template #icon><icon-line-height /></template></a-button>
          <template #content>
            <div class="tools-popup">
              <a-radio-group v-model="density" direction="vertical">
                <a-radio value="small">紧凑</a-radio><a-radio value="medium">默认</a-radio><a-radio value="large">宽松</a-radio>
              </a-radio-group>
            </div>
          </template>
        </a-trigger>
        <a-trigger trigger="click" position="br">
          <a-button type="text" aria-label="显示列"><template #icon><icon-settings /></template></a-button>
          <template #content>
            <div class="tools-popup stack">
              <a-checkbox v-for="(col, i) in columns" :key="i" :model-value="!hidden.includes(i)"
                :disabled="!!col.fixed || (visible.length === 1 && !hidden.includes(i))" @change="toggle(i)">{{ col.title }}</a-checkbox>
              <a-link @click="hidden = []">恢复默认</a-link>
            </div>
          </template>
        </a-trigger>
      </a-space>
    </div>
    <a-table :data="rows.slice((page - 1) * size, page * size)" :row-key="rowKey" :columns="visible" :pagination="false" :size="density" :scroll="{x:width}"
      :bordered="{cell:true}" :loading="admin.busy">
      <template v-for="name in Object.keys($slots).filter(key => key !== 'toolbar')" :key="name" #[name]="scope">
        <slot :name="name" v-bind="scope" />
      </template>
    </a-table>
    <a-pagination v-if="rows.length" v-model:current="page" v-model:page-size="size" :page-size-options="[10,20,50]" :total="rows.length"
      show-total show-page-size :buffer-size="1" @page-size-change="page = 1" />
  </div>
</template>
<style scoped>
.table-shell{display:grid;grid-template-columns:minmax(0,1fr);gap:14px;min-width:0}
.table-shell :deep(.arco-pagination){justify-content:flex-end;flex-wrap:wrap;row-gap:8px}
.table-shell .arco-btn-text{color:var(--color-text-2)}
@media(min-width:881px){.table-shell :deep(.arco-table-empty .arco-empty){padding-block:clamp(65px,15vh,140px)}}
.tools-popup{padding:14px;max-height:55vh;overflow:auto;background:var(--color-bg-popup);border:1px solid var(--color-border-2);box-shadow:0 5px 18px #12285314;border-radius:6px}
</style>
