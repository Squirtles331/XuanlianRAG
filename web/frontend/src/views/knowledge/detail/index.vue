<script setup lang="ts">
import { useKnowledgeSpace } from '@/hooks/useKnowledgeSpace'
import ErrorPanel from '@/components/ErrorPanel/index.vue'
import LoadingState from '@/components/LoadingState/index.vue'
import ReadRetryButton from '@/components/ReadRetryButton/index.vue'
import SpaceInspector from './SpaceInspector.vue'

defineOptions({ name: 'SpaceDetailView' })

const store = useKnowledgeSpace()
</script>

<template>
  <header class="page-heading">
    <div>
      <div class="breadcrumb"><RouterLink to="/spaces">知识库目录</RouterLink><span>/</span>库详情</div>
      <h1>{{ store.space?.name ?? '知识库详情' }}</h1>
    </div>
    <RouterLink class="button" to="/spaces">返回知识库目录</RouterLink>
  </header>
  <div class="v3-split">
    <section class="v3-primary kb-catalog" aria-label="知识库信息">
      <LoadingState v-if="store.busy.detail" label="正在核查知识库及权限…" />
      <ErrorPanel v-else-if="store.errors.detail" :error="store.errors.detail">
        <ReadRetryButton channel="detail" /><RouterLink to="/spaces">返回知识库列表</RouterLink>
      </ErrorPanel>
      <template v-else-if="store.space && !store.accessBlocked">
        <h2>知识库概览</h2>
        <p v-if="store.space.canAsk" class="kb-intro">从授权资料中检索原文，逐段核对引用。</p>
        <p v-else class="kb-intro" role="status">当前不可提问。仍可查看已授权的历史记录。</p>
        <div class="kb-cards">
          <article class="kb-card">
            <div>
              <h3>智能问答</h3>
              <span class="badge" :class="store.space.canAsk ? 'success' : 'warning'">{{ store.space.canAsk ? '可提问' : '不可提问' }}</span>
            </div>
            <p>检索当前知识库中的相关片段和来源。</p>
            <RouterLink v-if="store.space.canAsk" :to="`/spaces/${store.kbId}/chat`">开始提问</RouterLink>
            <button v-else disabled>当前不可提问</button>
          </article>
          <article class="kb-card">
            <h3>会话历史</h3>
            <p>查看本人在此知识库的会话与问答。</p>
            <RouterLink :to="`/spaces/${store.kbId}/history`">查看历史</RouterLink>
          </article>
        </div>
      </template>
    </section>
    <SpaceInspector v-if="store.space && !store.accessBlocked" :space="store.space" />
  </div>
</template>
