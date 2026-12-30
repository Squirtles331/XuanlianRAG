<script setup lang="ts">
import { computed, ref } from 'vue'
import { useWorkspace } from '@/stores/modules/workspace'
import { useDrafts } from '@/stores/modules/drafts'

const workspace = useWorkspace()
const drafts = useDrafts()
const help = ref(false)
const active = computed(() => workspace.authenticated && !workspace.accessBlocked)
const local = computed(() => [
  drafts.recent.length + ' 份草稿', drafts.documents.length + ' 个附件条目',
  drafts.material && '材料内容', drafts.workflow && '工作流内容',
].filter(Boolean).join('、'))
</script>

<template>
  <div class="session-panel v3-split">
    <section class="session-main">
      <div class="session-warning">
        <strong>{{ active ? '退出提示' : '访问受限' }}</strong>
        <h2>{{ active ? '退出后需要重新登录' : '请重新登录' }}</h2>
        <p>{{ active ? '当前浏览器已登录。退出将清除本次登录中的草稿和附件清单。' : '当前身份不可用。完成身份验证后可重新选择知识库。' }}</p>
      </div>
      <h3>处理记录</h3>
      <div class="session-row">
        <div><strong>身份凭据</strong><p>访问资源时由企业服务重新核验权限</p></div>
        <span :class="active ? 'success' : 'warning'">{{ active ? '已登录' : '需验证' }}</span>
      </div>
      <div class="session-row">
        <div><strong>本机数据</strong><p>{{ active ? local : '当前会话不可用' }}</p></div>
        <span class="info">{{ active ? '仅本次会话' : '已隐藏' }}</span>
      </div>
      <div class="session-row">
        <div><strong>消息订阅</strong><p>本页未接收实时任务通知</p></div>
        <RouterLink class="info" to="/workspace/account/notifications">通知偏好</RouterLink>
      </div>
      <div class="session-row">
        <div><strong>后台任务</strong><p>如有已提交的任务，请核对实际执行状态。</p></div>
        <RouterLink class="warning" to="/workspace/tasks/queue">任务中心</RouterLink>
      </div>
    </section>
    <aside class="session-aside">
      <h2>安全退出</h2>
      <dl>
        <dt>访问状态</dt><dd>{{ active ? '本机已登录' : '当前身份不可用' }}</dd>
        <dt>项目数据</dt><dd>{{ active ? '按当前权限访问' : '已隐藏' }}</dd>
        <dt>下一步</dt><dd>{{ active ? '核对本机草稿，确认是否退出' : '重新进行企业登录' }}</dd>
      </dl>
      <p class="session-warning" role="status">{{ help
        ? '退出前请先处理本机草稿。再次访问时，请使用企业凭据登录，并在授权目录选择知识库。'
        : '退出登录不会自动取消已接收的后台任务。请勿重复提交。' }}</p>
      <div class="session-actions">
        <button :aria-pressed="help" @click="help = !help">{{ help ? '收起帮助' : '查看帮助' }}</button>
        <RouterLink v-if="active" class="button primary" to="/workspace/account/logout">前往退出确认</RouterLink>
        <button v-else class="primary" @click="workspace.logout()">返回企业登录</button>
      </div>
    </aside>
  </div>
</template>

<style scoped>
.session-panel{--rule:light-dark(#e6e6e6,var(--border));font-size:clamp(16px,.86vw,22px)}
.session-main,.session-aside{min-width:0;padding:clamp(20px,2.5vw,64px) var(--page-gutter)}
.session-panel h2{color:var(--ink);margin:0}
.session-panel p{margin:0}
.session-warning{background:var(--error-bg);color:var(--error);border-radius:16px}
.session-main .session-warning{min-height:clamp(190px,10.51vw,269px);padding:clamp(20px,1.4vw,36px) clamp(20px,1.48vw,38px)}
.session-warning strong,.session-row> :is(a,span){display:grid;place-items:center;min-height:clamp(36px,1.64vw,42px);width:clamp(118px,7.5vw,192px);font-size:clamp(14px,.665vw,17px);border-radius:8px}
.session-warning h2{font-size:clamp(22px,1.25vw,32px);margin:clamp(16px,1.17vw,30px) 0 clamp(14px,1.09vw,28px)}
.session-warning p{color:var(--label);font-size:clamp(15px,.78vw,20px)}
.session-main h3{font-size:clamp(18px,.98vw,25px);margin:clamp(30px,3.125vw,80px) 0 clamp(12px,1.8vw,46px)}
.session-row{display:flex;gap:12px;justify-content:space-between;align-items:center;flex-wrap:wrap;min-height:clamp(90px,5.47vw,140px);margin-bottom:11px;border-bottom:1px solid var(--rule);padding:14px 4px 22px 0}
.session-row p{margin-top:clamp(6px,.72vw,18px);color:var(--muted);font-size:clamp(15px,.74vw,19px)}
.session-aside{background:light-dark(#f6f8fb,var(--bg));border-left:1px solid var(--rule);display:flex;flex-direction:column;padding:clamp(20px,2.42vw,62px) clamp(20px,2.15vw,55px)}
.session-aside h2{border-bottom:1px solid var(--rule);padding-bottom:clamp(22px,1.45vw,37px)}
.session-aside dl{flex:1;margin:clamp(24px,1.76vw,45px) 0 0}
.session-aside dt,.session-actions{font-size:clamp(15px,.7vw,18px)}
.session-aside dt{color:var(--muted)}
.session-aside dd{margin:clamp(8px,.55vw,14px) 0 clamp(30px,2.9vw,74px)}
.session-aside .session-warning{padding:clamp(18px,.94vw,24px);min-height:clamp(96px,5.94vw,152px);font-size:clamp(15px,.74vw,19px)}
.session-actions{display:grid;gap:clamp(12px,.78vw,20px);grid-template-columns:minmax(0,295fr) minmax(0,380fr);border-top:1px solid var(--rule);margin-top:clamp(24px,2.15vw,55px);padding-top:clamp(24px,2.07vw,53px)}
.session-actions>*{min-height:clamp(44px,2.42vw,62px);text-align:center}
@media(max-width:767px){.session-aside{border-left:0}.session-actions{grid-template-columns:1fr}.session-warning strong{display:block;min-height:0}}
</style>
