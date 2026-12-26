<script setup lang="ts">
import { onBeforeUnmount, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { useWorkspace } from '../stores/workspace'
import ErrorPanel from '../components/ErrorPanel.vue'
import LoadingState from '../components/LoadingState.vue'
import ReadRetryButton from '../components/ReadRetryButton.vue'
const store = useWorkspace()
const route = useRoute()
onMounted(() => { store.context(String(route.params.kbId)); void store.loadDetail() })
onBeforeUnmount(() => store.context())
</script>
<template>
  <div class="breadcrumb"><RouterLink to="/spaces">知识库</RouterLink><span>/</span><span>库详情</span></div>
  <LoadingState v-if="store.busy.detail" label="正在核查知识库及权限…" />
  <ErrorPanel v-else-if="store.errors.detail" :error="store.errors.detail"><ReadRetryButton channel="detail" /><RouterLink to="/spaces">返回知识库列表</RouterLink></ErrorPanel>
  <template v-else-if="store.space && !store.accessBlocked">
    <div class="page-heading"><div><p class="eyebrow">KNOWLEDGE SPACE</p><h1>{{ store.space.name }}</h1><p class="muted">从这个知识库开始，查找有出处的答案。</p></div><RouterLink to="/spaces">切换知识库 →</RouterLink></div>
    <section class="panel detail-summary" aria-label="知识库信息">
      <div class="section-heading"><h2>知识库概览</h2><span class="badge" :class="store.space.status === 'AVAILABLE' ? 'success' : 'warning'">{{ store.space.status === 'AVAILABLE' ? '可用' : '不可用' }}</span></div>
      <dl class="detail-fields"><dt>知识库标识</dt><dd><code>{{ store.space.kbId }}</code></dd><dt>问答权限</dt><dd>{{ store.space.canAsk ? '可提问' : '当前不可提问' }}</dd><dt>设置权限</dt><dd>{{ store.space.canConfigure ? '可配置' : '只读' }}</dd></dl>
    </section>
    <div v-if="!store.space.canAsk" class="warning-panel">知识库当前不可问，或账号缺少提问权限。仍可查看已授权的历史记录。</div>
    <div class="detail-actions">
      <section class="panel action-card"><span class="eyebrow">01 / ASK</span><h2>向知识库提问</h2><p class="muted">从授权资料中检索原文，逐段核对引用。</p><RouterLink v-if="store.space.canAsk" class="button primary" :to="`/spaces/${store.kbId}/chat`">开始提问 →</RouterLink><button v-else disabled>当前不可提问</button></section>
      <section class="panel action-card"><span class="eyebrow">02 / HISTORY</span><h2>继续已有会话</h2><p class="muted">查看本人在此知识库的会话与问答。</p><RouterLink :to="`/spaces/${store.kbId}/history`">查看历史 →</RouterLink></section>
      <section class="panel action-card"><span class="eyebrow">03 / SETTINGS</span><h2>检索设置</h2><p class="muted">查看返回片段数和当前设置版本。</p><RouterLink :to="`/spaces/${store.kbId}/settings`">{{ store.space.canConfigure ? '管理设置' : '查看设置' }} →</RouterLink></section>
    </div>
  </template>
</template>
