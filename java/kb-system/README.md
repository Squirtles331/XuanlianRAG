# Java 本机系统管理台

[Vue 管理台](../../web/admin/README.md) 由 Java 在 `/admin/` 同源提供。旧页面及专用脚本已移除。管理接口继续使用 `/api/v1/system`，知识库接口保持独立。

## 启动与试用

环境为 Windows、NTFS、Node.js 22.12+、JDK 17、Maven 3.9、PowerShell 7.2 及以上。在 `java/` 构建后启动 [Start-KbSystem.ps1](../scripts/Start-KbSystem.ps1)。

```powershell
pwsh -NoProfile -File ./scripts/Build-KbSystem.ps1
pwsh -NoProfile -File ./scripts/Start-KbSystem.ps1 -Port 8080 -Instance system
```

1. 打开 [系统管理](http://127.0.0.1:8080/admin/)。若调整端口，请使用终端显示的地址，保留末尾斜线。直接访问 Java 同源页面。无需启动 Python、Vite、数据库或 Docker。
2. 首次选择「凭据登录」，在脚本提示的私有文件内取 `users[0].browser.token` 登录平台管理员。进入「个人中心」设置登录账号和密码，保存后会退出。重新选择「平台账号」登录。管理员默认建议用户名为 `admin`，没有初始密码。请勿使用 `delegation.token`。
3. 在「部门管理」建立部门。在「角色管理」新增字典维护角色，勾选「字典管理」及右侧「允许编辑」。在「用户管理」以 `users[1].subject` 为用户标识，填写姓名，选择部门和刚建的角色。
4. 新开标签页，用 `users[1].browser.token` 登录。这名用户有工作台、消息、个人文件和资料入口，以及角色获准的管理菜单。创建字典并添加选项，管理员刷新即可查看。停用上级部门或用户后，再次刷新会退出管理台。
5. 在「系统配置」修改系统名称、版权文字、每页条数、标志和主题。保存后侧栏和列表使用新值，可恢复默认。配置只影响管理台，知识库个人检索设置保持原有流程。

6. 管理员在「通知公告」向第二名用户发一条公告。成员刷新「消息中心」，打开后标记已读，再到「文件管理」试用上传、下载和回收站。管理员在「在线用户」下线此成员后，成员下次请求会回到登录页。

Ctrl+C 停止服务。每次启动生成新凭据，有效期 8 小时。脚本正常退出时删除本轮登记，强制终止 PowerShell 可能留下登记文件。请勿分享文件、截图或提交运行目录。页面凭据仅存内存，刷新页面需重新登录。修改后点击工具栏刷新按钮即可重读数据。

## 试用两个租户

1. 以管理员身份登录平台。先在「租户套餐」新增套餐，勾选组织与权限、字典、短信和邮件，人数上限填 2。
2. 在「租户管理」新增租户，选择已启用的套餐和未来的到期时间。管理员标识填本次私有登记里的 `systemUsers[0].subject`。再用 `systemUsers[1].subject` 创建另一个租户。
3. 分别在新标签页用对应记录的 `browser.token` 首次登录并设置账号密码。之后选择「租户账号」，填写该租户的编码、账号和密码。可以创建编码相同、内容不同的字典，或分别设置默认短信配置。平台只管理租户资料、套餐和成员用量，不能打开租户的内部快照。
4. 切回平台，试用续期、变更套餐和停用。重新读取时按最新套餐与角色授权取交集。撤销某项功能会保留数据，同时拒绝访问并停止对应的任务调度。停用套餐、停用租户或到期后，管理和应用接口都停止访问。恢复后需重新登录。

租户和套餐各最多 32 条。每个套餐可选组织、字典、系统配置、公告、文件、应用、任务、代码生成、短信、邮件十项能力，人数 1 至 256，包含管理员和停用账号。每个主体只属于一个空间，禁用期间仍保留归属。管理员创建后不能替换。服务端根据已认证主体或应用访问标识确定空间，不接受自报租户头。平台与各租户独立校验写入版本，套餐或租户资料变更会使关联租户旧版本失效。

删除前须先停用。套餐不能有关联租户。租户需无业务数据且已恢复初始配置，已有任务批次历史的租户只能停用。租户管理只覆盖本机 Java 管理域，未改变 Python 知识库的授权边界。

## 密码、角色和外观

- 在「密码与登录配置」设置最短长度（10 至 64）、有效天数（1 至 365）、禁止重复次数（1 至 5，包含当前密码）、连续错误上限（3 至 10）和锁定时间（10 至 900 秒）。各空间分别管理密码策略。图形验证码开关由平台管理，五位数字、两分钟有效、一次尝试后作废。
- 在「个人中心」设置账号及本机管理密码。账号须在当前空间内唯一，使用 3 至 32 个小写字母、数字、点、下划线或短横线，以字母开头。`admin` 留给本空间管理员。登录依赖仍有效的本机 Web 主体登记。修改成功会退出该账号全部会话。管理员在「用户管理」重置成员密码后，成员首次登录需同时输入临时密码和新密码。过期密码也须更换。密码使用独立随机盐和 PBKDF2-HMAC-SHA256（600,000 次）派生。管理员请妥善保管自己的密码，脚本重启只轮换登记凭据。
- 在「个人中心」刷新会话可同时轮换两个令牌。刷新后旧令牌立即失效，首次登录的总时长上限保持不变。管理员强制下线、客户端停用、租户停用及到期均不能通过刷新恢复。
- 在「角色管理」授权页面后，可设置全部、本人、本部门、本部门及下级、自定义部门五种数据范围。自定义部门不自动包含下级。用户和部门页面分别计算有效角色的并集，隐藏无权查看的上级与关联编号。字典可单独授权新增、编辑和删除，站点参数及外观可分别授权编辑和恢复。每次请求重新核对授权。
- 在「个人中心」裁剪头像，在「系统配置」裁剪站点标志和浏览器图标。选择不超过 4 MiB、宽高各不超过 4096 的 PNG。浏览器仅上传 96 × 96 或 48 × 48 的裁剪结果。服务端再次校验 PNG 格式与尺寸，限制为 40 KiB。删除后恢复内置样式。

## 文件与对象存储

- 「文件管理」可按类型筛选、统计文件夹、暂停、续传和取消上传。超过 12 KiB 自动分片。暂存与主体、空间和当前登录会话绑定，15 分钟内可在同一会话重选相同文件继续上传。每人最多两份，整实例最多 16 份、合计 2 MiB。服务重启后须重新上传。完整校验字节数、摘要和剩余配额后才写入文件。
- 图片支持宽高各不超过 1024 的 PNG、JPEG。音视频支持标准 PCM WAV、自包含 MP4，实际播放取决于浏览器解码器。DOCX、XLSX、PPTX 只提取受限正文和已保存的单元格值，不执行宏与公式。文件内容或资源消耗超出限制时可下载原件。
- PDF 预览使用 [Mozilla PDF.js 6.5.438](https://github.com/mozilla/pdf.js/releases/tag/v6.5.438)，由 [Maven Central WebJar](https://repo.maven.apache.org/maven2/org/webjars/npm/pdfjs-dist/6.5.438/) 随程序提供。只按需加载同源主模块和解析线程，显示不超过 50 页的只读画布，禁用表单、链接交互及批注。字体、图片和排版请以原件为准。
- 「存储配置」可保存一份 S3 兼容参数，预览路径式和虚拟主机式地址，下载去掉凭据引用的 JSON。仅接受 HTTPS 域名和两个不同的 `KB_S3_*` 引用名。保存时不读取密钥、不连接对象存储，文件仍使用本机配额。

## 通信、客户端与分析

- 短信支持阿里云、腾讯云的签名与模板参数。邮件支持 SMTP，465 端口用 TLS 直连，587 端口用强制 STARTTLS。短信和邮件每个空间各最多 32 项。启用列表只有一个默认项，停用或删除默认项会选取第一条仍启用的配置。
- 凭据字段只接受 `KB_SMS_*` 或 `KB_MAIL_*` 格式的引用名，不要填写密钥和密码。预览使用本机虚构示例，不读取环境变量、不联系服务商、不发送消息。要从配置文件新增，请在对应页面点击「导入配置」，下载模板，选择单条 UTF-8 JSON（最多 16 KiB），预览、编辑后确认保存。配置文件使用下表的新增字段，拒绝重复键和未知键。
- 「短信日志」可导入脱敏的发送和回执记录，按条件查询、查看详情、导出 CSV 和删除。每批最多 100 条，每空间 500 条。记录标记为手工导入，本机预览不会生成记录。厂商编号与引用号唯一确定一组事件，最多一条发送和一条最终回执。引用号使用 `SMS-` 加 8 位大写字母或数字，收件人只保留 7 个星号和末 4 位。状态 `SENT`、`DELIVERED` 的原因填 `NONE`，`FAILED` 的原因限 `INVALID_NUMBER`、`REJECTED`、`RATE_LIMIT`、`EXPIRED`、`UNKNOWN`。
- 每个空间的管理员可设置 Web、移动端和终端的空闲时限与登录总时长，均为 1 至 480 分钟，空闲时限不能超过总时长。两项分别与登录安全策略取较短值。停用客户端立即结束相应会话，Web 始终启用。客户端类型由服务端凭据确定，可用同一 `systemUsers` 条目中的 `mobile.token` 和 `terminal.token` 试用。
- 连续凭据失败次数和暂停时长由平台统一管理。任何空间成功登录都会重置连续失败计数。租户只能修改本空间的空闲时限、登录总时长和并发上限。
- 分析页按本机日期筛选当前空间最近 500 条管理请求和最近 200 条任务批次。请求趋势、失败原因和 P95 耗时按所选时段计算，当前资源与在线会话显示最新快照。

## 对照 ContiNew Admin

参考上游 [v4.2.0 功能清单](https://github.com/continew-org/continew-admin/blob/v4.2.0/README.md#系统功能) 和控制器职责，按本工程已有身份、响应与开发模式约束实现。接口路径、模型和权限范围在本工程独立定义。

| 功能与上游参考 | 当前可用 | 尚未覆盖 |
| --- | --- | --- |
| 工作台、分析页 | 个人消息、文件、请求趋势、失败分布、P95、任务统计和资源明细 | 跨进程历史报表 |
| [租户](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-plugin/continew-plugin-tenant/src/main/java/top/continew/admin/tenant/controller/TenantController.java)、[套餐](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-plugin/continew-plugin-tenant/src/main/java/top/continew/admin/tenant/controller/PackageController.java) | 空间隔离、功能与人数限制、续期、变更套餐、启停 | 企业身份、生产数据库隔离与计费 |
| 短信与邮件配置 | 配置文件导入、参数校验、启停、默认项、离线预览 | 真实服务商鉴权、外发和回执回调 |
| 客户端配置 | 登录类型绑定、会话时限、双令牌轮换、启停和恢复默认 | 原生移动客户端 |
| 个人中心 | 昵称、头像裁剪和上传、邮箱、电话、部门和角色、管理密码和刷新会话 | 邮箱或短信验证、微信等第三方账号绑定 |
| [用户](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/UserController.java) | 虚构主体资料增删改查、部门归属、多角色分配、停用、筛选、预览和批量导入、导出 JSON、重置成员密码 | 企业身份同步 |
| [角色](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/RoleController.java) | 菜单与操作授权、五类用户及部门数据范围、批量分配或移除角色 | 业务表级数据权限 |
| [部门](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/DeptController.java) | 多级树、折叠、排序、移动、停用上级、循环及关联保护、导入导出 JSON | 组织同步 |
| [菜单](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/MenuController.java) | 目录与页面、角色动态导航、排序、启停、关联保护，角色中细分七项操作权限 | 自定义页面与按钮注册 |
| [字典](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/DictController.java)与[字典项](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/DictItemController.java) | 字典及选项编辑、编码唯一性、排序、启停、标签颜色、有效选项查询 | 其他业务模块接入 |
| [系统参数](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/OptionController.java) | 站点标题、版权、默认分页、Logo 与浏览器图标裁剪上传、主题、恢复默认 | 外部图片资源 |
| 通知公告、消息中心 | 草稿、全员或指定人、定时、置顶、登录弹窗、撤回、单条或全部已读、个人删除 | 站外推送 |
| [文件管理](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/FileController.java)、存储配置 | 目录统计、列表与网格、筛选、分片续传、图片、影音、PDF 和 Office 文本预览、回收站、配额与 S3 参数 | S3 实际读写、旧版 Office 二进制和完整排版 |
| 登录安全、在线用户 | 会话期限、空闲时限、并发上限、失败保护、密码策略、图形验证码、会话明细、强制下线 | 企业统一认证及行为验证码 |
| [日志](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/LogController.java) | 管理台登录与操作日志、筛选、详情、CSV 导出，知识库另有[离线看板](../README.md#操作日志与离线看板) | 外部日志平台、原始请求及响应头 |
| [短信日志](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/SmsLogController.java) | 脱敏导入、筛选详情、CSV 导出、单删及批量删除 | 自动采集服务商回执 |
| [应用管理](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-plugin/continew-plugin-open/src/main/java/top/continew/admin/open/controller/AppController.java) | 应用增删改查、只读接口授权、有效期、启停、签发和重置密钥 | 外部网关、历史明文密钥回显 |
| [任务调度](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-plugin/continew-plugin-schedule/src/main/java/top/continew/admin/schedule/controller/JobController.java)、[批次日志](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-plugin/continew-plugin-schedule/src/main/java/top/continew/admin/schedule/controller/JobLogController.java) | 固定频率、六段 Cron 与表单生成、启停、手动执行、筛选、停止待执行批次、重试 | 分布式调度、运行中的外部任务 |
| [代码生成](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-plugin/continew-plugin-generator/src/main/java/top/continew/admin/generator/controller/GeneratorController.java) | 离线同步表结构、字段绑定、保存方案、多文件预览、下载 Java、SQL、Vue 3 和 TypeScript 代码 | 在线数据库连接、写入宿主源码树 |

公告按服务端时间在读取时判断是否生效，到点刷新即可查看。登录时提示未读弹窗公告。撤回或重排发布时间、修改正文后重新计算已读状态。个人删除只影响本人。每次导入只追加新行，任一行无效就整批拒绝。删除用户会清除个人资料、管理密码、头像、私有文件（含回收站）和相关消息记录，需要临时限制访问时请用停用。

真实外发、企业身份与生产存储仍需独立接入与验收。

## 开发与调度

只有平台管理员和套餐允许的租户管理员可访问相应页面及数据。沿用 Java 的本机受限存储和版本控制。旧实例的 1 至 4 版快照经过校验后在内存中升级，第一次成功保存写入第 5 版。启动、单纯读取或校验失败均不改写旧文件。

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

[SystemController](src/main/java/com/industrialai/kb/system/SystemController.java) 在 `/api/v1/system` 下提供以下接口。管理请求使用 Java 自身的环回 Host 和同源 Origin，不接受查询串和自报身份头。请求正文使用 UTF-8 JSON，默认最多 65,536 字节，创建文件和批量导入上限 512 KiB。响应统一为 `code/message/data/traceId`，禁止缓存。入口和资源不属于冻结的[知识库接口](../openapi.yaml)。

参考 ContiNew Admin 4.2.0 的[账号登录](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/auth/model/req/AccountLoginReq.java)和[验证码](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-server/src/main/java/top/continew/admin/controller/CaptchaController.java)，本项目保留本机路由和会话头。先调用 `GET /captcha`，启用时将返回的 `id` 作为 `captchaId`，连同图中数字 `captcha` 一起登录。

- 账号模式提交 `tenantId`、`username`、`password` 三个字符串。平台的 `tenantId` 为空字符串，租户填写编码。无需在浏览器提交登记凭据。成功后，后续请求携带响应头中的 `X-System-Session`。刷新只发送 `X-System-Refresh`。
- 凭据模式在登录和后续请求中额外携带同一 `Authorization: Bearer <本轮客户端凭据>`，不填用户名或租户编码。已设置密码时仍须填写密码。两种模式禁止混用。服务端逐次复核登记、主体、会话和空间权限。
- 本机 [Swagger UI](http://127.0.0.1:8080/swagger-ui/index.html) 使用打包的 WebJar 静态资源，读取 [管理接口定义](http://127.0.0.1:8080/v3/api-docs)。可用页面的图形验证码按钮获取图片和编号。调试请求会实际读写当前实例，请用单独的虚构实例。调试后清除授权并关闭页面，避免分享请求或响应。另有[只读知识库文档](http://127.0.0.1:8080/swagger-ui/knowledge.html)。

| 方法和相对路径 | 行为 |
| --- | --- |
| `GET /captcha` | 返回 `enabled`、`id` 和 Base64 图像 `png`。不携带任何令牌或应用凭据 |
| `POST /login` | 凭据模式未设置密码及验证码时提交 `{}`。账号模式使用上述三个字段。按需提交字符串 `password`、`replacement`（临时或过期时的新密码）、`captchaId` 和 `captcha` |
| `POST /refresh` | 正文 `{}`，携带 `X-System-Refresh`，凭据模式还需原 Bearer，不带会话头。返回最新快照和一对新令牌 |
| `PUT /password`、`PUT /resets/{用户标识}` | 本人提交 `current` 与 `replacement`（首次设置的 current 为空串），管理员重置成员提交 `replacement`。增加 `username` 可设置登录名，省略则保留原绑定 |
| `PUT` 或 `DELETE /accountPolicy` | 保存或重置密码与登录策略。租户提交的 `captcha` 必须为 false |
| `PUT` 或 `DELETE /avatar`、`/brandImages/logo`、`/brandImages/favicon` | 提交 `{"content":"<PNG 的 Base64>"}` 或移除自定义图片 |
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
| `POST /uploads`、`GET /uploads/{id}` | 创建或查询暂存。创建提交 `parentId`、`name`、原始字节数 `size` 和小写十六进制 `sha256`，返回编号、分片大小、已收序号和到期时间 |
| `PUT /uploads/{id}`、`DELETE /uploads/{id}` | 分片 `{"action":"part","index":0,"content":"<Base64>"}` 从零计数，已传片仅允许重复相同字节。合并提交 `{"action":"complete"}`，取消用 DELETE |
| `PUT` 或 `DELETE /objectStore` | 保存或清除当前空间对象存储参数 |
| `POST /smsLogs`、`DELETE /smsLogs/{id}` | 提交 `{"rows":[...]}` 导入、`{"deleteIds":["<编号>"]}` 批量删除，或按编号单删 |
| `POST /plans`、`PUT` 或 `DELETE /plans/{id}` | 平台管理员维护套餐，人数不能调低到已用人数以下 |
| `POST /tenants`、`PUT` 或 `DELETE /tenants/{id}` | 平台管理员维护租户，续期和切换套餐用 PUT 提交完整资料 |
| `POST /sms`、`POST /mail`、`PUT` 或 `DELETE /{sms或mail}/{id}` | 提交不含 id 的完整配置，PUT 也可仅提交 `action` 为 enable、disable 或 default |
| `PUT` 或 `DELETE /clients/{id}` | 设置或恢复 web、mobile、terminal 策略 |
| `POST /applications`、`PUT` 或 `DELETE /applications/{id}` | 完整保存应用或删除，重置用 PUT 正文 `{"action":"rotate"}`。一次性密钥在 `data.issued` |
| `POST /tasks`、`PUT` 或 `DELETE /tasks/{id}` | PUT 中 `action` 可为 edit（含完整配置）、enable、disable、run、stop 或 retry，后两项还需 `logId` |
| `POST /generator`、`PUT` 或 `DELETE /generator/{id}` | 保存或删除方案，列绑定含 Java 属性名 `property` |
| `GET /generator/{id}/preview`、`GET /generator/{id}/archive` | 按保存的方案获取 `files` 或 ZIP 文件名和 Base64 内容，均需管理员会话 |

登录、刷新会话、退出和强制下线不需要版本头。登录时更换临时或过期密码会推进版本号。分片写入和取消都需版本头，只有合并才推进版本号。其余写请求均需携带上一份快照的强版本头，如 `If-Match: "1"`。成功返回 200 和新快照。如策略立即结束了提交者自己的会话，成功响应只含新版本和 `signedOut: true`，请重新登录。无版本返回 428，旧版本返回 412。出现冲突或写入结果未知时，先刷新核对，禁止自动覆盖。其余错误包括格式错误 400、未认证 401、无权 403、目标不存在 404、关联或唯一性冲突 409、字段校验错误 422、登录限流或会话容量不足 429、登记或存储不可用 503。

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
| `plans` | `{"id":"team","name":"协作套餐","features":["organization","sms","mail"],"maxUsers":2,"enabled":true,"description":""}` |
| `tenants` | `{"id":"plant","name":"示范工厂","adminId":"<登记主体 UUID>","planId":"team","contact":"","phone":"","expiresAt":"2030-01-01T00:00:00Z","enabled":true}` |
| `sms` | `{"name":"工厂通知","provider":"ALIYUN","signature":"示范工厂","templateId":"SMS_10001","appId":"","accessKeyRef":"KB_SMS_APP_ID","secretRef":"KB_SMS_APP_KEY","enabled":true,"primary":true}` |
| `mail` | `{"name":"站内通知","host":"smtp.example.com","port":465,"tls":"SSL","from":"test@example.com","sender":"示范工厂","usernameRef":"KB_MAIL_USER","passwordRef":"KB_MAIL_PASSWORD","enabled":true,"primary":true}` |
| `clients` | `{"id":"terminal","enabled":true,"idleMinutes":10,"sessionMinutes":120}` |
| 租户 `security` | `{"idleMinutes":30,"sessionMinutes":480,"maxSessions":5}` |
| 平台 `security` | `{"idleMinutes":30,"sessionMinutes":480,"maxSessions":5,"failureLimit":5,"lockSeconds":60}` |
| `accountPolicy` | `{"minLength":12,"validityDays":90,"history":3,"maxFailures":5,"lockSeconds":60,"captcha":false}` |
| `objectStore` | `{"endpoint":"https://s3.example.com","bucket":"demo-assets","region":"cn-test-1","prefix":"qa/docs","pathStyle":false,"accessKeyRef":"KB_S3_TEST_ID","secretRef":"KB_S3_TEST_SECRET"}` |
| `smsLogs` | `{"rows":[{"provider":"ALIYUN","reference":"SMS-0123ABCD","recipient":"*******1234","status":"DELIVERED","reason":"NONE","eventAt":"2026-01-01T00:00:00Z"}]}` |
| `storage` | `{"uploadEnabled":true,"maxFileKiB":320,"quotaKiB":512}` |
| `notices` | `{"title":"示例","content":"资料已更新","allUsers":true,"userIds":[],"published":true,"publishAt":"","pinned":false,"popup":false}` |
| `files` | `{"parentId":"","name":"示例目录","folder":true,"content":""}` |
| `applications` | `{"name":"设备看板","enabled":true,"expiresAt":"2030-01-01T00:00:00Z","scopes":["status","dictionaries"],"dictionaryIds":["status"]}` |
| `tasks` | `{"name":"每日统计","enabled":true,"handler":"inventory","schedule":"cron","expression":"0 0 8 * * *"}` |
| `generator` | `{"name":"设备台账","table":"asset_device","packageName":"com.example.asset","className":"Device","client":true,"columns":[{"name":"id","property":"id","type":"BIGINT","nullable":false},{"name":"note","property":"note","type":"TEXT","nullable":true}]}` |

- 角色可追加 `"access":{"scope":"CUSTOM","departments":["plant"],"actions":["dictionaries.create"]}`。范围为 `ALL`、`SELF`、`DEPARTMENT`、`TREE`、`CUSTOM`，仅最后一项填写非空部门数组。操作可填 `dictionaries.create/edit/delete`、`settings.edit/reset`、`branding.edit/reset` 中的单个完整名称，仍需相应写菜单。新增时省略 access 沿用原来可写菜单的全部操作，修改时省略保留原限制。管理员在快照的 `roleAccess` 中读取显式规则。
- 部门、菜单、角色、字典的 `id` 和字典项 `value` 使用 `[a-z][a-z0-9_-]{0,31}`。名称和标签 1 至 48 个码点，版权最多 100 个码点，排序 0 至 9999，默认分页可选 10、20、50。每集合上限 256 条，每个字典最多 100 项，树深度最多 12 层。
- `parentId` 为空表示根节点。菜单 `target` 为空表示目录，页面的值限定为上表五个集合名或 `settings`。这六个基础页面可用于角色授权。管理员还可访问公告、存储、安全与监控、应用、调度和生成方案。普通用户的导航由已启用角色、菜单和所有父目录共同决定。分配给角色的菜单需先解除授权才能换绑页面。
- 用户管理维护本地资料。登录主体须在当前私有登记中有效，创建用户不会签发身份。资料停用只限制本管理台。普通用户读取角色授权的管理数据，可在明确授予写权限时编辑字典或站点，站点展示参数随视图返回。用户、角色、菜单和部门的写入权限仅归当前空间的管理员。任何管理权限均不能授予知识库访问权。

## 存储与运行边界

[启动配置](../kb-server/src/main/java/com/industrialai/kb/config/SystemConfiguration.java)要求 `dev`、`KB_DEV_ENABLED=true` 和 `KB_SYSTEM_ADMIN` 为已登记主体的规范小写 UUID。未指定管理员时不会创建管理文件或注册页面与接口。不支持生产 profile。启动脚本自动设置子进程参数。知识库路由也遵循原开发开关，但管理台不请求知识库或 Python。

本地虚构实例使用 `java/.run/<实例名>/` 保存 `subjects.txt`、`management-subjects.txt`、`system-state.json` 和 `system-state.lock`。同一实例只允许一个写进程，平台与所有租户共用 4 MiB 快照上限。文件按原始字节限制，单个最多 320 KiB，个人最多 512 KiB，每个空间最多 1 MiB，回收站也占容量。调低上限不会删除旧文件。每次写入校验完整关系及版本后，以同目录临时文件原子替换快照。重启时重新校验管理员绑定和数据格式。运行中检测到外部修改会拒绝继续读写。请保留原主体及快照，不要手改文件。切换到新的 `-Instance` 可独立试用。此方式只用于本机虚构数据，未建立生产数据库或企业授权真源。

第 5 版快照中的已有密码保留，仅配合登记凭据使用。显式设置登录名后才能独立进行账号密码登录。旧版快照通过校验后在内存中升级，第一次成功保存才写入新版格式。会话、登录失败计数和最近 500 条管理请求记录只在进程内，重启清空。连续凭据失败会暂停整个实例的新登录，已有会话继续按有效期检查。日志只记别名、时间、方法、资源分类、结果、耗时、追踪号和 HTTP 摘要（状态码、是否 JSON、是否携带版本、缓存和类型嗅探策略），不记录请求正文、凭据或真实姓名。

## 浏览器复验

在独立的虚构实例上按[新版验收说明](../../web/admin/ACCEPTANCE.md)运行。先在 `java/` 执行 `pwsh -NoProfile -File ./scripts/Start-KbSystem.ps1 -Instance check-vue-4 -Port 18680`，在另一终端的仓库根目录依次执行下列命令。完整用例会创建虚构用户和租户并配置密码，下一轮请换用空实例。

```powershell
node web/admin/qa/docs.mjs 4 18680
node web/admin/qa/browser.mjs 4 18680 full
```
