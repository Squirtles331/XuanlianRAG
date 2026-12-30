<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Message } from '@arco-design/web-vue'
import { useAdmin } from '@/stores/admin'
import { groups, visiblePages, type PageId } from '@/router/pages'
import BrandIcon from '@/components/BrandIcon.vue'

const admin = useAdmin()
const router = useRouter()
const route = useRoute()
const allowed = computed(() => visiblePages(admin.view))
const sections = computed(() => groups.map(group => ({
  ...group, items: allowed.value.filter(([key]) => group.pages.some(([id]) => key === id)),
})).filter(group => group.items.length))
const current = computed(() => route.name as PageId)
const section = computed(() => sections.value.find(group => group.items.some(([id]) => id === current.value)) || sections.value[0])
const title = computed(() => admin.view.settings.title === '工业知识库' ? '玄链知库' : admin.view.settings.title)
const display = computed(() => admin.view.profile.nickname || admin.view.displayName)
const tabs = ref<PageId[]>(['home'])
const dark = ref(false)
const collapsed = ref(false)
const drawer = ref(false)
const media = window.matchMedia('(max-width: 980px)')
const compact = ref(media.matches)
const showing = ref(true)
const popup = computed(() => admin.view.notices?.inbox.find(row => row.popup && !row.read))
function resize() { compact.value = media.matches; drawer.value = false }
onMounted(() => media.addEventListener('change', resize))
onBeforeUnmount(() => {
  media.removeEventListener('change', resize)
  document.body.removeAttribute('arco-theme')
  delete document.body.dataset.palette
  document.querySelector('#site-icon')?.remove()
})
function go(name: string) {
  drawer.value = false
  if (!admin.busy && name !== current.value) void router.push({ name })
}
function removeTab(id: PageId) {
  if (admin.busy || id === 'home') return
  const index = tabs.value.indexOf(id)
  const previous = tabs.value[index-1] || 'home'
  if (id === current.value) go(previous)
  tabs.value = tabs.value.filter(key => key !== id)
}
function pageName(id: string) {
  const page = allowed.value.find(row => row[0] === id)
  if (!page) return ''
  return (!admin.view.admin && admin.view.menus.find(row => row.enabled && row.target === id)?.name) || page[1]
}
watch([current, allowed], () => {
  if (!admin.loggedIn) return
  tabs.value = tabs.value.filter(key => allowed.value.some(([id]) => id === key))
  if (!tabs.value.includes(current.value) && pageName(current.value)) tabs.value.push(current.value)
  document.title = pageName(current.value) + ' · ' + title.value
  void nextTick(() => document.querySelector('.tabs .active')?.scrollIntoView({block:'nearest',inline:'nearest'}))
}, { immediate: true })
watch([dark, () => admin.view.branding, () => admin.view.images.favicon], () => {
  document.body.setAttribute('arco-theme', dark.value ? 'dark' : 'light')
  document.body.dataset.palette = admin.view.branding.theme
  void nextTick(() => {
    const svg = document.querySelector('.brand-mark')
    if (!svg || !admin.loggedIn) return
    const link = document.querySelector<HTMLLinkElement>('#site-icon') || document.createElement('link')
    link.id = 'site-icon'
    link.rel = 'icon'
    const copy = svg.cloneNode(true) as SVGElement
    copy.removeAttribute('style')
    copy.setAttribute('xmlns', 'http://www.w3.org/2000/svg')
    copy.setAttribute('color', getComputedStyle(svg).color)
    link.href = admin.view.images.favicon ? 'data:image/png;base64,' + admin.view.images.favicon
      : 'data:image/svg+xml,' + encodeURIComponent(copy.outerHTML)
    document.head.append(link)
  })
}, {immediate: true})
async function fullscreen() {
  try {
    if (document.fullscreenElement) await document.exitFullscreen()
    else await document.documentElement.requestFullscreen()
  } catch { Message.warning('浏览器当前无法切换全屏') }
}
</script>
<template>
  <div class="shell" :class="{mini:collapsed && !compact}">
    <div v-if="compact && drawer" class="mask" @click="drawer=false" />
    <aside v-show="!compact || drawer" :class="{mobile:compact}" @keydown.esc="drawer=false">
      <div class="brand">
        <img v-if="admin.view.images.logo" :src="'data:image/png;base64,' + admin.view.images.logo" alt="站点标志" />
        <BrandIcon v-show="!admin.view.images.logo" class="brand-mark" :logo="admin.view.branding.logo"/>
        <b :title="title">{{ title }}</b>
      </div>
      <nav aria-label="页面导航">
        <template v-for="group in compact ? sections : [section]" :key="group.label">
          <div class="group-title">{{ group.label }}</div>
          <button v-for="[key,,icon] in group.items" :key="key" :class="{active: current===key}" :title="pageName(key)" @click="go(key)">
            <component :is="'icon-'+icon" /><span>{{ pageName(key) }}</span>
            <a-badge v-if="key==='inbox' && admin.view.notices" :count="admin.view.notices.unread" />
          </button>
        </template>
      </nav>
      <div class="role"><icon-safe /><span>{{ admin.view.tenant?.name || (admin.view.admin?'系统管理员':'授权成员') }}</span></div>
    </aside>
    <div class="workspace">
      <header>
        <button aria-label="切换菜单" @click="compact ? drawer=!drawer : collapsed=!collapsed"><icon-menu-unfold v-if="collapsed"/><icon-menu-fold v-else/></button>
        <strong v-if="compact" class="mobile-title">{{ pageName(current) }}</strong>
        <div v-else class="categories">
          <button v-for="group in sections" :key="group.label" :class="{active:group.label===section.label}" @click="go(group.items[0][0])">
            <component :is="'icon-'+group.icon" />{{ group.label }}
          </button>
        </div>
        <div class="spacer"/>
        <a class="api-docs" href="/swagger-ui/index.html" target="_blank" rel="noopener noreferrer" title="接口文档" aria-label="接口文档（新窗口）">
          <icon-book />
        </a>
        <button title="刷新" aria-label="刷新当前页面" :disabled="admin.busy" @click="admin.refresh"><icon-refresh :spin="admin.busy"/></button>
        <button v-if="!compact" title="全屏" aria-label="切换全屏" @click="fullscreen"><icon-fullscreen/></button>
        <button title="主题切换" aria-label="切换主题" @click="dark=!dark"><icon-sun v-if="dark"/><icon-moon v-else/></button>
        <button v-if="admin.view.notices" title="消息中心" aria-label="消息中心" @click="go('inbox')"><a-badge :count="admin.view.notices.unread" dot><icon-notification /></a-badge></button>
        <a-dropdown trigger="click" position="br">
          <button class="account" aria-label="账号菜单">
            <a-avatar :key="admin.view.images.avatar ? 'image' : 'text'" :size="30" :class="'avatar-'+admin.view.profile.avatar">
              <img v-if="admin.view.images.avatar" :src="'data:image/png;base64,' + admin.view.images.avatar" alt="" />
              <span v-else>{{ Array.from(display)[0] }}</span>
            </a-avatar>
            <span v-if="!compact" class="username">{{ display }}</span><icon-down v-if="!compact" />
          </button>
          <template #content>
            <a-doption @click="go('profile')"><template #icon><icon-user/></template>个人中心</a-doption>
            <a-doption @click="admin.logout"><template #icon><icon-export/></template>退出登录</a-doption>
          </template>
        </a-dropdown>
      </header>
      <div class="tabs" aria-label="打开的页面">
        <div v-for="key in tabs" :key="key" :class="{active:current===key}">
          <button @click="go(key)"><icon-home v-if="key==='home'"/>{{ pageName(key) }}</button>
          <button v-if="key!=='home'" :aria-label="'关闭'+pageName(key)" @click="removeTab(key)"><icon-close/></button>
        </div>
      </div>
      <main :key="current" :data-page="current">
        <a-alert v-if="admin.stale" type="warning" class="conflict">
          {{ admin.error || '数据版本已变化' }} 请重新读取并核对后再保存。
          <template #action><a-button size="small" @click="admin.refresh">放弃更改并刷新</a-button></template>
        </a-alert>
        <RouterView v-if="pageName(current)" :key="current+':'+admin.generation"/>
        <footer v-if="admin.view.settings.copyright">{{ admin.view.settings.copyright }}</footer>
      </main>
    </div>
    <a-modal v-if="popup && showing" visible title="未读公告" ok-text="查看消息" cancel-text="稍后处理"
      @cancel="showing=false" @ok="showing=false;go('inbox')">
      <h3>{{ popup.title }}</h3><p class="announcement">{{ popup.content }}</p>
    </a-modal>
  </div>
</template>

<style scoped>
.shell{height:100dvh;display:flex;--rail:216px;--primary:rgb(var(--primary-6))}
button{display:inline-flex;align-items:center;justify-content:center;gap:8px;padding:0 9px;border:0;background:transparent;color:var(--color-text-2);font:inherit;cursor:pointer;border-radius:5px;white-space:nowrap}
button:hover{color:var(--primary);background:var(--color-fill-2)}
button:disabled{cursor:wait}
aside{display:flex;flex-direction:column;width:var(--rail);flex:none;background:var(--color-bg-1);border-right:1px solid var(--color-border-2)}
aside.mobile{position:fixed;inset:0 auto 0 0;z-index:21}
.mask{position:fixed;inset:0;z-index:20;background:#09193366}
.brand,.role{display:flex;align-items:center;gap:10px;padding:0 19px;height:56px;flex:none}
.brand b,.username,.mobile-title,nav span{overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.brand img{width:34px;height:34px;border-radius:7px;flex:none}
.api-docs{display:inline-flex;flex:none;align-items:center;justify-content:center;height:34px;width:34px;border-radius:5px;color:var(--color-text-2)}
.api-docs:hover,.api-docs:focus-visible{background:var(--color-fill-2);color:var(--primary)}
.brand b{font-size:19px;color:var(--color-text-1)}
.role{color:var(--color-text-3);font-size:13px;border-top:1px solid var(--color-border-1)}
nav{flex:1;overflow:auto;padding:6px 10px}
.group-title{padding:14px 13px 10px;font-size:12px;color:var(--color-text-3)}
nav button{width:100%;justify-content:flex-start;height:44px;padding:0 14px;gap:12px;margin:2px 0}
nav button.active,.tabs .active{background:var(--color-primary-light-1);color:var(--primary);font-weight:500}
nav button .arco-badge{margin-left:auto}
.mini{--rail:68px}
.mini :is(.brand,.role,nav button){padding:0;justify-content:center}
.mini :is(.brand b,.role span,nav span,.group-title,nav .arco-badge){display:none}
.workspace{display:flex;flex:1;min-width:0;flex-direction:column}
header,.categories,.tabs,.tabs>div{display:flex;align-items:center}
header{height:56px;flex:none;padding:0 16px;background:var(--color-bg-1);gap:4px;border-bottom:1px solid var(--color-border-2)}
header button{height:34px}
.categories{align-self:stretch;margin-left:8px;gap:4px;overflow-x:auto}
.categories button{height:100%;padding:0 13px;border-radius:0;position:relative}
.categories .active{color:var(--primary);font-weight:600}
.categories .active:after{content:'';position:absolute;bottom:0;left:9px;right:9px;height:3px;background:currentColor}
header .arco-icon,nav .arco-icon,.role .arco-icon{font-size:18px;flex:none}
header .account{padding:0 2px 0 8px}
.account .arco-icon{font-size:11px}
.username{max-width:100px}
.tabs{flex:none;gap:8px;height:42px;overflow-x:auto;scrollbar-width:none;background:var(--color-bg-1);padding:0 14px;border-bottom:1px solid var(--color-border-2)}
.tabs>div{background:var(--color-fill-2);border-radius:5px}
.tabs button{height:28px;font-size:13px;color:inherit}
.tabs button+button{padding:0 7px 0 3px;font-size:11px}
main{flex:1;overflow:auto;padding:14px}
.conflict{margin-bottom:14px}
footer{font-size:12px;color:var(--color-text-3);margin-top:22px;text-align:center}
.announcement{white-space:pre-wrap;overflow-wrap:anywhere}
@media(max-width:1250px){.categories button{padding:0 9px}.categories .arco-icon,.username{display:none}header{padding:0 9px;gap:0}}
@media(max-width:700px){main{padding:10px}header button{padding:0 7px}.mobile-title{margin-left:6px}}
</style>
