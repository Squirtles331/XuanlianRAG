<script setup lang="ts">
import type { Message, Segment } from '@/types/knowledge'
defineProps<{ message: Message }>()
defineEmits<{ source: [segment: Segment, index: number] }>()
</script>
<template>
  <article class="answer-record" :aria-label="`问答记录：${message.question}`">
    <div class="question-card"><span class="eyebrow">问题</span><p>{{ message.question }}</p></div>
    <div class="answer-meta"><span class="badge info">抽取式 · 非模型生成</span><time :datetime="message.createdAt">{{ new Date(message.createdAt).toLocaleString('zh-CN') }}</time></div>
    <p class="muted small">本次采用 Top K {{ message.appliedTopK }} · 设置版本 {{ message.settingsRevision }} · 实际 {{ message.segments.length }} 段</p>
    <div v-if="message.resultStatus === 'NO_RESULTS'" class="empty-result" role="status">
      <h3>未找到相关内容</h3><p>检索已完成，当前没有命中证据，无法据此作答。可调整问题后重试。</p><span class="muted">0 个片段 · 0 条引用</span>
    </div>
    <section v-for="(segment, index) in message.segments" :key="`${message.messageId}-${index}`" class="answer-segment" :aria-label="`片段 ${index + 1}`">
      <div class="segment-heading"><span class="segment-number">{{ String(index + 1).padStart(2, '0') }}</span><h3>片段 {{ index + 1 }}</h3></div>
      <p class="source-text">{{ segment.text }}</p>
      <button class="text-button" aria-controls="source-dialog" :aria-label="`查看片段 ${index + 1} 的来源`" @click="$emit('source', segment, index)">查看来源 · 版本 {{ segment.source.documentVersion }} ↗</button>
    </section>
  </article>
</template>
