<script setup lang="ts">
defineOptions({ name: 'AdminDashboard' })
import { computed } from 'vue'
import { useAdmin } from '@/stores/admin'
import { visiblePages, type PageId } from '@/router/pages'
import KnowledgeArt from '@/components/KnowledgeArt.vue'

const admin = useAdmin()
const view = computed(() => admin.view)
const available = computed(() => visiblePages(view.value))
const metrics = computed(() => {
  const { notices, files, monitor, users, grantedRoles, department, admin } = view.value
  const items: {key: PageId; title: string; value: number; hint: string; icon: string}[] = []
  if (notices) items.push({ key:'inbox', title:'未读消息', value:notices.unread, hint:'共 ' + notices.inbox.length + ' 条站内消息', icon:'notification' })
  if (files) items.push({ key:'files', title:'个人文件', value:files.fileCount, hint:'已用 ' + Math.ceil(files.usedBytes/1024) + ' KiB', icon:'folder' })
  if (admin) {
    if (available.value.some(([id]) => id === 'users')) {
      items.push({ key:'users', title:'启用用户', value:users.filter(row => row.enabled).length, hint:'共 ' + users.length + ' 个普通账号', icon:'user-group' })
    }
    items.push({ key:'online', title:'在线会话', value:monitor.sessions.length, hint:new Set(monitor.sessions.map(row => row.actor)).size + ' 名用户在线', icon:'desktop' })
  } else {
    items.push({ key:'profile', title:'生效角色', value:grantedRoles.length, hint:department || '未分配部门', icon:'safe' })
    if (files) items.push({ key:'files', title:'回收站', value:files.trashCount, hint:'可恢复的文件和文件夹',icon:'delete' })
  }
  return items
})
const quick = computed(() => {
  const preferred = ['users','tenants','notices','settings','tasks','generator']
  const options = available.value.filter(([key]) => key !== 'home')
  if (!view.value.admin) return options.slice(0, 6)
  return [...options.filter(([key]) => preferred.includes(key)),
    ...options.filter(([key]) => !preferred.includes(key))].slice(0, 6)
})
const summary = computed(() => {
  const logs = view.value.monitor.logs
  return [['GET','查询'],['POST','新增及登录'],['PUT','修改'],['DELETE','删除及退出']].map(([method,label]) => {
    const rows = logs.filter(row => row.method === method)
    return { label, total:rows.length, ratio:rows.length / Math.max(1,logs.length), errors:rows.filter(row => row.decision !== 'OK').length }
  })
})
const today = new Date().toLocaleDateString('zh-CN',{year:'numeric',month:'long',day:'numeric',weekday:'long'})
</script>
<template>
  <div class="stack">
    <div class="panel welcome">
      <KnowledgeArt />
      <div>
        <h1>欢迎回来，{{ view.profile.nickname || view.displayName }}</h1>
        <div class="muted">{{ today }}　·　{{ view.tenant?.name || (view.admin ? '系统管理员' : view.department || '授权成员') }}</div>
      </div>
    </div>
    <div class="metrics">
      <RouterLink v-for="item in metrics" :key="item.title" :to="{name:item.key}" class="panel metric">
        <div class="glyph"><component :is="'icon-'+item.icon"/></div>
        <div><span>{{ item.title }}</span><strong>{{ item.value }}</strong><small class="muted">{{ item.hint }}</small></div>
      </RouterLink>
    </div>
    <div class="columns" :class="{ single: !view.admin && !view.notices }">
      <div v-if="view.admin || view.notices" class="stack">
        <section v-if="view.admin" class="panel activity">
          <div class="toolbar"><h2 class="panel-title">管理请求分布</h2><div class="spacer"/><a-link @click="$router.push('/analytics')">数据分析</a-link><a-link @click="$router.push('/logs')">查看日志 <icon-right/></a-link></div>
          <p class="muted">本次运行 · 最近 {{ view.monitor.logs.length }} 条请求</p>
          <div v-for="(row,i) in summary" :key="row.label" class="bar">
            <span>{{ row.label }}</span><a-progress :percent="row.ratio" :show-text="false" :stroke-width="10" :color="['#246aff','#18b68c','#805be3','#ff9944'][i]" />
            <span>{{ row.total }} 次</span><span :class="row.errors?'failed':'muted'">{{ row.errors }} 次失败</span>
          </div>
        </section>
        <section v-if="view.notices" class="panel">
          <div class="toolbar"><h2 class="panel-title">最新消息</h2><div class="spacer"/><a-link @click="$router.push('/inbox')">全部消息 <icon-right/></a-link></div>
          <RouterLink v-for="row in view.notices.inbox.slice(0,5)" :key="row.id" class="news" to="/inbox">
            <a-tag v-if="row.pinned" color="orange">置顶</a-tag><a-badge v-if="!row.read" status="processing"/><span>{{ row.title }}</span><time>{{ new Date(row.publishAt).toLocaleDateString('zh-CN') }}</time>
          </RouterLink>
          <a-empty v-if="!view.notices.inbox.length" description="暂无消息" />
        </section>
      </div>
      <div class="stack">
        <section class="panel">
          <h2 class="panel-title">快捷入口</h2>
          <div class="shortcuts"><RouterLink v-for="[key,label,icon] in quick" :key="key" :to="{name:key}"><component :is="'icon-'+icon"/>{{ label }}</RouterLink></div>
        </section>
        <section v-if="view.files" class="panel">
          <div class="toolbar"><h2 class="panel-title">个人存储</h2><div class="spacer"/><a-link @click="$router.push('/files')">文件管理 <icon-right/></a-link></div>
          <p>{{ Math.ceil(view.files.usedBytes/1024) }} KiB <span class="muted">/ {{ view.files.quotaBytes/1024 }} KiB</span></p>
          <a-progress :percent="Math.min(1, view.files.usedBytes/Math.max(1,view.files.quotaBytes))" />
          <p class="muted">{{ view.files.folderCount }} 个文件夹 · 回收站 {{ view.files.trashCount }} 项</p>
        </section>
      </div>
    </div>
  </div>
</template>
<style scoped>
a{text-decoration:none;color:var(--color-text-1)}
.welcome{position:relative;overflow:hidden;display:flex;align-items:center;padding:26px 28px;min-height:130px;background:linear-gradient(115deg,var(--color-bg-1) 40%,var(--color-primary-light-1))}
.welcome>div{max-width:70%;overflow-wrap:anywhere}
.welcome svg{position:absolute;width:264px;right:6%;top:-23px}
h1{margin:0 0 10px;font-size:23px;font-weight:600}
.metrics,.columns,.shortcuts{display:grid;gap:14px;grid-template-columns:repeat(4,minmax(0,1fr))}
.metric{display:flex;align-items:center;gap:20px;padding:21px 8%}
.metric:hover,.shortcuts a:hover{color:rgb(var(--primary-6));box-shadow:0 3px 12px #16285b0c}
.glyph,.shortcuts .arco-icon{display:grid;place-items:center;background:rgb(var(--blue-1));color:rgb(var(--blue-6));border-radius:15px;width:54px;height:54px;flex:none;font-size:27px}
.metric:nth-child(2) .glyph,.shortcuts a:nth-child(2n) svg{background:rgb(var(--green-1));color:rgb(var(--green-6))}
.metric:nth-child(3) .glyph,.shortcuts a:nth-child(3n) svg{background:rgb(var(--purple-1));color:rgb(var(--purple-6))}
.metric:nth-child(4) .glyph{background:rgb(var(--orange-1));color:rgb(var(--orange-6))}
strong{display:block;font-size:30px;line-height:1.4}
small{font-size:12px}
.columns{grid-template-columns:minmax(0,1.8fr) minmax(300px,1fr)}
.columns.single{grid-template-columns:minmax(0,1fr)}
.columns section{padding:20px}
.shortcuts{grid-template-columns:repeat(3,1fr);margin-top:18px}
.shortcuts a{display:flex;flex-direction:column;align-items:center;gap:8px;font-size:13px}
.shortcuts .arco-icon{padding:10px;width:42px;height:42px;border-radius:10px}
.bar{display:grid;grid-template-columns:78px 1fr 54px 72px;gap:12px;align-items:center;text-align:right;margin:22px 0}
.bar>span:first-child{text-align:left}
.failed{color:rgb(var(--red-6))}
.news{display:flex;align-items:center;gap:10px;padding:14px 0;border-bottom:1px solid var(--color-border-1)}
.news>span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
time{margin-left:auto;color:var(--color-text-3);font-size:12px}
@media(max-width:1120px){.metric{gap:12px}.glyph{width:38px;height:38px;font-size:20px}.columns{grid-template-columns:minmax(0,1fr) 290px}}
@media(max-width:820px){.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.columns{grid-template-columns:minmax(0,1fr)}.welcome svg{right:0;width:200px;top:0}}
@media(max-width:580px){.welcome{padding:18px;min-height:100px}.welcome svg,.glyph{display:none}.welcome>div{max-width:100%}h1{font-size:19px}.bar{grid-template-columns:70px 1fr 38px 58px;gap:6px;font-size:12px}.metric{padding:13px 15px}}
</style>
