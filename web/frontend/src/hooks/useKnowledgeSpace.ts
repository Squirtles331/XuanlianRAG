import { onBeforeUnmount, onMounted, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useWorkspace } from '@/stores/modules/workspace'

interface SpaceOptions {
  includeSession?: boolean
  onReady?: (store: ReturnType<typeof useWorkspace>) => void
}

/**
 * 在页面挂载时读取库详情，离页时取消该作用域的请求。
 * 关联读取跟随已确认的库编号，这样详情重试成功也能继续，卸载后不会补发请求。
 */
export function useKnowledgeSpace({ includeSession = false, onReady }: SpaceOptions = {}) {
  const route = useRoute()
  const store = useWorkspace()
  if (onReady) {
    watch(() => store.space?.kbId, value => {
      if (value === store.kbId) onReady(store)
    })
  }
  onMounted(() => {
    const sessionId = includeSession ? String(route.query.sessionId ?? route.params.sessionId ?? '') : ''
    store.context(String(route.params.kbId ?? ''), sessionId)
    void store.loadDetail()
  })
  onBeforeUnmount(() => store.context())
  return store
}
