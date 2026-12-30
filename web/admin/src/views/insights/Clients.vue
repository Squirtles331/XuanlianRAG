<script setup lang="ts">
import { computed, ref } from 'vue'
import { IconDesktop, IconMobile, IconCodeSquare } from '@arco-design/web-vue/es/icon'
import { GiForm, type ColumnItem } from '@/components/GiForm'
import GiCellStatus from '@/components/GiCell/GiCellStatus.vue'
import { useAdmin } from '@/stores/admin'
import { clientTypes, effectiveLimits, policyError, type ClientPolicy } from './model'

defineOptions({ name: 'ClientSettings' })
const props = defineProps<{ policies: ClientPolicy[] }>()
const admin = useAdmin()
const icons = { web: IconDesktop, mobile: IconMobile, terminal: IconCodeSquare }
const cards = computed(() => props.policies.map(row => {
  const sessions = admin.view.monitor?.sessions?.filter(item => item.client === row.id)
  return {
    row, name: clientTypes[row.id].name, current: !!sessions?.some(item => item.current),
    sessions: sessions?.length ?? '—', limits: effectiveLimits(row, admin.view.security),
  }
}))

type Action = '编辑' | '停用' | '启用' | '恢复默认'
const dialog = ref<{ action: Action; current: boolean; revision: number; draft: ClientPolicy }>()
const stale = computed(() => admin.stale || (dialog.value && dialog.value.revision !== admin.view.revision))
const disabled = computed(() => admin.busy || stale.value || !admin.view.admin)
const fields: ColumnItem<ClientPolicy>[] = [
  { field: 'idleMinutes', label: '空闲时限（分钟）' },
  { field: 'sessionMinutes', label: '单次登录总时长（分钟）' },
]
const error = computed(() => dialog.value && policyError(dialog.value.draft))
const estimate = computed(() => dialog.value && effectiveLimits(dialog.value.draft, admin.view.security))

function open(card: typeof cards.value[number], action: Action) {
  dialog.value = { action, current: card.current, revision: admin.view.revision, draft: { ...card.row } }
}
async function confirm() {
  if (!dialog.value || disabled.value || error.value) return false
  const { action, draft } = dialog.value
  const { id, idleMinutes, sessionMinutes } = draft
  if (id === 'web' && action === '停用') return false
  const restore = action === '恢复默认'
  const enabled = action === '编辑' ? draft.enabled : action === '启用'
  const saved = await admin.write('/clients/' + id, restore ? 'DELETE' : 'PUT',
    restore ? undefined : { id, enabled, idleMinutes, sessionMinutes },
    clientTypes[id].name + (restore ? '已恢复默认配置' : '配置已更新'))
  if (saved) dialog.value = undefined
  return saved
}
</script>

<template>
  <div class="stack">
    <header class="panel toolbar">
      <h2 class="panel-title">客户端管理</h2>
      <div class="spacer" />
      <a-button :disabled="admin.busy" aria-label="刷新客户端配置" @click="admin.refresh">
        <template #icon><icon-refresh /></template>刷新
      </a-button>
    </header>
    <section class="panel limits">
      <icon-safe />
      <div>
        <h3>登录安全上限</h3>
        空闲 {{ admin.view.security.idleMinutes }} 分钟，单次登录最长 {{ admin.view.security.sessionMinutes }} 分钟。
        各项时限均取登录安全和客户端配置中较短的一项。
      </div>
      <RouterLink to="/security">查看登录安全 <icon-right /></RouterLink>
    </section>
    <div class="card-grid">
      <article v-for="card in cards" :key="card.row.id" :data-client="card.row.id" :aria-label="card.name" class="panel client">
        <div class="toolbar">
          <span class="symbol"><component :is="icons[card.row.id]" /></span>
          <h3>{{ card.name }}</h3>
          <div class="spacer" />
          <GiCellStatus :status="card.row.enabled ? 1 : 2" />
        </div>
        <div class="toolbar sessions">
          在线会话 <strong>{{ card.sessions }}</strong>
          <a-tag v-if="card.current" color="arcoblue" size="small">当前登录</a-tag>
        </div>
        <div class="muted">{{ card.row.enabled ? '生效时限' : '启用后生效的时限' }}</div>
        <dl>
          <div><dt>空闲时限</dt><dd><strong class="idle">{{ card.limits.idle }}</strong> 分钟</dd>
            <dd class="muted">配置 {{ card.row.idleMinutes }} 分钟</dd></div>
          <div><dt>单次登录总时长</dt><dd><strong class="total">{{ card.limits.total }}</strong> 分钟</dd>
            <dd class="muted">配置 {{ card.row.sessionMinutes }} 分钟</dd></div>
        </dl>
        <div class="toolbar actions">
          <a-button type="primary" :disabled="disabled" @click="open(card, '编辑')">编辑</a-button>
          <a-button v-if="card.row.id !== 'web'" :disabled="disabled" :status="card.row.enabled ? 'danger' : 'normal'"
            @click="open(card, card.row.enabled ? '停用' : '启用')">{{ card.row.enabled ? '停用' : '启用' }}</a-button>
          <div class="spacer" />
          <a-button type="text" :disabled="disabled" @click="open(card, '恢复默认')">恢复默认</a-button>
        </div>
      </article>
    </div>
    <p class="muted note">Web 浏览器始终启用。移动端和终端使用各自的本机凭据，客户端类型由服务端绑定。凭据失效后访问将立即停止。</p>

    <a-modal v-if="dialog" visible width="min(480px, 94vw)"
      :title="clientTypes[dialog.draft.id].name + ' · ' + dialog.action"
      :ok-text="dialog.action === '编辑' ? '保存' : '确认' + dialog.action"
      :ok-button-props="{ disabled: !!disabled || !!error, status: dialog.action === '停用' ? 'danger' : 'normal' }"
      :mask-closable="false" :on-before-ok="confirm" @cancel="dialog = undefined">
      <GiForm v-if="dialog.action === '编辑'" v-model="dialog.draft" layout="vertical" :columns="fields">
        <template #idleMinutes>
          <a-input-number v-model="dialog.draft.idleMinutes" aria-label="空闲时限（分钟）" mode="button" :min="1" :max="480" :precision="0" />
        </template>
        <template #sessionMinutes>
          <a-input-number v-model="dialog.draft.sessionMinutes" aria-label="单次登录总时长（分钟）" mode="button" :min="1" :max="480" :precision="0" />
        </template>
        <a-alert v-if="error" type="error">{{ error }}</a-alert>
        <a-alert v-else-if="estimate" aria-live="polite">{{ dialog.draft.enabled ? '保存' : '启用' }}后空闲时限为 {{ estimate.idle }} 分钟，
          单次登录最长 {{ estimate.total }} 分钟。缩短时限可能使已有会话下线。</a-alert>
      </GiForm>
      <p v-else-if="dialog.action === '恢复默认'">将启用此客户端，恢复空闲时限 {{ clientTypes[dialog.draft.id].idle }} 分钟、
        单次登录总时长 {{ clientTypes[dialog.draft.id].total }} 分钟。超时会话将下线。</p>
      <p v-else-if="dialog.action === '停用'">停用后，此客户端的在线会话将下线，绑定此类型的凭据也将暂停登录。</p>
      <p v-else>启用后，可用已绑定此客户端的有效凭据重新登录。</p>
      <p v-if="dialog.current">此操作会影响当前会话，保存后可能需要重新登录。</p>
      <a-alert v-if="stale" type="warning">数据已变化，请关闭弹窗并刷新后核对。</a-alert>
    </a-modal>
  </div>
</template>

<style scoped>
h3 { margin: 0; font-size: 16px; }
.limits { display: flex; align-items: center; flex-wrap: wrap; gap: 14px; background: var(--color-primary-light-1); }
.limits > svg { font-size: 28px; color: rgb(var(--primary-6)); }
.limits div { flex: 1 1 320px; }
.limits h3 { margin-bottom: 4px; }
.limits a { color: rgb(var(--primary-6)); text-decoration: none; }
.card-grid { display: grid; gap: 14px; grid-template-columns: repeat(auto-fit, minmax(min(315px,100%),1fr)); }
.client { padding: clamp(14px, 1.45vw, 26px); }
.symbol { display: grid; place-items: center; width: 42px; height: 42px; font-size: 24px; color: rgb(var(--primary-6)); background: var(--color-primary-light-1); border-radius: 10px; }
[data-client=mobile] .symbol { color: rgb(var(--green-6)); background: rgb(var(--green-1)); }
[data-client=terminal] .symbol { color: rgb(var(--purple-6)); background: rgb(var(--purple-1)); }
.sessions { margin: 20px 0; padding: 12px; background: var(--color-fill-1); border-radius: 6px; }
.sessions strong { font-size: 18px; }
.sessions .arco-tag { margin-left: auto; }
dl { display: grid; grid-template-columns: 1fr 1fr; margin: 8px 0 22px; }
dl > div:last-child { border-left: 1px solid var(--color-border-2); padding-left: 14px; }
dd { margin: 0; font-size: 13px; }
dd strong { font-size: 25px; font-variant-numeric: tabular-nums; }
.actions { margin-top: auto; border-top: 1px solid var(--color-border-2); padding-top: 18px; gap: 6px; }
.note { margin: 0 4px; line-height: 1.8; }
@media(max-width: 400px) { .actions .arco-btn { padding-inline: 11px; } }
</style>
