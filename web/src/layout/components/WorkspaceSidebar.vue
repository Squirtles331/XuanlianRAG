<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ProductNav from '@/components/ProductNav.vue'
import type { NavigationLink } from '@/config/navigation'

const props = defineProps<{ links: NavigationLink[] }>()
const route = useRoute()
const router = useRouter()
const unavailable = ref<HTMLDialogElement | null>(null)
const needsSpace = ref(false)
const current = computed(() => ['chat','settings','history'].includes(String(route.name)) ? 'B02' : 'B04')
function open(id: string) {
  if (id === 'B04') return router.push('/spaces')
  if (id === 'B02' || id === 'new') {
    const link = props.links.find(item => item.path.endsWith('/chat'))
    if (link) return router.push(link.path)
    needsSpace.value = true
  } else needsSpace.value = false
  unavailable.value?.showModal()
}
</script>

<template>
  <aside class="sidebar">
    <ProductNav :current="current" :enabled="['B02','B04']" account="个人中心 · 未接入" @open="open" />
    <dialog ref="unavailable" aria-labelledby="service-heading">
      <h2 id="service-heading">{{ needsSpace ? '选择知识库' : '功能未接入' }}</h2>
      <p>{{ needsSpace ? '请先在知识中心选择有提问权限的知识库。' : '此功能尚未接入当前服务，可在知识中心使用已授权的功能。' }}</p>
      <button class="primary" @click="unavailable?.close()">知道了</button>
    </dialog>
  </aside>
</template>
