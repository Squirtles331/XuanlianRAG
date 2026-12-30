<script setup lang="ts">
import { RadioGroup, RadioGroupOption, RadioGroupLabel } from '@headlessui/vue'
import type { Values } from '@/stores/modules/drafts'

defineProps<{ fields: string[]; values: Values }>()
const emit = defineEmits<{ update: [patch: Values] }>()
function update(field: string, event: Event) {
  emit('update', { [field]: (event.target as HTMLInputElement).value })
}
const choices: Record<string,string[]> = {
  实现方式: ['配置型','绑定已注册执行器'], 审核结论: ['建议通过','退回补充'], 优先级: ['高','中','低'], 满意度: ['有帮助','部分有用','无帮助'], 问题类型: ['依据不足','引用错误','内容有误','其他'],
  严重程度: ['提示','警告','阻断'], 创建方式: ['从空白开始','复用本次草稿'],
  结论: ['建议通过','建议补充','建议退回'], 文件格式: ['Word','PDF'], 格式: ['Word','PDF'],
}
const numeric = new Set(['在役设备总数','已接入设备数','数量','假设单价'])
const isLong = (field: string) => /说明|原因|意见|依据|要求|描述|内容|处理方式|结构|口径|任务$/.test(field)

</script>
<template>
  <div class="bench-stack">
    <template v-for="field in fields" :key="field">
      <RadioGroup v-if="choices[field]" :model-value="values[field]" @update:model-value="emit('update', { [field]: $event })">
        <RadioGroupLabel>{{ field }}</RadioGroupLabel>
        <div class="bench-actions">
          <RadioGroupOption v-for="item in choices[field]" :key="item" :value="item" v-slot="{ checked: chosen }" as="template">
            <button type="button" :class="{ chosen }">{{ item }}</button>
          </RadioGroupOption>
        </div>
      </RadioGroup>
      <label v-else>
        <span>{{ field }}</span>
        <textarea v-if="isLong(field)" :value="values[field]" @input="update(field, $event)" rows="3" :placeholder="'请填写' + field" maxlength="2000"></textarea>
        <input v-else :value="values[field]" @input="update(field, $event)" :type="field.endsWith('日期') || field === '截止时间' ? 'date' : 'text'"
          :inputmode="numeric.has(field) ? 'decimal' : undefined" maxlength="240" autocomplete="off"
          :placeholder="field === '假设单价' ? '按元填写，最多两位小数' : '请填写' + field">
      </label>
    </template>
  </div>
</template>
<style scoped>
.chosen{color:var(--brand);background:var(--accent-bg);border-color:var(--brand)}
</style>
