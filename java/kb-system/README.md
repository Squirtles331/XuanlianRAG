# Java 本机系统管理台

## 启动与试用

环境为 Windows、NTFS、JDK 17、PowerShell 7.2 及以上。在 `java/` 构建后启动 [Start-KbSystem.ps1](../scripts/Start-KbSystem.ps1)。

```powershell
mvn -B -ntp clean verify
pwsh -NoProfile -File ./scripts/Start-KbSystem.ps1 -Port 8080 -Instance system
```

1. 打开 [系统管理](http://127.0.0.1:8080/system/)。若调整端口，请使用终端显示的地址，保留末尾斜线。直接访问 Java 同源页面。无需启动 Python、Vite、数据库或 Docker。
2. 在当前用户的本机受限目录打开脚本提示的登记文件。只取第一名用户的 `browser.token` 登录管理员，保留第二名用户的 `subject` 用于下一步。请勿复制整个文件或使用 `delegation.token` 登录。
3. 在「部门管理」建立部门。在「角色管理」新增字典维护角色，勾选「字典管理」及右侧「允许编辑」。在「用户管理」以第二名用户的 `subject` 为用户标识，填写姓名，选择部门和刚建的角色。
4. 新开标签页，用 `users[1].browser.token` 登录。这名用户只会看到获准的菜单。创建字典并添加选项，管理员刷新即可查看。停用上级部门或用户后，再次刷新会退出管理台。
5. 在「系统配置」修改系统名称、版权文字和每页条数。保存后侧栏和列表使用新值，可恢复默认。配置只影响管理台，知识库个人检索设置保持原有流程。

Ctrl+C 停止服务。每次启动生成新凭据，有效期 8 小时。脚本正常退出时删除本轮登记，强制终止 PowerShell 可能留下登记文件。请勿分享文件、截图或提交运行目录。页面凭据仅存内存，刷新页面需重新登录。修改后点击工具栏刷新按钮即可重读数据。

## 对照 ContiNew Admin

参考上游 [v4.2.0 功能清单](https://github.com/continew-org/continew-admin/tree/v4.2.0#系统功能) 和控制器职责，按本工程已有身份、响应与开发模式约束实现。接口路径、模型和权限范围在本工程独立定义。

| 功能与上游参考 | 当前可用 | 尚未覆盖 |
| --- | --- | --- |
| [用户](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/UserController.java) | 虚构主体资料增删改查、部门归属、多角色分配、停用、按状态和关键词筛选 | 企业身份同步、密码重置、批量导入导出 |
| [角色](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/RoleController.java) | 按菜单授予查看权限，单独委派字典或站点编辑，停用角色收回其授权 | 企业数据范围、租户隔离、批量授权 |
| [部门](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/DeptController.java) | 多级树、折叠、排序、移动、停用上级、循环及关联保护 | 组织同步和导出 |
| [菜单](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/MenuController.java) | 目录与页面、角色动态导航、排序、启停、关联保护 | 任意路由扩展、细分到每个操作按钮的独立授权 |
| [字典](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/DictController.java)与[字典项](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/DictItemController.java) | 字典及选项编辑、编码唯一性、排序、启停、有效选项查询 | 标签颜色及其他业务模块接入 |
| [系统参数](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/OptionController.java) | 管理台站点标题、版权、默认分页和恢复默认 | Logo、站点图标、登录和密码策略、邮件、短信、存储及客户端配置 |
| [日志](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/LogController.java) | 既有知识库 [离线操作看板](../README.md#操作日志与离线看板)，管理接口另记最小操作结果 | 管理日志在线检索、登录会话管理与强制下线 |

通知公告、消息中心、文件中心、应用和租户管理、任务调度及代码生成尚未实现。后续可先做本机公告、阅读状态和个人中心。外发、真实身份与生产存储需要另外的授权和验收。

## 管理接口

[SystemController](src/main/java/com/industrialai/kb/system/SystemController.java) 在 `/api/v1/system` 下提供以下接口。所有请求均携带 `Authorization: Bearer <本轮浏览器凭据>`，使用 Java 自身的环回 Host 和同源 Origin，不接受查询串和自报身份头。请求正文使用 UTF-8 JSON，最多 65,536 字节。响应统一为 `code/message/data/traceId`，禁止缓存。入口和资源不属于冻结的[知识库接口](../openapi.yaml)。

| 方法和相对路径 | 行为 |
| --- | --- |
| `GET /api/v1/system`（基路径本身） | 读取当前用户可见的完整快照，返回版本 `revision` 和 `ETag`。列表分页和查询在页面内进行 |
| `POST /{section}` | 创建一条记录，正文为完整对象 |
| `PUT /{section}/{id}` | 替换一条记录，正文标识须与路径一致 |
| `DELETE /{section}/{id}` | 无正文，仍被引用的记录拒绝删除 |
| `PUT /settings` | 整体更新标题、版权和默认分页 |
| `DELETE /settings` | 无正文，恢复默认站点配置 |
| `GET /dictionaries/{id}/options` | 返回 `revision` 和 `items`，仅含已启用的 `label` 与 `value`，按排序值及编码升序。停用字典返回 404 |

写请求均需携带上一份快照的强版本头，如 `If-Match: "1"`。成功返回 200 和新快照。无版本返回 428，旧版本返回 412。出现冲突或写入结果未知时，先刷新核对，禁止自动覆盖。其余错误包括格式错误 400、未认证 401、无权 403、目标不存在 404、关联或唯一性冲突 409、字段校验错误 422、登记或存储不可用 503。

| 集合 | 完整行示例 |
| --- | --- |
| `departments` | `{"id":"plant","name":"制造中心","parentId":"","sort":10,"enabled":true}` |
| `menus` | `{"id":"basic","name":"基础配置","parentId":"","sort":10,"enabled":true,"target":""}` |
| `roles` | `{"id":"editor","name":"字典维护","menuIds":["dictionaries"],"writeMenuIds":["dictionaries"],"enabled":true}` |
| `users` | `{"id":"<第二名用户的规范小写 UUID>","name":"测试员","departmentId":"plant","roleIds":["editor"],"enabled":true}` |
| `dictionaries` | `{"id":"status","name":"状态","enabled":true,"items":[{"label":"已启用","value":"active","sort":10,"enabled":true}]}` |
| 单例 `settings` | `{"title":"工业知识库","copyright":"","pageSize":10}` |

- `id`（用户除外）和字典项 `value` 使用 `[a-z][a-z0-9_-]{0,31}`。名称和标签 1 至 48 个码点，版权最多 100 个码点，排序 0 至 9999，默认分页可选 10、20、50。每集合上限 256 条，每个字典最多 100 项，树深度最多 12 层。
- `parentId` 为空表示根节点。菜单 `target` 为空表示目录，页面的值限定为上表五个集合名或 `settings`。管理员有固定的六个管理入口。普通用户的导航由已启用角色、菜单和所有父目录共同决定。分配给角色的菜单需先解除授权才能换绑页面。
- 用户管理维护本地资料。只有当前私有登记中有效的浏览器和委派凭据才能通过认证，创建用户不会签发身份。资料停用只限制本管理台。普通用户只读授权范围内的管理数据，站点展示参数随视图返回。用户、角色、菜单和部门的写入权限仅归启动时指定的管理员。任何管理权限均不能授予知识库访问权。

## 存储与运行边界

[启动配置](../kb-server/src/main/java/com/industrialai/kb/config/SystemConfiguration.java)要求 `dev`、`KB_DEV_ENABLED=true` 和 `KB_SYSTEM_ADMIN` 为已登记主体的规范小写 UUID。未指定管理员时不会创建管理文件或注册页面与接口。不支持生产 profile。启动脚本自动设置子进程参数。知识库路由也遵循原开发开关，但管理台不请求知识库或 Python。

本地虚构实例使用 `java/.run/<实例名>/` 保存 `subjects.txt`、`system-state.json` 和 `system-state.lock`。同一实例只允许一个写进程，总快照上限 2 MiB。每次写入校验完整关系及版本后，以同目录临时文件原子替换快照。重启时重新校验管理员绑定和数据格式。运行中检测到外部修改会拒绝继续读写。请保留原主体及快照，不要手改文件。切换到新的 `-Instance` 可独立试用。此方式只用于本机虚构数据，未建立生产数据库或企业授权真源。
