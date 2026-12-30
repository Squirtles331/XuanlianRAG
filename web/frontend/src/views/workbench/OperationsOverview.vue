<script setup lang="ts">
import { computed, ref } from 'vue'
import { Dialog, DialogDescription, DialogPanel, DialogTitle } from '@headlessui/vue'
import type { ProductPage } from '@/config/workbench'

defineProps<{ page: ProductPage }>()
const cards = [
  ['正在运行', '任务', '任务队列', '/workspace/tasks/queue'],
  ['待人工确认', '待办', '我的待办', '/workspace/home/todo'],
  ['检索服务', '状态', '索引生效记录', '/workspace/knowledge/index'],
  ['剩余额度', '本周期', '额度策略', '/workspace/governance/quota'],
] as const
const periods = [
  { label: '最近 1 小时', interval: '5 分钟', minutes: 60 },
  { label: '最近 6 小时', interval: '15 分钟', minutes: 360 },
  { label: '最近 24 小时', interval: '1 小时', minutes: 1440 },
  { label: '最近 7 天', interval: '6 小时', minutes: 10080 },
]
const period = ref(periods[1])
const metrics = ['请求总量', '失败数']
const selected = ref([...metrics])
const logsOpen = ref(false)
const heading = computed(() => selected.value.length === metrics.length ? '请求量与失败数' : selected.value[0])
// 横轴只描述用户选取的相对时间范围。监控服务接入前不生成采样时间、纵轴刻度或观测值。
const ticks = computed(() => {
  const minutes = period.value.minutes
  const divisions = minutes === 10080 ? 7 : 6
  const unit = minutes === 10080 ? 1440 : minutes >= 360 ? 60 : 1
  const suffix = unit === 1440 ? '天' : unit === 60 ? '小时' : '分钟'
  return Array.from({ length: divisions + 1 }, (_, i) =>
    i === divisions ? '现在' : (minutes / divisions / unit) * (divisions - i) + suffix + '前')
})
function toggleMetric(metric: string) {
  if (!selected.value.includes(metric)) selected.value = [...metrics]
  else selected.value = selected.value.length === 1 ? [...metrics] : selected.value.filter(name => name !== metric)
}
</script>

<template>
  <div class="v3-split operations">
    <section class="v3-primary">
      <h2>平台运行概览</h2>
      <p class="subtitle">{{ page.moduleName }}　/　{{ page.title }}　·　更新信息未获取</p>
      <div class="metrics">
        <RouterLink v-for="[title, unit, action, path] in cards" :key="path" :to="path"
          :aria-label="title + '未获取，前往' + action" :title="'前往' + action">
          <span>{{ title }}</span>
          <div><strong>未获取</strong><small>{{ unit }}</small></div>
        </RouterLink>
      </div>
      <figure aria-labelledby="trend-title">
        <figcaption>
          <h3 id="trend-title">{{ heading }}</h3>
          <span>{{ period.label }}　/　{{ period.interval }}间隔</span>
        </figcaption>
        <div class="plot">
          <div class="grid" aria-hidden="true"><i v-for="n in 4" :key="n"></i></div>
          <p role="status">{{ period.label }}的{{ heading }}未获取</p>
        </div>
        <div class="axis" aria-hidden="true">
          <span v-for="tick in ticks" :key="tick">{{ tick }}</span>
        </div>
        <div class="legend" role="group" aria-label="趋势指标">
          <button v-for="metric in metrics" :key="metric" type="button"
            :aria-pressed="selected.includes(metric)" @click="toggleMetric(metric)">
            {{ metric }}
          </button>
        </div>
      </figure>
      <div class="alerts warning">待处理告警未获取。当前无法判断服务是否异常。</div>
    </section>

    <aside class="v3-inspector detail-rail">
      <h2>服务运行状态</h2>
      <dl class="rail-list">
        <dt>模型网关</dt>
        <dd>未获取<RouterLink to="/workspace/governance/models">模型连接</RouterLink></dd>
        <dt>知识索引</dt>
        <dd>未获取<RouterLink to="/workspace/knowledge/index">索引生效记录</RouterLink></dd>
        <dt><label for="ops-period">统计范围</label></dt>
        <dd>
          <select id="ops-period" v-model="period">
            <option v-for="item in periods" :key="item.minutes" :value="item">{{ item.label }}</option>
          </select>
        </dd>
        <dt>预警对象</dt>
        <dd class="recipient">未获取<RouterLink to="/workspace/governance/permissions">权限矩阵</RouterLink></dd>
      </dl>
      <p class="rail-note caution">监控服务尚未接入。切换统计范围和图例可以调整视图，无法读取实时指标或历史告警。</p>
      <div class="rail-actions">
        <RouterLink class="button" to="/workspace/governance/quota">管理额度</RouterLink>
        <button type="button" class="primary" @click="logsOpen = true">查看告警与日志</button>
      </div>
    </aside>

    <Dialog :open="logsOpen" class="ops-dialog" @close="logsOpen = false">
      <DialogPanel class="log-panel">
        <div class="title-row">
          <DialogTitle>告警与日志</DialogTitle>
          <button type="button" @click="logsOpen = false">关闭</button>
        </div>
        <DialogDescription>{{ period.label }}　/　{{ heading }}</DialogDescription>
        <dl>
          <dt>告警记录</dt><dd>未获取</dd>
          <dt>服务日志</dt><dd>未获取</dd>
        </dl>
        <p>当前没有可查询的监控接口。可前往脱敏审计填写查看范围，或核对灰度观察记录。</p>
        <div class="rail-actions">
          <RouterLink class="button" to="/workspace/governance/rollout">灰度观察</RouterLink>
          <RouterLink class="button primary" to="/workspace/governance/audit">脱敏审计</RouterLink>
        </div>
      </DialogPanel>
    </Dialog>
  </div>
</template>

<style scoped>
.operations { --separator: light-dark(#e6e6e6,var(--border)); }
.operations .v3-primary { padding-top: clamp(24px,2.27vw,58px); }
.operations .v3-primary h2 { margin-bottom: clamp(16px,1.094vw,28px); }
.subtitle { color: var(--muted); margin: 0 0 clamp(24px,2.852vw,73px); }
.metrics { display: grid; grid-template-columns: repeat(4,minmax(0,1fr)); gap: clamp(12px,.86vw,22px); margin-right: 2px; }
.metrics a { min-width: 0; padding: clamp(14px,.86vw,22px); min-height: clamp(110px,6.64vw,170px); background: light-dark(#f6f8fb,var(--bg)); color: var(--label); font-size: clamp(15px,.704vw,18px); border-radius: 12px; }
.metrics a:hover { text-decoration: none; box-shadow: inset 0 0 0 1px var(--brand); }
.metrics div { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 16px; margin-top: clamp(10px,.742vw,19px); }
.metrics strong { font-size: clamp(21px,1.72vw,44px); color: var(--ink); }
.metrics small { flex: 1; text-align: center; font-size: clamp(14px,.665vw,17px); color: var(--muted); }
.metrics a:last-child { background: var(--warning-bg); }
.metrics a:last-child strong { color: var(--warning); }
figure { margin: clamp(32px,2.77vw,71px) 0 0; }
figcaption,.title-row,.rail-list dd { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
figcaption h3 { font-size: clamp(18px,.938vw,24px); margin: 0; line-height: 1.5; }
figcaption span { min-width: min(100%,13.28vw); color: var(--muted); font-size: clamp(15px,.704vw,18px); }
.plot { display: grid; place-items: center; position: relative; min-height: clamp(180px,10.47vw,268px); margin: clamp(28px,2.383vw,61px) 9px 0 clamp(0px,2.15vw,55px); }
.grid { display: flex; flex-direction: column; position: absolute; inset: 0; justify-content: space-between; }
.grid i { height: 1px; background: var(--separator); }
.plot p { position: relative; margin: 0; padding: 12px; background: var(--surface); color: var(--muted); text-align: center; font-size: clamp(15px,.704vw,18px); }
.axis { display: flex; justify-content: space-between; gap: 8px; margin: 18px 0 0 clamp(0px,1.64vw,42px); font-size: clamp(13px,.625vw,16px); color: var(--muted); }
.legend { display: flex; gap: clamp(20px,3.52vw,90px); margin: clamp(20px,1.68vw,43px) 0 clamp(24px,1.76vw,45px); }
.legend button { padding: 7px; border: 0; font-size: clamp(15px,.704vw,18px); color: var(--brand); }
.legend button:last-child { color: var(--warning); }
.legend button[aria-pressed=false] { color: var(--muted); text-decoration: line-through; }
.alerts { display: flex; align-items: center; margin-right: 3px; padding: clamp(16px,1.094vw,28px); border-radius: 12px; min-height: clamp(80px,4.375vw,112px); font-size: clamp(16px,.82vw,21px); }
.operations .detail-rail { padding-right: clamp(16px,2.23vw,57px); }
.operations .detail-rail h2 { margin-bottom: clamp(24px,1.836vw,47px); }
.rail-list dd { align-content: flex-start; margin-top: 14px; min-height: clamp(66px,4.18vw,107px); color: var(--text); }
.rail-list dd a { font-size: .85em; }
.rail-list select,.rail-list .recipient { width: 100%; padding: 12px 18px; border: 1px solid var(--border); border-radius: 9px; background: var(--surface); min-height: clamp(46px,2.46vw,63px); font-size: clamp(15px,.78vw,20px); }
.rail-list .recipient { align-content: center; }
.operations .rail-note { background: var(--warning-bg); }
.operations .rail-actions { margin-top: clamp(24px,2.15vw,55px); padding-top: clamp(18px,2.07vw,53px); }
.ops-dialog { position: fixed; inset: 0; z-index: 50; display: grid; place-items: center; background: #11182755; padding: 16px; overflow-y: auto; }
.log-panel { width: min(100%,680px); background: var(--surface); border-radius: 16px; padding: clamp(18px,2vw,44px); }
.log-panel dl { display: grid; grid-template-columns: auto 1fr; gap: 18px; padding-block: 20px; border-block: 1px solid var(--border); }
.log-panel dd { margin: 0; text-align: right; color: var(--muted); }
@media (max-width: 1599px) {
  .metrics { grid-template-columns: repeat(2,minmax(0,1fr)); }
  .axis span:nth-child(even):not(:last-child) { display: none; }
}
@media (max-width: 767px) {
  .metrics small { text-align: left; flex-basis: 100%; }
  .plot,.axis { margin-inline: 0; }
  .axis span:not(:first-child,:last-child) { display: none; }
}
</style>
