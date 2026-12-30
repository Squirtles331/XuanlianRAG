# 玄链知库管理后台验收记录

## 对照原则

采用 [ContiNew Admin UI v4.2.0](https://github.com/continew-org/continew-admin-ui/tree/v4.2.0) 的混合导航、分组菜单、多页签和明亮主题。登录参考左右分栏，工作台采用信息面板和快捷入口，用户管理采用部门树加数据表。保留玄链知库图形和本机开发凭据。对照的是布局与交互，未声明与外部演示站像素一致。

## 业务路径和接口

登录页为 `/admin/#/login`。使用 `POST /api/v1/system/login` 登录、`DELETE /api/v1/system/logout` 退出。其余页面在切换和刷新时通过 `GET /api/v1/system` 读取当前可见快照。表中的相对接口均位于该前缀下。增改删分别使用集合 POST、单项 PUT 和单项 DELETE。查询、过滤和分页仅针对当前获准读取的数据。

| 页面 | Hash 路径 | 对照项目 | 数据来源与操作 |
| --- | --- | --- | --- |
| 工作台 | `#/home` | 欢迎区、指标卡、最近消息和快捷方式 | 读取快照中的消息、文件、用户、会话、日志统计 |
| 消息中心 | `#/inbox` | 消息分类、正文抽屉、已读状态 | PUT inbox、PUT / DELETE inbox/{id} |
| 文件管理 | `#/files` | 文件夹、列表与网格、预览、回收站 | POST files、PUT / DELETE files/{id}、GET files/{id}/content |
| 个人中心 | `#/profile` | 资料编辑、角色与部门信息 | PUT profile |
| 用户管理 | `#/users` | 左部门树、右筛选表、详情与用户编辑、导入导出 | users 增改删、POST imports/users |
| 角色管理 | `#/roles` | 授权菜单树、查看与编辑范围、批量授权 | roles 增改删、POST grants/{roleId} |
| 部门管理 | `#/departments` | 层级折叠、移动、排序、启停、导入导出 | departments 增改删、POST imports/departments |
| 菜单管理 | `#/menus` | 目录树、关联的页面目标、排序与启停 | menus 增改删 |
| 字典管理 | `#/dictionaries` | 字典列表、字典项、颜色及生效预览 | dictionaries 增改删、GET dictionaries/{id}/options |
| 系统配置 | `#/settings` | 基础参数和站点外观分栏、主题与标志 | PUT / DELETE settings、PUT branding |
| 通知公告 | `#/notices` | 收件人、草稿、定时、发布、撤回 | notices 增改删 |
| 存储配置 | `#/storage` | 上传开关、文件大小、个人配额 | PUT storage |
| 在线用户 | `#/online` | 用户别名、会话起止、强制下线 | 读取 monitor.sessions、DELETE online/{publicId} |
| 系统日志 | `#/logs` | 登录与操作分栏、条件筛选、详情、CSV 导出 | 读取 monitor.logs，本地生成 CSV |
| 登录安全 | `#/security` | 登录策略、并发限制、失败保护 | PUT / DELETE security |
| 应用管理 | `#/applications` | 应用授权、启停、一次性凭据与重置 | applications 增改删及 rotate |
| 任务管理 | `#/tasks` | 固定频率与六段 Cron、执行与启停 | tasks 增改删及 enable、disable、run |
| 任务日志 | `#/taskLogs` | 执行摘要、筛选、待执行批次停止与重试 | 读取 tasks.logs、PUT tasks/{id} 的 stop、retry |
| 代码生成 | `#/generator` | 同步表结构、字段绑定、预览、ZIP 下载 | generator 增改删、GET generator/{id}/preview 或 archive |

工作台、消息、文件及个人中心面向所有已登记且有访问权的用户。普通成员可进入服务端授权的组织管理页面，编辑权限由服务端的可写清单决定。开发、监控、公告管理及存储配置仅向管理员开放。身份失效时立即清理客户端数据，收回页面权限在下一次换页、刷新或请求时生效。

## 2026-12-30 公共组件复用

本轮在 `d054299` 的基础上引入 [ContiNew Admin UI v4.2.0 的组件源文件](https://github.com/continew-org/continew-admin-ui/tree/67da8a3e7326c32fe7fc9f4bd856cb04552578e1/src/components)。以下范围有重叠，共涉及 14 个业务页面。保留工作台、消息中心、系统配置、存储配置、登录安全及独立登录页已有实现。

| 公共组件 | 页面范围 |
| --- | --- |
| GiTable、ColumnSetting | 用户、角色、部门、菜单、字典项、通知公告、在线用户、系统日志、应用、任务、任务日志、代码生成，共 12 页 |
| GiForm | 上述列表中除字典外的 11 个查询栏，以及个人中心资料编辑，共 12 页 |
| GiPageLayout | 用户、字典、文件的可折叠侧栏，共 3 页 |
| GiCellAvatar、Avatar、GiCellTags、GiCellStatus、GiCellTag | 用户、角色、部门、菜单、字典、应用，共 6 页，按字段使用 |

依赖通过锁文件全新安装，`npm ls --depth=0`、ESLint、类型检查和 9 个测试文件的 82 项单测通过。两次 Vue 构建的 25 个文件 SHA-256 逐项一致。新增列拖动依赖 `vue-draggable-plus@0.6.1`，实际使用 Arco 2.59.0 的弹层开关和本地分页。

本机 Maven 离线 `clean verify` 通过全部 392 项 Java 测试。安装包内 25 个后台文件均与构建产物一致，并核对入口脚本中 3 份许可全文。使用 Java 同源测试实例和虚构数据执行以下检查。

| 测试 | 本轮结果 |
| --- | --- |
| `node web/admin/qa/browser.mjs 31706 18706 full` | 19 页在 1440、1920、1366、768 和 375 像素宽度的 95 项检查均通过。运行时错误和越界请求均为 0 |
| 公共组件交互 | 侧栏折叠与展开、表格密度、全屏和 Esc 退出、键盘与鼠标排序、固定列、全选与取消、跨页保存和恢复默认均通过 |
| 权限与业务回归 | 只读成员与撤权、强制下线、资料编辑、文件、消息与公告、应用、任务、代码生成、日志导出、并发版本冲突与退出均通过 |
| 原管理台 `Test-KbSystem.cjs` | 独立实例 31707 在 main 阶段 28 项、重启后 reopen 阶段 22 项均通过 |

首次全量检查把操作日志的选择框占位文字当作普通文本定位。核对实际输入控件后，改为检查占位属性，并增加切回登录日志后该字段消失的检查，完整流程复测通过。前台未改动，下节的前台结果属于初版回归，本轮未重复执行前台 Ardot 比对。

## 2026-12-30 初版回归（d054299）

基于 `master` 的 `6d3e1e9`，使用 Windows 11、Node 22.23.4、npm 11.6.0、Playwright 1.58.2、Chromium 145.0.7632.6、JDK 17.0.8 和 Maven 3.9.11。浏览器通过同源地址连接 Java 测试实例，使用两名虚构用户。新旧管理台各使用独立实例。

| 项目 | 结果 |
| --- | --- |
| 新后台依赖、静态检查与单测 | `npm ci`、`npm ls --depth=0`、`npm run lint` 通过，`npm test` 的 6 个文件共 64 项通过 |
| 构建和打包 | 两次 `npm run build` 的 21 个产物逐项 SHA-256 一致，Java 包内 21 项均与最终构建匹配 |
| Java 工程 | 使用本机 Maven Central 缓存离线执行 `clean verify`，392 项通过，无跳过、失败或错误 |
| 新后台浏览器测试 | `node web/admin/qa/browser.mjs 31629 18629 full` 通过。19 页分别在 1920、1440、1366、768、375 像素宽度检查，共 95 项。另留存登录页与 19 页桌面截图 |
| 原管理台浏览器测试 | `Test-KbSystem.cjs` 的 main 阶段 28 项、重启后的 reopen 阶段 22 项通过 |
| 前台构建和业务回归 | lint、两种构建及构建隔离检查通过。312 项单测、31 个产品场景、41 条交互流程和 263 页工作台检查通过，覆盖 1,052 组工作台布局 |
| 前台 Ardot 基准比对 | 使用已有的本机 Ardot 基准图。263 项几何检查、2,104 项响应式检查通过。263 张图均有像素差异，无缺图或尺寸不一致。前台仍未达到逐像素一致 |
| 仓库静态校验 | Python 3.14 执行 `tools/validate_starter.py --self-test` 通过，含 4 项反向用例 |

回归时修复了撤权后的重复读取和弹窗未关闭问题。重新验证了撤权退回工作台、强制下线、过期数据清理、并发写入冲突后刷新，以及文件回收与恢复、消息、任务执行与重试、应用凭据重置和生成结果下载。前台流程测试首次缺少验收服务，视觉检查首次缺少本地基准，补齐后均已重跑。

本次安装提示 ESLint 9.39.2 已停止支持。当前保留与前台相同的锁定版本。以上为本机工程验证，未运行生产部署或真实客户验收。

## 验收方式

使用[启动和验证说明](README.md)中的测试实例。完整运行输出一个新的私有目录，包含 `summary.json`、登录图和与 Hash 对应的 19 张页面截图。上述截图在虚构实例执行业务变更前采集。另存的 `columns.png` 展示添加虚构成员后的列设置，截图遮盖账号标识。Java 测试实例目录不纳入 Git，凭据、应用密钥、用户原始数据和完整服务日志不进入报告。

浏览器检查覆盖菜单、页签、响应式页面、授权与撤权、文件读写、消息、调度、生成方案、策略、冲突和退出。矩阵列出页面已实现的能力，未逐一穷举每个字段、所有操作组合和浏览器。生产身份、外部服务、租户隔离与正式部署仍需单独验收。
