<script setup lang="ts">
import { computed, ref } from 'vue'
import { features, featureLabels, featureChanges, planPayload, type Plan, type TenancyView } from './model'

const props = defineProps<{ view: TenancyView; original?: Plan }>()
const emit = defineEmits<{ save: [payload: Plan] }>()
const original = props.original
const draft = ref<Plan>(original ? { ...original, features: [...original.features] } : {
  id: '', name: '', features: ['organization', 'dictionaries'], maxUsers: 10, description: '', enabled: true,
})
const assigned = computed(() => props.view.tenants.filter(row => row.planId === original?.id))
const minimum = computed(() => Math.max(1, ...assigned.value.map(row => row.members)))
const removed = computed(() => featureChanges(original?.features ?? [], draft.value.features).removed)
const error = ref('')

function submit() {
  try {
    emit('save', planPayload(draft.value, props.view, original))
    error.value = ''
  } catch (cause) {
    error.value = (cause as Error).message
  }
}
defineExpose({ submit })
</script>

<template>
  <a-form :model="draft" layout="vertical" @submit-success="submit">
    <a-form-item label="套餐名称" required>
      <a-input v-model="draft.name" placeholder="请输入套餐名称" :max-length="48" show-word-limit />
    </a-form-item>
    <a-form-item label="套餐标识" required extra="以小写字母开头，可包含数字、短横线和下划线。创建后不可修改。">
      <a-input v-model="draft.id" placeholder="请输入套餐标识" :disabled="!!original" :max-length="32" />
    </a-form-item>
    <a-form-item label="人数上限" required :extra="'每个租户可设置 ' + minimum + ' 至 256 人，含管理员和已停用账号。'">
      <a-input-number v-model="draft.maxUsers" aria-label="人数上限" :min="minimum" :max="256" :precision="0" mode="button" />
    </a-form-item>
    <a-form-item label="套餐功能" required>
      <div class="options">
        <div class="toolbar">
          <span class="muted">已选 {{ draft.features.length }} 项</span>
          <span class="spacer" />
          <a-link @click="draft.features = [...features]">全选</a-link>
          <a-link @click="draft.features = []">清空</a-link>
        </div>
        <a-checkbox-group v-model="draft.features" class="choices">
          <a-checkbox v-for="id in features" :key="id" :value="id">{{ featureLabels[id] }}</a-checkbox>
        </a-checkbox-group>
      </div>
    </a-form-item>
    <a-form-item label="套餐说明">
      <a-textarea v-model="draft.description" placeholder="选填套餐说明" :max-length="200" show-word-limit />
    </a-form-item>
    <a-form-item label="启用套餐"><a-switch v-model="draft.enabled" /></a-form-item>
    <a-alert v-if="assigned.length" :type="!draft.enabled || removed.length ? 'warning' : 'info'">
      变更将影响 {{ assigned.length }} 个租户，当前最多已用 {{ minimum }} 个账号。
      <span v-if="!draft.enabled">停用期间，关联租户无法访问。</span>
      <span v-else-if="removed.length">保存后将收回{{ removed.join('、') }}权限。</span>
    </a-alert>
    <a-alert v-if="error" type="error">{{ error }}</a-alert>
  </a-form>
</template>

<style scoped>
.options { width: 100%; border: 1px solid var(--color-border-2); border-radius: 6px; }
.toolbar { background: var(--color-fill-1); padding: 5px 12px; }
.choices { display: grid; grid-template-columns: repeat(auto-fit,minmax(122px,1fr)); gap: 12px 0; padding: 14px; }
.choices :deep(.arco-checkbox) { margin: 0; }
</style>
