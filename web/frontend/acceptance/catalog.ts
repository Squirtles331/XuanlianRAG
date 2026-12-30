import type { Scene } from './types'

const layers = import.meta.glob<Record<string, Scene>>('./scenes/*.json', {
  eager: true, import: 'default',
})
export const scenes: Record<string, Scene> = Object.assign({}, ...Object.values(layers))
