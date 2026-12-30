<script setup lang="ts">
import { computed, ref } from 'vue'
import { useAdmin } from '@/stores/admin'
import type { ClientPolicy } from './tenant'
import { clientDefaults, clientLimits } from './clientLimits'

defineOptions({ name: 'ClientSettings' })
const admin = useAdmin()
const disabled = computed(() => admin.busy || admin.stale)
const rows = computed(() => (admin.view.clients || []).map(policy => {
  const sessions = admin.view.monitor?.sessions?.filter(row => row.client === policy.id)
  return {
    policy, ...clientDefaults[policy.id], limits: clientLimits(policy, admin.view.security),
    online: sessions?.length ?? '—', current: sessions?.some(row => row.current),
  }
}))
const action = ref<'编辑' | '启用' | '停用' | '恢复默认'>('编辑')
const draft = ref<ClientPolicy>()
const definition = computed(() => draft.value && clientDefaults[draft.value.id])
const preview = computed(() => draft.value && clientLimits(draft.value, admin.view.security))
const current = computed(() => rows.value.find(row => row.policy.id === draft.value?.id)?.current)
function open(row: ClientPolicy, operation: typeof action.value) {
  action.value = operation
  draft.value = { ...row }
}
async function save() {
  const row = draft.value
  if (disabled.value || !row || preview.value?.error || (action.value === '停用' && row.id === 'web')) return false
  const path = '/clients/' + row.id
  if (action.value === '恢复默认') {
    return admin.write(path, 'DELETE', undefined, '已恢复默认客户端配置')
  }
  const enabled = action.value === '编辑' ? row.enabled : action.value === '启用'
  return admin.write(path, 'PUT', { ...row, enabled }, '已更新客户端配置')
}
</script>

<template>
  <div v-if="admin.view.admin && admin.view.clients" class="stack">
    <section class="panel toolbar">
      <div>
        <h2 class="panel-title">登录安全上限</h2>
        <div class="muted">空闲 {{ admin.view.security.idleMinutes }} 分钟，单次登录最长 {{ admin.view.security.sessionMinutes }} 分钟。每项均取全局与客户端配置中较短的时限。</div>
      </div>
      <span class="spacer" />
      <a-link @click="$router.push('/security')">查看登录安全<icon-right /></a-link>
      <a-button aria-label="刷新客户端配置" :loading="admin.busy" @click="admin.refresh"><template #icon><icon-refresh /></template>刷新</a-button>
    </section>
    <div class="clients">
      <article v-for="row in rows" :key="row.policy.id" class="panel stack" :data-client="row.policy.id" :aria-label="row.name">
        <div class="toolbar">
          <component :is="'icon-' + row.icon" class="symbol" />
          <h2 class="panel-title">{{ row.name }}</h2>
          <span class="spacer" />
          <a-tag :color="row.policy.enabled ? 'green' : 'gray'">{{ row.policy.enabled ? '已启用' : '已停用' }}</a-tag>
        </div>
        <div class="toolbar online">
          在线会话 <strong>{{ row.online }}</strong>
          <a-tag v-if="row.current" color="arcoblue">当前登录</a-tag>
        </div>
        <span class="muted">{{ row.policy.enabled ? '生效时限' : '启用后生效的时限' }}</span>
        <dl>
          <div>
            <dt>空闲时限</dt>
            <dd><strong>{{ row.limits.idle }}</strong> 分钟</dd>
            <dd class="muted">配置 {{ row.policy.idleMinutes }} 分钟</dd>
          </div>
          <div>
            <dt>单次登录总时长</dt>
            <dd><strong>{{ row.limits.total }}</strong> 分钟</dd>
            <dd class="muted">配置 {{ row.policy.sessionMinutes }} 分钟</dd>
          </div>
        </dl>
        <div class="toolbar controls">
          <a-button :disabled="disabled" @click="open(row.policy, '编辑')">编辑</a-button>
          <a-link v-if="row.policy.id !== 'web'" :status="row.policy.enabled ? 'danger' : 'normal'" :disabled="disabled"
            @click="open(row.policy, row.policy.enabled ? '停用' : '启用')">{{ row.policy.enabled ? '停用' : '启用' }}</a-link>
          <a-link :disabled="disabled" @click="open(row.policy, '恢复默认')">恢复默认</a-link>
        </div>
      </article>
    </div>
    <div class="muted">Web 浏览器始终启用。移动端和终端使用服务端绑定的独立凭据。凭据失效后，访问会立即停止。</div>

    <a-modal v-if="draft && definition && preview" visible :title="definition.name + ' · ' + action"
      :ok-text="action === '编辑' ? '保存' : '确认' + action" :mask-closable="false"
      :ok-button-props="{ disabled: disabled || !!preview.error, status: action === '停用' ? 'danger' : 'normal' }"
      :on-before-ok="save" @ok="draft = undefined" @cancel="draft = undefined">
      <a-form v-if="action === '编辑'" :model="draft" layout="vertical" :disabled="disabled">
        <a-form-item label="空闲时限（分钟）" extra="1 至 480 分钟，不能超过单次登录总时长。">
          <a-input-number v-model="draft.idleMinutes" :precision="0" :min="1" :max="480" mode="button"
            :input-attrs="{ 'aria-label': '空闲时限（分钟）' }" />
        </a-form-item>
        <a-form-item label="单次登录总时长（分钟）" extra="1 至 480 分钟。缩短时限可能使已有会话下线。">
          <a-input-number v-model="draft.sessionMinutes" :precision="0" :min="1" :max="480" mode="button"
            :input-attrs="{ 'aria-label': '单次登录总时长（分钟）' }" />
        </a-form-item>
        <a-alert v-if="preview.error" type="error">{{ preview.error }}</a-alert>
        <a-alert v-else>{{ draft.enabled ? '保存' : '启用' }}后生效的空闲时限为 {{ preview.idle }} 分钟，单次登录最长 {{ preview.total }} 分钟。</a-alert>
      </a-form>
      <p v-else-if="action === '恢复默认'">将启用此客户端，并将空闲时限恢复为 {{ definition.idleMinutes }} 分钟，单次登录总时长恢复为 {{ definition.sessionMinutes }} 分钟。超时会话将下线。</p>
      <p v-else-if="action === '停用'">停用后，此客户端的在线会话将下线，也不能再使用该类型的凭据登录。</p>
      <p v-else>启用后，可用已绑定此客户端的有效凭据重新登录。</p>
      <p v-if="current" class="muted">此操作会影响当前会话，保存后可能需要重新登录。</p>
    </a-modal>
  </div>
  <a-result v-else status="403" title="无权访问该页面" />
</template>

<style scoped>
.clients { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(285px,100%),1fr)); gap: 14px; }
.symbol { color: var(--primary); font-size: 23px; }
.online { background: var(--color-fill-1); border-radius: 5px; padding: 10px 14px; }
strong { font-size: 23px; font-variant-numeric: tabular-nums; }
dl { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin: 0; }
dd { margin: 4px 0 0; }
.controls { padding-top: 14px; border-top: 1px solid var(--color-border-2); margin-top: auto; }
</style>
