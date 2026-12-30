<script setup lang="ts">
import { computed, ref } from 'vue'
import type { ProductPage } from '@/config/workbench'
import { useDrafts, type Values } from '@/stores/modules/drafts'
import { coverage } from './calculations'

const props = defineProps<{page:ProductPage; values:Values}>()
const emit = defineEmits<{update:[patch:Values]}>()
const drafts = useDrafts()
const opened = ref('')
const diagnosis = props.page.domain === 'B06'
const workflow = props.page.domain === 'B14'
const external = props.page.domain === 'B17'
const read = (path:string) => drafts.entries['/workspace/'+path]?.values
const inventory = computed(() => read('diagnostics/recalculate') || read('diagnostics/devices'))
const rate = computed(() => coverage(inventory.value || {}))
const title = computed(() => diagnosis ? '设备联网覆盖率　' + (rate.value.value || '待复算')
  : workflow ? (props.values.版本 || '候选版本') + '　发布前检查' : external ? '确认这一次的外发范围' : '核对正式成果作废范围')
const details = computed<[string,string,string|undefined][]>(() => {
  if (diagnosis) {
    const k = inventory.value
    const total = k?.在役设备总数
    const count = k?.已接入设备数
    return [
      ['在役设备',k?.采用依据 || '设备盘点清单',total],
      ['已联网设备','接入登记',count],
      ['待接入设备',read('diagnostics/issues')?.现象 || '问题清单',rate.value.value ? String(Number(total)-Number(count)) : undefined],
      ['联网覆盖率',rate.value.formula,rate.value.value],
    ]
  }
  if (workflow) {
    const graph = drafts.workflow ? JSON.parse(drafts.workflow) as {nodes:unknown[];edges:unknown[]} : undefined
    const diff = read('workflows/diff')
    return [
      ['流程结构','本次画布草稿',graph && graph.nodes.length+' 个节点　'+graph.edges.length+' 条连线'],
      ['发布依赖','固定依赖版本',diff?.['目标·依赖版本']],
      ['质量评测','受控隔离环境',undefined],
      ['权限与安全','在途任务和权限',diff?.影响范围],
    ]
  }
  const release = read('results/publish')
  return [
    ['生效版本','成果版本',release?.版本说明],['原始签核','独立审核记录',undefined],
    ['分发记录','已授权接收范围',undefined],['修订影响','本次拟作废范围',props.values.分发范围],
  ]
})
const links = computed(() => diagnosis ? [['诊断清单','diagnostics/devices'],['检查复算','diagnostics/recalculate']]
  : workflow ? [['节点画布','workflows/canvas'],['查看依赖差异','workflows/diff']]
  : external ? [['核对原申请','governance/export'],['查看审批超时记录','governance/expired']]
  : [['打开成果目录','results/directory'],['核对版本','results/versions']])
const exportFields = [['外发文件','文件版本','请注明本次外发的文件和版本。'],['接收方','接收范围','核对实际接收人，避免扩大范围。'],['用途','用途','仅申请本次用途。'],['授权范围','准许字段','本次申请不复用旧审批决定。']]
function set(label:string,event:Event) {
  emit('update',{[label]:(event.target as HTMLInputElement).value})
}
</script>
<template>
  <div class="submission">
    <header>
      <h2>{{ title }}</h2>
      <p>{{ external ? '本次为新申请，原申请状态与发送结果仍须单独核查。' : workflow ? '草稿结构和版本信息仅供核对。编译与隔离评测结果以执行服务返回为准。' : diagnosis ? '依据本次登录中的设备清单复算，提交前需独立核对判定方法与授权。' : '先核实签核与分发记录，作废申请不会删除已有版本。' }}</p>
    </header>
    <div v-if="external" class="export-fields">
      <label v-for="[label,field,hint] in exportFields" :key="field">
        <span>{{ label }}</span>
        <input :aria-label="label" :value="values[field]" maxlength="240" @input="set(field,$event)">
        <small>{{ hint }}</small>
      </label>
    </div>
    <div v-else-if="!workflow && !diagnosis" class="void">
      <p>作废将终止该版本的正式效力。已签核的正文和引用必须保留。</p>
      <label v-for="name in ['作废原因','替代版本','分发范围']" :key="name">
        {{ name }}<input :value="values[name]" maxlength="240" @input="set(name,$event)">
      </label>
      <h3>受影响的使用记录</h3>
      <details><summary>项目共享链接与分发记录</summary>
        <p v-for="[label,,value] in details" :key="label">{{ label }}　{{ value || '未获取' }}</p>
      </details>
    </div>
    <div v-else class="facts">
      <div class="fact head"><span>检查项</span><span>依据</span><span>本次内容</span><span>核查</span></div>
      <div v-for="[label,source,value] in details" :key="label">
        <button type="button" class="fact" :aria-expanded="opened===label"
          @click="opened=opened===label?'':label">
          <strong>{{ label }}</strong><span>{{ source }}</span><span>{{ value || '未获取' }}</span>
          <small>{{ values['核查·'+label] ? '有备注' : '待核对' }}</small>
        </button>
        <label v-if="opened===label" class="note">{{ label }}核对依据
          <input :value="values['核查·'+label]" maxlength="300" @input="set('核查·'+label,$event)">
        </label>
      </div>
    </div>
    <details v-if="!external && !workflow && !diagnosis" class="delivery-log">
      <summary>外发登记</summary>
      <p>当前没有可核实的外发结果，需通过原始外发流水确认。</p>
    </details>
    <p v-else class="tip" :class="{external}">{{ external ? '需重新核对申请、审批与原始外发流水。此处不会读取或发送文件。' : diagnosis ? rate.message : workflow ? '请检查节点依赖和隔离评测记录。保存发布申请草稿不改变在线版本。' : '分发记录与既有签核仍需留存，相关附件与引用应逐项复查。' }}</p>
    <div class="bench-between"><RouterLink v-for="[label,path] in links" :key="path" :to="'/workspace/'+path">{{ label }}　›</RouterLink></div>
  </div>
</template>
<style scoped>
.void>p{padding:28px;background:light-dark(#fff5e8,var(--warning-bg));color:var(--warning);min-height:118px}
.delivery-log summary{cursor:pointer;background:var(--bg);padding:14px;margin-top:22px}
.void label{display:block;margin:clamp(24px,2.1vw,54px) 0}
.void input{display:block;width:100%;margin-top:16px;min-height:56px}
.void summary{cursor:pointer;background:var(--bg);padding:14px}
.submission{font-size:clamp(15px,.7vw,18px)}
.submission h2{font-size:clamp(19px,.98vw,25px);margin-bottom:17px}
header{border-bottom:1px solid var(--border);padding-bottom:clamp(15px,1.25vw,32px);margin-bottom:clamp(20px,1.6vw,41px)}
header p{margin:0;color:var(--muted)}
.fact{display:grid;grid-template-columns:30fr 36fr 17fr 16fr;gap:12px;width:100%;border:0;border-bottom:1px solid var(--border);min-height:clamp(84px,4.3vw,110px);text-align:left;border-radius:0;padding:12px 24px;align-items:center}
.fact>*{overflow-wrap:anywhere;min-width:0}
.fact.head{background:light-dark(#f5f6f8,var(--bg));min-height:clamp(44px,2.42vw,62px);border:none}
.fact small{text-align:center;background:var(--accent-bg);color:var(--brand);padding:6px 8px;border-radius:8px}
.tip{margin:clamp(20px,1.9vw,48px) 0 clamp(24px,2.75vw,70px);padding:clamp(20px,1.2vw,30px);min-height:clamp(90px,5.23vw,134px);background:var(--accent-bg);border-radius:12px;line-height:1.8}
.tip.external{background:light-dark(#e5f6ee,var(--success-bg))}
.export-fields label{display:grid;grid-template-columns:20% minmax(0,1fr);align-items:center;gap:7px 12px;margin-bottom:clamp(16px,1.12vw,29px)}
.export-fields input,.note input{width:100%;min-height:clamp(42px,2.35vw,60px)}
.export-fields small{grid-column:2;color:var(--muted)}
.note{display:block;padding:20px}
@media(max-width:780px){.fact{grid-template-columns:minmax(0,1fr) minmax(0,1fr);padding:14px 0}.fact.head{display:none}.export-fields label{display:block}}
</style>
