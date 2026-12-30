<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { useKnowledgeSpace } from '@/hooks/useKnowledgeSpace'
import type { Settings } from '@/types/knowledge'
import { parseTopK } from '@/utils/validation'
import ErrorPanel from '@/components/ErrorPanel/index.vue'
import LoadingState from '@/components/LoadingState/index.vue'
import ReadRetryButton from '@/components/ReadRetryButton/index.vue'

defineOptions({ name: 'SettingsView' })

const store = useKnowledgeSpace({ onReady: space => void space.loadSettings() })
const mode = ref<'edit' | 'conflict' | 'reedit' | 'saved' | 'adopted'>('edit')
const original = ref<Settings | null>(null)
const previousDraft = ref<number | null>(null)
const discarded = ref<number | null>(null)
const touched = ref(false)
const conflictTab = ref<'compare' | 'scope'>('compare')
const conflictConfirmed = ref(false)
const draft = computed(() => parseTopK(store.draftTopK))
const writable = computed(() => store.authenticated && !store.accessBlocked
  && store.space?.status === 'AVAILABLE' && store.space.canConfigure)
const current = computed(() => store.settingsNeedsRead ? null : store.settings)
const correction = computed(() => previousDraft.value ?? current.value?.topK)
const canEdit = computed(() => writable.value && !!current.value && !store.busy.settings
  && (mode.value === 'edit' || mode.value === 'reedit'))
const invalid = computed(() => canEdit.value && touched.value && draft.value === null)
const canSave = computed(() => canEdit.value && draft.value !== null && store.dirtySettings)
const completed = computed(() => mode.value === 'saved' || mode.value === 'adopted')
const compare = computed(() => mode.value === 'conflict' && !!original.value && !!current.value)
const title = computed(() => {
  if (invalid.value) return '检查检索条数'
  if (compare.value) return conflictConfirmed.value ? '保存冲突' : '核对检索设置'
  if (mode.value === 'reedit') return '重新编辑检索设置'
  if (mode.value === 'saved') return '设置已生效'
  if (mode.value === 'adopted') return '使用最新值'
  return '检索设置'
})

// 快照只用于本次页面内的版本比较。身份、库或写权变化时，连同输入提示一起清除。
watch([() => store.epoch, writable], () => {
  original.value = null
  previousDraft.value = null
  discarded.value = null
  mode.value = 'edit'
  touched.value = false
}, { flush: 'sync' })

function confirmLeaving() { return !store.authenticated || !store.dirtySettings || window.confirm('放弃本页未保存修改并离开？') }
onBeforeRouteLeave(confirmLeaving)
onBeforeRouteUpdate(confirmLeaving)

async function focusControl(id: string) {
  await nextTick()
  document.getElementById(id)?.focus()
}
function showComparison() {
  mode.value = 'conflict'
  conflictTab.value = 'compare'
  void focusControl('settings-comparison')
}
function useLatest() {
  if (!current.value || store.busy.settings) return
  discarded.value = draft.value
  store.draftTopK = String(current.value.topK)
  mode.value = 'adopted'
  store.notice = ''
  void focusControl('settings-confirmation')
}
function edit() {
  // 连续键入 21 时的中间值 2 不是修正依据，保留进入重新编辑时的合法草稿。
  previousDraft.value = draft.value
  mode.value = 'reedit'
  touched.value = true
  store.notice = ''
  void focusControl('top-k')
}
function restore(value: number, discard = false) {
  if (!canEdit.value) return
  if (discard && !window.confirm('放弃本页未保存修改并恢复已读取值？')) return
  store.draftTopK = String(value)
  touched.value = false
  store.notice = ''
  void focusControl('top-k')
}
async function reread() {
  if (store.busy.settings || store.accessBlocked) return
  if (store.dirtySettings && !window.confirm('重新读取服务端当前值，并保留本页草稿供比较？')) return
  const started = store.epoch
  const previous = current.value
  const preserve = store.dirtySettings
  const ok = store.errors.settings ? await store.retryRead('settings') : await store.loadSettings(preserve)
  if (!ok || started !== store.epoch || !current.value) return
  if (!preserve) store.draftTopK = String(current.value.topK)
  if (preserve && previous && previous.revision !== current.value.revision && writable.value && draft.value !== null) {
    original.value = previous
    conflictConfirmed.value = true
    showComparison()
  } else if (compare.value) await focusControl('settings-comparison')
}
async function save() {
  touched.value = true
  if (!canSave.value || !current.value) return
  const started = store.epoch
  original.value = current.value
  conflictConfirmed.value = false
  const saved = await store.saveSettings()
  if (started !== store.epoch || !store.authenticated || store.accessBlocked) return
  if (saved) {
    mode.value = 'saved'
    await focusControl('settings-confirmation')
    return
  }

  // PUT 冲突或结果未知时只查当前值。PUT 成功后的确认 GET 失败只允许手工重读。
  const error = store.errors.settings
  if (store.settingsWriteFailed && error && ['REVISION_CONFLICT', 'UPSTREAM_TIMEOUT', 'NETWORK_ERROR', 'FORBIDDEN'].includes(error.code)) {
    if (error.code === 'REVISION_CONFLICT') {
      conflictConfirmed.value = true
      mode.value = 'conflict'
    }
    await store.loadSettings(writable.value)
    if (started !== store.epoch || store.accessBlocked) return
    store.notice = `本次保存未确认成功。${store.notice}`
  }
  if (original.value && current.value
    && (conflictConfirmed.value || original.value.revision !== current.value.revision)) showComparison()
}
</script>

<template>
  <header class="page-heading">
    <div>
      <div class="breadcrumb">
        <RouterLink to="/spaces">知识库目录</RouterLink>
        <template v-if="store.space"><span>/</span><RouterLink :to="`/spaces/${store.kbId}`">{{ store.space.name }}</RouterLink></template>
        <span>/</span>检索设置
      </div>
      <h1>{{ title }}</h1>
    </div>
    <RouterLink v-if="store.space?.canAsk" class="button" :to="`/spaces/${store.kbId}/chat`">返回智能问答</RouterLink>
    <RouterLink v-else class="button" to="/spaces">返回知识库目录</RouterLink>
  </header>
  <div v-if="store.busy.detail || store.errors.detail || store.accessBlocked" class="v3-primary">
    <LoadingState v-if="store.busy.detail" label="正在核查知识库…" />
    <ErrorPanel v-else-if="store.errors.detail" :error="store.errors.detail">
      <ReadRetryButton channel="detail" /><RouterLink to="/spaces">返回知识库列表</RouterLink>
    </ErrorPanel>
    <ErrorPanel v-else-if="store.errors.settings" :error="store.errors.settings"><RouterLink to="/spaces">返回授权列表</RouterLink></ErrorPanel>
    <div v-else class="warning-panel" role="alert">当前资源访问已失效。<RouterLink to="/spaces">返回授权列表</RouterLink></div>
  </div>

  <div v-else-if="store.space" class="v3-split">
    <template v-if="completed && current">
      <section class="v3-primary kb-settings">
        <div class="settings-result success" role="status">
          <span class="badge">{{ mode === 'saved' ? '已生效' : '已同步' }}</span>
          <h2 id="settings-confirmation" tabindex="-1">{{ mode === 'saved' ? '检索设置已更新' : '已采用最新设置' }}</h2>
          <p v-if="mode === 'saved'">已从服务端读回本次保存的值与版本。</p>
          <p v-else>已放弃本机{{ discarded ? '的 ' + discarded + ' 条' : '' }}草稿。当前设置仍是版本 {{ current.revision }}，未产生新版本。</p>
        </div>
        <h3 class="settings-log-title">处理记录</h3>
        <div class="settings-row">
          <div><h4>目标知识库</h4><p>{{ store.space.name }}</p></div>
          <span class="badge success">{{ mode === 'saved' ? '已生效' : '已核对' }}</span>
        </div>
        <div class="settings-row">
          <div>
            <h4>返回片段上限</h4>
            <p v-if="mode === 'saved'">基于版本 {{ original?.revision }} 提交 {{ current.topK }} 条，重新读取为 {{ current.topK }} 条</p>
            <p v-else>重新读取为 {{ current.topK }} 条，沿用当前已保存的设置</p>
          </div>
          <span class="badge success">{{ mode === 'saved' ? '一致' : '已读取' }}</span>
        </div>
        <div class="settings-row">
          <div><h4>版本核验</h4><p>已读取到版本 {{ current.revision }}{{ mode === 'adopted' ? '，未提交写入' : '' }}</p></div>
          <span class="badge success">{{ mode === 'saved' ? '已确认' : '未变更' }}</span>
        </div>
      </section>
      <aside class="v3-inspector kb-inspector">
        <h2>当前设置</h2>
        <dl>
          <div><dt>片段上限</dt><dd>{{ current.topK }} 条</dd></div>
          <div><dt>版本</dt><dd>{{ current.revision }}</dd></div>
          <div><dt>历史问答</dt><dd>保持原始记录</dd></div>
        </dl>
        <p class="kb-advice success">设置仅影响后续问题。实际返回数量仍取决于检索结果和当前权限。</p>
        <div class="kb-actions">
          <RouterLink v-if="store.space.canAsk" class="button" :to="`/spaces/${store.kbId}/chat`">继续提问</RouterLink>
          <RouterLink class="button primary" :to="`/spaces/${store.kbId}`">返回知识库</RouterLink>
        </div>
      </aside>
    </template>

    <template v-else-if="compare && original && current">
      <section class="v3-primary kb-settings">
        <h2 id="settings-comparison" tabindex="-1">{{ conflictConfirmed ? '检索设置已被更新' : '请核对当前检索设置' }}</h2>
        <p class="kb-intro">{{ conflictConfirmed ? '你的草稿仍在本机，尚未覆盖最新版本。' : '本次保存未确认成功，请核对草稿和重新读取的值。' }}</p>
        <div class="settings-tabs" role="group" aria-label="核对内容">
          <button :aria-pressed="conflictTab === 'compare'" @click="conflictTab = 'compare'">版本对比</button>
          <button :aria-pressed="conflictTab === 'scope'" @click="conflictTab = 'scope'">设置范围</button>
        </div>
        <template v-if="conflictTab === 'compare'">
          <div class="settings-row settings-version settings-original">
            <div><h3>开始编辑时</h3><p>版本 {{ original.revision }} · 返回 {{ original.topK }} 条</p></div>
            <span class="badge info">旧版本</span>
          </div>
          <div class="settings-row settings-version">
            <div><h3>当前已生效</h3><p>版本 {{ current.revision }} · 返回 {{ current.topK }} 条</p></div>
            <span class="badge success">已更新</span>
          </div>
          <div class="settings-row settings-version">
            <div><h3>你的草稿</h3><p>返回 {{ store.draftTopK }} 条 · {{ conflictConfirmed ? '尚未保存' : '待核对' }}</p></div>
            <span class="badge settings-alert">{{ conflictConfirmed ? '冲突' : '待核对' }}</span>
          </div>
        </template>
        <div v-else class="settings-row settings-version">
          <div><h3>{{ store.space.name }}</h3><p>设置仅对当前账号在此知识库的后续问题生效，历史回答保持原样。</p></div>
        </div>
        <p class="settings-access-note">仅展示当前身份有权查看的内容</p>
      </section>
      <aside class="v3-inspector kb-inspector">
        <h2>核对最新值</h2>
        <dl>
          <div><dt>知识库</dt><dd>{{ store.space.name }}</dd></div>
          <div><dt>本机草稿</dt><dd class="kb-readout">{{ store.draftTopK }} 条</dd></div>
          <div><dt>当前版本</dt><dd>{{ current.revision }}</dd></div>
          <div><dt>处理方式</dt><dd>放弃草稿或重新编辑</dd></div>
        </dl>
        <p class="kb-advice info">使用最新值将放弃本机草稿。重新编辑会保留草稿，保存前再次检查版本。</p>
        <div class="kb-actions">
          <button class="button" @click="useLatest">使用最新值</button>
          <button class="button primary" @click="edit">重新编辑</button>
        </div>
      </aside>
    </template>

    <template v-else>
      <section class="v3-primary kb-settings">
        <template v-if="invalid">
          <h2>返回片段上限不符合要求</h2>
          <p class="kb-intro">输入值未提交，当前设置版本 {{ current?.revision }} 仍然有效。</p>
        </template>
        <template v-else-if="mode === 'reedit' && current">
          <h2>基于版本 {{ current.revision }} 调整检索条数</h2>
          <p class="kb-intro">已保留你的草稿。请先核对最新值 {{ current.topK }} 条，然后决定是否保存。</p>
        </template>
        <template v-else>
          <h2>{{ store.space.name }} · 检索设置</h2>
          <p class="kb-intro">设置影响本库后续问题，已生成的历史回答保持原样。</p>
        </template>

        <div v-if="!writable" class="warning-panel">当前知识库不可配置，或账号缺少配置权限。仅可查看已保存值。</div>
        <LoadingState v-if="store.busy.settings" label="正在读取或保存设置…" :rows="2" />
        <ErrorPanel v-if="store.errors.settings" :error="store.errors.settings" />
        <p v-if="store.notice && (store.settingsNeedsRead || store.settingsWriteFailed)" class="info-panel" role="status">{{ store.notice }}</p>
        <form id="settings-form" class="settings-fields" :aria-busy="!!store.busy.settings" @submit.prevent="save">
          <div>
            <label for="top-k">返回片段上限</label>
            <input
              id="top-k" v-model="store.draftTopK" type="text" inputmode="numeric" autocomplete="off"
              :disabled="!canEdit" :aria-invalid="invalid" aria-describedby="top-k-help" @input="touched = true"
            />
            <p v-if="invalid" id="top-k-help" class="settings-invalid" role="alert">最多返回 20 条。请输入 1 至 20 之间的整数。</p>
            <p v-else id="top-k-help">范围 1–20，仅接受整数，实际来源可能更少。</p>
          </div>
          <div>
            <span>当前已保存</span>
            <div class="settings-value">{{ current ? current.topK + ' 条' : '尚未读取到已保存值' }}</div>
            <p v-if="current">设置版本 {{ current.revision }}{{ mode === 'reedit' ? '，保存时将再次比较版本。' : '' }}</p>
          </div>
          <div>
            <span>生效范围</span>
            <div class="settings-value">{{ store.space.name }}</div>
            <p>仅限有配置权限的人员修改</p>
          </div>
          <div class="button-row">
            <button v-if="current && writable" type="button" class="text-button" :disabled="!canEdit || !store.dirtySettings" @click="restore(current.topK, true)">恢复已保存值</button>
            <button type="button" class="text-button" :disabled="store.busy.settings || (!!store.errors.settings && !store.canRetryRead('settings'))" @click="reread">重新读取当前值</button>
          </div>
        </form>
      </section>
      <aside class="v3-inspector kb-inspector">
        <h2>{{ invalid ? '请修正输入' : writable ? '确认更改' : '当前设置' }}</h2>
        <dl>
          <div><dt>原值</dt><dd>{{ current ? current.topK + ' 条' : '待核对' }}</dd></div>
          <div><dt>新值</dt><dd class="kb-readout">{{ store.draftTopK ? store.draftTopK + ' 条' : '未输入' }}</dd></div>
          <div><dt>基准版本</dt><dd>{{ current?.revision ?? '待核对' }}</dd></div>
          <div><dt>核对方式</dt><dd>{{ invalid ? '未提交更改' : writable ? '保存后重新读取' : '仅查看' }}</dd></div>
        </dl>
        <p v-if="invalid" class="kb-advice settings-alert">修改后才能保存。你也可以放弃这次输入，沿用最新设置。</p>
        <p v-else-if="mode === 'reedit' && current" class="kb-advice settings-alert">仅在版本仍为 {{ current.revision }} 时提交更改。如果设置再次更新，系统会保留草稿。</p>
        <p v-else-if="writable" class="kb-advice settings-alert">版本发生冲突时保留草稿并显示最新值。未读回确认前不显示保存成功。</p>
        <p v-else class="kb-advice info">实际返回数量取决于检索结果和当前权限。</p>
        <div class="kb-actions">
          <button v-if="invalid && current" type="button" class="button" @click="useLatest">使用最新值</button>
          <button v-else-if="mode === 'reedit' && current" type="button" class="button" :disabled="!canEdit" @click="showComparison">返回冲突详情</button>
          <RouterLink v-else class="button" :to="`/spaces/${store.kbId}`">返回知识库</RouterLink>
          <button v-if="invalid && correction" type="button" class="button primary" @click="restore(correction)">改为 {{ correction }} 条</button>
          <button v-else form="settings-form" type="submit" class="button primary" :disabled="!canSave">{{ mode === 'reedit' && draft ? '保存 ' + draft + ' 条' : '保存设置' }}</button>
        </div>
      </aside>
    </template>
  </div>
</template>
