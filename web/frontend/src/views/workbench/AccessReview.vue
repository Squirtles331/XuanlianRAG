<script setup lang="ts">
import { computed, ref } from 'vue'
import { pageAt, type ProductPage } from '@/config/workbench'
import { useDrafts, type Values } from '@/stores/modules/drafts'
import { useWorkspace } from '@/stores/modules/workspace'
import { isUuid } from '@/utils/validation'

const props = defineProps<{ page: ProductPage }>()
const store = useWorkspace()
const drafts = useDrafts()
const links = computed(() => props.page.slug === 'links')
const authorized = computed(() => store.authenticated && !store.accessBlocked)
const spaces = computed(() => authorized.value && store.spacesLoaded && !store.errors.spaces && !store.busy.spaces
  ? store.spaces.items : [])
const showDrafts = ref(false)
const checkTime = ref('')
const result = ref('')
const checkedId = ref('')
const checkedSpace = computed(() => spaces.value.find(space => space.kbId === checkedId.value))
const address = ref<HTMLInputElement>()
const subscribe = '/workspace/capabilities/subscribe'
const subscription = computed(() => drafts.entries[subscribe]?.values)
const sample = ref<Values>({ ...drafts.entries[props.page.path]?.values })
const saved = ref(false)
const examples = ['样例一','样例二']
const differences = computed(() => examples.filter(key => comparison(key) === '结果不同'))
function comparison(key: string) {
  const before = sample.value[key + '当前']?.trim()
  const after = sample.value[key + '候选']?.trim()
  if (!before || !after) return '待补充两版结果'
  return before === after ? '文本相同' : '结果不同'
}
function save() {
  if (!authorized.value || !Object.values(sample.value).some(value => value.trim())) return
  drafts.save(props.page.path, sample.value)
  saved.value = true
}
function check(id: string) {
  if (!authorized.value) return
  checkTime.value = new Date().toLocaleString('zh-CN')
  checkedId.value = id
  const item = checkedSpace.value
  if (!id) result.value = '请使用本站知识库链接'
  else if (!spaces.value.length) result.value = '路径格式正确，当前目录没有可供核对的记录'
  else if (!item) result.value = '当前已加载目录中未匹配到该知识库'
  else result.value = item.status === 'AVAILABLE' ? '匹配到当前授权目录中的知识库' : '目录显示该知识库暂不可用'
}
function inspect() {
  if (!address.value) return
  // 只核对同源知识库路径。立即清除完整地址，不保留、打开或转发用户输入的查询参数。
  const raw = address.value.value.trim()
  address.value.value = ''
  let id = ''
  try {
    const url = new URL(raw, window.location.origin)
    const match = /^\/spaces\/([^/]+)(?:\/(?:chat|history|settings))?\/?$/.exec(url.pathname)
    if (url.origin === window.location.origin && !url.username && !url.password && match && isUuid(match[1])) id = match[1]
  } catch { /* 格式错误时与非本站链接采用同一提示。 */ }
  check(id)
}
const details = computed(() => links.value ? [
  ['登录身份', authorized.value ? '本机已登录' : '当前不可用'],
  ['目标知识库',checkedSpace.value?.name || '尚未匹配'],
  ['目录权限',checkedSpace.value?.status === 'AVAILABLE' ? [checkedSpace.value.canAsk ? '可提问' : '只读',
    checkedSpace.value.canConfigure ? '可配置' : ''].filter(Boolean).join(' · ') : '未核实'],
  ['检查时间',checkTime.value || '尚未检查'],
  ['核对范围',spaces.value.length ? '已加载的 ' + spaces.value.length + ' 个知识库' : '当前未加载授权目录'],
] : [
  ['订阅资产',subscription.value?.资产名称 || '尚未填写'],
  ['当前版本',subscription.value?.当前版本 || '尚未填写'],
  ['候选版本',subscription.value?.目标版本 || '尚未填写'],
  ['影响范围',subscription.value?.范围 || '尚未填写'],
  ['最近回归','未取得服务端回归记录'],
])
</script>

<template>
  <div class="v3-split access-review">
    <section class="v3-primary">
      <header>
        <div>
          <h2>{{ links ? '请选择可访问的知识库' : '核对回归样例' }}</h2>
          <p>{{ links ? '仅核对当前已加载的授权目录，原链接中的资料不会带入其他项目。' : '手动录入同一样例下的两版结果。仅比较文本，不会运行回归。' }}</p>
        </div>
        <span :class="links ? 'neutral' : 'warning'">{{ links ? '未切换项目' : '未切换版本' }}</span>
      </header>
      <div v-if="links" class="choices">
        <h3>可以从以下位置继续</h3>
        <form class="access-entry" @submit.prevent="inspect">
          <label>核对知识库链接
            <input ref="address" required type="text" maxlength="2048" placeholder="本站 /spaces/… 地址" autocomplete="off" spellcheck="false">
          </label>
          <button type="submit" class="info">本机检查</button>
        </form>
        <div v-if="spaces.length" class="loaded">
          <button v-for="item in spaces" :key="item.kbId" class="access-entry" :aria-pressed="item === checkedSpace" @click="check(item.kbId)">
            <span><strong>{{ item.name }}</strong><small>选择后核对当前目录权限</small></span>
            <span :class="item.status === 'AVAILABLE' && item.canAsk ? 'success' : 'neutral'">
              {{ item.status !== 'AVAILABLE' ? '暂不可用' : item.canAsk ? '可提问' : '仅可阅读' }}
            </span>
          </button>
        </div>
        <RouterLink v-else to="/spaces" class="access-entry">
          <span><strong>授权知识库目录</strong><small>当前没有已加载的知识库。请进入目录重新查看。</small></span><span class="success">打开目录</span>
        </RouterLink>
        <RouterLink to="/workspace/account/access" class="access-entry">
          <span><strong>申请权限</strong><small>确认所需范围，填写本次权限申请草稿。</small></span><span class="neutral">填写草稿</span>
        </RouterLink>
      </div>
      <div v-else class="samples" @input="saved = false">
        <section v-for="key in examples" :key="key">
          <label>{{ key }}<input v-model="sample[key]" maxlength="90" :aria-label="key + '名称'" placeholder="填写样例名称或编号"></label>
          <label>当前版本 {{ subscription?.当前版本 }}<input v-model="sample[key + '当前']" maxlength="220" :aria-label="key + '当前结果'" placeholder="填写结果及单位"></label>
          <label>候选版本 {{ subscription?.目标版本 }}<input v-model="sample[key + '候选']" maxlength="220" :aria-label="key + '候选结果'" placeholder="填写结果及单位"></label>
          <small aria-live="polite">{{ comparison(key) }}</small>
        </section>
      </div>
      <div class="warning notice">
        <strong>{{ links ? '切换前请先处理未保存内容' : differences.length ? differences.join('、') + '结果不同' : '请核对两版的统计范围和单位' }}</strong>
        <p v-if="links">本次登录有 {{ drafts.recent.length }} 份表单草稿和 {{ drafts.documents.length }} 个附件条目。刷新或退出会清空。</p>
        <p v-else>两版结果相同也不能据此认定回归通过。请保留原始依据，在差异复核中说明口径变化。</p>
      </div>
      <footer v-if="links">
        <button class="text-button" :aria-expanded="showDrafts" @click="showDrafts = !showDrafts">{{ showDrafts ? '收起草稿' : '查看本次草稿' }}　›</button>
        <RouterLink class="button" to="/workspace/home/projects">打开项目选择器</RouterLink>
      </footer>
      <footer v-else>
        <RouterLink to="/workspace/capabilities/regression">查看回归结果　›</RouterLink>
        <button :disabled="saved || !Object.values(sample).some(value => value.trim())" @click="save">{{ saved ? '已保留本机草稿' : '保留核对草稿' }}</button>
      </footer>
      <div v-if="links && showDrafts" class="bench-lines">
        <RouterLink v-for="entry in drafts.recent" :key="entry.path" :to="entry.path">
          {{ pageAt.get(entry.path)?.title }}<time>{{ new Date(entry.edited).toLocaleString('zh-CN') }}</time>
        </RouterLink>
        <p v-if="!drafts.recent.length">暂无表单草稿。</p>
      </div>
    </section>
    <aside class="v3-inspector">
      <h2>{{ links ? '访问范围核对' : '处理回归差异' }}</h2>
      <div class="warning notice" role="status">
        <strong>{{ links ? result || '链接不可用或当前身份无权查看时' : '候选版本以本次订阅草稿为准' }}</strong>
        <p>{{ links ? '本站只检查目录匹配，不打开原链接。具体资料和会话权限需进入知识库后重新核实。' : '没有服务端执行结果时无法判定回归状态。保留核对草稿不会提交审批或更新订阅。' }}</p>
      </div>
      <dl>
        <div v-for="[label,value] in details" :key="label"><dt>{{ label }}</dt><dd>{{ value }}</dd></div>
      </dl>
      <p>{{ links ? '目录可能仅加载部分记录。若授权有变，请从知识库目录重新进入。' : '提交复核前请再次确认版本与影响范围。本机草稿仅保留至刷新或退出。' }}</p>
      <footer v-if="links">
        <RouterLink class="button" to="/workspace/home/identity">核对身份</RouterLink>
        <RouterLink v-if="checkedSpace?.status === 'AVAILABLE'" class="button primary" :to="'/spaces/' + checkedSpace.kbId">查看知识库</RouterLink>
        <RouterLink v-else class="button primary" to="/workspace/home/overview">返回工作台</RouterLink>
      </footer>
      <footer v-else>
        <RouterLink class="button" :to="subscribe">核对订阅版本</RouterLink>
        <RouterLink class="button primary" to="/workspace/capabilities/differences">填写差异复核</RouterLink>
      </footer>
    </aside>
  </div>
</template>

<style scoped>
.access-review{--rule:light-dark(#e6e6e6,var(--border));font-size:clamp(15px,.665vw,17px)}
.access-review>:is(.v3-primary,.v3-inspector){display:flex;flex-direction:column}
.access-review header,.access-entry,.access-review footer{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:12px}
.access-review header{align-items:start;min-height:clamp(94px,4.53vw,116px);border-bottom:1px solid var(--rule);padding-bottom:18px}
.access-review :is(.v3-inspector,.v3-primary) h2{font-size:clamp(20px,.94vw,24px);color:var(--text);margin:0;padding:0;border:0}
.access-review p{margin:clamp(12px,.82vw,21px) 0 0;color:var(--muted)}
.access-review :is(header,.access-entry)>:last-child{display:inline-flex;align-items:center;justify-content:center;min-width:clamp(100px,6.64vw,170px);min-height:38px;padding:5px 12px;font-size:clamp(14px,.625vw,16px);border:0;border-radius:9px}
.neutral{background:light-dark(#f1f3f6,var(--bg));color:var(--label)}
.choices,.samples{margin:clamp(22px,1.72vw,44px) 0 clamp(26px,2.62vw,67px);min-height:clamp(340px,19.22vw,492px)}
.choices,.loaded{display:grid;grid-template-columns:minmax(0,1fr);gap:clamp(12px,.9vw,23px)}
.choices h3{margin-bottom:clamp(6px,.6vw,15px)}
.loaded{overflow:auto;max-height:clamp(160px,12vw,310px)}
.access-entry,.samples>section{min-width:0;background:light-dark(#f8f9fb,var(--bg));border-radius:12px;padding:clamp(14px,.7vw,18px) clamp(14px,1.17vw,30px);color:var(--text)}
.access-entry{width:100%;text-align:left;border:0;min-height:clamp(94px,4.73vw,121px)}
.access-entry:is(form,:hover,[aria-pressed=true]),.samples>section:last-child{background:light-dark(#f0f5ff,var(--accent-bg))}
.access-entry strong,.notice strong,.samples label:first-child,.access-entry label{font-size:clamp(16px,.75vw,19px);font-weight:600}
.access-entry label{flex:1 1 180px;min-width:0}
.access-review small{display:block;font-size:inherit;margin-top:10px;color:var(--muted)}
.samples{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:22px}
.samples>section{display:flex;flex-direction:column;justify-content:space-around;gap:16px}
.samples label:first-child{border-bottom:1px solid var(--rule);padding-bottom:22px}
.access-review input{width:100%;display:block;margin-top:10px;font-size:clamp(15px,.7vw,18px);font-weight:400}
.notice{background:light-dark(#fff3e4,var(--warning-bg));padding:clamp(16px,.94vw,24px);min-height:clamp(110px,5.23vw,134px);border-radius:12px}
.notice p{margin-top:10px;color:inherit}
.v3-inspector .notice{margin-top:clamp(24px,1.68vw,43px);min-height:clamp(124px,5.94vw,152px)}
.access-review dl{margin:clamp(14px,.625vw,16px) 0 clamp(24px,1.56vw,40px)}
.access-review dl div{display:grid;grid-template-columns:28% minmax(0,1fr);min-height:clamp(76px,3.67vw,94px);align-items:center;border-bottom:1px solid var(--rule);padding:12px 0}
.access-review dt{color:var(--muted)}
.access-review dd{margin:0;font-weight:500}
.access-review footer{margin-top:clamp(36px,2.9vw,74px)}
.access-review aside>p{flex:1;padding-bottom:28px}
.access-review aside footer{margin-top:clamp(20px,1vw,26px);padding-top:clamp(22px,1.88vw,48px);justify-content:flex-end;border-top:1px solid var(--rule)}
.access-review footer>:not(.text-button):is(button,.button){min-height:clamp(44px,2.19vw,56px);min-width:min(100%,clamp(150px,8.7vw,223px));font-size:clamp(14px,.625vw,16px)}
@media(max-width:767px){.samples{grid-template-columns:1fr}.access-review dl div{grid-template-columns:38% minmax(0,1fr)}.access-review footer>*{flex:auto}.access-entry label{flex-basis:100%}}
</style>
