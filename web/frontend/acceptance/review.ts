import type { InjectionKey } from 'vue'

export interface Interaction {
  move: (label:string, node:string) => void
  values: Record<string,string>
  selected: Record<string,boolean>
  screen: string
}

export const interaction: InjectionKey<Interaction> = Symbol('offline-review')
