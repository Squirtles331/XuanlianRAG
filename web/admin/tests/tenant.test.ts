import { describe, expect, it } from 'vitest'
import { objectPath, tenantStatus, type Tenant, type Plan, type ObjectStore } from '@/views/tenant'
import { visiblePages } from '@/router/pages'
import type { Snapshot } from '@/api/system'

const plan: Plan = { id:'branch', name:'基础版', maxUsers:4, enabled:true, description:'', features:['files'] }
const branch: Tenant = {
  id:'factory', name:'测试工厂', adminId:'', contact:'', phone:'', members:1, enabled:true,
  expiresAt:'2030-01-01T00:00:00Z', planId:plan.id,
}
const profile: ObjectStore = {
  endpoint:'https://s3.example.com', region:'test', bucket:'demo', prefix:'store/docs',
  pathStyle:false, accessKeyRef:'KB_S3_TEST', secretRef:'KB_S3_TOKEN',
}
describe('租户管理与存储配置', () => {
  it('到期即停止访问，停用租户和停用套餐分别显示', () => {
    const now = Date.parse(branch.expiresAt)
    expect(tenantStatus(branch,plan,now-1)).toBe('正常')
    expect(tenantStatus(branch,plan,now)).toBe('已到期')
    expect(tenantStatus(branch,{...plan,enabled:false},now-1)).toBe('套餐停用')
    expect(tenantStatus({...branch,enabled:false},plan,now-1)).toBe('已停用')
  })
  it('平台管理员独有租户维护入口，租户管理员只可见套餐授予的通信模块', () => {
    const menus = (tenant:Tenant|null, admin:boolean) => visiblePages({
      admin, tenant, menus:[], writable:[], tenancy:{plans:[plan], tenants:[branch]}, channels:{sms:[]},
    } as unknown as Snapshot).map(([id])=>id)
    expect(menus(null,true)).toEqual(expect.arrayContaining(['plans','tenants']))
    const pages=menus(branch,true)
    expect(pages).toContain('sms')
    for (const id of ['mail','tenants','plans']) expect(pages).not.toContain(id)
    expect(menus(null,false)).not.toContain('tenants')
  })
  it('区分虚拟主机与路径式地址，预览不会暴露凭据引用', () => {
    expect(objectPath(profile)).toBe('https://demo.s3.example.com/store/docs/example.txt')
    expect(objectPath({...profile,pathStyle:true,bucket:'test.docs',prefix:''})).toBe('https://s3.example.com/test.docs/example.txt')
  })
  it.each([{prefix:'docs/../x'},{prefix:'docs//files'},{endpoint:'http://test.com'},{endpoint:'https://a..example.com'},
    {bucket:'test.docs'},{bucket:'192.0.2.1',pathStyle:true},{bucket:'a..b',pathStyle:true}])('拒绝无效地址 %j', invalid=>{
    expect(objectPath({...profile,...invalid})).toBe('')
  })
})
