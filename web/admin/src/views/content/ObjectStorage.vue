<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useAdmin } from '@/stores/admin'
import { objectPath, type ObjectStore } from '../tenant'

const admin = useAdmin()
const saved = computed(()=>admin.view.objectStore)
const empty = ():ObjectStore=>({endpoint:'',region:'',bucket:'',prefix:'',pathStyle:false,accessKeyRef:'',secretRef:''})
const form = ref(empty())
const preview = computed(()=>objectPath(form.value))
const ready=computed(()=>!!preview.value && /^[a-z0-9](?:[a-z0-9-]{0,46}[a-z0-9])?$/.test(form.value.region)
  && [form.value.accessKeyRef,form.value.secretRef].every(key=>/^KB_S3_[A-Z][A-Z0-9_]{0,57}$/.test(key))
  && form.value.accessKeyRef!==form.value.secretRef)
watch(saved,data=>{form.value=data?{...data}:empty()},{immediate:true})
function save() {
  if(ready.value) void admin.write('/objectStore','PUT',{...form.value},'已保存对象存储配置')
}
async function download(){
  if (!await admin.refresh() || !saved.value) return
  const {endpoint,region,bucket,prefix,pathStyle}=saved.value
  const file=new Blob([JSON.stringify({endpoint,region,bucket,prefix,pathStyle},null,2)],{type:'application/json'})
  const link=document.createElement('a')
  link.href=URL.createObjectURL(file)
  link.download='s3-settings.json'
  link.click()
  setTimeout(()=>URL.revokeObjectURL(link.href),1000)
}
</script>
<template>
  <a-divider/>
  <div class="toolbar"><h2 class="panel-title">S3 兼容存储</h2><a-tag :color="saved?'green':'gray'">{{ saved?'已配置':'未配置' }}</a-tag></div>
  <a-alert>只保存参数和凭据引用名，文件仍保存在本机。请勿输入真实密钥。下载的配置不含凭据引用。</a-alert>
  <a-form :model="form" layout="vertical" class="object-form" @submit-success="save">
    <a-form-item label="服务地址" required><a-input v-model.trim="form.endpoint" placeholder="https://s3.example.com" aria-label="服务地址"/></a-form-item>
    <a-form-item label="区域" required><a-input v-model.trim="form.region" placeholder="cn-test-1" aria-label="区域"/></a-form-item>
    <a-form-item label="存储桶" required><a-input v-model.trim="form.bucket" placeholder="kb-assets" aria-label="存储桶"/></a-form-item>
    <a-form-item label="目录前缀"><a-input v-model.trim="form.prefix" placeholder="assets/files" aria-label="目录前缀"/></a-form-item>
    <a-form-item label="访问标识引用名" required><a-input v-model.trim="form.accessKeyRef" aria-label="访问标识引用名" placeholder="KB_S3_ACCESS_ID"/></a-form-item>
    <a-form-item label="密钥引用名" required><a-input v-model.trim="form.secretRef" aria-label="密钥引用名" placeholder="KB_S3_ACCESS_SECRET"/></a-form-item>
    <a-checkbox v-model="form.pathStyle">使用路径式地址</a-checkbox>
    <span class="muted object-path">{{ preview || '填写 HTTPS 域名、存储桶和有效目录后预览地址' }}</span>
    <a-space wrap class="object-buttons">
      <a-button html-type="submit" type="primary" :disabled="admin.stale || admin.busy || !ready">保存对象存储配置</a-button>
      <a-button :disabled="admin.stale || admin.busy || !saved" @click="download">下载配置</a-button>
      <a-popconfirm content="确认清除已保存的 S3 兼容参数？" @ok="admin.write('/objectStore','DELETE',undefined,'已清除配置')">
        <a-button status="danger" :disabled="admin.stale || admin.busy || !saved">清除配置</a-button>
      </a-popconfirm>
    </a-space>
  </a-form>
</template>
<style scoped>
.object-form { display:grid; grid-template-columns: repeat(auto-fit,minmax(min(100%,290px),1fr)); column-gap:24px; max-width:850px; align-items:center }
.object-path { overflow-wrap:anywhere }
.object-buttons { grid-column:1/-1; margin-top:16px }
</style>
