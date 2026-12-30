<!--
  源自 ContiNew Admin UI v4.2.0 的 src/components/GiPageLayout/index.vue（Apache-2.0）。
  适配本项目的列宽与卡片间距，窄屏改为上下重排，补充键盘操作和读屏标签。
-->
<template>
  <a-row align="stretch" :wrap="false" class="gi-page-layout" :class="{ 'gi-page-layout--stacked': stacked }">
    <a-col v-if="slots.left" v-show="!isCollapsed" :id="leftId" class="gi-page-col"
      :flex="stacked ? 'none' : leftWidth + 'px'">
      <div class="gi-page-layout__left">
        <slot name="left"></slot>
      </div>
    </a-col>
    <div v-if="slots.left" class="gi-page-layout__divider">
      <button type="button" class="gi-split-button" :aria-controls="leftId" :aria-expanded="!isCollapsed"
        :aria-label="(isCollapsed ? '展开' : '收起') + leftLabel" @click="toggleCollapsed">
        <icon-right v-if="isCollapsed" />
        <icon-left v-else />
      </button>
    </div>
    <a-col class="gi-page-col" flex="1">
      <div v-if="slots.header" class="gi-page-layout__header">
        <slot name="header"></slot>
      </div>
      <div class="gi-page-layout__body">
        <slot></slot>
      </div>
    </a-col>
  </a-row>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, useId } from 'vue'
import { Col as ACol, Row as ARow } from '@arco-design/web-vue'
import { IconLeft, IconRight } from '@arco-design/web-vue/es/icon'

defineOptions({ name: 'GiPageLayout' })

const props = withDefaults(defineProps<{
  leftLabel?: string
  leftWidth?: number
  stackAt?: number
}>(), { leftLabel: '侧栏', leftWidth: 234, stackAt: 880 })

const slots = defineSlots<{
  header?: () => unknown
  left?: () => unknown
  default: () => unknown
}>()
const leftId = useId()
const isCollapsed = ref(false)
const toggleCollapsed = () => {
  isCollapsed.value = !isCollapsed.value
}

const stacked = ref(false)
let screen: MediaQueryList
function resize() {
  stacked.value = screen.matches
}
onMounted(() => {
  screen = window.matchMedia(`(max-width: ${props.stackAt}px)`)
  resize()
  screen.addEventListener('change', resize)
})
onBeforeUnmount(() => screen.removeEventListener('change', resize))
</script>

<style scoped>
.gi-page-layout {
  position: relative;
  min-width: 0;
}
.gi-page-col,
.gi-page-layout__left,
.gi-page-layout__body {
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.gi-page-layout__left,
.gi-page-layout__body,
:slotted(.panel) {
  flex: 1 1 auto;
}
.gi-page-layout__header {
  border-bottom: 1px solid var(--color-border);
}
.gi-page-layout__divider {
  position: relative;
  flex: 0 0 14px;
}
.gi-split-button {
  position: absolute;
  top: min(50%, 38vh);
  left: 50%;
  transform: translate(-50%, -50%);
  display: flex;
  justify-content: center;
  align-items: center;
  z-index: 3;
  border: 1px solid var(--color-border-2);
  background-color: var(--color-bg-1);
  color: var(--color-text-2);
  cursor: pointer;
  padding: 0;
  width: 24px;
  height: 24px;
  border-radius: 50%;
  box-shadow: 0 2px 3px rgba(0, 0, 0, 0.1);
}
.gi-split-button:hover,
.gi-split-button:focus-visible {
  color: rgb(var(--primary-6));
  border-color: currentColor;
}
.gi-page-layout--stacked {
  flex-direction: column;
}
.gi-page-layout--stacked .gi-split-button {
  transform: translate(-50%, -50%) rotate(90deg);
}
</style>
