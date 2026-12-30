import { beforeEach, describe, expect, it, vi, afterEach } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'
import { useAdmin } from '@/stores/admin'
import { pages, visiblePages } from '@/router/pages'
import { type Snapshot, type EventLog, systemRequest } from '@/api/system'
import { asCsv, localDay } from '@/views/monitor'

vi.mock('@arco-design/web-vue', () => ({Message:{error:vi.fn(),success:vi.fn()}}))
const server=vi.fn()
function response(data:unknown,status=200,session=true) {
  return new Response(JSON.stringify({data,code:status===200?'OK':'FAILED', message:'合成测试'}), {
    status,headers:session?{'X-System-Session':'fixture-session'}:{},
  })
}
const base={admin:true,revision:1,settings:{pageSize:10},writable:['settings'],menus:[]}
async function connected() {
  const admin=useAdmin()
  server.mockResolvedValueOnce(response(base))
  expect(await admin.login('fixture-credential')).toBe(true)
  return admin
}
beforeEach(()=>{
  setActivePinia(createPinia())
  server.mockReset()
  vi.stubGlobal('fetch',server)
})
afterEach(()=>{vi.unstubAllGlobals()})

describe('同源管理台',()=>{
  it('27 个页面均有独立名称，成员只见公共页和生效的授权菜单',()=>{
    expect(new Set(pages.map(p=>p[0])).size).toBe(27)
    const view={...base,admin:false,notices:{},files:{},menus:[
      {id:'a',parentId:'',target:'',enabled:false},
      {id:'b',parentId:'a',target:'users',enabled:true},
      {id:'c',parentId:'',target:'dictionaries',enabled:true},
      {id:'x',parentId:'x',target:'settings',enabled:true},
      {id:'y',parentId:'',target:'generator',enabled:true},
    ]} as unknown as Snapshot
    expect(visiblePages(view).map(p=>p[0])).toEqual(['home','inbox','files','profile','dictionaries'])
  })
  it('套餐和真实快照控制租户、配置和分析页',()=>{
    const view = {...base, monitor:{}, clients:[], tenancy:{}, account:{policy:{}}, channels:{sms:[]}, smsLogs:{rows:[]}} as unknown as Snapshot
    const names = (s:Snapshot)=>visiblePages(s).map(row=>row[0])
    expect(names(view)).toEqual(expect.arrayContaining(['analytics','tenants','plans','sms','smsLogs','clients','accountPolicy']))
    expect(names(view)).not.toContain('mail')
    expect(names({...view,tenant:{id:'north',name:'分厂',planName:'基础'}})).not.toContain('tenants')
    expect(names({...view,admin:false})).toEqual(['home','profile'])
  })
  it('关闭的租户模块不给管理员提供菜单或对应路由',()=>{
    const view={...base,tenant:{name:'合成空间'},writable:['dictionaries'],files:null,notices:null} as unknown as Snapshot
    expect(visiblePages(view).map(p=>p[0])).toEqual(['home','profile','dictionaries','online','logs','security'])
    expect(visiblePages({...view,tasks:{jobs:[],logs:[]}}).map(p=>p[0])).toEqual(
      ['home','profile','dictionaries','online','logs','security','tasks','taskLogs'])
  })
  it('未带服务端会话的响应不能作为登录成功',async()=>{
    server.mockResolvedValueOnce(response(base,200,false))
    const admin=useAdmin()
    expect(await admin.login('sample')).toBe(false)
    expect(admin.loggedIn).toBe(false)
  })
  it('凭据只进入报头，写操作附带原版本并保留原始导入 JSON',async()=>{
    const admin=await connected()
    const [url,options]=server.mock.calls[0]
    expect(url).toBe('/api/v1/system/login')
    expect(options).toMatchObject({method:'POST',body:'{}',credentials:'omit',cache:'no-store',mode:'same-origin',redirect:'error'})
    expect(options.headers['X-System-Session']).toBeUndefined()
    expect(JSON.stringify(admin.$state)).not.toContain('fixture')
    server.mockResolvedValueOnce(response({...base,revision:2}))
    const body='{ "rows" : [] }'
    expect(await admin.write('/imports/users','POST',body)).toBe(true)
    expect(server.mock.calls[1][1]).toMatchObject({body,headers:{'X-System-Session':'fixture-session','If-Match':'"1"'}})
    expect(admin.view.revision).toBe(2)
  })
  it.each([412,428,503])('状态 %i 强制重新读取后才能再次提交',async(status)=>{
    const admin=await connected()
    server.mockResolvedValueOnce(response(null,status))
    expect(await admin.write('/settings','PUT',{})).toBe(false)
    expect(admin.stale).toBe(true)
    expect(await admin.write('/settings','PUT',{})).toBe(false)
    expect(server).toHaveBeenCalledTimes(2)
    server.mockResolvedValueOnce(response({...base,revision:8}))
    await admin.refresh()
    expect(admin.stale).toBe(false)
    expect(admin.view.revision).toBe(8)
  })
  it('断网后写入结果不明时禁止盲重发',async()=>{
    const admin=await connected()
    server.mockRejectedValueOnce(new TypeError('offline'))
    expect(await admin.write('/tasks','POST',{})).toBe(false)
    expect(admin.stale).toBe(true)
  })
  it('拒绝版本跳变，校验错误允许用户修正再提交',async()=>{
    const admin=await connected()
    server.mockResolvedValueOnce(response(null,422)).mockResolvedValueOnce(response({...base,revision:5}))
    await admin.write('/users','POST',{})
    expect(admin.stale).toBe(false)
    await admin.write('/users','POST',{})
    expect(admin.stale).toBe(true)
    expect(admin.view.revision).toBe(1)
  })
  it('仅可读取一次签发结果',async()=>{
    const admin=await connected()
    server.mockResolvedValueOnce(response({...base,revision:2,issued:{key:'only-once'}}))
    await admin.write('/applications','POST',{})
    expect(admin.view).not.toHaveProperty('issued')
    expect(admin.takeIssued()).toEqual({key:'only-once'})
    expect(admin.takeIssued()).toBeNull()
  })
  it('避免重复提交和退出后旧请求覆盖新身份',async()=>{
    const admin=await connected()
    let finish!:(response:Response)=>void
    server.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
    const pending=admin.write('/settings','PUT',{})
    expect(await admin.write('/settings','PUT',{})).toBe(false)
    server.mockResolvedValueOnce(response({signedOut:true}))
    await admin.logout()
    finish(response({...base,revision:2}))
    expect(await pending).toBe(false)
    expect(admin.loggedIn).toBe(false)
    expect(admin.view).toBeNull()
  })
  it.each([401,403])('失效或越权 %i 清空身份及数据',async status=>{
    const admin=await connected()
    server.mockResolvedValueOnce(response(null,status))
    await admin.refresh()
    expect(admin.loggedIn).toBe(false)
    expect(admin.view).toBeNull()
  })
  it('服务端即时收回当前会话时不再保留快照',async()=>{
    const admin=await connected()
    server.mockResolvedValueOnce(response({signedOut:true,revision:2}))
    await admin.write('/security','PUT',{})
    expect(admin.loggedIn).toBe(false)
  })
  it('拒绝自定义上游和带查询串的管理路径',async()=>{
    for(const path of ['https://invalid.example','/tasks?q=x','/../users','//example.invalid']) {
      await expect(systemRequest(path,'GET',undefined,{token:'test',session:'test'},new AbortController().signal)).rejects.toThrow()
    }
    expect(server).not.toHaveBeenCalled()
  })
  it('日期按本地自然日选择，导出保护公式和双引号',()=>{
    const date=new Date(2026,11,1,0,15)
    expect(localDay(date.toISOString())).toBe('2026-12-01')
    const log:EventLog={time:date.toISOString(),actor:'=1+1',decision:'OK',method:'GET',resource:'logs',elapsedMs:42,traceId:'a"b'}
    const csv=asCsv([log])
    expect(csv).toContain("'=1+1")
    expect(csv).toContain('a""b')
  })
})
