<script setup lang="ts">
import { computed, ref } from 'vue'
import { operationFor } from '@/config/operations'
import type { ProductPage } from '@/config/workbench'
import { useDrafts } from '@/stores/modules/drafts'
import { coverage, estimate } from './calculations'

const props = defineProps<{ page: ProductPage }>()
const drafts = useDrafts()
const context = computed(() => operationFor(props.page)!)
const tab = ref('当前内容')
const selected = ref(0)
const titles: Record<string,string> = {
  'diagnostics/review':'独立复核问卷', 'governance/export-review':'核查脱敏后的外发申请',
  'preferences/review':'是否保留这条偏好？', 'collaboration/decision':'确认设备统计范围',
  'collaboration/rerun':'按裁定重新计算','capabilities/differences':'核对回归差异',
  'knowledge/publish-review':'审核知识发布申请','governance/export':'授权字段清单','planning/confirm':'核对分期路线',
}
const sources = computed(() => context.value.sources.map(item => {
  const draft = drafts.entries[item.path]
  const values = draft?.values
  const summary = !values ? undefined : item.kind === 'diagnostic' ? coverage(values) : item.kind === 'budget' ? estimate(values) : undefined
  return { item, draft, values, summary }
}))
const dates = computed(() => sources.value.filter(s => s.draft).sort((a,b)=>b.draft!.edited-a.draft!.edited))
const rows = computed(() => context.value.checks.map((label,index) => {
  const source = sources.value.find(s => s.values?.[label]) || sources.value[index] || sources.value[0]
  const text = source.values?.[label] || source.summary?.value ||
    source.item.fields.filter(k=>source.values?.[k]).map(k=>k+' · '+source.values?.[k]).join('　')
  return {label,source,text}
}))
</script>
<template>
  <div class="operation">
    <h2>{{ titles[page.group+'/'+page.slug] || page.title }}</h2>
    <p class="bench-note">核对{{ context.checks.join('、') }}。本次登录的输入尚未经项目审核。</p>
    <div class="bench-tabs" role="group" aria-label="核对视图">
      <button v-for="label in ['当前内容','引用依据','变更记录']" :key="label" type="button" :aria-pressed="tab===label" @click="tab=label">{{ label }}</button>
    </div>
    <template v-if="tab==='当前内容'">
      <button v-for="(row,i) in rows" :key="row.label" type="button" class="check" :aria-pressed="selected===i" @click="selected=i">
        <span><strong>{{ row.label }}</strong><span>{{ row.text || '等待核对' + row.source.item.title + '的内容' }}</span></span>
        <small>{{ row.text ? '本次草稿' : '待核实' }}</small>
      </button>
      <RouterLink v-if="rows[selected]" :to="rows[selected].source.item.path">核对{{ rows[selected].source.item.title }}　›</RouterLink>
    </template>
    <template v-else-if="tab==='引用依据'">
      <section v-for="{ item, values, summary } in sources" :key="item.path">
        <RouterLink :to="item.path">{{ item.title }}　↗</RouterLink>
        <p v-if="!values">暂无本次草稿。</p>
        <template v-else>
          <p v-if="summary?.value">{{ summary.formula }} = {{ summary.value }}</p>
          <dl class="bench-summary">
            <template v-for="field in item.fields" :key="field">
              <template v-if="values[field]?.trim()"><dt>{{ field }}</dt><dd>{{ values[field] }}</dd></template>
            </template>
          </dl>
        </template>
      </section>
    </template>
    <div v-else class="bench-lines">
      <p class="bench-note">这里只列出各关联草稿在本次登录中的最后保存时间。</p>
      <p v-if="!dates.length">还没有保存相关草稿。</p>
      <RouterLink v-for="{ item, draft } in dates" :key="item.path" :to="item.path">
        {{ item.title }}<time>{{ new Date(draft!.edited).toLocaleString('zh-CN') }}</time>
      </RouterLink>
    </div>
  </div>
</template>
<style scoped>
.bench-tabs{margin-bottom:12px;flex-wrap:wrap}
.bench-tabs [aria-pressed=true]{color:var(--brand);box-shadow:inset 0 -3px var(--brand)}
.check{width:100%;border-radius:0;border:0;border-bottom:1px solid var(--border);padding:clamp(14px,1.1vw,28px);text-align:left;min-height:clamp(100px,6.65vw,170px);display:flex;justify-content:space-between}
.check[aria-pressed=true]{background:light-dark(#f6f8fb,var(--bg))}
.check strong{font-size:1.1em}
.check span{min-width:0;overflow-wrap:anywhere}
.check span span{display:block;margin-top:16px;color:var(--muted);font-size:.95em;white-space:pre-wrap}
.check small{background:var(--accent-bg);color:var(--brand);padding:8px 15px;border-radius:8px;text-align:center;min-width:clamp(76px,6.4vw,164px)}
.operation>a{display:block;margin-top:40px}
section{padding-block:22px;border-bottom:1px solid var(--border)}
</style>
