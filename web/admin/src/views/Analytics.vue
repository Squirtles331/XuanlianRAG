<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useAdmin } from '@/stores/admin'
import { localDay } from './monitor'
import { batchCounts, periodFilter, periods, requestStats, resourceStats, trend, type Period } from './statistics'

defineOptions({ name: 'AdminAnalytics' })
const admin = useAdmin()
const now = Date.now()
const period = ref<Period>('today')
const start = ref(localDay(new Date(now).toISOString()))
const end = ref(start.value)
const options = (['today', '7', '30', 'all', 'custom'] as const).map(value => ({ value, label: periods[value] }))
const accepts = computed(() => periodFilter(period.value, now, start.value, end.value))
const logs = computed(() => admin.view.monitor.logs.filter(row => accepts.value?.(row.time)))
const stats = computed(() => requestStats(logs.value))
const sessions = computed(() => admin.view.monitor.sessions)
const userCount = computed(() => new Set(sessions.value.map(item => item.actor)).size)
const batches = computed(() => accepts.value && admin.view.tasks && batchCounts(admin.view.tasks.logs, accepts.value))
const resources = computed(() => resourceStats(admin.view, now))
const bins = computed(() => trend(logs.value))
const selected = ref(0)
watch(bins, rows => { selected.value = rows.findIndex(row => row.peak === row.total) }, { immediate: true })
</script>

<template>
  <div v-if="admin.view.admin && admin.view.monitor" class="stack">
    <section class="panel">
      <div class="toolbar">
        <h2 class="panel-title">统计周期</h2>
        <a-select v-model="period" aria-label="统计周期" :options="options" />
        <template v-if="period === 'custom'">
          <label>开始日期 <input v-model="start" type="date" max="9999-12-31" /></label>
          <label>结束日期 <input v-model="end" type="date" max="9999-12-31" /></label>
        </template>
        <span class="spacer" />
        <a-button aria-label="刷新分析页" :loading="admin.busy" @click="admin.refresh"><template #icon><icon-refresh /></template>刷新</a-button>
      </div>
      <p role="status" :class="accepts ? 'muted' : 'warning'">{{ accepts ? '按本机日期统计。管理请求仅含本次运行最近 500 条记录。' : '请选择有效日期，开始日期不能晚于结束日期。' }}</p>
    </section>
    <template v-if="accepts">
      <div class="metrics">
        <section v-for="metric in stats.metrics" :key="metric.title" class="panel">
          {{ metric.title }}<strong>{{ metric.value }}</strong><span class="muted">{{ metric.hint }}</span>
        </section>
        <section class="panel">
          当前会话<strong>{{ sessions.length }}</strong><span class="muted">{{ userCount }} 名在线用户</span>
        </section>
      </div>
      <div class="charts">
        <section class="panel">
          <div class="toolbar">
            <h2 class="panel-title">管理请求趋势</h2>
            <span class="spacer" />
            <a-link @click="$router.push('/logs')">查看系统日志<icon-right /></a-link>
          </div>
          <template v-if="bins.length">
            <div class="toolbar legend">
              <i />成功<i class="failed" />失败<span class="muted">选择柱形查看时段明细</span>
            </div>
            <div class="chart">
              <button v-for="(bin, index) in bins" :key="index" :aria-label="bin.summary" :aria-pressed="selected === index"
                @click="selected = index">
                <b>{{ bin.total }}</b>
                <svg :viewBox="'0 0 1 ' + bin.peak" preserveAspectRatio="none" aria-hidden="true">
                  <rect width="1" :height="bin.success" :y="bin.peak - bin.success" />
                  <rect width="1" class="failed" :height="bin.failed" :y="bin.peak - bin.total" />
                </svg>
                <span>{{ bin.label }}</span>
              </button>
            </div>
            <p role="status">{{ bins[selected]?.summary }}</p>
          </template>
          <a-empty v-else description="所选时段暂无请求记录" />
        </section>
        <section class="panel">
          <h2 class="panel-title">失败原因</h2>
          <template v-if="stats.errors.length">
            <p class="muted">按占全部请求的比例显示。</p>
            <div v-for="[label, count] in stats.errors" :key="label" class="error">
              <span>{{ label }}</span>
              <a-progress :percent="count / stats.total" status="danger" :show-text="false" />
              <b>{{ count }} 次</b>
            </div>
          </template>
          <a-empty v-else :description="stats.total ? '所选记录均成功' : '暂无可分析记录'" />
        </section>
      </div>
      <section v-if="batches" class="panel">
        <div class="toolbar">
          <h2 class="panel-title">任务执行情况</h2>
          <span class="spacer" />
          <a-link @click="$router.push('/taskLogs')">查看任务日志<icon-right /></a-link>
        </div>
        <p class="muted">按入队时间筛选最近保留的 200 个批次，展示当前状态。</p>
        <div class="metrics batches">
          <span v-for="batch in batches" :key="batch.key" :class="{ warning: batch.key === 'FAILED' && batch.count }">
            {{ batch.label }} <b>{{ batch.count }}</b>
          </span>
        </div>
      </section>
    </template>
    <section class="panel">
      <div class="toolbar">
        <h2 class="panel-title">当前资源</h2>
        <span class="spacer" />
        <a-link @click="$router.push('/online')">查看在线用户<icon-right /></a-link>
      </div>
      <p class="muted">最新快照，不随统计周期变化。</p>
      <div class="resources">
        <RouterLink v-for="row in resources" :key="row.key" :to="{ name: row.key }">
          {{ row.label }} <strong :class="{ warning: row.warn }">{{ row.value }}</strong>
          <small class="muted">{{ row.hint }}</small><icon-right />
        </RouterLink>
      </div>
    </section>
  </div>
  <a-result v-else status="403" title="无权访问该页面" />
</template>

<style scoped>
.toolbar :deep(.arco-select-view) { width: 158px; }
input { padding: 4px 8px; background: var(--color-fill-2); border: 1px solid var(--color-border-2); color: inherit; border-radius: 4px; }
p { margin: 12px 0 0; font-size: 13px; }
.metrics,.charts,.resources { display: grid; gap: 14px; grid-template-columns: repeat(4,minmax(0,1fr)); }
strong { display: block; font-size: 24px; margin: 6px 0; font-variant-numeric: tabular-nums; }
.metrics .muted { font-size: 13px; }
.metrics .panel:first-child strong { color: var(--primary); }
.charts { grid-template-columns: minmax(0,3fr) minmax(280px,2fr); }
.legend { margin: 15px 0 10px; font-size: 13px; }
.legend i { width: 9px; height: 9px; border-radius: 50%; background: var(--primary); }
.legend .failed { background: rgb(var(--danger-6)); }
.chart { display: flex; gap: 4px; }
.chart button { display: grid; justify-items: center; gap: 6px; flex: 1; min-width: 0; color: inherit; padding: 6px 0; border: none; border-radius: 5px; background: transparent; cursor: pointer; }
.chart button:is(:hover,[aria-pressed="true"]) { background: var(--color-primary-light-1); }
.chart svg { width: min(34px,65%); height: 128px; fill: var(--primary); }
.chart .failed { fill: rgb(var(--danger-6)); }
.chart span { color: var(--color-text-2); font-size: 12px; }
.error { display: grid; grid-template-columns: 105px 1fr 46px; align-items: center; gap: 12px; margin-top: 12px; font-size: 13px; }
.error b { text-align: right; }
.arco-empty { margin-top: 50px; }
.resources,.batches { margin-top: 14px; }
.resources { grid-template-columns: repeat(auto-fit, minmax(min(185px,100%),1fr)); gap: 8px; }
.resources a,.batches span { padding: 12px; border-radius: 5px; background: var(--color-fill-1); }
.resources a { color: inherit; text-decoration: none; position: relative; }
.resources a:hover { background: var(--color-primary-light-1); }
.resources strong,.batches b { font-size: 18px; }
.resources .arco-icon { position: absolute; top: 16px; right: 12px; }
.warning { color: rgb(var(--danger-6)); }
@media (max-width: 990px) {
  .charts { grid-template-columns: minmax(0,1fr); }
  .metrics { grid-template-columns: repeat(2,minmax(0,1fr)); gap: 8px; }
}
@media (max-width: 450px) {
  .chart { gap: 1px; }
  .chart span { font-size: clamp(9px,2.5vw,11px); }
  strong { font-size: 20px; }
}
</style>
