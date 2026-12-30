# 玄链知库管理后台

这是单独构建的 Vue 3 管理应用。界面参考 [ContiNew Admin UI v4.2.0 的混合导航](https://github.com/continew-org/continew-admin-ui/blob/v4.2.0/src/layout/LayoutMix.vue) 和[用户管理布局](https://github.com/continew-org/continew-admin-ui/blob/v4.2.0/src/views/system/user/index.vue)。页面使用 Arco Design Vue 2.59.0。服务、权限、菜单目标和可操作字段沿用本仓库的[本机管理接口](../../java/kb-system/README.md#管理接口)。

## 复用 ContiNew 公共组件

公共组件来自 [ContiNew Admin UI v4.2.0 的组件目录](https://github.com/continew-org/continew-admin-ui/tree/67da8a3e7326c32fe7fc9f4bd856cb04552578e1/src/components)。上游将其放在应用源码中。本工程按需引入并适配显式导入、原生 CSS 和既有权限模型。后续新增同类业务优先使用以下入口。

| 入口 | 适用场景 | 项目中的用法 |
| --- | --- | --- |
| [GiPageLayout](src/components/GiPageLayout/index.vue) | 左侧导航与右侧内容 | 用户、字典、文件。通过 `#left` 提供可折叠侧栏，窄屏自动上下排列 |
| [GiForm](src/components/GiForm/src/GiForm.vue) | 列表筛选、资料编辑 | 用 `ColumnItem` 描述字段，支持条件显示、响应式栅格、重置与控件插槽。筛选只读当前授权数据 |
| [GiTable](src/components/GiTable/src/GiTable.vue) 和 [ColumnSetting](src/components/GiTable/src/components/ColumnSetting.vue) | 列表工具、列管理与表格全屏 | [PanelTable](src/components/PanelTable.vue) 只负责传入当前页面、快照刷新与分页设置。业务页提供行、授权列、操作栏与单元格插槽 |
| [GiCell](src/components/GiCell) 和 [Avatar](src/components/Avatar/index.vue) | 头像、状态、字典和多标签展示 | 复用姓名头像、溢出标签和状态图标。权限与状态值由页面传入 |

表格工具支持刷新、四档密度、全屏、拖动调整列宽，以及左右固定、显示和排序。列设置中的拖动手柄也可用上下方向键调整顺序。点击保存后，浏览器为该页面保留列键、顺序、显隐和固定方向，同一浏览器的其他登录也会使用此布局。恢复默认会清除该页偏好。渲染时始终从当前授权列取交集，偏好不包含行数据、身份或凭据。窄屏空间不足时暂时解除固定。

上游组件版权归 Charles7c Authors，遵循 [Apache-2.0](licenses/ContiNew-Admin-UI.txt)。列拖动使用 [vue-draggable-plus](licenses/vue-draggable-plus.txt) 及内含的 [Sortable](licenses/Sortable.txt)，均为 MIT 许可。适配说明位于对应源文件，许可文本也随构建入口分发。更新时按上述提交对照上游源码，复查权限、窄屏与浏览器用例。

## 启动

在 Windows 的 NTFS 工作区使用 Node 22.23.4、PowerShell 7.2 以上、JDK 17、Maven 3.9。从仓库根目录依次执行。

```powershell
Set-Location web/admin
npm ci
npm run lint
npm test
npm run build
Set-Location ../../java
$env:KB_REQUIRE_ADMIN_UI = "true"
mvn -B -ntp clean verify
pwsh -NoProfile -File ./scripts/Start-KbSystem.ps1 -Port 8080 -Instance system
```

打开[管理后台](http://127.0.0.1:8080/admin/)，地址末尾保留斜线。脚本给出本轮本机私有登记文件的位置。不要将登记内容写入 URL、构建参数、日志或截图。关闭服务按 Ctrl+C。

1. 首次开通时选择「凭据登录」，平台管理员使用 `users[0].browser.token`，租户管理员使用已绑定的 `systemUsers` 条目中的 `browser.token`。如果本人已设置密码，须一并填写。
2. 在「个人中心」点击「设置账号密码」。平台及租户管理员的默认用户名都是 `admin`，成员可自行设置用户名。保存后本人所有会话退出。没有通用初始密码。
3. 默认选中「平台账号」。平台用户直接输入用户名和密码。租户用户选择「租户账号」，再填写租户编码和该租户下的用户名、密码。密码过期或管理员重置后，登录页会提示再次填写原密码或临时密码，并设置新密码。
4. 平台在「密码与登录配置」启用图形验证码后，所有空间登录时需填写五位数字。可点击图片更换，验证失败后自动刷新。浏览器仅在内存中持有当前会话，个人中心可手动轮换令牌。
5. 登录页右上角提供同源 [Swagger 接口文档](http://127.0.0.1:8080/swagger-ui/index.html)。

- 管理后台统一使用 `/admin/`，Hash 保留在浏览器中。原 `/system/` 界面和资源已删除。管理 API 前缀保持 `/api/v1/system`，PDF 预览模块由 Java 从同源 WebJar 提供。
- Maven 从 `dist` 打包入口与 JS、CSS 文件。只构建 Java 且没有前端产物时，页面返回 404。完整验证设置 `KB_REQUIRE_ADMIN_UI=true`，此时缺少入口将导致验证失败。
- `npm run dev` 只监听源文件并构建。调试已打包的同源页面时需重新构建 Java 并重启实例。后台与前台分开安装和构建，前台不加载后台脚本或样式。
- 登录和退出、读写冲突、会话失效均由管理接口控制。切换页面时重新获取当前可见数据。刷新浏览器需要重新登录，工具栏刷新按钮只重读数据。版本冲突或结果不明时先核对最新内容，禁止自动重发。
- 仅本机开发模式启用。用户和部门属于管理台本机资料，赋予管理角色不会授予知识库访问权。租户用户只看到本机 Java 快照授予的模块。平台管理员在租户中心维护套餐与租户。短信、邮件和对象存储仅维护本机配置、引用与预览，不访问外部服务商。当前未接入企业单点登录或生产存储。

## 验证

从仓库根目录使用新编号启动专用虚构测试实例。下列测试会写入该实例并在其受限目录中输出页面截图及结果。每次完整重跑使用新编号，避免重复创建验证数据。

```powershell
pwsh -NoProfile -File java/scripts/Start-KbSystem.ps1 -Port 18680 -Instance check-vue-31680
```

在另一个终端进入 `web/admin`。首次运行需有与锁文件匹配的 Playwright Chromium。

```powershell
npx playwright install chromium
npm run test:browser -- 31680 18680
```

测试读取同编号测试目录里的虚构登录信息，完整覆盖 27 个页面、5 档宽度、组织权限、租户与套餐、轮换会话、登录保护、内容与调度操作、版本冲突和退出。所有页面通过同源 Java 服务验证。服务端接口与限制见[管理台说明](../../java/kb-system/README.md)。

在命令末尾追加 `tenant`、`channels`、`insights`、`access`、`images`、`objectStore` 或 `fileTools` 可分别复测对应功能。兼容已使用的 `dashboard`、`storage`、`files`，分别对应 `insights`、`objectStore`、`fileTools`。追加 `visual` 仅检查响应式布局、导航和主题切换。完整测试通过后停止并重启同名实例，再执行 `npm run test:browser -- 31680 18680 reopen`，核对持久化数据和租户权限。

页面对照和实测范围见[验收记录](ACCEPTANCE.md)。

请另启一个编号和端口均独立的虚构测试实例，追加 `auth` 复验平台和租户账号开通、密码登录和会话轮换。此模式会设置随机密码，仅在当前进程内使用，结束后不能继续使用该实例执行重启复验。运行 `node qa/docs.mjs 31680 18680` 可对相应测试实例单独核对 Swagger 文档、验证码调试和知识库文档只读限制。
