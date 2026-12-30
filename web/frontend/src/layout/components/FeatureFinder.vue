<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Dialog, DialogPanel, DialogTitle } from '@headlessui/vue'
import { useRouter } from 'vue-router'
import { modules, productPages } from '@/config/workbench'

const open = defineModel<boolean>({ required: true })
const props = defineProps<{ domain: string }>()
const router = useRouter()
const search = ref('')
const group = ref('')
const input = ref<HTMLInputElement>()
const results = computed(() => productPages.filter(page =>
  !['guest','login'].includes(page.kind) && (!group.value || page.domain === group.value)
  && (page.moduleName + page.title + page.fields.join('')).includes(search.value.trim())))
watch(open, value => { if (value) { group.value = props.domain; search.value = '' } })
function go(path: string) {
  open.value = false
  void router.push(path)
}
</script>

<template>
  <Dialog :open="open" :initial-focus="input" @close="open = false">
    <div class="finder-mask" aria-hidden="true"></div>
    <div class="finder-stage">
      <DialogPanel class="finder-panel">
        <header><DialogTitle>全部功能</DialogTitle><button @click="open = false">关闭</button></header>
        <form @submit.prevent="results.length && go(results[0].path)">
          <input ref="input" v-model="search" type="search" aria-label="查找功能" placeholder="搜索功能或字段" maxlength="80">
          <select v-model="group" aria-label="筛选功能模块">
            <option value="">全部模块</option>
            <option v-for="item in modules" :key="item.domain" :value="item.domain">{{ item.moduleName }}</option>
          </select>
        </form>
        <div class="finder-pages">
          <p v-if="!results.length" role="status">没有找到匹配的功能。</p>
          <button v-for="page in results" :key="page.path" :aria-current="page.path === $route.path ? 'page' : undefined"
            @click="go(page.path)"><small>{{ page.moduleName }}</small>{{ page.title }}</button>
        </div>
      </DialogPanel>
    </div>
  </Dialog>
</template>
<style scoped>
.finder-mask,.finder-stage{position:fixed;inset:0;z-index:30}
.finder-mask{background:#08192e55}
.finder-stage{display:grid;place-items:center;padding:16px}
.finder-panel{display:flex;flex-direction:column;width:min(940px,100%);max-height:86dvh;min-width:0;padding:clamp(16px,3vw,34px);background:var(--surface);border-radius:18px;box-shadow:0 24px 60px #09192b30}
header,form{display:flex;align-items:center;gap:12px;margin-bottom:18px}
header{justify-content:space-between}h2{margin:0}
input,select{min-width:0}input{flex:1}select{max-width:44%}
.finder-pages{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,225px),1fr));gap:12px;overflow:auto;padding:4px}
.finder-pages button{align-items:start;flex-direction:column;text-align:left;padding:16px;gap:3px;overflow-wrap:anywhere}
small{color:var(--muted);font-weight:400}
[aria-current]{background:var(--accent-bg);border-color:var(--brand)}
</style>
