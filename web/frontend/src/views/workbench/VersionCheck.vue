<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Values } from '@/stores/modules/drafts'
import type { ProductPage } from '@/config/workbench'

const props = defineProps<{ page: ProductPage; values: Values }>()
const emit = defineEmits<{ update: [patch: Values] }>()
const rollback = props.page.slug === 'rollback'
const subscription = props.page.slug === 'subscribe'
const workflow = props.page.domain === 'B14'
const knowledge = props.page.domain === 'B04'
const confirmation = rollback && (workflow || knowledge)
const preflight = workflow && props.page.slug === 'diff'
const compare = workflow && !rollback && !preflight
const sides = ['当前', '目标']
const tabs = ['版本对比', '依赖检查', '变更记录']
const tab = ref(tabs[0])
const changedOnly = ref(false)
const labels = computed(() => {
  if (preflight) return ['证据不足时', '诊断助手', '指标包', '编译摘要', '运行范围']
  if (knowledge) return ['索引与资料版本', '可检索内容', '使用范围']
  if (workflow) return rollback ? ['注册执行器', '条件分支', '依赖版本', '在途任务']
    : ['条件分支', '注册执行器', '原始授权', '在途任务', '依赖版本']
  if (subscription) return ['在役设备', '时间范围', '指标单位', '精度']
  return ['策略版本', '适用范围', '知识与工具依赖', '新建任务']
})
const before = computed(() => props.values.当前版本 || props.values.原版本 || props.values.对照版本)
const after = computed(() => props.values.目标版本 || props.values.回滚目标 || props.values.待发布版本 || props.values.候选版本)
const heading = computed(() => {
  if (preflight) return before.value && after.value ? '版本 ' + before.value + ' 与草稿 ' + after.value + ' 的差异' : '发布前版本对比'
  if (subscription) return (after.value ? '版本 ' + after.value : '候选版本') + '改变了哪些规则？'
  if (compare) return before.value && after.value ? '比较版本 ' + before.value + ' 与 ' + after.value : '核对版本差异'
  if (knowledge) return '核对问答检索的回滚目标与范围'
  if (confirmation) return '确认将新任务切回' + (after.value ? '版本 ' + after.value : '目标版本')
  return rollback ? '核对回滚目标与影响范围' : '核对版本差异'
})
const subtitle = computed(() => {
  if (preflight) return '核对在线版本与候选草稿。编译和隔离评测结果尚未获取。'
  if (subscription) return '完成回归并确认变化后，才可申请切换本项目的订阅版本。'
  if (compare) return '选择可回滚版本前核对差异。'
  if (knowledge) return '此次只调整本项目的检索版本，操作前请核对文件、索引与使用范围。'
  if (confirmation) return '请核对目标版本、执行器和依赖。审批记录尚未获取。'
  return '左右分别填写当前和候选版本的内容，比较仅用于本地核对。'
})
// 只有两侧均已填写时才有可比较的值。空白不计为相同，也不计入差异。
function state(field: string) {
  const current = props.values['当前·' + field]?.trim()
  const target = props.values['目标·' + field]?.trim()
  if (!current || !target) return '待核查'
  return current === target ? '未变更' : '有变化'
}
const differences = computed(() => labels.value.filter(field => state(field) === '有变化'))
const visible = computed(() => {
  if (!compare) return changedOnly.value ? differences.value : labels.value
  if (tab.value === '变更记录') return differences.value
  if (tab.value === '依赖检查') {
    const dependencies = ['注册执行器', '依赖版本', '原始授权']
    return changedOnly.value ? dependencies.filter(field => differences.value.includes(field)) : dependencies
  }
  return changedOnly.value ? differences.value : labels.value.slice(0, 4)
})
function revise(key: string, e: Event) {
  emit('update', { [key]: (e.target as HTMLInputElement).value })
}
</script>
<template>
  <div class="compare-versions" :class="{ confirmation, subscription, compare, preflight }">
    <header>
      <h2>{{ heading }}</h2>
      <span v-if="confirmation" class="tag">待核对</span>
      <p>{{ subtitle }}</p>
    </header>
    <div class="controls">
      <div v-if="compare" class="tabs" role="group" aria-label="核对内容">
        <button v-for="item in tabs" :key="item" type="button" :aria-pressed="tab === item"
          @click="tab = item; changedOnly = false">{{ item }}</button>
      </div>
      <span aria-live="polite">已发现 {{ differences.length }} 项差异</span>
      <label v-if="tab !== '变更记录'"><input v-model="changedOnly" type="checkbox">只显示差异</label>
    </div>

    <table v-if="subscription || preflight" class="pairs rules" :aria-label="preflight ? '发布前版本对比' : '订阅规则对比'">
      <thead>
        <tr>
          <th scope="col">{{ preflight ? '核对项' : '规则' }}</th>
          <th scope="col">{{ preflight ? '在线版本' : '当前版本' }} {{ before }}</th>
          <th scope="col">候选版本 {{ after }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="field in visible" :key="field" :class="{ different: differences.includes(field) }">
          <th scope="row">{{ field }}</th>
          <td v-for="side in sides" :key="side">
            <span>{{ side === '当前' ? (preflight ? '在线版本' : '当前版本') : '候选版本' }}</span>
            <input :aria-label="side+'·'+field" :value="values[side+'·'+field]" placeholder="待核对" maxlength="240"
              @input="revise(side+'·'+field,$event)">
          </td>
        </tr>
      </tbody>
    </table>
    <div v-else-if="compare" class="pairs changes">
      <p v-if="tab === '变更记录'" class="muted">仅列出本次草稿中两侧内容不同的项目，未读取服务端发布记录。</p>
      <article v-for="field in visible" :key="field" :class="{ different: differences.includes(field) }">
        <h3>{{ field }}</h3>
        <div class="versions">
          <template v-for="side in sides" :key="side">
            <p v-if="tab === '变更记录'">{{ side }}　{{ values[side+'·'+field] }}</p>
            <label v-else>
              <span>{{ side }}</span>
              <input :aria-label="side+'·'+field" :value="values[side+'·'+field]" placeholder="待核对" maxlength="240"
                @input="revise(side+'·'+field,$event)">
            </label>
          </template>
        </div>
        <span class="tag" :class="{ equal: state(field) === '未变更' }">{{ state(field) }}</span>
      </article>
      <div v-if="tab === '变更记录'" class="footnote">
        <span>变更点　{{ values.变更点 || '待填写' }}</span>
        <RouterLink to="/workspace/workflows/releases">查看发布记录　›</RouterLink>
      </div>
    </div>
    <div v-else class="pairs columns">
      <section v-for="(side,index) in sides" :key="side" class="column">
        <h3>{{ index ? (rollback ? '回滚目标' : '候选版本') : '当前版本' }} · {{ (index ? after : before) || '待填写' }}</h3>
        <template v-for="field in visible" :key="field">
          <label v-if="!confirmation || !workflow || field !== '在途任务'"
            :class="{ different: differences.includes(field), metadata: confirmation && field === labels[0] }">
            <span>{{ field }}</span>
            <input :aria-label="side+'·'+field" :value="values[side+'·'+field]" placeholder="待核对" maxlength="240"
              @input="revise(side+'·'+field,$event)">
          </label>
        </template>
      </section>
    </div>
    <p v-if="!visible.length" class="empty" role="status">当前没有已填写且内容不同的项目。</p>
    <template v-if="confirmation">
      <div class="notice">
        <b>{{ knowledge ? '过去的回答仍保留原引用版本' : '只改变新任务的版本绑定' }}</b>
        <p>{{ knowledge ? '打开历史引用时仍需检查当前权限，不能用同名文档或其他版本替换原证据。'
          : '在途任务仍使用启动时的版本。已发送的通知与外部操作不会被撤销，必要时请单独核查。' }}</p>
      </div>
      <footer class="footnote">
        <RouterLink :to="knowledge ? '/workspace/knowledge/chunks' : '/workspace/workflows/releases'">
          {{ knowledge ? '核对资料片段' : '查看发布记录' }}　›
        </RouterLink>
        <RouterLink class="button" :to="knowledge ? '/workspace/knowledge/index' : '/workspace/tasks/queue'">
          {{ knowledge ? '核对目标索引' : '查看受影响任务' }}
        </RouterLink>
      </footer>
      <details v-if="workflow && visible.includes('在途任务')" :open="changedOnly">
        <summary>在途任务核对 · {{ state('在途任务') }}</summary>
        <div class="versions">
          <label v-for="side in sides" :key="side">{{ side }}
            <input :aria-label="side+'·在途任务'" :value="values[side+'·在途任务']" placeholder="待核对" maxlength="240"
              @input="revise(side+'·在途任务',$event)">
          </label>
        </div>
      </details>
    </template>
    <details v-else-if="subscription" class="related">
      <summary>查看订阅影响范围与相关配置</summary>
      <p>{{ values.范围 || '使用范围待填写' }}。规则变动需要独立复核并重新完成项目回归。</p>
      <div class="footnote">
        <RouterLink to="/workspace/agents/directory">核对智能体</RouterLink>
        <RouterLink to="/workspace/templates/templates">核对模板</RouterLink>
      </div>
    </details>
    <template v-else-if="preflight">
      <div class="bindings">
        <details>
          <summary>固定依赖版本 · {{ state('依赖版本') }}</summary>
          <div class="versions">
            <label v-for="side in sides" :key="side">{{ side === '当前' ? '在线版本' : '候选版本' }}
              <input :aria-label="side+'·依赖版本'" :value="values[side+'·依赖版本']" placeholder="填写依赖名称与版本"
                maxlength="240" @input="revise(side+'·依赖版本',$event)">
            </label>
          </div>
          <p>保存草稿后，发布检查将读取候选版本的固定依赖。修改依赖后须重新编译和评测。</p>
        </details>
        <RouterLink to="/workspace/workflows/publish">继续发布检查　›</RouterLink>
      </div>
      <p class="privacy">当前对比仅供发布前复核，不会修改在线版本。</p>
    </template>
    <p v-else-if="compare" class="privacy">仅核对当前身份有权查看的内容。两侧均填写后才比较差异。</p>
    <p v-else class="rail-note">切换前要复核授权、依赖与评测依据，已有任务仍需遵守原有执行边界。</p>
  </div>
</template>
<style scoped>
.compare-versions { --rule:1px solid light-dark(#e6e6e6,var(--border)); --orange:light-dark(#98440b,var(--warning)); --sand:light-dark(#fff3e4,var(--warning-bg)); min-width:0; }
.compare-versions header { display:grid; grid-template-columns:minmax(0,1fr) auto; align-items:start; gap:clamp(14px,1.09vw,28px); }
.compare-versions header h2 { margin:0; color:var(--ink); }
header p { grid-column:1/-1; color:var(--muted); margin:0; }
.controls,.controls label,.tabs,.footnote,.versions,.versions label { display:flex; flex-wrap:wrap; align-items:center; gap:12px; }
.controls { gap:10px 24px; justify-content:flex-end; min-height:clamp(62px,3.2vw,82px); color:var(--muted); font-size:clamp(14px,.665vw,17px); }
.controls label { cursor:pointer; gap:8px; }
.controls input[type=checkbox] { margin:0; min-height:0; width:18px; height:18px; accent-color:var(--brand); }
.compare-versions input:not([type=checkbox]) { width:100%; min-width:0; font-weight:400; border-radius:7px; color:var(--text); min-height:44px; border-color:transparent; border-bottom-color:var(--border); background:transparent; }
.compare-versions input:not([type=checkbox]):is(:focus,:hover) { background:var(--surface); border-color:var(--brand); }
.tag { display:grid; place-items:center; background:var(--sand); color:var(--orange); border-radius:8px; font-size:clamp(14px,.665vw,17px); min-height:38px; width:clamp(84px,6.64vw,170px); }
.tag.equal { color:var(--success); background:var(--success-bg); }
.different .tag { color:var(--brand); background:var(--accent-bg); }
.footnote { justify-content:space-between; }
.columns { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:clamp(14px,.86vw,22px); }
.column { background:light-dark(#f7f8fa,var(--bg)); border-radius:12px; padding:clamp(16px,1.17vw,30px); }
.column h3 { font-size:clamp(18px,.78vw,20px); line-height:1.5; margin:0; }
.column:last-child { background:light-dark(#f0f5ff,var(--accent-bg)); }
.column:last-child h3 { color:light-dark(#275bc6,var(--brand)); }
.column label { display:block; padding-block:clamp(16px,1.17vw,30px); color:var(--muted); font-size:clamp(15px,.625vw,16px); }
.column input { margin-top:8px; font-size:1.15em; }
.column .different input { color:var(--brand); border-bottom-color:var(--brand); }
.column .metadata { display:flex; gap:10px; align-items:center; flex-wrap:wrap; min-height:clamp(68px,3.04vw,78px); padding:8px 0; border-bottom:var(--rule); }
.metadata input { margin:0; flex:1 1 135px; font-size:1em; }
.empty { color:var(--muted); margin:20px 0; }
.confirmation { margin-top:-4px; font-size:clamp(15px,.665vw,17px); }
.confirmation header { gap:clamp(14px,.86vw,22px); }
.confirmation header h2 { color:var(--text); font-size:clamp(20px,.938vw,24px); }
.confirmation .controls { min-height:clamp(44px,2.5vw,64px); border-bottom:var(--rule); margin-bottom:clamp(20px,1.76vw,45px); }
.confirmation .column { min-height:clamp(355px,19.22vw,492px); }
.notice { background:var(--sand); color:var(--orange); border-radius:12px; padding:clamp(14px,.78vw,20px) clamp(16px,.94vw,24px); margin:clamp(26px,2.62vw,67px) 0 clamp(30px,2.97vw,76px); min-height:clamp(105px,5.24vw,134px); }
.notice b { font-size:1.12em; font-weight:500; }
.notice p { margin:12px 0 0; }
.footnote .button { min-width:min(100%,239px); min-height:clamp(44px,2.19vw,56px); }
details { margin-top:20px; }
summary { cursor:pointer; color:var(--muted); }
details[open] summary { margin-bottom:20px; }
.subscription { margin:clamp(20px,1.92vw,49px) clamp(0px,.27vw,7px) 0 clamp(0px,1.92vw,49px); font-size:clamp(15px,.665vw,17px); }
.subscription header h2 { color:var(--text); font-size:clamp(22px,1.094vw,28px); }
.subscription header { gap:clamp(18px,1.21vw,31px); }
.subscription .controls { min-height:clamp(60px,4.063vw,104px); }
.rules { border-collapse:collapse; width:100%; table-layout:fixed; }
.rules tr { border-block:var(--rule); height:clamp(82px,4.805vw,123px); }
.rules th,.rules td { font-weight:500; text-align:left; padding:10px clamp(12px,1.13vw,29px); }
.rules th:first-child { width:22.15%; }
.rules td { padding-inline:clamp(10px,.625vw,16px); }
.rules td span { display:none; }
.rules .different { background:light-dark(#fff5e8,var(--warning-bg)); }
.rules .different td:last-child input { color:var(--orange); }
.preflight { margin-top:-3px; }
.preflight header { gap:clamp(14px,1.056vw,27px); }
.preflight .controls { min-height:clamp(58px,2.65625vw,68px); }
.preflight .rules { color:var(--ink); }
.preflight .rules tr { height:clamp(90px,5.234vw,134px); border-top:0; }
.preflight .rules thead tr { height:clamp(60px,3.125vw,80px); border:0; }
.preflight .rules th { padding-inline:clamp(12px,1.016vw,26px); }
.preflight .rules thead th { font-weight:600; background:light-dark(#f6f8fb,var(--bg)); }
.preflight .rules thead th:first-child { border-radius:10px 0 0 10px; }
.preflight .rules thead th:last-child { border-radius:0 10px 10px 0; }
.preflight .rules td { padding-inline:clamp(6px,.508vw,13px); }
.preflight .rules td input { color:var(--muted); }
.preflight .rules td:last-child input { color:var(--ink); }
.preflight .rules .different { background:transparent; }
.preflight .rules .different td:last-child input { color:var(--brand); }
.bindings { display:flex; justify-content:space-between; align-items:baseline; gap:14px; flex-wrap:wrap; font-size:clamp(15px,.704vw,18px); margin-top:clamp(18px,1.17vw,30px); }
.bindings details { margin:0; min-width:0; }
.bindings details[open] { flex-basis:100%; }
.bindings details p { margin:14px 0 0; color:var(--muted); }
.preflight .privacy { margin-top:clamp(22px,2.5vw,64px); }
@media (min-width:681px) {
  .preflight .rules tbody tr:first-child { height:clamp(90px,5.37vw,137.5px); }
  .preflight .rules th:first-child { width:21.66%; }
  .preflight .rules th:nth-child(2) { width:39.24%; }
}
@media (max-width:680px) {
  .preflight .rules tr { height:auto; }
}
.related { background:var(--bg); border-radius:10px; margin-top:clamp(30px,3.67vw,94px); padding:16px 20px; }
.related summary { color:var(--text); }
.compare { margin-top:-4px; }
.compare .controls { border-bottom:var(--rule); margin:clamp(18px,1.6vw,41px) 0 clamp(20px,1.21vw,31px); min-height:clamp(68px,3.36vw,86px); }
.tabs { margin-right:auto; gap:clamp(16px,3.75vw,96px); }
.tabs button { border:none; background:transparent; border-radius:0; padding:12px 0; color:var(--muted); font-size:clamp(16px,.78vw,20px); min-width:clamp(74px,3.52vw,90px); }
.tabs button[aria-pressed=true] { color:var(--brand); box-shadow:0 clamp(6px,.55vw,14px) 0 -1px var(--surface),0 clamp(10px,.7vw,18px) 0 -1px currentColor; }
.changes article { display:grid; align-content:start; grid-template-columns:minmax(0,1fr) auto; gap:12px 24px; min-height:clamp(125px,6.641vw,170px); margin-bottom:4px; border-bottom:var(--rule); padding:clamp(16px,.98vw,25px) clamp(16px,1.406vw,36px) 16px clamp(16px,1.016vw,26px); }
.changes article:first-of-type,.changes article.different { border:0; border-radius:10px; background:light-dark(#f6f8fb,var(--bg)); }
.changes h3 { margin:0; font-size:clamp(18px,.898vw,23px); line-height:1.5; }
.changes .tag { grid-column:2; grid-row:1/3; align-self:center; width:clamp(88px,7.23vw,185px); min-height:42px; }
.versions label,.versions p { flex:1 1 170px; min-width:0; font-size:clamp(15px,.743vw,19px); color:var(--muted); }
.versions label input { flex:1 1 88px; }
.privacy { margin:clamp(28px,3.48vw,89px) 0 0; color:var(--muted); font-size:clamp(15px,.704vw,18px); }
@media (min-width:1800px) {
  .confirmation { margin-inline:1px; }
  .confirmation .controls { min-height:0; height:33px; }
  .confirmation details { margin-top:12px; }
  .compare .controls { margin-bottom:32px; }
  .subscription .controls { min-height:105px; }
}
@media (max-width:900px) {
  .subscription { margin-inline:0; }
  .controls { justify-content:space-between; padding-block:12px; }
  .tabs { width:100%; }
  .tabs button[aria-pressed=true] { box-shadow:inset 0 -3px currentColor; }
}
@media (max-width:680px) {
  .columns { grid-template-columns:1fr; }
  .compare-versions header { grid-template-columns:1fr; }
  .confirmation .column { min-height:0; }
  .changes .versions { grid-column:1/-1; }
  .changes .tag { grid-row:1; }
  .rules,.rules tbody,.rules tr,.rules th,.rules td,.rules td span { display:block; width:100%; }
  .rules thead { display:none; }
  .rules th:first-child { width:100%; }
  .rules tr { height:auto; padding-block:10px; }
  .rules td span { color:var(--muted); font-size:14px; }
}
</style>
