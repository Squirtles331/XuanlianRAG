<script setup lang="ts">
import { computed, ref } from 'vue'
import { pageAt, type ProductPage } from '@/config/workbench'
import type { Checkpoint } from '@/config/checkpoints'
import { useDrafts, type Values } from '@/stores/modules/drafts'
import { coverage } from './calculations'

const props = defineProps<{ page:ProductPage; spec:Checkpoint; values:Values }>()
const emit = defineEmits<{update:[patch:Values]}>()
const drafts = useDrafts()
const view = ref('当前内容')
const active = ref('')
const source = computed(() => pageAt.get(props.spec.source)!)
const saved = computed(() => drafts.entries[source.value.path])
const previous = computed(() => drafts.entries[props.page.path])
const edits = computed(() => Object.keys({...previous.value?.values,...props.values}).filter(k =>
  (previous.value?.values[k] || '') !== (props.values[k] || '')))
const files = computed(() => ['documents','knowledge'].includes(props.page.group) ? drafts.documents : [])
const labels = computed(() => props.spec.labels.map(label => {
  const note = props.values['核查·' + label]
  const data = saved.value?.values
  const input = props.values[label]
  const rate = label==='当前覆盖率' && data ? coverage(data).value : undefined
  const fallback = data?.[label]
  return { label, note, summary:note || input || (fallback || rate ? '来源草稿 · ' + (rate || fallback) : '点击填写核对依据') }
}))
const hasSource = computed(() => source.value.fields.some(label => saved.value?.values[label]?.trim()))
function revise(label:string,event:Event) {
  emit('update',{['核查·'+label]:(event.target as HTMLTextAreaElement).value})
}
</script>
<template>
  <div class="checkpoints" :class="[spec.variant, {skill:page.group==='preferences' && page.slug==='versions'}]">
    <h2>{{ spec.title }}</h2>
    <p class="bench-note">核对{{ page.moduleName }}相关依据。输入保留为草稿，刷新或退出后清空。</p>
    <div class="bench-tabs" role="group" aria-label="核对视图">
      <button v-for="name in ['当前内容','引用依据','变更记录']" :key="name" type="button" :aria-pressed="view===name" @click="view=name">{{ name }}</button>
    </div>
    <template v-if="view==='当前内容'">
      <div class="items">
        <div v-for="(item,i) in labels" :key="item.label" class="check">
          <button type="button" class="line" :aria-expanded="active===item.label"
            @click="active=active===item.label?'':item.label">
            <span v-if="['timeline','steps'].includes(spec.variant)" class="number">{{ String(i+1).padStart(2,'0') }}</span>
            <span class="content">
              <strong>{{ item.label }}</strong>
              <span>{{ item.summary }}</span>
            </span>
            <small>{{ item.note ? '有备注' : '待核对' }}</small>
          </button>
          <label v-if="active===item.label" class="annotation">
            {{ item.label }}核对依据
            <textarea :value="item.note" :aria-label="item.label+'核对依据'" maxlength="1200" rows="3"
              placeholder="记录依据、待核实项或修订原因" @input="revise(item.label,$event)"></textarea>
          </label>
        </div>
      </div>
    </template>
    <div v-else-if="view==='引用依据'" class="basis">
      <h3>{{ source.title }}</h3>
      <dl v-if="hasSource" class="bench-summary">
        <template v-for="field in source.fields" :key="field">
          <template v-if="saved?.values[field]?.trim()"><dt>{{ field }}</dt><dd>{{ saved.values[field] }}</dd></template>
        </template>
      </dl>
      <p v-else class="bench-note">暂无可引用的表单草稿。请到关联页核实来源。</p>
      <div v-if="files.length"><h3>本机文件清单</h3>
        <p v-for="(file,i) in files" :key="i">{{ file.name }}　{{ file.size }} 字节</p>
      </div>
      <RouterLink :to="spec.source">打开{{ source.title }}　›</RouterLink>
    </div>
    <div v-else>
      <p class="bench-note">{{ previous ? '与本次登录最近一次保存的草稿对比' : '与空白草稿对比' }}</p>
      <p v-if="!edits.length">没有尚未保存的修改。</p>
      <div v-for="key in edits" :key="key" class="changes">
        <strong>{{ key }}</strong><del>{{ previous?.values[key] || '未填写' }}</del><span>{{ values[key] || '已清空' }}</span>
      </div>
    </div>
  </div>
</template>
<style scoped>
.bench-tabs button[aria-pressed=true]{color:var(--brand);box-shadow:inset 0 -3px var(--brand)}
.line{display:flex;align-items:center;justify-content:space-between;width:100%;text-align:start;gap:18px;min-height:clamp(116px,6.65vw,170px);padding:clamp(14px,1.1vw,28px);border:0;border-radius:0;border-bottom:1px solid light-dark(#e6e6e6,var(--border))}
.line:hover,.line[aria-expanded=true],.rows .check:first-child .line{background:light-dark(#f6f8fb,var(--bg))}
.content{flex:1;min-width:0;overflow-wrap:anywhere}
.content strong{font-size:clamp(18px,.86vw,22px)}
.content>span{display:block;color:var(--muted);margin-top:17px;white-space:pre-wrap;font-size:.94em}
.line small,.number{display:block;color:var(--brand);background:var(--accent-bg);padding:8px 18px;text-align:center;font-size:.85em;border-radius:8px}
.line small{min-width:clamp(72px,6.4vw,164px)}
.cards .items{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:22px 32px}
.cards .line,.steps .line{border:1px solid var(--border);border-radius:16px}
.cards .line{align-items:start;min-height:clamp(165px,10.2vw,262px)}
.steps .line{margin-block:20px;width:90%}
.steps .check:nth-child(even) .line{margin-left:auto}
.skill{display:flex;flex-direction:column}
.skill .bench-tabs{order:1}
.skill .items{padding:0 clamp(8px,.7vw,18px);margin-top:clamp(14px,1.5vw,38px)}
.skill .check{position:relative}
.skill .check+.check::before{content:"";display:block;width:3px;background:#8aa5bf;height:clamp(26px,2.27vw,58px);margin-left:42%}
.skill .line{max-width:1030px;min-height:clamp(105px,5.94vw,152px);margin:0}
.skill .check:nth-child(2) .line{background:var(--accent-bg)}
@media(min-width:741px){.skill .check:nth-child(even) .line{margin-left:min(10%,8vw)}}
.annotation{display:block;padding:16px;font-size:.9em;color:var(--muted)}
.annotation textarea{display:block;margin-top:12px;width:100%}
.changes{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:18px;padding:22px;border-bottom:1px solid var(--border)}
.changes strong{grid-column:1/-1}.changes del{color:var(--muted)}
@media(max-width:740px){.cards .items{grid-template-columns:1fr}.line{gap:10px}.number{display:none}.line small{padding:6px;min-width:0}.bench-tabs{flex-wrap:wrap}.steps .line{width:100%}}
</style>
