<script setup lang="ts">
import type { Space } from '@/types/knowledge'

defineProps<{ space: Space | null; preview?: boolean }>()
</script>

<template>
  <aside id="kb-preview" class="v3-inspector kb-inspector" aria-label="所选知识库">
    <h2 aria-live="polite">{{ space?.name ?? '知识库详情' }}</h2>
    <template v-if="space">
      <dl>
        <div><dt>知识库标识</dt><dd><code>{{ space.kbId }}</code></dd></div>
        <div><dt>当前状态</dt><dd>{{ space.status === 'AVAILABLE' ? '可用' : '不可用' }}</dd></div>
        <div><dt>问答权限</dt><dd class="kb-readout">{{ space.canAsk ? '可提问' : '当前不可提问' }}</dd></div>
        <div><dt>设置权限</dt><dd class="kb-readout">{{ space.canConfigure ? '可配置' : '只读' }}</dd></div>
      </dl>
      <p class="kb-advice warning">读取权限不等于对外发送许可。未通过校验的片段不会返回给提问者。</p>
      <div class="kb-actions">
        <RouterLink class="button" :to="`/spaces/${space.kbId}/settings`">检索设置</RouterLink>
        <RouterLink v-if="preview" class="button primary" :to="`/spaces/${space.kbId}`">查看详情</RouterLink>
        <RouterLink v-else-if="space.canAsk" class="button primary" :to="`/spaces/${space.kbId}/chat`">开始提问</RouterLink>
        <RouterLink v-else class="button primary" :to="`/spaces/${space.kbId}/history`">查看历史</RouterLink>
      </div>
    </template>
    <p v-else class="muted">选择目录中的知识库，查看状态和访问权限。</p>
  </aside>
</template>
