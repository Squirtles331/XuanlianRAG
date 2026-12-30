<!-- ContiNew Admin UI v4.2.0 · Apache-2.0 · 保留字段配置、栅格和插槽，改为本地即时筛选及不可变更新，移除远程字典和级联请求。 -->
<template>
  <a-form ref="formRef" class="gi-form" :model="modelValue" :layout="layout ?? (search ? 'inline' : 'horizontal')">
    <a-grid class="gi-form__grid" :col-gap="8" :row-gap="search ? 8 : 0">
      <template v-for="item in columns" :key="item.field">
        <a-grid-item v-if="isShow(item)" :span="item.span ?? 24">
          <a-form-item v-bind="item.formItemProps" :field="item.field" :label="item.label" :hide-label="search">
            <slot :name="item.field">
              <component
                :is="`a-${item.type}`" v-if="item.type" v-bind="getComponentBindProps(item)"
                :aria-label="item.label" :model-value="modelValue[item.field]"
                @update:model-value="updateValue($event, item.field)"
              >
                <template v-for="(slotValue, slotKey) in item.slots" :key="slotKey" #[slotKey]>
                  <component :is="slotValue" />
                </template>
              </component>
            </slot>
          </a-form-item>
        </a-grid-item>
      </template>
      <a-grid-item v-if="search" :span="gridItemProps?.span ?? 24">
        <slot name="suffix">
          <a-button @click="emit('reset')">
            <template #icon><icon-refresh /></template>
            <template #default>重置</template>
          </a-button>
        </slot>
      </a-grid-item>
    </a-grid>
    <slot />
  </a-form>
</template>

<script setup lang="ts" generic="F extends object">
import { useTemplateRef } from 'vue'
import { Grid as AGrid, GridItem as AGridItem, type FormInstance, type GridItemProps } from '@arco-design/web-vue'
import type { ColumnItem } from './type'

const props = defineProps<{
  modelValue: F
  columns: ColumnItem<F>[]
  layout?: FormInstance['layout']
  gridItemProps?: GridItemProps
  search?: boolean
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: F): void
  (e: 'reset'): void
}>()
const formRef = useTemplateRef<FormInstance>('formRef')
const isShow = (item: ColumnItem<F>) =>
  typeof item.show === 'function' ? item.show(props.modelValue) : item.show !== false

function getComponentBindProps(item: ColumnItem<F>) {
  const defaults = item.type === 'input'
    ? { maxLength: 255, showWordLimit: !props.search, placeholder: `请输入${item.label}` }
    : item.type === 'select' ? { placeholder: `请选择${item.label}` } : {}
  return { allowClear: true, ...defaults, ...item.props }
}

function updateValue<K extends keyof F>(value: F[K], field: K) {
  emit('update:modelValue', { ...props.modelValue, [field]: value })
}
defineExpose({ formRef })
</script>

<style scoped>
.gi-form__grid { width: 100%; min-width: 0; }
.gi-form :deep(.arco-form-item-layout-inline) { margin: 0; }
.gi-form :deep(.arco-picker) { width: 100%; }
</style>
