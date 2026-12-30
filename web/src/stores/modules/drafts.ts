import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

export type Values = Record<string, string>
export interface FileEntry { name: string; size: number; type: string; modified: number }
export interface Draft { path: string; values: Values; edited: number }

// 只保留用户主动编辑的内容。不得把服务端正文、凭据、文件字节或授权结果放入草稿。
export const useDrafts = defineStore('workbenchDrafts', () => {
  const entries = ref<Record<string, Draft>>({})
  const documents = ref<FileEntry[]>([])
  const material = ref('')
  const workflow = ref('')
  const handoff = ref<{ kb: string; question: string }>()
  const recent = computed(() => Object.values(entries.value).sort((a, b) => b.edited - a.edited))
  function save(path: string, values: Values) {
    entries.value[path] = { path, values: { ...values }, edited: Date.now() }
  }
  function discard(path: string) { delete entries.value[path] }
  function reset() {
    entries.value = {}
    documents.value = []
    material.value = ''
    workflow.value = ''
    handoff.value = undefined
  }
  return { entries, documents, material, workflow, handoff, recent, save, discard, reset }
})
