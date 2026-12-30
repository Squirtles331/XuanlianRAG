<script setup lang="ts">
import { computed } from 'vue'
import DraftFields from './DraftFields.vue'
import { useDrafts, type Values } from '@/stores/modules/drafts'
defineProps<{values:Values}>()
const emit = defineEmits<{update:[patch:Values]}>()
const drafts = useDrafts()
const settings = computed(() => drafts.entries['/workspace/agents/configure']?.values)
const proposed = computed(() => drafts.entries['/workspace/agents/publish']?.values.回滚版本)
</script>
<template>
  <div class="revert">
    <h2>将新任务恢复到{{ values.目标版本 || '指定助手版本' }}</h2>
    <p class="bench-note">确认目标依赖可用并说明原因。已运行的任务保留原有版本绑定。</p>
    <button v-if="proposed" type="button" @click="emit('update',{目标版本:proposed})">带入发布草稿的回滚版本　{{ proposed }}</button>
    <DraftFields :fields="['目标版本','申请原因']" :values="values" @update="emit('update',$event)" />
    <h3>依赖检查</h3>
    <details>
      <summary>索引与工具　·　{{ settings ? '核对助手配置草稿' : '尚未取得依赖信息' }}</summary>
      <p>知识库　{{ settings?.知识库 || '未填写' }}　　工具　{{ settings?.工具 || '未填写' }}</p>
      <RouterLink to="/workspace/agents/configure">查看配置与试问　›</RouterLink>
    </details>
    <details>
      <summary>原有任务　·　待核实运行记录</summary>
      <p>本次申请只针对新任务。已开始的任务应保留原始版本和依赖记录。</p>
      <RouterLink to="/workspace/tasks/queue">核查任务范围　›</RouterLink>
    </details>
  </div>
</template>
<style scoped>
.revert .bench-note{margin-bottom:clamp(26px,2.6vw,66px)}
.revert :deep(.bench-stack){gap:clamp(28px,2.4vw,62px)}
.revert :deep(.bench-stack label input){background:light-dark(#f6f8fb,var(--bg));min-height:clamp(50px,3.2vw,82px)}
.revert :deep(.bench-stack label textarea){min-height:clamp(120px,6.95vw,178px)}
h3{margin:clamp(25px,2.6vw,67px) 0 32px}
details{border:1px solid var(--border);border-radius:12px;padding:clamp(18px,1.1vw,28px);margin-bottom:28px}
summary{cursor:pointer;line-height:1.65;padding-block:clamp(6px,.86vw,22px)}
</style>
