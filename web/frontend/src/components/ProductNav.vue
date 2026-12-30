<script setup lang="ts">
import { computed } from 'vue'
import navigation from '@/assets/v3/navigation.json'

const props = defineProps<{ current: string; account: string; enabled?: string[] }>()
const emit = defineEmits<{ open: [domain: string] }>()
const icons = import.meta.glob('../assets/v3/B*.svg', { eager: true, query: '?url', import: 'default' })
const modules = computed(() => navigation.items.map(item => ({
  ...item, title:item.name, asset:String(icons['../assets/v3/' + item.id + '.svg']),
  inactive:!!props.enabled && !props.enabled.includes(item.id),
})))
</script>

<template>
  <div class="product-navigation" :data-ardot-node="navigation.component">
    <div class="product-logo"><img src="@/assets/v3/logo.svg" width="34" height="34" alt=""><strong>知库助手</strong></div>
    <button class="new-question" title="新建问答" aria-label="新建问答" @click="emit('open','new')"><b aria-hidden="true">＋</b><span>新建问答</span></button>
    <div class="domains" role="navigation" aria-label="项目导航">
      <template v-for="(item,index) in modules" :key="item.id">
        <h2 v-if="index === 0 || index === 11">{{ index === 0 ? '项目工作区' : '编排与管理' }}</h2>
        <button :class="{ inactive: item.inactive }" :aria-current="item.id === current ? 'page' : undefined"
          :title="item.title + (item.inactive ? '（未接入）' : '')" :aria-label="item.title + (item.inactive ? '（未接入）' : '')"
          @click="emit('open',item.id)">
          <img :src="item.asset" :data-ardot-node="item.icon" width="21" height="21" alt="">
          <span :data-ardot-node="item.label">{{ item.title }}</span>
        </button>
      </template>
    </div>
    <button class="profile" :aria-label="account" :title="account" @click="emit('open','profile')">
      <img src="@/assets/v3/profile.svg" width="21" height="21" alt=""><span>{{ account }}</span>
    </button>
  </div>
</template>

<style scoped>
.product-navigation {height:100%;display:flex;flex-direction:column;background:var(--bg);color:var(--text);font:500 17px/26px "Noto Sans SC","Microsoft YaHei",sans-serif}
.product-logo {height:84px;display:flex;align-items:center;padding:0 24px;gap:14px;flex:none;font-size:22px}
.product-navigation button {display:flex;justify-content:flex-start;align-items:center;width:100%;border:none;border-radius:0;background:transparent;color:inherit;font:inherit;cursor:pointer;position:relative;padding:0 25px;gap:16px;min-height:0}
.product-navigation button:hover,.product-navigation button:focus-visible {background:var(--soft);outline-offset:-3px}
.product-navigation button.new-question {background:light-dark(#000,var(--text));color:var(--surface);width:calc(100% - 34px);margin:0 17px 12px;flex:none;justify-content:center;height:51px;font-size:18px;border-radius:10px}
.new-question b {display:none}
.product-navigation button.new-question:hover {opacity:.85}
.domains {flex:1;overflow:auto;scrollbar-width:thin;padding-bottom:10px}
.domains button {height:55px;color:light-dark(#475465,var(--text))}
.domains button[aria-current] {color:var(--text)}
.domains h2 {color:var(--muted);font-weight:400;font-size:15px;line-height:23px;margin:0;height:67px;padding:35.5px 24px 0}
.domains h2:first-child {height:51.5px;padding-top:19px}
.domains button[aria-current]::before {content:"";position:absolute;left:7px;width:4px;height:27px;background:#2063b3}
.domains button.inactive {color:var(--muted)}
.product-navigation .profile {margin:0 20px 13px;width:calc(100% - 40px);height:59px;border-top:1px solid var(--border);flex:none;padding:5px}
@media (min-width:2560px) and (min-height:1392px) {
  .product-logo {padding-bottom:2px;line-height:33px}
  .product-logo strong {transform:translateY(-2px)}
  .product-navigation .new-question span {transform:translateY(-1px)}
  .domains button[aria-current]::before {height:26px}
  .domains button span {width:194px;text-align:left;flex:none}
  .product-navigation .profile {padding-top:11px;border-color:light-dark(#e6e6e6,var(--border));color:light-dark(#475465,var(--text))}
  .product-navigation .profile span {white-space:pre}
}
@media (min-width:768px) and (max-width:1199px){
  .product-logo strong, .product-navigation button span,.domains h2 {display:none}
  .product-logo,.product-navigation button,.product-navigation .profile {justify-content:center;padding:0}
  .product-navigation .new-question b {display:inline;font-size:24px}
  .product-navigation button.new-question {width:48px;margin:0 auto 8px;height:48px}
}
@media (max-width:767px),(max-height:1050px){
  .product-logo {height:66px}
  .domains button {height:44px}
  .domains h2,.domains h2:first-child {height:40px;padding-top:8px}
  .product-navigation .profile {height:48px;margin-bottom:0}
}
</style>
