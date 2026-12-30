<script setup lang="ts">
import type { ProductPage } from '@/config/workbench'
import type { Values } from '@/stores/modules/drafts'

defineProps<{ page: ProductPage; values: Values }>()
const emit = defineEmits<{ update: [patch: Values] }>()

// 手填信息只作为重试草稿。运行状态、既有输出和操作回执仍须从原任务核实。
function update(field: string, event: Event) {
  emit('update', { [field]: (event.target as HTMLInputElement).value })
}
</script>

<template>
  <section class="v3-primary retry-record" aria-label="子任务详情">
    <h2>{{ page.title }}</h2>
    <div class="task">
      <label>任务标识
        <input :value="values.任务标识" autocomplete="off" maxlength="240"
          placeholder="填写原任务标识" @input="update('任务标识', $event)">
      </label>
      <RouterLink to="/workspace/tasks/run">查看运行详情</RouterLink>
    </div>
    <div class="note caution">
      <b>运行记录与失败详情未获取</b>
      <label>原因
        <input :value="values.原因" autocomplete="off" maxlength="2000"
          placeholder="填写申请重试的原因" @input="update('原因', $event)">
      </label>
    </div>
    <dl>
      <div>
        <dt>输入资料</dt>
        <dd>未获取<span v-if="values.输入版本?.trim()">　·　手填版本 {{ values.输入版本 }}</span></dd>
      </div>
      <div><dt>上次成功步骤</dt><dd>未获取</dd></div>
      <div><dt>输出</dt><dd>未获取</dd></div>
      <div>
        <dt>重试范围</dt>
        <dd>{{ values.子任务范围?.trim() ? '拟重试　' + values.子任务范围 : '待填写子任务范围' }}</dd>
      </div>
      <div><dt>后续步骤</dt><dd>未获取</dd></div>
    </dl>
  </section>
  <aside class="v3-inspector retry-confirm" aria-label="重试确认">
    <h2>只重试这个步骤？</h2>
    <p>重试前须重新检查当前资料版本和访问权限。失效的输入不能继续使用。</p>
    <div class="checks">
      <label>子任务范围
        <input :value="values.子任务范围" maxlength="240" autocomplete="off" placeholder="填写要重试的节点标识与名称"
          @input="update('子任务范围', $event)">
      </label>
      <label>输入版本
        <input :value="values.输入版本" maxlength="240" autocomplete="off" placeholder="填写输入资料名称与版本"
          @input="update('输入版本', $event)">
      </label>
    </div>
    <div class="note reminder">
      <b>上次操作结果待核实</b>
      <p>如果外部操作结果未知，必须先<RouterLink to="/workspace/tasks/verify">核查回执</RouterLink>，不能直接重试。</p>
    </div>
    <div class="retry-actions"><slot /></div>
  </aside>
</template>

<style scoped>
.bench-form .v3-primary.retry-record,.bench-form .v3-inspector.retry-confirm {
  --rule: light-dark(#e6e6e6,var(--border));
  --small-text: clamp(15px,.625vw,16px);
  --body-text: clamp(15px,.665vw,17px);
  align-self: start;
  min-width: 0;
  border: 0;
  border-radius: 16px;
  padding: clamp(24px,2.27vw,58px) clamp(18px,2.11vw,54px) clamp(24px,3.2vw,82px);
  font-size: var(--body-text);
  overflow-wrap: anywhere;
}
.bench-form .v3-inspector.retry-confirm {
  display: flex;
  flex-direction: column;
  padding-inline: clamp(18px,2.03vw,52px) clamp(18px,2.11vw,54px);
  padding-bottom: clamp(24px,3.01vw,77px);
}
.bench-form .retry-record h2,.bench-form .retry-confirm h2 {
  border: 0;
  color: var(--text);
  font-size: clamp(21px,1.094vw,28px);
  line-height: 1.5;
  padding: 0;
  margin: 0;
}
.bench-form .retry-confirm h2 { font-size: clamp(20px,1.016vw,26px); }
.task,.task label,.note label { display: flex; align-items: center; flex-wrap: wrap; gap: 12px 20px; }
.task { margin: clamp(14px,.625vw,16px) 0 clamp(26px,2.15vw,55px); }
.task label { min-width: 0; flex: 1 1 240px; color: var(--muted); }
.retry-record input { min-width: 0; flex: 1 1 145px; font-size: var(--body-text); color: var(--text); }
.note { min-height: clamp(99px,4.61vw,118px); border-radius: 12px; padding: 17px clamp(14px,.86vw,22px); }
.note b { display: block; font-size: var(--body-text); font-weight: 600; margin-bottom: 8px; }
.note label,.note p { margin: 0; font-size: var(--small-text); }
.caution { color: light-dark(#a25616,var(--warning)); background: light-dark(#fff5e8,var(--warning-bg)); }
.caution input { min-height: 44px; border-color: transparent; }
.caution input:hover { border-color: var(--warning-border); }
dl { margin: clamp(26px,2.735vw,70px) 0 0; }
dl > div {
  border-top: 1px solid var(--rule);
  display: grid;
  grid-template-columns: minmax(0,27%) minmax(0,1fr);
  align-items: center;
  min-height: clamp(66px,3.477vw,89px);
  padding: 12px 2px;
}
dt { color: var(--muted); }
dd { margin: 0; font-size: clamp(16px,.704vw,18px); }
.retry-confirm > p { font-size: clamp(16px,.743vw,19px); margin: clamp(18px,1.56vw,40px) 0 0; }
.checks { display: grid; gap: clamp(22px,2.266vw,58px); margin: clamp(34px,5.06vw,129.5px) 0 clamp(26px,2.344vw,60px); }
.checks label { font-size: var(--small-text); font-weight: 400; color: var(--muted); }
.checks input {
  display: block;
  margin-top: 16px;
  width: 100%;
  color: var(--text);
  font-size: var(--body-text);
  padding-inline: 16px;
  min-height: clamp(46px,2.266vw,58px);
  border-color: var(--rule);
}
.reminder { background: light-dark(#eef3ff,var(--accent-bg)); color: light-dark(#305bc7,var(--brand)); }
.reminder a { text-decoration: underline; color: inherit; }
.retry-actions { margin-top: auto; padding-top: clamp(32px,3.008vw,77px); }
.retry-actions :deep(.rail-actions) { border: 0; margin: 0; padding: 0; }
.retry-actions :deep(.rail-actions button) { min-height: clamp(44px,2.266vw,58px); font-size: var(--small-text); }
@media (min-width:1200px) {
  .bench-form .v3-primary.retry-record,.bench-form .v3-inspector.retry-confirm { min-height: clamp(670px,36.68vw,939px); }
}
@media (max-width:767px) {
  dl > div { grid-template-columns: minmax(0,1fr); gap: 6px; }
  .task label,.note label { display: grid; grid-template-columns: minmax(0,1fr); gap: 8px; }
  .retry-record input { width: 100%; }
}
</style>
