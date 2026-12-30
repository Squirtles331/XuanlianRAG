<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Listbox, ListboxButton, ListboxOptions, ListboxOption } from '@headlessui/vue'
import type { ProductPage } from '@/config/workbench'
import type { Space } from '@/types/knowledge'
import KnowledgeHistory from './KnowledgeHistory.vue'
import { pageAt } from '@/config/workbench'
import { useDrafts } from '@/stores/modules/drafts'
import { useWorkspace } from '@/stores/modules/workspace'
import { codePoints, parseTopK } from '@/utils/validation'
import ErrorPanel from '@/components/ErrorPanel/index.vue'
import ReadRetryButton from '@/components/ReadRetryButton/index.vue'
import ModuleLinks from './ModuleLinks.vue'

const props = defineProps<{ page: ProductPage }>()
const store = useWorkspace()
const drafts = useDrafts()
const router = useRouter()
const question = ref('')
const kb = ref('')
const search = ref('')
const error = ref('')
const access = ref('all')
const line = ref('')
const period = ref('')
const shift = ref('全部班次')
const topK = ref('')
const previous = ref('')
const comparisonTab = ref('版本对比')
const home = computed(() => props.page.kind === 'home')
const compose = computed(() => home.value || props.page.kind === 'ask')
const settings = computed(() => props.page.kind === 'settings')
const slug = computed(() => props.page.slug)
const spaces = computed(() => store.spaces.items.filter(s => !compose.value || (s.status === 'AVAILABLE' && s.canAsk)))
const filtered = computed(() => spaces.value.filter(s => {
  if (!s.name.toLowerCase().includes(search.value.trim().toLowerCase())) return false
  if (access.value === 'all') return true
  const allowed = s.status === 'AVAILABLE' && (settings.value ? s.canConfigure : s.canAsk)
  return access.value === 'allowed' ? allowed : !allowed && s.status === 'AVAILABLE'
}))
const selected = computed(() => filtered.value.find(s => s.kbId === kb.value) ?? filtered.value[0])
const ready = computed(() => selected.value?.status === 'AVAILABLE' && store.authenticated &&
  !store.busy.spaces && !store.errors.spaces && !store.accessBlocked)
const canAsk = computed(() => ready.value && selected.value?.canAsk)
const permission = computed(() => settings.value ? '可配置' : '可提问')
const rephrase = computed(() => ['insufficient', 'withdrawn', 'unavailable'].includes(slug.value))
const recover = computed(() => ['withdrawn', 'unavailable'].includes(slug.value))
const switchBack = computed(() => slug.value === 'switch-back')
const jumps = computed(() => [
  ['基于当前资料重新提问','保留提问意图，在当前知识库内重新检索。','编辑问题'],
  ['查看仍可访问的依据','从原会话核对仍可查看的版本、定位与原文片段。','查看原文'],
  ['返回原会话','查看历史回答，不会自动补发请求。','打开历史'],
])
const reviewModes: Record<string, [string,string,string,string,string[][]]> = {
  unavailable: ['核对历史回答的来源','重新提问','重新提问将创建新的回答记录','本次只使用当前身份可访问的资料。原会话仍保留，原有引用不会带入。',
    [['原回答编号','在原会话中查看'],['知识库','library'],['检索范围','当前获准访问的项目资料'],['可用来源','打开原会话后核对'],['重新编辑问题','input']]],
  withdrawn: ['核查引用状态','引用详情','无法打开原文时','请核对当前身份和共享范围。没有读取权限时不展示原文、摘要或下载入口。',
    [['失效引用','在原会话中核实'],['现有权限','permission'],['知识库','library'],['影响范围','需核实引用关联的结论'],['下一步','input']]],
  method: ['当前问题','本次使用范围','当前可用方式为检索原文','本次请求尚未发送。请确认知识库范围后再进入问答。',
    [['本次选择','仅检索原文'],['资料范围','library'],['目录权限','permission'],['能力限制','仅引用原文，不执行工具'],['生效范围','仅本次请求']]],
  insufficient: ['补充检索线索','补充依据或修改问题','核对问题所需的原始资料','若需比较变化并解释原因，请分别核对比较期间的原始记录、统计范围与单位。',
    [['知识库','library'],['目录权限','permission'],['相关依据','请在原会话查看引用'],['当前结论','尚未读取原回答']]],
  sources: ['核实回答来源','原文核对','核对版本与定位','仅可查看当前身份有权读取的片段。请在原会话中选择引用并核对原文。',
    [['知识库','library'],['目录权限','permission'],['引用位置','进入原会话后查看'],['文档版本','以引用详情为准']]],
}
const review = computed(() => reviewModes[slug.value])
function continueQuestion() {
  if (!question.value.trim() && recover.value) {
    rephrased.value?.focus()
    return
  }
  void open('chat')
}
const rephrased = ref<HTMLTextAreaElement | null>(null)
function bindQuestion(el: unknown) {
  rephrased.value = el instanceof HTMLTextAreaElement ? el : null
}
function chooseStep(index: number) {
  if (index === 0) rephrased.value?.focus()
  else if (index === 1) void router.push('/workspace/questions/sources')
  else void open('history')
}
const scope = computed(() => [
  line.value.trim() && '产线范围：' + line.value.trim(),
  period.value.trim() && '比较区间：' + period.value.trim(),
  '班次：' + shift.value,
].filter(Boolean).join('；'))
const requestText = computed(() => {
  const text = question.value.trim()
  return slug.value === 'clarify' && text ? text + '\n' + scope.value : text
})
const topKValue = computed(() => parseTopK(topK.value.trim()))
const oldValue = computed(() => parseTopK(previous.value.trim()))
const compareLimit = computed(() => ['conflict', 'latest', 'effective'].includes(slug.value))
const conflicting = computed(() => slug.value === 'conflict')
const invalidCount = computed(() => (!!topK.value && topKValue.value === null) || (!!previous.value && oldValue.value === null))
const difference = computed(() => {
  if (oldValue.value === null || topKValue.value === null) return ''
  const delta = topKValue.value - oldValue.value
  return delta ? (delta > 0 ? '增加 ' : '减少 ') + Math.abs(delta) + ' 条' : '两次输入相同'
})
// 目录只返回访问范围。回答、版本、配置读写均由目标知识库页面重新核实。
const destinations: Record<string, [string, string, string]> = {
  new: ['想先核实什么？', '选择问题方向，或直接输入要核实的内容。', '新建问答'],
  clarify: ['补充问题范围', '范围会附加到问题正文，检索仍限定在选定的授权知识库。', '选择资料范围'],
  method: ['选择可用的问答方式', '本次请求尚未发送。可用方式由当前知识库服务提供。', '本次使用范围'],
  answer: ['查看已提交的问题', '进入历史会话核对回答是否已返回。若提交状态未知，请先核查记录，避免重复发送。', '本次提问'],
  conversation: ['继续问答', '从原会话继续追问，或新建独立会话。查看来源可核对引用的文档版本和片段。', '继续会话'],
  insufficient: ['补充检索线索', '先核对原问题，再尝试补充设备编号、时间范围或来源关键词。', '修改后重新提问'],
  sources: ['选择原文所在知识库', '打开原会话，选中回答下方的引用，核对文档、版本与片段定位。', '核对原文'],
  history: ['我的历史会话', '按知识库查看已授权的会话。打开会话时将重新核查当前可读范围。', '恢复会话'],
  withdrawn: ['核查引用状态', '通过原会话核实引用是否仍可访问。不可访问时请从当前授权资料重新提问。', '重新选择资料'],
  unavailable: ['核对历史回答的来源', '查看原会话中仍可访问的回答和引用。可重新编辑问题，已失效的内容不会被带入。', '重新编辑问题'],
  settings: ['检索设置', '可先检查拟用的返回片段上限，再进入知识库查看当前版本和实际生效值。', '确认更改'],
  conflict: ['核对保存冲突', '手动比较两次输入。请进入设置页核实服务端版本，再决定是否重新编辑。', '核对最新值'],
  effective: ['核对生效设置', '将预期条数与重新读取的条数核对。保存是否成功以设置页的回读结果为准。', '当前设置'],
  latest: ['核对项目最新设置', '核对原有记录与最新读取的数量。查看设置不会触发写入。', '核对当前值'],
  edit: ['在最新版本上编辑', '请先检查拟调整值，进入知识库后在重新读取的版本上编辑并确认。', '检查调整范围'],
  validation: ['检查检索条数', '仅接受 1 到 20 的整数，不接受小数、负数或带单位的文字。', '输入校验'],
}
const detail = computed(() => destinations[slug.value])
const examples = [
  ['设备运行', '如何核查设备在指定时段的开机时长？'],
  ['接入情况', '资料中有哪些设备还未接入？'],
  ['政策条款', '哪些条款要求保留原始记录？'],
  ['对照分析', '不同来源的统计口径有哪些差异？'],
]
const shortcuts = [
  ['/workspace/documents/upload', '添加资料', '选择文件并核对待上传清单'],
  ['/workspace/writing/create', '编写材料', '创建提纲、编辑正文和比较快照'],
  ['/workspace/workflows/directory', '编排工作流', '组织节点、映射变量和校验连接'],
]
const recent = computed(() => drafts.recent.filter(d => pageAt.has(d.path)).slice(0,5))
const action = computed(() => props.page.kind === 'settings' ? '查看检索设置' :
  props.page.kind === 'history' ? '打开历史会话' : compose.value ? '进入问答' : '查看知识库')
const info = computed(() => {
  if (detail.value) return detail.value[1]
  if (props.page.kind === 'spaces') return '当前身份可访问以下知识库。项目切换需由企业身份服务提供授权。'
  return '问题只会带入下一页。创建会话后可修改并发送。'
})
onMounted(() => {
  if (!store.spacesLoaded && !store.accessBlocked) {
    store.context()
    void store.loadSpaces()
  }
})
onBeforeUnmount(() => { if (!store.accessBlocked) store.context() })
async function open(target?: 'chat' | 'history' | 'settings', space: Space | null | undefined = selected.value) {
  if (!space || !store.authenticated || store.accessBlocked || space.status !== 'AVAILABLE') return
  if (space !== store.space && (!ready.value || space !== selected.value)) return
  const section = target ?? (compose.value ? 'chat' : props.page.kind === 'history' ? 'history' : settings.value ? 'settings' : '')
  if (section === 'chat') {
    if (!space.canAsk) return
    const text = requestText.value
    if (codePoints(text) > 2000) { error.value = '问题和补充范围合计不能超过 2000 个字符。'; return }
    drafts.handoff = text ? { kb: space.kbId, question: text } : undefined
  }
  const base = '/spaces/' + space.kbId
  if (await router.push(section ? base + '/' + section : base)) drafts.handoff = undefined
}
</script>
<template>
  <KnowledgeHistory v-if="['conversation','history'].includes(slug)" :selected="selected"
    :conversation="slug === 'conversation'" :ready="ready">
    <template #default>
      <select v-if="filtered.length" class="space-toggle" aria-label="选择知识库" :value="selected?.kbId"
        @change="kb = ($event.target as HTMLSelectElement).value">
        <option v-for="space in filtered" :key="space.kbId" :value="space.kbId">{{ space.name }}</option>
      </select>
      <button v-if="store.spaces.nextCursor" :disabled="store.busy.spaces" @click="store.loadSpaces(true)">加载更多知识库</button>
    </template>
    <template #question="{ space, allowed }">
      <textarea v-model="question" aria-label="输入问题" placeholder="输入新问题，进入问答后再确认…" @input="error = ''"></textarea>
      <p v-if="error" role="alert" class="bench-danger">{{ error }}</p>
      <div class="composer-footer">
        <RouterLink class="button" to="/workspace/documents/upload">＋ 添加资料</RouterLink>
        <button class="primary" :disabled="!allowed || !space?.canAsk" @click="open('chat',space)">新建问答</button>
      </div>
    </template>
  </KnowledgeHistory>
  <div v-else-if="compareLimit" class="v3-split setting-review" :class="{ conflicting }">
    <section class="v3-primary">
      <header>
        <span v-if="!conflicting">手动核对</span>
        <h2>{{ detail[0] }}</h2>
        <p>{{ info }}</p>
      </header>
      <div v-if="conflicting" class="compare-tabs" role="group" aria-label="设置核对方式">
        <button v-for="tab in ['版本对比','设置范围','变更记录']" :key="tab" :aria-pressed="tab === comparisonTab"
          @click="comparisonTab = tab">{{ tab }}</button>
      </div>
      <h3 v-else>核对记录</h3>
      <div v-if="comparisonTab === '设置范围'" class="question-preview">
        <strong>{{ selected?.name || '未选择知识库' }}</strong>
        <p>调整仅用于此库后续检索，不会更改历史回答。保存前需重新核对身份和版本。</p>
      </div>
      <p v-else-if="comparisonTab === '变更记录'" class="bench-note">当前服务未提供设置变更历史。请进入检索设置核对当前值与版本。</p>
      <template v-else>
        <div class="checking-row">
          <div><strong>目标知识库</strong>
            <select v-if="filtered.length" class="space-toggle" aria-label="选择知识库" :value="selected?.kbId"
              @change="kb = ($event.target as HTMLSelectElement).value; previous = ''; topK = ''">
              <option v-for="space in filtered" :key="space.kbId" :value="space.kbId">{{ space.name }}</option>
            </select>
            <p v-else>{{ store.busy.spaces ? '正在读取授权目录…' : '暂无匹配的知识库' }}</p>
          </div>
          <span>{{ !ready ? '暂不可用' : selected?.canConfigure ? '目录可配置' : '只读' }}</span>
        </div>
        <div class="checking-row">
          <div>
            <strong>返回片段上限</strong>
            <div class="count-inputs">
              <label>{{ slug === 'effective' ? '预期条数' : '原记录条数' }}
                <input v-model="previous" inputmode="numeric" maxlength="8" placeholder="手动输入" :aria-invalid="!!previous && oldValue === null">
              </label>
              <label>回读条数
                <input v-model="topK" inputmode="numeric" maxlength="8" placeholder="请输入 1 至 20 的整数" :aria-invalid="!!topK && topKValue === null">
              </label>
            </div>
          </div>
          <span role="status">{{ invalidCount ? '输入有误' : difference || '待比较' }}</span>
        </div>
        <div class="checking-row">
          <div><strong>{{ conflicting ? '本机对照' : '版本核验' }}</strong>
            <p>{{ difference ? '仅展示两次手工输入的差异，尚未读取服务端版本。' : '填写两项即可比较差异。' }}</p>
          </div>
          <span>未写入</span>
        </div>
      </template>
      <div v-if="invalidCount" class="bench-danger" role="alert">
        请填写 1 到 20 的整数，输入值尚未提交。
        <button @click="topK = ''; previous = ''">清空输入</button>
      </div>
      <ErrorPanel v-if="store.errors.spaces" :error="store.errors.spaces"><ReadRetryButton channel="spaces" /></ErrorPanel>
      <details class="compare-search">
        <summary>筛选知识库</summary>
        <input type="search" aria-label="搜索知识库" v-model="search" @input="previous = ''; topK = ''" placeholder="搜索已加载的知识库">
        <select v-model="access" aria-label="按权限筛选" @change="previous = ''; topK = ''">
          <option value="all">全部</option><option value="allowed">可配置</option><option value="readonly">只读</option>
        </select>
      </details>
      <button v-if="store.spaces.nextCursor" :disabled="store.busy.spaces" @click="store.loadSpaces(true)">加载更多</button>
    </section>
    <aside class="v3-inspector">
      <h2>{{ detail[2] }}</h2>
      <dl>
        <template v-if="conflicting"><dt>知识库</dt><dd>{{ selected?.name || '未选择知识库' }}</dd></template>
        <dt>片段上限 · 手动回读</dt><dd>{{ topKValue ? topKValue + ' 条' : '待填写' }}</dd>
        <dt>版本</dt><dd>进入检索设置后读取</dd>
        <dt>{{ conflicting ? '处理方式' : '历史问答' }}</dt>
        <dd>{{ conflicting ? '核实最新版本后再编辑' : '保持原始记录' }}</dd>
      </dl>
      <p>手工输入仅供本页核对，不会写入或带入知识库。实际条数与版本以服务端回读结果为准。</p>
      <footer>
        <button :disabled="!canAsk" @click="open('chat')">继续提问</button>
        <button class="primary" :disabled="!ready" @click="open('settings')">查看检索设置</button>
      </footer>
    </aside>
  </div>
  <div v-else-if="review" class="v3-split verify" :class="slug">
    <section class="v3-primary">
      <header>
        <h2>{{ review[0] }}</h2>
        <span v-if="slug === 'unavailable'" class="warning">需要重新核实</span>
        <p>{{ info }}</p>
      </header>
      <template v-if="slug === 'unavailable'">
        <h3>可以选择以下方式继续</h3>
        <div class="recovery-options">
          <button v-for="([title,desc,actionName],i) in jumps" :key="title" :disabled="i === 2 && !ready" @click="chooseStep(i)">
            <span><strong>{{ title }}</strong><small>{{ desc }}</small></span>
            <span :class="['info','success','neutral'][i]">{{ actionName }}</span>
          </button>
        </div>
        <div class="review-alert warning">
          <strong>原引用和当前资料不能互相替代</strong>
          <p>以重新打开会话后可见的依据为准。重新提问时只带入手动填写的问题，不会复制旧引用。</p>
        </div>
        <div class="review-actions">
          <RouterLink to="/workspace/questions/sources">查看仍可访问的来源　›</RouterLink>
          <button :disabled="!ready" @click="open('history')">查看原问题</button>
        </div>
      </template>
      <template v-else-if="slug === 'withdrawn'">
        <h3>需要重新核实结论</h3>
        <p class="body-copy">如果原引用已撤回，请先核实仍可访问的依据、来源版本和统计范围，再判断原结论是否适用。</p>
        <div class="review-alert warning">
          <strong>无法核实的引用不能直接使用</strong>
          <p>请勿将缺少有效来源的段落直接用于诊断或正式成果。</p>
        </div>
        <button class="source-line" :disabled="!ready" @click="open('history')">原会话　/　核对回答与引用范围　›</button>
        <RouterLink class="source-line" to="/workspace/questions/unavailable">来源不可用时的处理方式　›</RouterLink>
        <div class="review-actions"><RouterLink to="/workspace/questions/feedback">反馈纠错</RouterLink><button disabled>采纳原结论</button></div>
      </template>
      <template v-else-if="slug === 'method'">
        <label class="prompt">问题草稿
          <textarea v-model="question" aria-label="输入问题" rows="3" placeholder="输入问题，或从授权知识库开始" @input="error = ''"></textarea>
        </label>
        <h3>可用方式</h3>
        <div class="method-row" v-for="label in ['项目默认模型','项目内备用模型']" :key="label">
          <div><strong>{{ label }}</strong><small>当前服务未提供。</small></div><button disabled>不可用</button>
        </div>
        <div class="method-row info">
          <div><strong>仅检索原文</strong><small>仅列出匹配片段，不生成模型回答。</small></div><span>已选择</span>
        </div>
      </template>
      <template v-else>
        <p v-if="slug === 'insufficient'" class="question-hint info">{{ question || '可尝试把复合问题拆分为可单独核实的问题。' }}</p>
        <h3>{{ slug === 'insufficient' ? '核查现有资料是否足以支撑结论' : '打开原会话并选择引用片段' }}</h3>
        <p class="body-copy">本页未读取会话正文。请核实原始问题和对应的回答版本，再查看授权范围内的资料。</p>
        <button class="source-line" :disabled="!ready" @click="open('history')">相关原文　/　打开历史会话　›</button>
        <div v-if="slug === 'insufficient'" class="prompt">
          <textarea v-model="question" aria-label="输入问题" rows="2" placeholder="补充设备编号、时段或来源关键词" @input="error = ''"></textarea>
          <div class="bench-between"><RouterLink class="button" to="/workspace/documents/upload">＋ 添加资料</RouterLink>
            <button class="primary" :disabled="!question.trim() || !canAsk" @click="continueQuestion">带入问题并编辑</button>
          </div>
        </div>
        <template v-else>
          <div class="scope-table"><strong>文档</strong><strong>版本</strong><strong>片段</strong><strong>原文位置</strong></div>
          <p class="scope-empty">选择原会话后，可在回答下方查看原文和位置。</p>
          <div class="review-actions"><RouterLink class="button" to="/workspace/questions/feedback">引用有误</RouterLink>
            <button :disabled="!canAsk" @click="open('chat')">新建问答</button>
          </div>
        </template>
      </template>
    </section>
    <aside class="v3-inspector">
      <h2>{{ review[1] }}</h2>
      <div class="review-alert" :class="slug === 'unavailable' || slug === 'sources' ? 'info' : 'warning'">
        <strong>{{ review[2] }}</strong><p>{{ review[3] }}</p>
      </div>
      <dl>
        <div v-for="[label,value] in review[4]" :key="label">
          <dt>{{ label }}</dt>
          <dd v-if="value === 'library'">
            <select v-if="filtered.length" class="space-toggle" aria-label="选择知识库" :value="selected?.kbId"
              @change="kb = ($event.target as HTMLSelectElement).value">
              <option v-for="space in filtered" :key="space.kbId" :value="space.kbId">{{ space.name }}</option>
            </select>
            <span v-else>{{ store.busy.spaces ? '正在读取授权目录…' : '暂无匹配的知识库' }}</span>
            <button v-if="store.spaces.nextCursor" :disabled="store.busy.spaces" @click="store.loadSpaces(true)">加载更多</button>
          </dd>
          <dd v-else-if="value === 'input'"><textarea :ref="bindQuestion" v-model="question" aria-label="输入问题" rows="1"
            placeholder="输入问题，发送前可继续编辑" @input="error = ''"></textarea></dd>
          <dd v-else-if="value === 'permission'">{{ !ready ? '暂不可用' : canAsk ? '可提问' : '只读' }}</dd>
          <dd v-else>{{ value }}</dd>
        </div>
      </dl>
      <ErrorPanel v-if="store.errors.spaces" :error="store.errors.spaces"><ReadRetryButton channel="spaces" /></ErrorPanel>
      <p v-if="error" role="alert" class="bench-danger">{{ error }}</p>
      <div class="verify-more">
        <p>{{ slug === 'sources' ? '打开原文时会再次核验权限。' : '进入问答后仍需手动确认发送。' }}</p>
        <button class="text-button" :disabled="!ready" @click="open('settings')">检索设置</button>
        <RouterLink v-if="slug !== 'withdrawn'" to="/workspace/questions/feedback">反馈纠错</RouterLink>
        <details v-if="!recover && slug !== 'method'">
          <summary>筛选知识库</summary>
          <input type="search" aria-label="搜索知识库" v-model="search" placeholder="搜索已加载的知识库">
          <select v-model="access" aria-label="按权限筛选"><option value="all">全部</option><option value="allowed">可提问</option><option value="readonly">只读</option></select>
        </details>
      </div>
      <div class="review-actions">
        <button :disabled="!ready" @click="open('history')">{{ slug === 'withdrawn' ? '查看可用来源' : '打开历史会话' }}</button>
        <RouterLink v-if="slug === 'withdrawn' && !question.trim()" class="button primary" to="/workspace/questions/sources">重新选择资料</RouterLink>
        <button v-else-if="slug === 'sources' || slug === 'insufficient'" class="primary" :disabled="!ready" @click="open('history')">打开原会话</button>
        <button v-else class="primary" :disabled="!canAsk" @click="continueQuestion">{{ recover ? '带入问题并编辑' : '进入问答' }}</button>
      </div>
    </aside>
  </div>
  <div v-else :class="[home ? 'launchpad' : 'v3-split', { 'switch-back':switchBack }]">
    <section v-if="!home" class="v3-primary">
      <div v-if="switchBack" class="question-preview">
        <span class="badge info">等待核对</span>
        <h2>核对切换范围</h2>
        <p>切换前请核实目标知识库与可用权限。打开知识库后重新检查访问范围。</p>
      </div>
      <h2 v-else>{{ detail?.[0] || '选择知识库' }}</h2>
      <p class="bench-note">{{ info }}</p>
      <div v-if="slug === 'clarify'" class="bench-stack" @input="error = ''">
        <div class="bench-grid">
          <label>产线范围<input v-model="line" placeholder="输入要核对的车间或产线" maxlength="100"></label>
          <label>比较区间<input v-model="period" placeholder="输入起止日期或比较周期" maxlength="100"></label>
        </div>
        <div class="bench-actions" role="group" aria-label="班次">
          <button v-for="item in ['全部班次','仅白班','仅晚班']" :key="item"
            :aria-pressed="shift === item" @click="shift = item; error = ''">{{ item }}</button>
        </div>
        <label>补充提问<textarea v-model="question" aria-label="输入问题" rows="5" placeholder="输入需要核实的问题"></textarea></label>
        <div class="question-preview"><strong>问题预览</strong><p>{{ requestText || scope }}</p></div>
      </div>
      <div v-else-if="compose" class="bench-grid">
        <button v-for="[name,text] in examples" :key="name" class="bench-tile" :aria-pressed="question === text" @click="question = text; error = ''">
          <strong>{{ name }}</strong><span>{{ text }}</span><span class="bench-link">填入问题</span>
        </button>
      </div>
      <template v-else>
        <div v-if="settings" class="bench-stack limit-check">
            <label>返回片段上限
              <input v-model="topK" inputmode="numeric" placeholder="请输入 1 至 20 的整数" :aria-invalid="!!topK && topKValue === null">
            </label>
            <div v-if="(topK && topKValue === null) || (previous && oldValue === null)" class="bench-danger" role="alert">
              请填写 1 到 20 的整数，输入值尚未提交。
              <button @click="topK = ''; previous = ''">清空输入</button>
            </div>
            <p v-else class="bench-note" role="status">
              {{ topKValue ? '输入有效，最多返回 ' + topKValue + ' 条。' : '输入 1 到 20 的整数。' }}
              仅供本页核对，不会写入或带入知识库。
            </p>
        </div>
        <div class="bench-between">
          <h3>知识库范围</h3>
          <input type="search" aria-label="搜索知识库" v-model="search" placeholder="搜索已加载的知识库">
        </div>
        <div class="bench-actions filters" role="group" aria-label="按权限筛选">
          <button v-for="[value, label] in [['all','全部'],['allowed',permission],['readonly','只读']]" :key="value"
            :aria-pressed="access === value" @click="access = value">{{ label }}</button>
        </div>
        <div class="bench-lines">
          <button v-for="space in filtered" :key="space.kbId" :aria-pressed="selected?.kbId === space.kbId" @click="kb = space.kbId">
            <strong>{{ space.name }}</strong>
            <span>{{ space.status !== 'AVAILABLE' ? '暂不可用' : (settings ? space.canConfigure : space.canAsk) ? permission : '只读' }}</span>
          </button>
        </div>
        <p v-if="spaces.length && !filtered.length" role="status">未找到匹配的知识库。</p>
      </template>
      <ModuleLinks v-if="!recover && !switchBack && !compose" :page="page" />
    </section>
    <div :class="home ? 'launch-body' : 'v3-inspector'">
      <h2>{{ home ? '有什么想核实的问题？' : switchBack ? '目标知识库' : detail?.[2] || page.title }}</h2>
      <p v-if="home" class="bench-note">从授权知识库查找原文，或继续本次登录中的工作。</p>
      <form class="bench-stack" @submit.prevent="open()">
        <dl v-if="!home && selected" class="bench-summary">
          <dt>知识库</dt><dd>{{ selected.name }}</dd>
          <template v-if="switchBack">
            <dt>所属项目</dt><dd>由企业身份服务核实</dd>
            <dt>本机待处理内容</dt><dd>{{ drafts.recent.length }} 份草稿 · {{ drafts.documents.length }} 个附件条目</dd>
          </template>
          <template v-if="settings">
            <dt>配置权限</dt><dd>{{ selected.canConfigure && ready ? '当前目录允许配置' : '仅查看已保存值' }}</dd>
            <dt>生效值和版本</dt><dd>打开检索设置后读取</dd>
          </template>
          <template v-else-if="compose">
            <dt>问答方式</dt><dd>仅检索原文</dd>
            <template v-if="slug === 'clarify'"><dt>提问范围</dt><dd>{{ scope }}</dd></template>
          </template>
          <template v-else>
            <dt>当前状态</dt><dd>{{ !ready ? '暂不可用' : canAsk ? '可提问' : '只读' }}</dd>
            <dt v-if="page.kind === 'history'">会话范围</dt><dd v-if="page.kind === 'history'">仅显示本次身份有权读取的记录</dd>
          </template>
        </dl>
        <label v-if="(compose && slug !== 'clarify') || rephrase">
          <span :class="{ 'sr-only': home }">{{ rephrase ? '重新编辑问题' : '输入问题' }}</span>
          <textarea v-model="question" aria-label="输入问题" rows="4" placeholder="输入问题，或从授权知识库开始" @input="error = ''"></textarea>
        </label>
        <p v-if="error" role="alert" class="bench-danger">{{ error }}</p>
        <p v-if="store.busy.spaces" role="status">正在读取授权目录…</p>
        <ErrorPanel v-else-if="store.errors.spaces" :error="store.errors.spaces"><ReadRetryButton channel="spaces" /></ErrorPanel>
        <p v-else-if="!spaces.length" role="status">{{ compose ? '暂无可提问的知识库。' : '暂无已授权的知识库。' }}</p>
        <p v-if="switchBack" class="question-preview">切换前先处理未保存的内容。其他知识库的会话与授权不会带入。</p>
        <div class="bench-actions">
          <RouterLink v-if="home" class="button" to="/workspace/documents/upload">＋ 资料</RouterLink>
          <Listbox v-if="filtered.length" :model-value="selected?.kbId" @update:model-value="kb = $event">
            <div class="space-picker">
              <ListboxButton class="space-toggle" type="button"><span>{{ selected?.name }}</span>⌄</ListboxButton>
              <ListboxOptions class="space-options">
                <ListboxOption v-for="space in filtered" :key="space.kbId" :value="space.kbId" v-slot="{ active, selected: chosen }" as="template">
                  <li :class="{ active, chosen }">{{ space.name }}</li>
                </ListboxOption>
              </ListboxOptions>
            </div>
          </Listbox>
          <button v-if="store.spaces.nextCursor" type="button" :disabled="store.busy.spaces" @click="store.loadSpaces(true)">加载更多</button>
          <button class="primary" :disabled="!ready || (slug === 'clarify' && !question.trim())">{{ action }}</button>
        </div>
        <p v-if="compose || rephrase" class="bench-note">仅带入问题，创建会话后可编辑并发送。</p>
        <div v-if="!home && page.domain === 'B02'" class="bench-actions">
          <button v-if="!compose" type="button" :disabled="!canAsk || (rephrase && !question.trim())" @click="open('chat')">
            {{ rephrase ? '带入问题并编辑' : '新建问答' }}
          </button>
          <button v-if="page.kind !== 'history'" type="button" :disabled="!ready" @click="open('history')">历史记录</button>
          <button v-if="!settings" type="button" :disabled="!ready" @click="open('settings')">检索设置</button>
          <RouterLink v-if="['sources','withdrawn','conversation','insufficient'].includes(slug)" to="/workspace/questions/feedback">反馈纠错</RouterLink>
        </div>
      </form>
      <template v-if="home">
        <div class="bench-grid">
          <RouterLink v-for="[path,name,tip] in shortcuts" :key="path" :to="path" class="bench-tile">
            <strong>{{ name }}　↗</strong><span>{{ tip }}</span>
          </RouterLink>
        </div>
        <div class="bench-between"><h3>最近的草稿</h3><RouterLink to="/workspace/tasks/queue">全部记录</RouterLink></div>
        <div class="bench-lines">
          <RouterLink v-for="draft in recent" :key="draft.path" :to="draft.path">
            <strong>{{ pageAt.get(draft.path)?.title }}</strong><time>{{ new Date(draft.edited).toLocaleString('zh-CN') }}</time>
          </RouterLink>
        </div>
        <p v-if="!recent.length" class="bench-note">本次登录还没有保存表单草稿。</p>
      </template>
    </div>
  </div>
</template>
<style scoped>
.setting-review{--rule:light-dark(#e6e6e6,var(--border));--pale:var(--success-bg);--tone:var(--success)}
.setting-review.conflicting{--pale:var(--accent-bg);--tone:var(--brand)}
.setting-review .v3-primary{padding-block:clamp(28px,2.5vw,64px)}
.setting-review header{min-height:clamp(195px,10.51vw,269px);background:var(--pale);border-radius:18px;padding:clamp(20px,1.4vw,36px) clamp(20px,1.48vw,38px)}
.setting-review header span,.checking-row>span{display:grid;place-items:center;min-width:min(100%,clamp(128px,7.5vw,192px));width:fit-content;min-height:clamp(36px,1.64vw,42px);border-radius:8px;color:var(--tone);background:var(--pale);font-size:clamp(14px,.664vw,17px)}
.setting-review header span{margin-bottom:clamp(18px,1.17vw,30px)}
.setting-review header p{color:var(--label);margin:0}
.setting-review h3{font-size:clamp(18px,.977vw,25px);margin:clamp(32px,3.125vw,80px) 0 clamp(18px,1.797vw,46px)}
.checking-row{display:flex;align-items:center;flex-wrap:wrap;justify-content:space-between;gap:12px;min-height:clamp(106px,5.47vw,140px);margin-bottom:clamp(8px,.43vw,11px);padding:16px 4px 20px 0;border-bottom:1px solid var(--rule)}
.checking-row>div{min-width:0;max-width:100%}
.checking-row strong{font-size:clamp(17px,.86vw,22px)}
.checking-row p,.checking-row select,.count-inputs,.compare-search{display:block;color:var(--muted);font-size:clamp(15px,.74vw,19px);margin:12px 0 0}
.checking-row select{padding:0;min-height:32px;border-color:transparent;background:transparent}
.count-inputs,.count-inputs label{display:flex;flex-wrap:wrap;align-items:center;gap:10px 20px}
.count-inputs input{width:clamp(165px,10.5vw,269px);font-size:clamp(14px,.625vw,16px);min-height:42px}
.compare-search{margin-top:clamp(24px,3vw,76px)}
.compare-search summary{cursor:pointer;width:fit-content}
.compare-search input,.compare-search select{margin-top:12px}
.conflicting header{background:transparent;padding:0;min-height:0}
.compare-tabs{display:flex;flex-wrap:wrap;gap:12px clamp(18px,4.14vw,106px);border-bottom:1px solid var(--rule);margin:clamp(26px,2.62vw,67px) 0 clamp(18px,1.21vw,31px)}
.compare-tabs button{border:0;border-radius:0;color:var(--muted);padding:0 0 clamp(16px,1.17vw,30px)}
.compare-tabs [aria-pressed=true]{color:var(--brand);box-shadow:inset 0 -4px var(--brand)}
.conflicting .checking-row{min-height:clamp(128px,6.64vw,170px);padding-inline:clamp(14px,1.25vw,32px);margin-bottom:4px}
.conflicting .compare-tabs+.checking-row{background:light-dark(#f6f8fb,var(--bg));border-radius:12px;border:0}
.setting-review .v3-inspector{display:flex;flex-direction:column;padding-block:clamp(24px,2.42vw,62px)}
.setting-review .v3-inspector h2{font-size:clamp(21px,1.13vw,29px);margin:0 0 clamp(24px,1.76vw,45px);padding-bottom:clamp(18px,1.45vw,37px);border-color:var(--rule)}
.setting-review dl{flex:1;margin:0}
.setting-review dt,.setting-review footer{font-size:clamp(15px,.703vw,18px)}
.setting-review dt{color:var(--muted)}
.setting-review dd{font-size:clamp(17px,.86vw,22px);margin:clamp(8px,.55vw,14px) 0 clamp(30px,2.89vw,74px)}
.setting-review aside>p{background:var(--pale);color:var(--tone);border-radius:12px;margin:0;padding:clamp(16px,.94vw,24px);min-height:clamp(96px,5.94vw,152px);font-size:clamp(15px,.74vw,19px)}
.setting-review footer{display:grid;grid-template-columns:minmax(0,295fr) minmax(0,380fr);gap:clamp(10px,.78vw,20px);border-top:1px solid var(--rule);margin-top:clamp(24px,2.15vw,55px);padding-top:clamp(22px,2.07vw,53px)}
.setting-review footer button{min-height:clamp(44px,2.42vw,62px);padding-inline:6px}
@media(max-width:600px){.count-inputs label,.count-inputs input{width:100%}.checking-row>span{min-width:110px}}
.launch-body{max-width:1540px;margin:auto;padding:clamp(40px,12vh,170px) 0 60px}
.launchpad{padding:0 var(--page-gutter)}
.launch-body h2{font-size:clamp(27px,1.5vw,38px)}
.launch-body form{border:1px solid var(--border);border-radius:20px;padding:clamp(16px,1.25vw,32px);margin:clamp(24px,3vw,76px) 0 clamp(24px,2vw,52px);gap:16px}
.launch-body .bench-stack label textarea{border:0;resize:vertical;padding:0;min-height:82px;margin-top:0}
.launch-body .bench-stack label textarea:focus-visible{outline-offset:4px}
.bench-actions button[aria-pressed=true],.bench-grid button[aria-pressed=true]{background:var(--accent-bg);color:var(--brand);border-color:var(--brand)}
.question-preview{padding:clamp(16px,1.5vw,38px);background:var(--accent-bg);border-radius:14px;white-space:pre-wrap}
.question-preview p{margin:14px 0 0}
.question-preview .bench-between,.bench-stack .bench-summary,.limit-check p,.limit-check .bench-danger{margin:0}
.bench-stack .bench-summary dd:last-child{margin:0}
.limit-check{margin:36px 0;gap:18px}
.filters{margin-bottom:18px}
.verify{--rule:light-dark(#e6e6e6,var(--border));--blue:light-dark(#eaf1fd,var(--accent-bg));font-size:clamp(15px,.664vw,17px)}
.verify :is(.v3-primary,.v3-inspector) h2{font-size:clamp(20px,.94vw,24px);color:var(--text);border:0;margin:0;padding:0}
.verify header{display:flex;align-items:start;justify-content:space-between;flex-wrap:wrap;gap:10px;min-height:clamp(100px,4.73vw,121px);border-bottom:1px solid var(--rule);padding-bottom:16px}
.verify.unavailable header{min-height:clamp(94px,4.49vw,115px)}
.verify header p{width:100%;margin:0;color:var(--muted)}
.verify p{line-height:1.5}
.verify h3{margin:clamp(24px,2.1vw,54px) 0 clamp(20px,1.44vw,37px);font-size:clamp(20px,1.05vw,27px)}
.verify.unavailable h3,.verify.method h3{font-size:clamp(18px,.82vw,21px);margin-top:clamp(24px,1.68vw,43px)}
.verify .warning{background:light-dark(#fff5e8,var(--warning-bg));color:light-dark(#a25616,var(--warning))}
.verify.unavailable .warning{background:light-dark(#fff3e4,var(--warning-bg));color:light-dark(#98440b,var(--warning))}
.verify .info{background:var(--blue);color:light-dark(#234eae,var(--brand))}
.verify header>span,.recovery-options button>span:last-child{display:grid;place-items:center;border-radius:8px;min-height:38px;width:clamp(120px,6.64vw,170px);font-size:clamp(14px,.625vw,16px)}
.verify .neutral{background:light-dark(#f1f3f6,var(--soft));color:var(--muted)}
.recovery-options{display:grid;gap:clamp(12px,.9vw,23px);margin-bottom:clamp(26px,3.16vw,81px)}
.recovery-options button,.method-row{background:light-dark(#f8f9fb,var(--bg));display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;text-align:left;gap:14px;padding:clamp(12px,.66vw,17px) clamp(16px,1.17vw,30px);border:0;min-height:clamp(96px,4.726vw,121px)}
.recovery-options button:first-child,.recovery-options button:hover{background:light-dark(#f0f5ff,var(--accent-bg))}
.recovery-options button>:first-child{flex:1 1 260px}
.verify strong{font-size:clamp(16px,.742vw,19px)}
.verify small{display:block;color:var(--muted);margin-top:12px;font-weight:400;font-size:inherit}
.review-alert{padding:clamp(16px,.77vw,20px) clamp(16px,.94vw,24px);min-height:clamp(105px,4.61vw,118px);border-radius:12px}
.review-alert p{margin:12px 0 0}
.unavailable .review-alert{min-height:clamp(110px,5.23vw,134px)}
.verify aside>.review-alert{margin-top:clamp(20px,1.407vw,36px)}
.unavailable aside>.review-alert{margin-top:clamp(24px,1.64vw,42px);min-height:clamp(112px,5.94vw,152px)}
.verify aside{display:flex;flex-direction:column}
.verify dl{margin:clamp(16px,.98vw,25px) 0 0}
.verify dl>div{display:grid;grid-template-columns:27.7% minmax(0,1fr);align-items:center;min-height:clamp(70px,4.14vw,106px);border-bottom:1px solid var(--rule);padding:8px 0}
.unavailable dl,.insufficient dl,.sources dl{margin-top:clamp(12px,.55vw,14px)}
.unavailable dl>div{min-height:clamp(68px,3.672vw,94px)}
.verify dt,.verify-more{color:var(--muted)}
.verify dd{margin:0;font-size:clamp(15px,.703vw,18px)}
.verify .space-toggle{width:100%;min-width:0;padding-left:0;border-color:transparent}
.verify dd textarea{min-height:46px;display:block}
.verify-more{flex:1;padding:clamp(26px,2.34vw,60px) 0 18px}
.verify-more summary{cursor:pointer}
.verify-more p{margin-bottom:10px}
.verify-more a{margin-left:14px}
.review-actions{display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;margin-top:clamp(28px,2.96vw,76px)}
.review-actions :is(button,.button){min-height:clamp(46px,2.19vw,56px);min-width:min(100%,clamp(145px,8.67vw,222px));font-size:clamp(14px,.625vw,16px)}
.verify aside .review-actions{justify-content:flex-end;margin:0 0 clamp(8px,.63vw,16px);padding-top:clamp(22px,1.875vw,48px)}
.unavailable aside .review-actions{border-top:1px solid var(--rule)}
.verify aside .primary{min-width:min(100%,clamp(148px,9.76vw,250px))}
.verify .body-copy{font-size:clamp(17px,.82vw,21px);min-height:clamp(80px,6.2vw,159px);margin-bottom:0}
.withdrawn .body-copy{min-height:clamp(108px,7.42vw,190px)}
.source-line{width:100%;border:0;display:flex;align-items:center;justify-content:space-between;text-align:left;background:var(--bg);color:var(--text);min-height:clamp(46px,2.27vw,58px);padding:12px 20px;border-radius:10px}
.withdrawn .review-alert+.source-line{margin-top:clamp(26px,3.36vw,86px)}
.withdrawn .source-line+.source-line{background:light-dark(#f2f3f5,var(--soft));color:var(--muted);margin-top:clamp(16px,.94vw,24px);justify-content:center}
.withdrawn section .review-actions{margin-top:clamp(32px,5.12vw,131px)}
.method-row{background:transparent;min-height:clamp(98px,5.7vw,146px);border-radius:12px}
.prompt{display:block;background:var(--bg);padding:clamp(16px,1.16vw,30px);min-height:clamp(146px,7.34vw,188px);margin-top:clamp(24px,1.72vw,44px);border-radius:12px}
.prompt textarea{display:block;margin-top:10px}
.question-hint{margin:clamp(24px,1.87vw,48px) 0 0 auto;width:75%;padding:clamp(16px,1.13vw,29px);border-radius:12px}
.scope-table{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));margin-top:clamp(24px,2vw,51px);background:var(--bg);padding:18px}
.scope-empty{padding:clamp(24px,1.56vw,40px) 16px;border-bottom:1px solid var(--rule)}
:is(.sources,.insufficient) aside .review-alert{min-height:clamp(104px,5.54vw,142px)}
:is(.sources,.insufficient) dl>div{min-height:clamp(72px,3.98vw,102px)}
@media(max-width:720px){
  .verify dl>div{grid-template-columns:minmax(0,1fr);gap:6px;padding:12px 0}
  .review-actions>*{flex:auto}.question-hint{width:100%}
}
.switch-back .question-preview{min-height:clamp(112px,5.2vw,134px)}
.switch-back .question-preview h2{margin:clamp(20px,1.3vw,34px) 0}
.switch-back .bench-lines>button{min-height:clamp(82px,5.46vw,140px)}
.switch-back .bench-stack .bench-summary dd{margin-bottom:clamp(18px,1.1vw,28px);padding-bottom:clamp(16px,1vw,26px);border-bottom:1px solid var(--border)}
.switch-back .bench-stack .bench-summary dd:last-child{margin-bottom:0}
.space-toggle span,.launch-body .bench-tile{min-width:0}
.launch-body form .primary{margin-left:auto}
.launch-body .bench-grid{grid-template-columns:repeat(3,minmax(0,1fr));margin-bottom:clamp(36px,5vw,104px)}
.launch-body .bench-tile{min-height:142px}
.launch-body form p{margin:0}
.space-picker{position:relative;min-width:0;max-width:100%}
.space-toggle{max-width:100%}.space-toggle span{white-space:nowrap;text-overflow:ellipsis;overflow:hidden}
.space-options{position:absolute;z-index:3;top:100%;left:0;list-style:none;max-height:230px;overflow:auto;width:max-content;max-width:min(65vw,475px);min-width:100%;padding:8px;margin:6px 0;background:var(--surface);box-shadow:0 10px 36px #0b1a3321;border:1px solid var(--border);border-radius:12px}
.space-options li{cursor:pointer;padding:9px 14px;border-radius:6px;overflow-wrap:anywhere}
.space-options .active{background:var(--bg)}.space-options .chosen{color:var(--brand)}
@media(max-width:1020px){.launch-body .bench-grid{grid-template-columns:1fr}.launch-body{padding:38px 0}}
</style>
