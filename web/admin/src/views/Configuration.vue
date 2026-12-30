<script setup lang="ts">
defineOptions({ name: 'AdminConfiguration' })
import { computed, ref } from 'vue'
import { useAdmin } from '@/stores/admin'
import BrandIcon from '@/components/BrandIcon.vue'
import ImageControls from '@/components/ImageControls.vue'

defineProps<{ page:string }>()
const admin = useAdmin()
const settings = ref({ ...admin.view.settings })
const branding = ref({ ...admin.view.branding })
const policy = ref({ ...admin.view.security })
const fields = [
  {id:'idleMinutes',label:'空闲时限（分钟）',min:1,max:480},
  {id:'sessionMinutes',label:'会话总时长（分钟）',min:5,max:480},
  {id:'maxSessions',label:'每人并发会话数',min:1,max:10},
  // 匿名登录保护由平台统一管理，租户只编辑本空间的会话限制。
  ...(admin.view.tenant ? [] : [
    {id:'failureLimit',label:'连续失败次数',min:3,max:10},
    {id:'lockSeconds',label:'暂停登录时长（秒）',min:10,max:300},
  ]),
]
const valid = computed(() => policy.value.idleMinutes <= policy.value.sessionMinutes && fields.every(({id,min,max}) =>
  Number.isInteger(policy.value[id]) && policy.value[id] >= min && policy.value[id] <= max))
const disabled = computed(() => admin.stale || admin.busy)
const allowed = (action: string) => admin.canEdit('settings') && admin.view.actions.includes(action)
const pictures = [{ kind: 'logo', title: '站点标志' }, { kind: 'favicon', title: '浏览器图标' }] as const
const tab = ref('base')
async function restore(section: 'security' | 'branding' | 'settings') {
  if (disabled.value || (section === 'security' ? !admin.view.admin : !allowed(section + '.reset'))) return
  if (!await admin.write('/'+section,'DELETE',undefined,'已恢复默认配置')) return
  if (section === 'settings') settings.value = { ...admin.view.settings }
  else if (section === 'branding') branding.value = { ...admin.view.branding }
  else policy.value = { ...admin.view.security }
}
</script>
<template>
  <section class="panel">
    <template v-if="page==='security' && admin.view.admin">
      <h2 class="panel-title">登录安全</h2>
      <a-form :model="policy" layout="vertical" class="settings">
        <template v-for="(field,i) in fields" :key="field.id">
          <h3 v-if="i===0 || i===3">{{ i===0?'会话有效期':'登录失败保护' }}</h3>
          <a-form-item :label="field.label">
            <a-input-number v-model="policy[field.id]" :min="field.min" :max="field.max" :precision="0" mode="button" />
            <template #extra>可设置 {{ field.min }} 至 {{ field.max }}</template>
          </a-form-item>
        </template>
        <a-alert v-if="!valid" type="warning">请检查各项范围，空闲时限不能超过会话总时长。</a-alert>
        <div class="toolbar">
          <a-button type="primary" :disabled="!valid || admin.busy || admin.stale" @click="admin.write('/security','PUT',policy,'已保存登录策略')">保存策略</a-button>
          <a-popconfirm content="超过默认限制的会话会立即下线，确认恢复？" @ok="restore('security')"><a-button :disabled="admin.busy || admin.stale">恢复默认策略</a-button></a-popconfirm>
        </div>
      </a-form>
    </template>
    <template v-else>
      <h2 class="panel-title">系统配置</h2>
      <a-tabs v-model:active-key="tab" class="setting-tabs">
        <a-tab-pane key="base" title="基本配置">
          <a-form :model="settings" class="settings" layout="vertical" :disabled="disabled || !allowed('settings.edit')">
            <a-form-item label="系统名称" required><a-input v-model="settings.title" :max-length="48" show-word-limit/></a-form-item>
            <a-form-item label="版权信息"><a-input v-model="settings.copyright" :max-length="100" show-word-limit/></a-form-item>
            <a-form-item label="默认每页条数"><a-radio-group v-model="settings.pageSize" :options="[10,20,50].map(value=>({value,label:value+' 条'}))"/></a-form-item>
          </a-form>
          <div class="toolbar">
              <a-button v-if="allowed('settings.edit')" type="primary" :disabled="disabled || !settings.title.trim()" @click="admin.write('/settings','PUT',{ ...settings,title:settings.title.trim(),copyright:settings.copyright.trim() },'已保存系统配置')">保存配置</a-button>
              <a-popconfirm v-if="allowed('settings.reset')" content="确认恢复默认站点配置？" @ok="restore('settings')"><a-button :disabled="disabled">恢复默认</a-button></a-popconfirm>
          </div>
        </a-tab-pane>
        <a-tab-pane key="theme" title="站点外观">
          <a-form :model="branding" class="settings" layout="vertical" :disabled="disabled || !allowed('branding.edit')">
            <a-form-item label="站点标志">
              <a-radio-group v-model="branding.logo">
                <a-radio v-for="(label,id) in {layers:'层叠',book:'书本',cube:'方块'}" :key="id" :value="id"><BrandIcon :logo="id"/>{{ label }}</a-radio>
              </a-radio-group>
            </a-form-item>
            <a-form-item label="主题颜色">
              <a-radio-group v-model="branding.theme" :options="[{value:'blue',label:'科技蓝'},{value:'green',label:'松石绿'},{value:'purple',label:'星云紫'}]"/>
            </a-form-item>
          </a-form>
          <div class="toolbar">
            <a-button v-if="allowed('branding.edit')" type="primary" :disabled="disabled" @click="admin.write('/branding','PUT',branding,'已保存外观')">保存外观</a-button>
            <a-popconfirm v-if="allowed('branding.reset')" content="恢复内置标志和主题颜色？自定义图片仍保留。" @ok="restore('branding')">
              <a-button :disabled="disabled">恢复默认外观</a-button>
            </a-popconfirm>
          </div>
          <a-divider />
          <h3>自定义图片</h3>
          <p class="muted">上传后优先显示自定义图片。移除后，使用当前内置标志。</p>
          <div v-for="{ kind, title } in pictures" :key="kind" class="picture">
            <img v-if="admin.view.images[kind]" :src="'data:image/png;base64,' + admin.view.images[kind]" :alt="title" />
            <BrandIcon v-else :logo="admin.view.branding.logo" />
            <div>
              <strong>{{ title }}</strong>
              <div class="muted">{{ admin.view.images[kind] ? '自定义' : '内置图标' }}</div>
            </div>
            <ImageControls :kind="kind" />
          </div>
        </a-tab-pane>
      </a-tabs>
    </template>
  </section>
</template>
<style scoped>
.settings{width:min(460px,100%);margin:20px 0 10px 0}
.picture{display:flex;align-items:center;flex-wrap:wrap;gap:10px 18px;padding-block:14px;max-width:650px}
.picture+.picture{border-top:1px solid var(--color-border-2)}
.picture>div:first-of-type{margin-right:auto}
.picture img,.picture .brand-icon{width:44px;height:44px;margin:0;object-fit:contain}
.setting-tabs{margin-top:13px}
.arco-input-number{width:220px}
h3{font-size:15px;margin:0 0 20px}
.brand-icon{vertical-align:middle;width:26px;margin-right:6px}
</style>
