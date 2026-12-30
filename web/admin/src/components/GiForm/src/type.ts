// ContiNew Admin UI v4.2.0 · Apache-2.0 · 限定已注册的控件和本地表单字段。
import type * as A from '@arco-design/web-vue'
import type { Component } from 'vue'

type ColumnControl =
  | { type: 'input'; props?: Partial<A.InputInstance['$props']> }
  | { type: 'input-number'; props?: Partial<A.InputNumberInstance['$props']> }
  | { type: 'input-search'; props?: Partial<A.InputSearchInstance['$props'] & A.InputInstance['$props']> }
  | { type: 'select'; props?: Partial<A.SelectInstance['$props']> }
  | { type: 'range-picker'; props?: Partial<A.RangePickerInstance['$props']> }
  | { type?: undefined; props?: never }

export type ColumnItem<F extends object> = ColumnControl & {
  field: Extract<keyof F, string>
  label: string
  span?: A.GridItemProps['span']
  formItemProps?: Omit<A.FormItemInstance['$props'], 'label' | 'field'>
  show?: boolean | ((form: F) => boolean)
  slots?: Partial<Record<'prefix' | 'suffix', Component>>
}
