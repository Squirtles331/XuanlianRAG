# 玄链知库管理后台

这是单独构建的 Vue 3 管理应用。界面参考 [ContiNew Admin UI v4.2.0 的混合导航](https://github.com/continew-org/continew-admin-ui/blob/v4.2.0/src/layout/LayoutMix.vue) 和[用户管理布局](https://github.com/continew-org/continew-admin-ui/blob/v4.2.0/src/views/system/user/index.vue)。页面使用 Arco Design Vue 2.59.0。服务、权限、菜单目标和可操作字段沿用本仓库的[本机管理接口](../../java/kb-system/README.md#管理接口)。

## 启动

在 Windows 的 NTFS 工作区使用 Node 22.23.4、PowerShell 7.2 以上、JDK 17、Maven 3.9。从仓库根目录依次执行。

```powershell
Set-Location web/admin
npm ci
npm run lint
npm test
npm run build
Set-Location ../../java
mvn -B -ntp clean verify
pwsh -NoProfile -File ./scripts/Start-KbSystem.ps1 -Port 8080 -Instance system
```

打开 [新版后台](http://127.0.0.1:8080/admin/) 或 [原管理台](http://127.0.0.1:8080/system/)，地址末尾保留斜线。脚本给出本轮本机私有登记文件的位置，只使用浏览器凭据登录。不要将登记内容写入 URL、构建参数、日志或截图。关闭服务按 Ctrl+C。

- 新后台入口为 `/admin/`，Hash 保留在浏览器中。Maven 从 `dist` 打包入口与 JS、CSS 文件。未构建后台时，原管理台和 Java 工程仍可单独运行，新入口返回 404。
- `npm run dev` 只监听源文件并构建。调试已打包的同源页面时需重新构建 Java 并重启实例。后台与前台分开安装和构建，前台不加载后台脚本或样式。
- 登录和退出、读写冲突、会话失效均由管理接口控制。切换页面时重新获取当前可见数据。刷新浏览器需要重新登录，工具栏刷新按钮只重读数据。版本冲突或结果不明时先核对最新内容，禁止自动重发。
- 仅本机开发模式启用。用户和部门属于管理台本机资料，赋予管理角色不会授予知识库访问权。当前未接入企业单点登录、租户隔离或生产存储。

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

测试自动读取同编号测试目录的两名虚构用户，覆盖 19 个页面、5 档宽度、菜单导航、权限变化、内容与调度操作、写入冲突和退出。只读界面复测可在参数后加 `visual`，仍会创建及退出测试会话。服务端已有测试和旧管理台浏览器用例见[管理台验证说明](../../java/kb-system/README.md)。

页面对照和实测范围见[验收记录](ACCEPTANCE.md)。
