<script setup lang="ts">
import type { Message } from '@/types/knowledge'

defineProps<{ message: Message; selectedIndex?: number }>()
defineEmits<{ source: [index: number] }>()
</script>

<template>
  <article class="answer-record" :aria-label="`问答记录：${message.question}`">
    <time :datetime="message.createdAt">{{ new Date(message.createdAt).toLocaleString('zh-CN') }}</time>
    <div class="question-card"><p>{{ message.question }}</p></div>
    <div class="answer-meta">
      <span class="answer-icon" aria-hidden="true"></span>
      <h2>知库助手</h2>
      <span class="muted">抽取式 · 非模型生成</span>
    </div>
    <div v-if="message.resultStatus === 'NO_RESULTS'" class="empty-result" role="status">
      <h3>未找到相关内容</h3>
      <p>现有资料无法核实这个问题。请调整关键词或缩小提问范围。</p>
      <span class="muted">0 个片段 · 0 条引用</span>
    </div>
    <template v-else>
      <section v-for="(segment, index) in message.segments" :key="index" class="answer-segment" :aria-label="`片段 ${index + 1}`">
        <p class="source-text">{{ segment.text }}</p>
        <button
          class="citation-button" aria-controls="source-dialog" :aria-expanded="selectedIndex === index"
          :aria-label="`查看片段 ${index + 1} 的来源`" @click="$emit('source', index)"
        >
          <strong>{{ index + 1 }}</strong>
          <span>文档 {{ segment.source.documentId.slice(-8) }} v{{ segment.source.documentVersion }} · {{ segment.source.locator }}</span>
        </button>
      </section>
    </template>
    <p class="answer-snapshot muted">本次采用 Top K {{ message.appliedTopK }} · 设置版本 {{ message.settingsRevision }} · 实际 {{ message.segments.length }} 段</p>
  </article>
</template>
