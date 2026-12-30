<!-- ContiNew Admin UI v4.2.0 · Apache-2.0。本项目适配后仅保留姓名头像，适配本地配色、空白与 Unicode 字符。 -->
<template>
  <a-avatar :size="size" :class="avatarColor" aria-hidden="true">
    <span>{{ avatarName }}</span>
  </a-avatar>
</template>

<script setup lang="ts">
import { computed } from 'vue'

defineOptions({ name: 'NameAvatar' })

const props = withDefaults(defineProps<{ name: string; size?: number }>(), { size: 20 })

// 英文姓名优先取两段首字母。其他姓名取末两字，超过四字时取首字。
const avatarName = computed(() => {
  const name = props.name.trim()
  if (!name) return ''
  const chars = Array.from(name)
  if (/^[a-z]/i.test(name)) {
    const words = name.split(/\s+/)
    if (words.length > 1 && /^[a-z]/i.test(words[1])) return words[0][0] + words[1][0]
    return chars.slice(0, 2).join('')
  }
  if (chars.length > 4) return chars[0]
  return chars.slice(-2).join('')
})

const colors = ['avatar-blue', 'avatar-green', 'avatar-purple', 'avatar-orange', 'avatar-red']
const avatarColor = computed(() => {
  let hash = 0
  for (let i = 0; i < props.name.length; i++) {
    hash = (hash << 5) - hash + props.name.charCodeAt(i)
  }
  return colors[Math.abs(hash) % colors.length]
})
</script>
