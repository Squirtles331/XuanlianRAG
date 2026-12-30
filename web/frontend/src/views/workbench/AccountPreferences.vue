<script setup lang="ts">
import { computed, inject, ref, type Ref } from 'vue'
import { Switch, SwitchGroup, SwitchLabel } from '@headlessui/vue'
import { useDrafts, type Values } from '@/stores/modules/drafts'
import { useWorkspace } from '@/stores/modules/workspace'
import type { ProductPage } from '@/config/workbench'

const props = defineProps<{ page: ProductPage }>()
const workspace = useWorkspace()
const drafts = useDrafts()
const theme = inject<Ref<string>>('workspaceTheme')!
const appearance = props.page.slug === 'appearance'
const defaults: Values = appearance
  ? { 文字大小: '标准', 列表密度: '适中', 发送快捷键: 'Enter 发送，Shift + Enter 换行', 启动页面: '工作台' }
  : { 待办与审核: '开启', 任务完成: '开启', 知识库更新: '关闭', 开始: '22:00', 结束: '08:00', 账号安全提醒: '始终开启' }
const options = {
  文字大小: ['标准','大号'], 列表密度: ['适中','紧凑','宽松'],
  发送快捷键: ['Enter 发送，Shift + Enter 换行','Ctrl + Enter 发送，Enter 换行'],
  启动页面: ['工作台','知识库目录','个人资料'],
}
const settings = ref<Values>({ ...defaults, ...drafts.entries[props.page.path]?.values })
const saved = ref(false)
const note = computed(() => appearance ? '外观立即生效，其他选项仅保留为本次偏好草稿。' : '仅保留本次偏好草稿，当前服务不发送通知。')
function save() {
  if (!workspace.authenticated || workspace.accessBlocked) return
  drafts.save(props.page.path, appearance ? { ...settings.value, 外观: theme.value } : settings.value)
  saved.value = true
}
function reset() {
  if (appearance) theme.value = 'system'
  settings.value = { ...defaults }
  drafts.discard(props.page.path)
  saved.value = false
}
function toggle(label: string, value: boolean) {
  settings.value[label] = value ? '开启' : '关闭'
  save()
}
</script>
<template>
  <form @submit.prevent="save" @input="saved = false">
    <template v-if="appearance">
      <label class="account-row">
        <span>外观</span><select v-model="theme"><option value="system">跟随系统</option><option value="light">浅色</option><option value="dark">深色</option></select>
      </label>
      <label class="account-row" v-for="(choices,label) in options" :key="label">
        <span>{{ label }}</span>
        <select v-model="settings[label]"><option v-for="item in choices" :key="item">{{ item }}</option></select>
      </label>
    </template>
    <template v-else>
      <template v-for="label in ['待办与审核','任务完成','知识库更新','免打扰时段','账号安全提醒']" :key="label">
        <div v-if="label === '免打扰时段'" class="account-row">
          <span>{{ label }}</span>
          <div class="bench-actions"><input v-model="settings.开始" required aria-label="免打扰开始" type="time">
            至<input v-model="settings.结束" required aria-label="免打扰结束" type="time"></div>
        </div>
        <SwitchGroup v-else>
          <div class="account-row">
            <SwitchLabel>{{ label }}</SwitchLabel>
            <div class="preference">
              <span>{{ settings[label] }}</span>
              <Switch :model-value="settings[label] !== '关闭'" :disabled="label === '账号安全提醒'" class="option-switch"
                @update:model-value="toggle(label, $event)"><span></span></Switch>
            </div>
          </div>
        </SwitchGroup>
      </template>
    </template>
    <footer class="account-actions">
      <span role="status">{{ saved ? '已保留。' : '' }}{{ note }}</span>
      <button type="button" @click="reset">恢复默认</button>
      <button class="primary" type="submit">保存偏好</button>
    </footer>
  </form>
</template>
<style scoped>
.preference{display:flex;align-items:center;justify-content:space-between;padding-right:4%}
.preference :deep(.option-switch){width:clamp(56px,2.74vw,70px);min-height:0;height:clamp(32px,1.48vw,38px);border:0;padding:5px;background:light-dark(#d5dbe3,var(--muted));border-radius:20px;justify-content:flex-start}
.preference :deep(.option-switch[aria-checked=true]){background:var(--success);justify-content:flex-end}
.preference :deep(.option-switch span){height:100%;aspect-ratio:1;border-radius:50%;background:white}
</style>
