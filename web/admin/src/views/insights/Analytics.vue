<script setup lang="ts">
import { computed, ref } from 'vue'
import { visiblePages } from '@/router/pages'
import { useAdmin } from '@/stores/admin'
import { localDay } from '../monitor'
import { currentResources, periodFilter, periods, requestStats, requestTrend, type Period } from './model'
import Trend from './Trend.vue'

defineOptions({ name: 'AnalyticsPage' })
const admin = useAdmin()
const allowed = computed(() => new Set(visiblePages(admin.view).map(([key]) => key)))
const now = new Date()
const period = ref<Period>('today')
const start = ref(localDay(now.toISOString()))
const end = ref(start.value)
function selectPeriod(value: Period) {
  period.value = value
  if (value === 'custom') return
  const since = new Date(now)
  since.setDate(now.getDate() - (Number(value) || 1) + 1)
  start.value = localDay(since.toISOString())
  end.value = localDay(now.toISOString())
}

const inRange = computed(() => periodFilter(period.value, now, start.value, end.value))
const rows = computed(() => admin.view.monitor.logs.filter(row => inRange.value?.(row.time)))
const stats = computed(() => requestStats(rows.value))
const bins = computed(() => requestTrend(rows.value))
const users = computed(() => new Set(admin.view.monitor.sessions.map(row => row.actor)).size)
const resources = computed(() => currentResources(admin.view, allowed.value, now.getTime()))
const batchStates = { SUCCESS: '成功', FAILED: '失败', STOPPED: '已停止', PENDING: '待执行' }
const batches = computed(() => {
  const logs = admin.view.tasks?.logs.filter(row => inRange.value?.(row.queuedAt)) ?? []
  return Object.entries(batchStates).map(([key, label]) => ({
    key, label, count: logs.filter(log => log.status === key).length,
  }))
})
</script>

<template>
  <div class="stack report">
    <header class="panel">
      <div class="toolbar">
        <h2 class="panel-title">数据分析</h2>
        <div class="spacer" />
        <div role="group" aria-label="统计周期" class="toolbar periods">
          <a-button v-for="[key, label] in periods" :key="key" :type="period === key ? 'primary' : 'secondary'"
            :aria-pressed="period === key" @click="selectPeriod(key)">{{ label }}</a-button>
        </div>
        <a-button :disabled="admin.busy" aria-label="刷新数据分析" @click="admin.refresh">
          <template #icon><icon-refresh /></template>刷新
        </a-button>
      </div>
      <div v-if="period === 'custom'" class="toolbar dates">
        <label>开始日期 <input v-model="start" type="date" max="9999-12-31"></label>
        <label>结束日期 <input v-model="end" type="date" max="9999-12-31"></label>
      </div>
      <p v-if="inRange" class="muted">按本机日期统计。管理请求仅含本次运行最近 500 条记录。</p>
      <a-alert v-else type="error">请选择有效日期，开始日期不能晚于结束日期。</a-alert>
    </header>

    <template v-if="inRange">
      <div class="grid metrics">
        <template v-if="allowed.has('logs')">
          <section class="panel">
            <icon-bar-chart />管理请求
            <strong class="request-total">{{ stats.total }}</strong>
            <span class="muted">登录 {{ stats.logins }} 次</span>
          </section>
          <section class="panel">
            <icon-check-circle />请求成功率
            <strong>{{ stats.rate }}</strong>
            <span class="muted">成功 {{ stats.success }} · 失败 {{ stats.failed }}</span>
          </section>
          <section class="panel">
            <icon-history />P95 耗时
            <strong>{{ stats.p95 == null ? '—' : stats.p95 + ' ms' }}</strong>
            <span class="muted">{{ stats.slowest == null ? '暂无耗时样本' : '最长 ' + stats.slowest + ' ms' }}</span>
          </section>
        </template>
        <section v-if="allowed.has('online')" class="panel">
          <icon-user-group />当前会话
          <strong>{{ admin.view.monitor.sessions.length }}</strong>
          <span class="muted">{{ users }} 名在线用户</span>
        </section>
      </div>

      <div v-if="allowed.has('logs')" class="grid charts">
        <Trend :bins="bins" />
        <section class="panel stack">
          <div class="toolbar">
            <h3 class="panel-title">失败原因</h3>
            <a-tag :color="stats.failed ? 'orange' : 'gray'">{{ stats.failed }} 次</a-tag>
          </div>
          <div v-if="stats.failed" class="stack reasons">
            <span class="muted">按占全部请求的比例显示。</span>
            <div v-for="item in stats.reasons" :key="item.label">
              <div class="toolbar">
                {{ item.label }}
                <div class="spacer" />
                <strong>{{ item.count }} 次</strong>
                <span class="muted">{{ (item.share * 100).toFixed(1) }}%</span>
              </div>
              <a-progress :percent="item.share" :show-text="false" status="warning" :aria-label="item.label + '占全部请求比例'" />
            </div>
          </div>
          <div v-else-if="stats.total" class="success"><icon-check-circle-fill />所选记录均成功</div>
          <a-empty v-else description="暂无可分析记录" />
        </section>
      </div>

      <section v-if="allowed.has('taskLogs') && admin.view.tasks" class="panel">
        <div class="toolbar">
          <h3 class="panel-title">任务执行情况</h3>
          <div class="spacer" />
          <RouterLink to="/taskLogs">查看任务日志 <icon-right /></RouterLink>
        </div>
        <p class="muted">按入队时间筛选最近保留的 200 个批次，展示当前状态。</p>
        <div class="grid batches">
          <div v-for="item in batches" :key="item.key" class="toolbar" :data-batch="item.key">
            {{ item.label }}
            <strong :class="{ warn: item.key === 'FAILED' && item.count }">{{ item.count }}</strong>
          </div>
        </div>
      </section>
    </template>

    <section class="panel">
      <div class="toolbar">
        <h3 class="panel-title">当前资源</h3>
        <div class="spacer" />
        <RouterLink v-if="allowed.has('online')" to="/online">查看在线用户 <icon-right /></RouterLink>
      </div>
      <p class="muted">以下为最新快照，不随统计周期变化。</p>
      <div class="grid resources">
        <RouterLink v-for="item in resources" :key="item.key" :to="{ name: item.key }">
          <icon-right />{{ item.label }}
          <strong :class="{ warn: item.warn }">{{ item.value }}</strong>
          <span class="muted">{{ item.detail }}</span>
        </RouterLink>
      </div>
    </section>
  </div>
</template>

<style scoped>
.report { font-variant-numeric: tabular-nums; }
.muted { font-size: 13px; }
a { color: rgb(var(--primary-6)); text-decoration: none; }
.periods { gap: 4px; }
.periods .arco-btn { padding-inline: 12px; }
p { margin: 6px 0 12px; }
header p { margin-bottom: 0; }
.dates { margin: 12px 0; }
input { background: var(--color-fill-2); padding: 5px 8px; border: 0; border-radius: 3px; color: inherit; }
:global(body[arco-theme=dark] input[type="date"]) { color-scheme: dark; }
.grid { display: grid; grid-template-columns: repeat(4,minmax(0,1fr)); gap: 14px; }
.metrics svg {
  float: right; padding: 9px; width: 40px; height: 40px; border-radius: 12px;
  color: rgb(var(--primary-6)); background: var(--color-primary-light-1);
}
.metrics section:nth-child(2) svg { background: rgb(var(--green-1)); color: rgb(var(--green-6)); }
.metrics section:nth-child(3) svg { background: rgb(var(--orange-1)); color: rgb(var(--orange-6)); }
.metrics section:last-child svg { background: rgb(var(--purple-1)); color: rgb(var(--purple-6)); }
.metrics strong { display: block; margin: 4px 0; font-size: clamp(22px,2vw,32px); line-height: 1.4; }
.charts { grid-template-columns: minmax(0, 2fr) minmax(295px, 1fr); }
.reasons { max-height: 280px; overflow-y: auto; }
.success { display: grid; place-items: center; gap: 12px; margin: auto; color: var(--color-text-2); padding: 30px 0; }
.success svg { font-size: 44px; color: rgb(var(--green-6)); }
.batches .toolbar, .resources a { padding: 10px 14px; border-radius: 5px; background: var(--color-fill-1); color: var(--color-text-2); }
.batches .toolbar::before { content: ''; width: 8px; height: 8px; background: rgb(var(--green-6)); border-radius: 50%; }
.batches [data-batch=FAILED]::before { background: rgb(var(--red-6)); }
.batches [data-batch=STOPPED]::before { background: var(--color-text-4); }
.batches [data-batch=PENDING]::before { background: rgb(var(--primary-6)); }
.batches strong, .resources strong { display: block; color: var(--color-text-1); font-size: 20px; margin-left: auto; }
strong.warn { color: rgb(var(--orange-7)); }
.resources svg { float: right; margin-top: 4px; color: var(--color-text-3); }
.resources a:hover, .resources a:focus-visible { background: var(--color-primary-light-1); color: rgb(var(--primary-6)); }
@media(max-width: 1100px) {
  .grid { grid-template-columns: repeat(2,minmax(0,1fr)); }
  .charts { grid-template-columns: 100%; }
}
@media(max-width: 750px) {
  .grid { gap: 8px; }
  .periods { order: 1; width: 100%; }
  .periods .arco-btn { padding-inline: 8px; }
  .metrics svg { padding: 5px; width: 26px; height: 26px; border-radius: 6px; }
  .batches .toolbar, .resources a { padding: 8px; gap: 5px; }
}
</style>
