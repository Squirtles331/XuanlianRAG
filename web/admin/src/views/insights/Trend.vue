<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { requestTrend } from './model'

defineOptions({ name: 'RequestTrend' })
const props = defineProps<{ bins: ReturnType<typeof requestTrend> }>()
const peak = computed(() => Math.max(1, ...props.bins.map(bin => bin.total)))
const selected = ref(0)
watch(() => props.bins, bins => {
  selected.value = bins.findIndex(bin => bin.total === peak.value)
}, { immediate: true })
const current = computed(() => props.bins[selected.value])
function summary(bin: typeof props.bins[number]) {
  return '成功 ' + (bin.total - bin.failed) + ' · 失败 ' + bin.failed
}
</script>

<template>
  <section class="panel stack">
    <div class="toolbar">
      <h3 class="panel-title">管理请求趋势</h3>
      <div class="spacer" />
      <RouterLink to="/logs">查看系统日志 <icon-right /></RouterLink>
    </div>
    <template v-if="current">
      <div class="toolbar muted legend">
        <span>成功</span><span>失败</span>
        <div class="spacer" />选择柱形查看时段明细
      </div>
      <div role="group" aria-label="按时段统计管理请求" class="bars">
        <button v-for="(bin, i) in bins" :key="i" type="button" :aria-pressed="selected === i"
          :aria-label="bin.interval + '，' + summary(bin)" @click="selected = i">
          <strong>{{ bin.total }}</strong>
          <svg viewBox="0 0 28 100" preserveAspectRatio="none" aria-hidden="true">
            <rect width="28" :y="100 * (peak - bin.total + bin.failed) / peak" :height="100 * (bin.total - bin.failed) / peak" />
            <rect width="28" :y="100 * (peak - bin.total) / peak" :height="100 * bin.failed / peak" />
          </svg>
          <span>{{ bin.label }}</span>
        </button>
      </div>
      <div class="toolbar detail" role="status">
        <span>{{ current.interval }}</span>
        <strong>{{ summary(current) }}</strong>
      </div>
    </template>
    <a-empty v-else description="所选时段暂无请求记录" />
  </section>
</template>

<style scoped>
.stack { --ok: rgb(var(--primary-6)); --bad: rgb(var(--orange-6)); }
a { color: var(--ok); text-decoration: none; }
.legend { font-size: 13px; }
.legend span::before { content: ''; display: inline-block; margin-right: 6px; width: 8px; height: 8px; background: var(--ok); border-radius: 50%; }
.legend span + span::before { background: var(--bad); }
.bars { display: flex; justify-content: center; gap: 4px; position: relative; }
.bars::before {
  content: ''; position: absolute; inset: 28px 0; pointer-events: none; border-bottom: 1px solid var(--color-border-2);
  background: repeating-linear-gradient(var(--color-border-1) 0 1px, transparent 1px 25%);
}
button {
  border: none; background: transparent; color: var(--color-text-2); border-radius: 5px; cursor: pointer;
  flex: 1; display: grid; grid-template-rows: 28px 148px 28px; place-items: center; position: relative;
  min-width: 0; max-width: 140px; padding: 0; font-size: 12px; font-variant-numeric: tabular-nums;
}
button:hover { background: var(--color-fill-1); }
button[aria-pressed=true] { color: var(--ok); background: var(--color-primary-light-1); }
button:focus-visible { outline: 2px solid var(--ok); }
button svg { width: min(44%, 42px); height: 100%; }
rect { fill: var(--ok); }
rect + rect { fill: var(--bad); }
.detail { justify-content: space-between; font-size: 13px; gap: 4px; padding: 8px 12px; background: var(--color-fill-1); border-radius: 4px; }
@media(max-width: 490px) { .bars { gap: 1px; } button { font-size: 10px; } }
</style>
