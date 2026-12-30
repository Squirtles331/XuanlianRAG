# Java 本机系统管理台

本页介绍原有 `/system/`。新版 Vue 管理台使用同一组接口和权限，需先[构建 web/admin](../../web/admin/README.md)，再执行 Maven 打包。启动后可通过 `/admin/` 访问。

## 启动与试用

环境为 Windows、NTFS、JDK 17、PowerShell 7.2 及以上。在 `java/` 构建后启动 [Start-KbSystem.ps1](../scripts/Start-KbSystem.ps1)。

```powershell
mvn -B -ntp clean verify
pwsh -NoProfile -File ./scripts/Start-KbSystem.ps1 -Port 8080 -Instance system
```

1. 打开 [系统管理](http://127.0.0.1:8080/system/)。若调整端口，请使用终端显示的地址，保留末尾斜线。直接访问 Java 同源页面。无需启动 Python、Vite、数据库或 Docker。
2. 在当前用户的本机受限目录打开脚本提示的登记文件。只取第一名用户的 `browser.token` 登录管理员，保留第二名用户的 `subject` 用于下一步。请勿复制整个文件或使用 `delegation.token` 登录。
3. 在「部门管理」建立部门。在「角色管理」新增字典维护角色，勾选「字典管理」及右侧「允许编辑」。在「用户管理」以第二名用户的 `subject` 为用户标识，填写姓名，选择部门和刚建的角色。
4. 新开标签页，用 `users[1].browser.token` 登录。这名用户有工作台、消息、个人文件和资料入口，以及角色获准的管理菜单。创建字典并添加选项，管理员刷新即可查看。停用上级部门或用户后，再次刷新会退出管理台。
5. 在「系统配置」修改系统名称、版权文字、每页条数、标志和主题。保存后侧栏和列表使用新值，可恢复默认。配置只影响管理台，知识库个人检索设置保持原有流程。

6. 管理员在「通知公告」向第二名用户发一条公告。成员刷新「消息中心」，打开后标记已读，再到「文件管理」试用上传、下载和回收站。管理员在「在线用户」下线此成员后，成员下次请求会回到登录页。

Ctrl+C 停止服务。每次启动生成新凭据，有效期 8 小时。脚本正常退出时删除本轮登记，强制终止 PowerShell 可能留下登记文件。请勿分享文件、截图或提交运行目录。页面凭据仅存内存，刷新页面需重新登录。修改后点击工具栏刷新按钮即可重读数据。

## 对照 ContiNew Admin

参考上游 [v4.2.0 功能清单](https://github.com/continew-org/continew-admin/blob/v4.2.0/README.md#系统功能) 和控制器职责，按本工程已有身份、响应与开发模式约束实现。接口路径、模型和权限范围在本工程独立定义。

| 功能与上游参考 | 当前可用 | 尚未覆盖 |
| --- | --- | --- |
| 工作台 | 个人未读数、文件用量、快捷入口及最新消息，管理员可看在线人数与管理请求结果 | 独立分析页及历史报表 |
| 个人中心 | 修改昵称、头像颜色、邮箱、电话，核对所属部门和生效角色 | 联系方式验证、第三方绑定、密码与头像上传 |
| [用户](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/UserController.java) | 虚构主体资料增删改查、部门归属、多角色分配、停用、筛选、预览和批量导入、导出 JSON | 企业身份同步、密码重置 |
| [角色](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/RoleController.java) | 按菜单授予查看权限，单独委派字典或站点编辑，停用角色收回其授权，批量分配或移除角色 | 企业数据范围、租户隔离 |
| [部门](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/DeptController.java) | 多级树、折叠、排序、移动、停用上级、循环及关联保护、导入导出 JSON | 组织同步 |
| [菜单](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/MenuController.java) | 目录与页面、角色动态导航、排序、启停、关联保护 | 任意路由扩展、细分到每个操作按钮的独立授权 |
| [字典](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/DictController.java)与[字典项](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/DictItemController.java) | 字典及选项编辑、编码唯一性、排序、启停、标签颜色、有效选项查询 | 其他业务模块接入 |
| [系统参数](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/OptionController.java) | 站点标题、版权、默认分页、内置标志与浏览器图标、主题、恢复默认 | 自定义图片、邮件、短信及多端客户端配置 |
| 通知公告、消息中心 | 草稿、全员或指定人、定时、置顶、登录弹窗、撤回、单条或全部已读、个人删除 | 站外推送 |
| 文件管理、存储配置 | 私有文件夹、列表和网格、搜索、上传下载、文本和小型 PNG 预览、重命名、回收站恢复与彻底删除、开关和容量 | 分片上传、Office 和影音预览、对象存储 |
| 登录安全、在线用户 | 会话期限、空闲时限、并发上限、登录失败保护、会话明细、强制下线 | 企业密码策略与验证码 |
| [日志](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/LogController.java) | 管理台登录与操作日志、筛选、详情、CSV 导出，知识库另有[离线看板](../README.md#操作日志与离线看板) | 外部日志平台、短信日志 |
| [应用管理](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-plugin/continew-plugin-open/src/main/java/top/continew/admin/open/controller/AppController.java) | 应用增删改查、只读接口授权、有效期、启停、签发和重置密钥 | 外部网关、历史明文密钥回显 |
| [任务调度](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-plugin/continew-plugin-schedule/src/main/java/top/continew/admin/schedule/controller/JobController.java)、[批次日志](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-plugin/continew-plugin-schedule/src/main/java/top/continew/admin/schedule/controller/JobLogController.java) | 固定频率、六段 Cron 与表单生成、启停、手动执行、筛选、停止待执行批次、重试 | 分布式调度、运行中的外部任务 |
| [代码生成](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-plugin/continew-plugin-generator/src/main/java/top/continew/admin/generator/controller/GeneratorController.java) | 离线同步表结构、字段绑定、保存方案、多文件预览、下载 Java、SQL、Vue 3 和 TypeScript 代码 | 在线数据库连接、写入宿主源码树 |

公告按服务端时间在读取时判断是否生效，到点刷新即可查看。登录时提示未读弹窗公告。撤回或重排发布时间、修改正文后重新计算已读状态。个人删除只影响本人。每次导入只追加新行，任一行无效就整批拒绝。删除用户会清除个人资料、私有文件（含回收站）和相关消息记录，需要临时限制访问时请用停用。

租户与套餐、外发、真实身份与生产存储仍需独立接入与验收。

## 开发与调度

仅管理员能看到下面四个页面及其数据。沿用 Java 的本机受限存储和版本控制。旧实例的 1、2 版快照经过校验后在内存中升级，第一次成功保存写入第 3 版。启动、单纯读取或校验失败均不改写旧文件。

### 应用管理

1. 先在「字典管理」新增字典并启用选项。到「应用管理」创建应用，选择有效期、服务状态或指定字典，保存。
2. 在签发弹窗分别保存访问标识 AK 和访问密钥 SK。SK 只在新建或重置成功后显示一次。关闭后无法找回，若遗失或响应中断，请刷新并重置密钥。管理快照只保存 SK 摘要。最多 128 个应用，每个应用最多关联 32 个字典。
3. 应用使用请求头 `X-App-Key` 和 `X-App-Secret` 访问同一环回服务。请勿携带 Bearer、管理会话或查询串。仅开放 `GET /api/v1/system/open/status` 和 `GET /api/v1/system/open/dictionaries/{id}/options`，返回状态或指定字典已启用的选项。不能凭应用身份访问知识库或管理接口。
4. 重置保留 AK，旧 SK 立即失效。应用停用、到期或删除后调用返回 401，超出授权及字典停用返回 403。须先移除授权方能删除关联字典。重启同一实例沿用应用授权。结束试用后请停用或删除不需要的应用。

### 任务管理与任务日志

- 新增任务时选择「管理对象统计」「存储容量巡检」或「数据关联校验」。三种处理器均只读本机管理快照，日志只给出统计或问题摘要。容量巡检能发现调低配额后保留的超限文件。没有通用脚本、SQL、网络请求或文件清理执行器。
- 固定频率可设 10 至 86400 秒。Cron 使用 UTC 的秒、分、时、日、月、星期，例如 `0 30 8 * * MON-FRI` 表示工作日 UTC 08:30。页面可按小时、天、每周一或工作日生成表达式。执行列表按浏览器所在时区显示。
- 每个实例有一个调度线程，约每秒检查一次。只有服务运行时才执行。手动执行和重试有 8 秒待执行窗口，计划批次等待 1 秒。每个任务至多有一个待执行批次，停用或删除时会停止待执行批次。已进入同步巡检的批次不能中断。失败或已停止的批次在原任务启用且处理器未变化时可重试一次。
- 调度进度和批次日志整批保存，不增加用户配置版本。管理变更总是读取最新批次状态。重启后，逾期超过五分钟的待执行批次记为已停止，错过多个计划周期最多补一次。最多 32 个任务，保留最近 200 条记录，优先保留待执行项。存在任务时在总容量内为滚动日志预留 800 KiB。

### 代码生成

在「代码生成」新增方案，使用设备台账、备件库存或手工录入。也可在获准的 PostgreSQL 开发库使用 [Export-KbTable.sql](../scripts/Export-KbTable.sql) 只读查询元数据。修改开头的模式名和表名，将结果单元格粘贴到「表结构 JSON」，点击「同步结构」。同名列保留原有 Java 属性名，缺失列移除，新增列按驼峰命名。保存前请核对绑定和可空性。

```json
{"table":"asset_device","columns":[
  {"name":"id","type":"BIGINT","nullable":false},
  {"name":"device_name","type":"VARCHAR","nullable":false},
  {"name":"checked_at","type":"TIMESTAMP","nullable":true}
]}
```

每个方案支持 2 至 32 列，首列必须是非空自增 BIGINT 主键 id。支持 BIGINT、INTEGER、VARCHAR、TEXT、BOOLEAN、DECIMAL 和 TIMESTAMP，最多保存 32 个方案。模板使用 varchar(255)、numeric(18,4) 和无时区时间戳。同步内容仅含表名、列名、类型及可空性，索引、外键、默认值等需另行核对。

预览确认后下载 ZIP，内含 Java 17 的实体及输入模型、JDBC 仓储、Spring Web 控制器、PostgreSQL 新表脚本和集成说明。勾选前端后另含 Vue 3 页面及同源 TypeScript 客户端。使用前需要宿主提供 DataSource、基于实际身份的 Permission 实现和前端已鉴权请求函数。请先审查数据范围并在独立开发库验证，新表脚本不能替代已有数据库迁移。Java 管理台不会连接数据库、执行生成代码或覆盖现有项目。

## 管理接口

[SystemController](src/main/java/com/industrialai/kb/system/SystemController.java) 在 `/api/v1/system` 下提供以下接口。除上述两个应用只读端点外，管理请求均携带 `Authorization: Bearer <本轮浏览器凭据>`，使用 Java 自身的环回 Host 和同源 Origin，不接受查询串和自报身份头。请求正文使用 UTF-8 JSON，默认最多 65,536 字节，创建文件和批量导入上限 512 KiB。响应统一为 `code/message/data/traceId`，禁止缓存。入口和资源不属于冻结的[知识库接口](../openapi.yaml)。

**原管理接口调用方需要先登录。** 首次管理登录只携带 Bearer。后续每次请求需同时携带相同的 Bearer 和登录成功响应头返回的 `X-System-Session`，服务端逐次复核登记、主体、会话与权限。页面已自动处理。请勿把凭据放入 URL 或日志。

| 方法和相对路径 | 行为 |
| --- | --- |
| `POST /login` | 正文 `{}`，返回本人快照及会话响应头 |
| `DELETE /logout`、`DELETE /online/{publicId}` | 退出当前会话，或管理员指定其他会话下线。公开编号不能用于认证 |
| `GET /api/v1/system`（基路径本身） | 读取当前用户可见的完整快照，返回版本 `revision` 和 `ETag`。列表分页和查询在页面内进行 |
| `POST /{section}` | 创建一条记录，正文为完整对象 |
| `PUT /{section}/{id}` | 替换一条记录，正文标识须与路径一致 |
| `DELETE /{section}/{id}` | 无正文，仍被引用的记录拒绝删除 |
| `PUT /settings` | 整体更新标题、版权和默认分页 |
| `DELETE /settings` | 无正文，恢复默认站点配置 |
| `GET /dictionaries/{id}/options` | 返回 `revision` 和 `items`，仅含已启用的 `label` 与 `value`，按排序值及编码升序。停用字典返回 404 |
| `POST /imports/users`、`POST /imports/departments` | 管理员提交 `{"rows":[...]}`，每行见下表，最多 256 条 |
| `POST /grants/{roleId}` | 管理员提交 `{"userIds":["<用户标识>"],"assign":true}`，设为 false 仅移除该角色 |
| `PUT` 或 `DELETE /profile`、`/branding`、`/security`、`/storage` | 全量保存或恢复默认。本人维护个人资料，站点编辑可改外观，安全和存储仅管理员可改 |
| `POST /notices`、`PUT` 或 `DELETE /notices/{id}` | 管理员新增、修改或删除公告。发布时刻用 UTC 时间，置空并发布为立即生效 |
| `PUT /inbox/{id}`、`PUT /inbox`、`DELETE /inbox/{id}` | PUT 正文 `{}`，按单条或全部标记已读。删除消息无正文 |
| `POST /files`、`GET /files/{id}/content` | 创建目录或上传 Base64 字节，按本人权限读取内容及预览类型 |
| `DELETE /files/{id}`、`PUT /files/{id}` | 移至回收站，或提交 `{"action":"rename","name":"新名"}`、`{"action":"restore"}`、`{"action":"purge","confirmName":"原名"}` |
| `POST /applications`、`PUT` 或 `DELETE /applications/{id}` | 完整保存应用或删除，重置用 PUT 正文 `{"action":"rotate"}`。一次性密钥在 `data.issued` |
| `POST /tasks`、`PUT` 或 `DELETE /tasks/{id}` | PUT 中 `action` 可为 edit（含完整配置）、enable、disable、run、stop 或 retry，后两项还需 `logId` |
| `POST /generator`、`PUT` 或 `DELETE /generator/{id}` | 保存或删除方案，列绑定含 Java 属性名 `property` |
| `GET /generator/{id}/preview`、`GET /generator/{id}/archive` | 按保存的方案获取 `files` 或 ZIP 文件名和 Base64 内容，均需管理员会话 |

登录、退出与强制下线不改变配置版本。其余写请求均需携带上一份快照的强版本头，如 `If-Match: "1"`。成功返回 200 和新快照。如策略立即结束了提交者自己的会话，成功响应只含新版本和 `signedOut: true`，请重新登录。无版本返回 428，旧版本返回 412。出现冲突或写入结果未知时，先刷新核对，禁止自动覆盖。其余错误包括格式错误 400、未认证 401、无权 403、目标不存在 404、关联或唯一性冲突 409、字段校验错误 422、登录限流或会话容量不足 429、登记或存储不可用 503。

| 集合 | 完整行示例 |
| --- | --- |
| `departments` | `{"id":"plant","name":"制造中心","parentId":"","sort":10,"enabled":true}` |
| `menus` | `{"id":"basic","name":"基础配置","parentId":"","sort":10,"enabled":true,"target":""}` |
| `roles` | `{"id":"editor","name":"字典维护","menuIds":["dictionaries"],"writeMenuIds":["dictionaries"],"enabled":true}` |
| `users` | `{"id":"<第二名用户的规范小写 UUID>","name":"测试员","departmentId":"plant","roleIds":["editor"],"enabled":true}` |
| `dictionaries` | `{"id":"status","name":"状态","enabled":true,"items":[{"label":"已启用","value":"active","sort":10,"enabled":true,"color":"green"}]}` |
| 单例 `settings` | `{"title":"工业知识库","copyright":"","pageSize":10}` |
| `profile` | `{"nickname":"示例","email":"","phone":"","avatar":"blue"}` |
| `branding` | `{"logo":"layers","theme":"blue"}` |
| `security` | `{"idleMinutes":30,"sessionMinutes":480,"maxSessions":5,"failureLimit":5,"lockSeconds":60}` |
| `storage` | `{"uploadEnabled":true,"maxFileKiB":320,"quotaKiB":512}` |
| `notices` | `{"title":"示例","content":"资料已更新","allUsers":true,"userIds":[],"published":true,"publishAt":"","pinned":false,"popup":false}` |
| `files` | `{"parentId":"","name":"示例目录","folder":true,"content":""}` |
| `applications` | `{"name":"设备看板","enabled":true,"expiresAt":"2030-01-01T00:00:00Z","scopes":["status","dictionaries"],"dictionaryIds":["status"]}` |
| `tasks` | `{"name":"每日统计","enabled":true,"handler":"inventory","schedule":"cron","expression":"0 0 8 * * *"}` |
| `generator` | `{"name":"设备台账","table":"asset_device","packageName":"com.example.asset","className":"Device","client":true,"columns":[{"name":"id","property":"id","type":"BIGINT","nullable":false},{"name":"note","property":"note","type":"TEXT","nullable":true}]}` |

- 部门、菜单、角色、字典的 `id` 和字典项 `value` 使用 `[a-z][a-z0-9_-]{0,31}`。名称和标签 1 至 48 个码点，版权最多 100 个码点，排序 0 至 9999，默认分页可选 10、20、50。每集合上限 256 条，每个字典最多 100 项，树深度最多 12 层。
- `parentId` 为空表示根节点。菜单 `target` 为空表示目录，页面的值限定为上表五个集合名或 `settings`。这六个基础页面可用于角色授权。管理员还可访问公告、存储、安全与监控、应用、调度和生成方案。普通用户的导航由已启用角色、菜单和所有父目录共同决定。分配给角色的菜单需先解除授权才能换绑页面。
- 用户管理维护本地资料。只有当前私有登记中有效的浏览器和委派凭据才能通过认证，创建用户不会签发身份。资料停用只限制本管理台。普通用户读取角色授权的管理数据，可在明确授予写权限时编辑字典或站点，站点展示参数随视图返回。用户、角色、菜单和部门的写入权限仅归启动时指定的管理员。任何管理权限均不能授予知识库访问权。

## 存储与运行边界

[启动配置](../kb-server/src/main/java/com/industrialai/kb/config/SystemConfiguration.java)要求 `dev`、`KB_DEV_ENABLED=true` 和 `KB_SYSTEM_ADMIN` 为已登记主体的规范小写 UUID。未指定管理员时不会创建管理文件或注册页面与接口。不支持生产 profile。启动脚本自动设置子进程参数。知识库路由也遵循原开发开关，但管理台不请求知识库或 Python。

本地虚构实例使用 `java/.run/<实例名>/` 保存 `subjects.txt`、`system-state.json` 和 `system-state.lock`。同一实例只允许一个写进程，总快照上限 4 MiB。文件按原始字节限制，单个最多 320 KiB，个人最多 512 KiB，全部最多 1 MiB，回收站也占容量。调低上限不会删除旧文件。每次写入校验完整关系及版本后，以同目录临时文件原子替换快照。重启时重新校验管理员绑定和数据格式。运行中检测到外部修改会拒绝继续读写。请保留原主体及快照，不要手改文件。切换到新的 `-Instance` 可独立试用。此方式只用于本机虚构数据，未建立生产数据库或企业授权真源。

旧版快照通过校验后在内存中升级，第一次成功保存才写入新版格式。会话、登录失败计数和最近 500 条管理请求记录只在进程内，重启清空。连续凭据失败会暂停整个实例的新登录，已有会话继续按有效期检查。日志只记别名、时间、方法、资源分类、结果、耗时及追踪号，不记录请求正文、凭据或真实姓名。

## 浏览器复验

可选的 [Test-KbSystem.cjs](../scripts/Test-KbSystem.cjs) 复用仓库现有 Playwright 和已安装的 Chromium。仅对单独的虚构测试实例执行。选用尚未占用的编号，例如在 `java/` 目录启动 `pwsh -NoProfile -File ./scripts/Start-KbSystem.ps1 -Instance check-admin-4 -Port 18576`，在另一终端运行 `node ./scripts/Test-KbSystem.cjs 4 main`。停止并重启同一实例，再运行 `node ./scripts/Test-KbSystem.cjs 4 reopen` 验证持久化。测试会调用 [Test-KbOperations.cjs](../scripts/Test-KbOperations.cjs)，检查应用授权、实际定时执行、批次停止与重试、表结构同步、源码预览和 ZIP 下载。结果、下载文件和截图在该实例的私有 `checks-*` 子目录。
