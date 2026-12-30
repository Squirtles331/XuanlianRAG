<script setup lang="ts">
import { computed, inject, ref, watch } from 'vue'
import { routeLocationKey } from 'vue-router'
import type { TableColumnData, TableData } from '@arco-design/web-vue'
import { useAdmin } from '@/stores/admin'
import GiTable from './GiTable'
import { columnKey } from './GiTable/src/columns'

// 仅桥接管理快照、当前页面和分页偏好。列定义始终由有权访问的业务页面传入。
const props = withDefaults(defineProps<{ rows: TableData[]; columns: TableColumnData[]; rowKey?: string }>(), { rowKey: 'id' })
const admin = useAdmin()
const route = inject(routeLocationKey, null)
// 首列标识操作对象。批量隐藏其余列时，仍须能辨认编辑或删除的是哪一条记录。
const requiredKeys = computed(() => props.columns.length ? [columnKey(props.columns[0])] : [])
const page = ref(1)
const size = ref(admin.view.settings.pageSize)
watch([() => props.rows, size], () => { page.value = 1 })
const pagination = computed(() => props.rows.length > 0 && ({
  current: page.value, pageSize: size.value, pageSizeOptions: [10, 20, 50], showTotal: true, showPageSize: true, bufferSize: 1,
}))
</script>

<template>
  <GiTable
    :data="rows" :row-key="rowKey" :columns="columns" :loading="admin.busy"
    :table-id="route?.name?.toString()" :disabled-column-keys="requiredKeys" :pagination="pagination"
    @refresh="admin.refresh" @page-change="page = $event" @page-size-change="size = $event"
  >
    <template #toolbar-left><slot name="toolbar" /></template>
    <template v-for="name in Object.keys($slots).filter(key => key !== 'toolbar')" :key="name" #[name]="scope">
      <slot :name="name" v-bind="scope" />
    </template>
  </GiTable>
</template>
