import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

/** 仅在当前应用生命周期中记录主题，刷新后继续跟随系统。 */
export function useTheme() {
  const theme = ref('system')
  watch(theme, value => { document.documentElement.dataset.theme = value })
  onMounted(() => { document.documentElement.dataset.theme = theme.value })
  onBeforeUnmount(() => { delete document.documentElement.dataset.theme })
  return theme
}
