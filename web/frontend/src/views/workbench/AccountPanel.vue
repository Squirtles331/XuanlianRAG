<script setup lang="ts">
import { computed, ref } from 'vue'
import { Dialog, DialogPanel, DialogTitle } from '@headlessui/vue'
import { moduleAt, pageAt, type ProductPage } from '@/config/workbench'
import { useDrafts } from '@/stores/modules/drafts'
import { useWorkspace } from '@/stores/modules/workspace'
import AccountSession from './AccountSession.vue'
import AccountPreferences from './AccountPreferences.vue'
import AccountEditor from './AccountEditor.vue'
import KnowledgeStart from './KnowledgeStart.vue'

const props = defineProps<{ page: ProductPage }>()
const workspace = useWorkspace()
const drafts = useDrafts()
const account = '/workspace/account/'
const home = '/workspace/home/overview'
const profile = computed(() => drafts.entries[account + 'edit'])
const active = computed(() => workspace.authenticated && !workspace.accessBlocked)
const slug = computed(() => props.page.slug)
const navigation = ['profile','security','devices','notifications','appearance','organizations','inbox']
const links = moduleAt.get('A01')!.pages.filter(item => navigation.includes(item.slug))
const owner: Record<string,string> = {
  edit:'profile', avatar:'profile', 'profile-result':'profile', password:'security',
  authenticator:'security', logout:'security', 'security-history':'devices', revocations:'devices', access:'organizations',
}
const sections: Record<string,[string,string]> = {
  profile: ['个人信息用于团队协作和审核记录。','角色由企业管理员分配，企业资料尚未返回。'],
  edit: ['修改对团队成员展示的姓名、联系方式和工作说明。',''],
  avatar: ['选择本机图片，核对文件名称、类型和大小。','请勿选择含客户信息或保密资料的图片。'],
  security: ['管理密码、登录验证及账号恢复方式。','如发现异常登录，请检查设备并及时修改密码。'],
  password: ['请前往企业身份服务修改登录密码。','本页不接收密码，请在企业身份服务中操作。'],
  authenticator: ['请前往企业身份服务验证工作邮箱并绑定验证器。','切勿转发绑定信息或验证码。'],
  devices: ['查看当前会话与设备注销范围。','无法读取其他设备的登录记录，请前往企业身份服务管理。'],
  notifications: ['选择在本机接收的通知和免打扰时段。',''],
  appearance: ['本机外观与键盘操作，不改变团队成员的设置。',''],
  organizations: ['查看归属企业与项目权限，项目之间的数据相互隔离。','授权目录仅提供知识库范围，切换企业需要重新登录。'],
  access: ['只申请完成当前工作所需要的最小权限。',''],
  logout: ['退出当前设备前，请先处理未保存的内容。','退出后本机草稿无法恢复，再次访问需重新登录。'],
  inbox: ['查看当前身份可以处理的待办与系统通知。','尚未接入企业消息，无法核实未读状态和处理结果。'],
  'profile-result': ['核对本次登录中保存的个人资料草稿。','本机草稿不会更改企业资料和已签核材料。'],
  'security-history': ['核对登录、密码及设备变更记录。','企业服务未返回安全事件记录，请在身份服务中核实。'],
  revocations: ['核对设备注销范围与重新登录要求。','企业服务未返回注销回执，无法确认其他设备的登录状态。'],
}
const actions: Record<string,[string,string,string,string]> = {
  profile: ['更换头像','avatar','编辑资料','edit'],
  security: ['修改密码','password','绑定验证器','authenticator'],
  password: ['取消','security','确认修改',''],
  authenticator: ['返回账号安全','security','验证身份',''],
  devices: ['安全记录','security-history','注销所选设备',''],
  organizations: ['切换项目','/workspace/home/projects','申请权限','access'],
  inbox: ['全部标为已读','','打开我的待办','/workspace/home/todo'],
  'profile-result': ['继续编辑','edit','返回工作台',home],
  'security-history': ['修改密码','password','管理登录设备','devices'],
  revocations: ['安全记录','security-history','管理登录设备','devices'],
}
const destination = (value: string) => value.startsWith('/') ? value : account + value
const buttons = computed(() => actions[slug.value])
const badge = computed(() => {
  if (slug.value === 'logout') return '等待确认'
  if (slug.value === 'profile-result') return profile.value ? '本机草稿' : '暂无草稿'
  if (slug.value === 'access') return '未提交'
  return active.value ? '本机已登录' : '访问受限'
})
const spacesOpen = ref(false)
const draftsOpen = ref(false)
const search = ref('')
const personalDrafts = computed(() => drafts.recent.filter(draft => {
  const item = pageAt.get(draft.path)
  return item?.domain === 'A01' && (item.title + Object.values(draft.values).join(' ')).includes(search.value.trim())
}))
const picture = ref<HTMLInputElement>()
const imageName = ref('')
const imageSize = ref('')
const message = ref('')
function previewSelection() {
  const file = picture.value?.files?.[0]
  if (!file || !picture.value) return
  // 只核对用户所选图片的元数据，不读取内容，也不保留本机文件引用。
  imageName.value = ''
  imageSize.value = ''
  if (['image/png','image/jpeg'].includes(file.type)) {
    imageName.value = file.name
    imageSize.value = file.type + ' · ' + file.size.toLocaleString('zh-CN') + ' 字节'
    message.value = '已核对本机文件信息，未上传。'
  } else message.value = '请选择 PNG 或 JPEG 图片。'
  picture.value.value = ''
}
type Row = [label: string, value: string, link?: string]
const rows = computed<Row[]>(() => {
  const draft = profile.value
  const values = draft?.values
  const session = active.value ? '本机浏览器 · 已登录' : '访问受限'
  const unavailable = '企业服务未提供'
  switch (slug.value) {
    case 'profile': return [
      ['显示名称',values?.显示名称 ? values.显示名称 + '（草稿）' : '查看资料保存记录','profile-result'],
      ['工作邮箱',unavailable], ['所属企业','查看企业与项目','organizations'], ['部门',unavailable], ['当前角色',unavailable],
    ]
    case 'avatar': return [
      ['选择图片',imageName.value || '尚未选择'], ['文件信息',imageSize.value || 'PNG 或 JPEG'],
      ['裁剪范围','当前仅核对文件信息'], ['可见范围','仅本机 · 未上传'],
    ]
    case 'security': return [
      ['工作邮箱',unavailable], ['登录密码','在企业身份服务中修改','password'], ['二次验证','查看验证器绑定方式','authenticator'],
      ['最近登录','查看登录设备','devices'], ['安全记录','查看最近账号操作','security-history'],
    ]
    case 'devices': return [
      ['当前设备',session], ['其他设备',unavailable], ['上次活动','查看安全记录','security-history'],
      ['选中设备','无可供选择的远程设备'], ['处理范围','查看设备注销记录','revocations'],
    ]
    case 'organizations': return [
      ['企业',unavailable], ['当前项目','查看授权知识库'], ['其他项目','查看项目切换范围','/workspace/home/projects'],
      ['只读项目','可在授权目录筛选只读知识库'], ['项目管理员',unavailable],
    ]
    case 'logout': return [
      ['当前账号',session], ['本机草稿',[drafts.recent.length + ' 份表单草稿',drafts.material && '材料正文',drafts.workflow && '工作流'].filter(Boolean).join('、')],
      ['仍在运行','前往任务中心核实','/workspace/tasks/queue'], ['退出范围','仅当前浏览器会话'],
      ['本机处理','清除本次登录凭据、临时草稿和 ' + drafts.documents.length + ' 个附件条目'],
    ]
    case 'inbox': return [
      ['待复核','打开审核工作台','/workspace/home/reviews'], ['待整改','查看异常处理','/workspace/home/exceptions'],
      ['已完成','前往任务中心核对','/workspace/tasks/queue'], ['安全提醒','查看安全记录','security-history'], ['已读',unavailable],
    ]
    case 'profile-result': return [
      ['显示名称',values?.显示名称 || '暂未填写'], ['职位',values?.职位 || '暂未填写'],
      ['草稿内容',Object.keys(values ?? {}).filter(key => values?.[key]?.trim()).join('、') || '暂无本机草稿'],
      ['更新时间',draft ? new Date(draft.edited).toLocaleString('zh-CN') : '暂无本机记录'], ['企业与权限','查看授权范围','organizations'],
    ]
    case 'security-history': return [
      ['当前会话',session,'/workspace/home/session'], ['登录时间',unavailable], ['设备注销','查看设备注销记录','revocations'],
      ['登录验证','查看账号安全','security'], ['密码修改','在企业身份服务中核实'],
    ]
    case 'revocations': return [
      ['当前设备',session], ['注销设备',unavailable], ['处理范围','由企业身份服务确认'],
      ['执行时间',unavailable], ['重新进入','被注销的设备需要重新验证身份'],
    ]
    default: return []
  }
})
const locked = computed(() => slug.value === 'password'
  ? [...props.page.fields,'其他设备'] : ['身份验证','邮箱验证码','验证器','动态验证码'])
</script>

<template>
  <AccountSession v-if="page.kind === 'session'" />
  <div v-else class="account-panel">
    <aside class="account-sidebar">
      <div class="account-logo"><img src="@/assets/v3/logo.svg" alt="" width="34" height="34"><strong>知库助手</strong></div>
      <RouterLink class="back" :to="home">返回工作台</RouterLink>
      <h2>账号与个人中心</h2>
      <nav aria-label="个人中心设置">
        <RouterLink v-for="item in links" :key="item.path" :to="item.path"
          :class="{ current: item.slug === (owner[slug] ?? slug) }">{{ item.title }}</RouterLink>
      </nav>
      <RouterLink class="logout-link" :to="account + 'logout'">退出登录</RouterLink>
    </aside>
    <section class="account-main">
      <header><h1>{{ page.title }}</h1><p>{{ sections[slug][0] }}</p></header>
      <div class="identity">
        <svg viewBox="0 0 100 100" class="default-avatar" aria-hidden="true">
          <circle cx="50" cy="50" r="48" fill="#dcedeb" />
          <circle cx="50" cy="38" r="15" fill="#2a736f" />
          <path d="M22 76 Q50 30 78 76 Q50 101 22 76" fill="#2a736f" />
        </svg>
        <div><strong>当前账号</strong>
          <button class="draft-link" @click="draftsOpen = true">个人中心　/　本次草稿</button>
        </div>
        <span v-if="slug !== 'avatar'" :class="slug === 'profile' || (slug === 'profile-result' && profile) ? 'success' : 'info'">{{ badge }}</span>
      </div>
      <AccountEditor v-if="page.kind === 'form'" :page="page" />
      <AccountPreferences v-else-if="page.kind === 'preferences'" :page="page" />
      <template v-else>
        <div v-if="page.kind === 'locked'" class="account-fields">
          <label v-for="field in locked" :key="field" class="account-row"><span>{{ field }}</span>
            <input disabled :type="page.fields.includes(field) ? 'password' : 'text'" autocomplete="off" placeholder="请前往企业身份服务处理">
          </label>
        </div>
        <div v-else class="account-fields" :class="{ 'avatar-fields': slug === 'avatar' }">
          <div v-if="slug === 'avatar'" class="avatar-preview">
            <svg viewBox="0 0 100 100" role="img" aria-label="默认头像">
              <circle cx="50" cy="50" r="48" fill="#dcedeb" />
              <circle cx="50" cy="38" r="15" fill="#2a736f" />
              <path d="M22 76 Q50 30 78 76 Q50 101 22 76" fill="#2a736f" />
            </svg>
          </div>
          <div>
            <div v-for="[label,value,link] in rows" :key="label" class="account-row">
              <span>{{ label }}</span>
              <button v-if="slug === 'organizations' && label === '当前项目'" class="space-toggle text-button"
                aria-haspopup="dialog" @click="spacesOpen = true">{{ value }}</button>
              <RouterLink v-else-if="link" :to="destination(link)">{{ value }}</RouterLink>
              <span v-else>{{ value }}</span>
            </div>
          </div>
        </div>
        <footer class="account-actions">
          <span role="status">{{ message || sections[slug][1] }}</span>
          <template v-if="page.kind === 'logout'">
            <RouterLink class="button" :to="drafts.recent[0]?.path || home">继续编辑</RouterLink>
            <button class="sign-out" @click="workspace.logout()">确认退出</button>
          </template>
          <template v-else-if="slug === 'avatar'">
            <div>
              <input ref="picture" hidden type="file" accept="image/jpeg,image/png" aria-label="选择头像" @change="previewSelection">
              <button @click="picture?.click()">{{ imageName ? '重新选择' : '选择图片' }}</button>
            </div>
            <button disabled>保存头像</button>
          </template>
          <template v-else-if="buttons">
            <RouterLink v-if="buttons[1]" class="button" :to="destination(buttons[1])">{{ buttons[0] }}</RouterLink>
            <button v-else disabled>{{ buttons[0] }}</button>
            <RouterLink v-if="buttons[3]" class="button primary" :to="destination(buttons[3])">{{ buttons[2] }}</RouterLink>
            <button v-else disabled>{{ buttons[2] }}</button>
          </template>
        </footer>
      </template>
    </section>
    <Dialog :open="spacesOpen || draftsOpen" class="account-overlay" @close="spacesOpen = draftsOpen = false">
      <DialogPanel class="account-dialog workbench">
        <div class="bench-between">
          <DialogTitle>{{ spacesOpen ? '授权知识库' : '本次草稿' }}</DialogTitle>
          <button @click="spacesOpen = draftsOpen = false">关闭</button>
        </div>
        <KnowledgeStart v-if="spacesOpen" :page="page" />
        <template v-else>
          <input type="search" aria-label="筛选本次草稿" v-model="search" placeholder="筛选本次草稿" maxlength="100">
          <div class="bench-lines">
            <RouterLink v-for="entry in personalDrafts" :key="entry.path" :to="entry.path" @click="draftsOpen = false">
              <strong>{{ pageAt.get(entry.path)?.title }}</strong>
              <time>{{ new Date(entry.edited).toLocaleString('zh-CN') }}</time>
            </RouterLink>
          </div>
          <p v-if="!personalDrafts.length" class="bench-note">没有匹配的个人中心草稿。</p>
        </template>
      </DialogPanel>
    </Dialog>
  </div>
</template>

<style scoped>
.account-panel{--line:light-dark(#e6e6e6,var(--border));--row:clamp(84px,4.6484vw,119px);--field:clamp(46px,3vw,77px);display:grid;grid-template-columns:clamp(220px,19.14vw,490px) minmax(0,1fr);min-height:calc(100dvh - var(--bar-height));font-size:clamp(16px,.8594vw,22px)}
.account-sidebar{display:flex;flex-direction:column;background:var(--bg);padding:clamp(28px,2.15vw,55px) clamp(16px,1.09vw,28px) clamp(36px,3.52vw,90px);font-size:clamp(16px,.82vw,21px)}
.account-logo,.back,.account-sidebar h2,.logout-link{margin-inline:clamp(8px,.8vw,21px)}
.account-logo{display:flex;align-items:center;gap:clamp(12px,.7vw,18px);font-size:clamp(20px,.98vw,25px)}
.back{margin-top:clamp(34px,2.695vw,69px);font-size:clamp(16px,.78vw,20px)}
.account-sidebar h2{margin-block:clamp(34px,3.2vw,82px) clamp(24px,1.72vw,44px);font-size:clamp(14px,.665vw,17px);font-weight:400;color:var(--muted)}
.account-sidebar nav{display:flex;flex-direction:column;gap:clamp(8px,.625vw,16px);padding-bottom:24px}
.account-sidebar nav a{display:flex;align-items:center;padding-inline:clamp(12px,1.13vw,29px);min-height:clamp(48px,2.695vw,69px);color:var(--label);border-radius:12px;font-weight:600}
.account-sidebar nav .current,.account-sidebar nav a:hover{background:light-dark(#e3eaf3,var(--accent-bg));color:var(--brand);text-decoration:none}
.logout-link{margin-top:auto;border-top:1px solid var(--line);padding-top:clamp(22px,1.84vw,47px);color:var(--error)}
.account-main{width:min(100% - 64px,1490px,74%);margin:clamp(40px,3.90625vw,100px) auto 36px;min-width:0}
.account-main header{min-height:clamp(120px,6.5234vw,167px);border-bottom:1px solid var(--line);padding:4px 0 20px}
.account-main h1{font-size:clamp(26px,1.5625vw,40px);line-height:1.5;color:var(--ink);font-weight:700;margin:0 0 clamp(12px,1.0156vw,26px)}
.account-main header p{margin:0;color:var(--muted)}
.identity{display:flex;align-items:center;gap:clamp(16px,1.48vw,38px);min-height:clamp(138px,7.2265vw,185px)}
.identity strong{font-size:clamp(20px,1.09375vw,28px)}
.default-avatar{width:clamp(74px,4.0625vw,104px);flex-shrink:0}
.identity .draft-link{display:block;margin-top:clamp(6px,.51vw,13px);color:var(--muted);border:0;padding:0;min-height:0;background:none;font-size:clamp(14px,.74vw,19px);text-align:left}
.draft-link:hover{color:var(--brand);text-decoration:underline}
.identity>span{margin:0 1.14% 0 auto;min-width:clamp(136px,8.09vw,207px);text-align:center;border-radius:8px;font-size:clamp(15px,.74vw,19px);padding:clamp(7px,.45vw,12px)}
.account-main :deep(.account-row),.account-main :deep(.account-field label){display:grid;grid-template-columns:minmax(0,20.81%) minmax(0,1fr);align-items:center;min-height:var(--row);padding:8px 0;font-weight:400;line-height:1.5}
.account-main :deep(.account-row){border-bottom:1px solid var(--line)}
.account-main :deep(.account-row:first-child:last-child){border:0}
.account-main :deep(.account-row:has(>input,>select)){border:0}
.account-main :deep(.account-row>:first-child),.account-main :deep(.account-field label>span){font-size:clamp(15px,.82vw,21px);color:var(--muted);padding-right:12px}
.account-main :deep(.account-field label :is(input,textarea)),.account-main :deep(.account-row>input),.account-main :deep(.account-row>select){border-color:var(--border);border-radius:10px;padding:clamp(10px,.78vw,20px);margin:0;width:99%;min-height:var(--field);height:var(--field);font-size:clamp(15px,.82vw,21px)}
.account-row a,.space-toggle{color:var(--text);justify-self:start;padding:0}
.account-row a:hover,.space-toggle:hover{color:var(--brand);text-decoration:underline}
.account-fields{min-height:calc(5 * var(--row))}
.avatar-fields{display:grid;grid-template-columns:minmax(0,556fr) minmax(0,846fr);gap:5.9%;align-items:start}
.avatar-preview{padding-top:2.4%}
.avatar-preview svg{display:block;background:light-dark(#f6f8fb,var(--bg));border-radius:14px;padding:7.55%;width:100%}
.avatar-preview::after{content:"";display:block;height:5px;background:var(--brand);margin-top:6.5%}
.avatar-fields .account-row{grid-template-columns:36.64% minmax(0,1fr)}
.account-main :deep(.account-actions){margin-top:clamp(36px,3.4vw,87px);display:grid;grid-template-columns:minmax(0,1fr) clamp(130px,7.81vw,200px) clamp(150px,9.2968vw,238px);gap:clamp(12px,.78vw,20px);align-items:center;color:var(--muted);font-size:clamp(14px,.74vw,19px)}
.account-main :deep(.account-actions>:is(button,.button)),.account-main :deep(.account-actions>div>button:not(.text-button)){min-height:clamp(46px,2.42vw,62px);font-size:clamp(15px,.7vw,18px);width:100%}
.account-actions .sign-out{background:var(--error);color:var(--surface);border-color:var(--error)}
.account-overlay{position:fixed;inset:0;z-index:12;background:#18273f55;overflow:auto;padding:4vh 12px;display:grid;place-items:center}
.account-dialog{padding:clamp(16px,1.5vw,38px);background:var(--surface);max-width:100%;width:min(92vw,1400px);min-width:0;border-radius:16px}
.account-dialog .bench-between{margin-top:0}
.account-dialog :deep(.v3-split){min-height:0}
@media(min-width:2100px){.account-main{margin-left:min(12.9469%,268px)}}
@media(max-width:1500px){.account-main{width:86%}}
@media(max-width:1100px){.account-main{width:calc(100% - 48px)}.account-main :deep(.account-actions){grid-template-columns:repeat(2,minmax(0,1fr))}.account-main :deep(.account-actions>:first-child){grid-column:1/-1}.avatar-fields{display:block}.avatar-preview{max-width:260px;margin:auto}.account-fields{min-height:0}}
@media(max-width:900px){
  .account-panel{display:block}
  .account-logo,.account-sidebar h2{display:none}
  .account-sidebar{display:grid;grid-template-columns:1fr auto;gap:12px;padding:14px 16px}
  .account-sidebar nav{grid-column:1/-1;grid-row:2;flex-direction:row;overflow:auto;gap:4px;padding-bottom:0}
  .account-sidebar nav a{white-space:nowrap;min-height:40px}
  .back,.logout-link{border:0;padding:0;margin:0}
  .account-main{margin:24px auto;width:calc(100% - 32px)}
  .identity{padding:20px 0;flex-wrap:wrap;min-height:0}
  .identity>span{margin:0 0 0 auto;min-width:auto}
  .account-main header{min-height:0}
}
@media(max-width:600px){
  .account-main :deep(.account-row),.account-main :deep(.account-field label),.avatar-fields .account-row{grid-template-columns:minmax(0,1fr);gap:8px;padding:12px 0}
  .default-avatar{width:58px}
  .identity>span{margin-left:0}
  .account-main :deep(.account-actions){margin-top:22px}
}
</style>
