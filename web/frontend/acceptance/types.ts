export interface DesignNode {
  id: string
  box: [number,number,number,number]
  kind: 'group'|'field'|'action'|'badge'|'logo'|'controls'|'check'|'circle'|'vector'|'text'|'rule'
  name?: string
  text?: string
  font?: [number,number,number,string]
  align?: 'left'|'center'|'right'
  bg?: string
  border?: string
  inset?: number
  radius?: number
  children?: DesignNode[]
}
export interface Scene {
  reviewer?: boolean
  layout: 'business'|'account'|'login'
  nodes: DesignNode[]
}
export interface Frame { id:string; nodeId:string; title:string; domain:string }
export interface Intent { label: string; id: string; value?:string }
