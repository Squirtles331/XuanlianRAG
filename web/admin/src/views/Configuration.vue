<script setup lang="ts">
defineOptions({ name: 'AdminConfiguration' })
import { computed, ref } from 'vue'
import { useAdmin } from '@/stores/admin'
import ImageEditor from './content/ImageEditor.vue'
import BrandIcon from '@/components/BrandIcon.vue'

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
const disabled = computed(() => !admin.canEdit('settings') || admin.stale || admin.busy)
const tab = ref('base')
async function restore(section: 'security' | 'branding' | 'settings') {
  if (admin.stale || admin.busy || (section === 'security' ? !admin.view.admin : !admin.canAction(section + '.reset'))) return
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
          <a-form :model="settings" class="settings" layout="vertical" :disabled="disabled || !admin.canAction('settings.edit')">
            <a-form-item label="系统名称" required><a-input v-model="settings.title" :max-length="48" show-word-limit/></a-form-item>
            <a-form-item label="版权信息"><a-input v-model="settings.copyright" :max-length="100" show-word-limit/></a-form-item>
            <a-form-item label="默认每页条数"><a-radio-group v-model="settings.pageSize" :options="[10,20,50].map(value=>({value,label:value+' 条'}))"/></a-form-item>
          </a-form>
          <div class="toolbar">
              <a-button v-if="admin.canAction('settings.edit')" type="primary" :disabled="disabled || !settings.title.trim()" @click="admin.write('/settings','PUT',{ ...settings,title:settings.title.trim(),copyright:settings.copyright.trim() },'已保存系统配置')">保存配置</a-button>
              <a-popconfirm v-if="admin.canAction('settings.reset')" content="确认恢复默认站点配置？" @ok="restore('settings')"><a-button :disabled="disabled">恢复默认</a-button></a-popconfirm>
          </div>
        </a-tab-pane>
        <a-tab-pane key="theme" title="站点外观">
          <a-form :model="branding" class="settings" layout="vertical" :disabled="disabled || !admin.canAction('branding.edit')">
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
            <a-button v-if="admin.canAction('branding.edit')" type="primary" :disabled="disabled" @click="admin.write('/branding','PUT',branding,'已保存外观')">保存外观</a-button>
            <a-popconfirm v-if="admin.canAction('branding.reset')" content="确认恢复默认外观？" @ok="restore('branding')"><a-button :disabled="disabled">恢复默认外观</a-button></a-popconfirm>
          </div>
          <a-divider />
          <h3>自定义图片</h3>
          <ImageEditor kind="logo" />
          <ImageEditor kind="favicon" />
        </a-tab-pane>
      </a-tabs>
    </template>
  </section>
</template>
<style scoped>
.settings{width:min(460px,100%);margin:20px 0 32px 0}
.setting-tabs{margin-top:13px}
.arco-input-number{width:220px}
h3{font-size:15px;margin:0 0 20px}
.brand-icon{vertical-align:middle;width:26px;margin-right:6px}
</style>
