# 业务前端回归记录 · 2026-12-30

本轮在 `web/frontend/` 增量实现 19 个模块、263 条业务路径。已从本机 Ardot 读回文件 `762439363313813` 的 263 个节点，逐一校验编号和 2560 × 1392 尺寸。[路由与逐页截图](PAGES.md)包括所有入口、可用范围和差异图。[机器可读结果](results.json)保存路径、测试环境、命令、退出码、源文件和图像摘要。仓库基线为 `ecd2420104a563bad5a3f500edb14b824d8c000a`，改动保留在工作区。

## 业务验证

在[登录页](http://127.0.0.1:5173/login)输入本次授权的浏览器开发凭据，通过后进入知识库目录。从工作台或“全部功能”进入各模块。桌面按 `Ctrl+K`，移动端打开导航。菜单搜索支持页面名和字段。访问需要登录的页面时，刷新会清空登录状态和本次草稿。

| 检查 | 本次结果 |
| --- | --- |
| Node 与浏览器 | v22.23.4 · Chromium 145.0.7632.6 |
| 代码与构建 | ESLint、Vue 类型检查、业务及验收构建、两套产物隔离检查、依赖树和 Git 差异检查通过 |
| Vitest | 16 个文件，311 项通过 |
| 业务页面 | 263 / 263，含登录、10 个公开帮助入口、252 个需认证入口 |
| 业务布局 | 2560、1440、375、320 四档宽度共 1052 次，未检测到页面级横向溢出 |
| 业务交互 | 20 个场景，宽度 2560、1440、1200、1199、768、375、320，无违规请求或脚本异常 |
| 与定稿逐图比较 | 263 张业务截图，平均异色像素占比 20.00% |

浏览器交互使用本机隔离夹具，实测了 登录、授权目录、知识库详情、设置编辑、保存冲突、采用最新值、重新编辑、输入校验、设置生效、新建问答、问答、历史会话、零命中、工作台问题交接、预算测算、校对切片、共享复核草稿、本地资料清单、工作流校验、草稿快照比较。额外核对了菜单和键盘进入、问题带入但不自动发送、共享申请与复核意见互相关联、未接通的提交按钮禁用、退出重登后草稿清空。截图可在[业务交互目录](../../../target/product-2026-12-30T06-07-25-837Z-0qXQDL/)查看。

## 能力边界

- 现有 [Java BFF 契约](../../../../../java/openapi.yaml)提供授权知识库、会话、消息、检索设置共八个业务操作。另有带知识库 ID 的详情、问答、历史、设置四种资源路径。保留单个掩码凭据。生产包不含验收场景和测试夹具。
- 已接入 [Headless UI for Vue](https://headlessui.com/v1/vue/dialog) 的弹窗、单选组、选择列表、开关、折叠区域和标签页。Vue 3、TypeScript、Pinia 与原生 CSS 延续原工程。
- 121 个表单、复核和计算入口支持本次登录的本地草稿。可核对文件元数据、从校对文本预览切片、逐台计算联网率、分批测算预算、编辑章节并比较和恢复快照，以及连接与校验工作流节点。所有这些操作均未向项目写入数据。
- 61 个记录入口、12 个执行前确认入口以及运行指标页保留服务端未接通提示和关联操作。账号管理、审批签核、上传、执行、上线、治理等需要相应服务支持。本轮未对真实企业服务、真实审批、客户资料或生产部署做验收。

## Ardot 视觉差异

业务截图以空白输入、未接通状态及受控测试库为准。按同尺寸原图逐像素比较，任一 RGBA 通道不同即计为差异，包含文字、抗锯齿、数据和控件状态变化。初次比较为 37.70%。依据图层修正详情栏色值、分栏比例、卡片外边距、六步导航后为 20.00%。263 张业务图仍有差异。该指标不代表功能完成度，也不作为像素一致性通过的证明。

差异较大的页面如下，建议结合原图与业务截图查看。

| 编号 | 业务标题 | 整图差异 |
| --- | --- | --- |
| B14.06 | [隔离调试](../../../target/workbench-2026-12-30T06-07-21-727Z-ZJyOw0/B14.06.png) | 50.74% |
| B01.08 | [会话状态](../../../target/workbench-2026-12-30T06-07-21-727Z-ZJyOw0/B01.08.png) | 49.39% |
| B08.02 | [提纲确认](../../../target/workbench-2026-12-30T06-07-21-727Z-ZJyOw0/B08.02.png) | 47.65% |
| B10.02 | [草稿预览](../../../target/workbench-2026-12-30T06-07-21-727Z-ZJyOw0/B10.02.png) | 47.57% |
| B14.07 | [校验结果](../../../target/workbench-2026-12-30T06-07-21-727Z-ZJyOw0/B14.07.png) | 47.41% |
| B08.08 | [核对草稿与恢复编辑](../../../target/workbench-2026-12-30T06-07-21-727Z-ZJyOw0/B08.08.png) | 46.03% |

独立验收入口单列核查。41 个流程场景通过，原尺寸位置检查 263 页，额外重排 2104 次通过。原始图层核对覆盖 11130 个标记点，最大偏差 1 CSS 像素。这组位置结果只适用于独立验收入口。

## 复测与证据

命令从 `web/frontend/` 执行。验收回归依赖本机 5174 服务及原始 Ardot 导出。详细准备步骤见[前端说明](../../../README.md)。日志及 PNG 在本机 `target` 保存，清理构建目录会删除这些文件。此报告和 results.json 保留摘要。

| 命令 | 退出码 | 日志 |
| --- | --- | --- |
| `npm run lint` | 0 | [查看](../../../target/business-release-1407/lint.log) |
| `npm test` | 0 | [查看](../../../target/business-release-1407/tests.log) |
| `npm run build` | 0 | [查看](../../../target/business-release-1407/build.log) |
| `npm run build:design` | 0 | [查看](../../../target/business-release-1407/design.log) |
| `node qa/check-build.mjs` | 0 | [查看](../../../target/business-release-1407/isolation.log) |
| `npm ls @headlessui/vue @tanstack/vue-virtual @tanstack/virtual-core` | 0 | [查看](../../../target/business-release-1407/deps.log) |
| `npm run test:product -- --screenshots` | 0 | [查看](../../../target/business-release-1407/product.log) |
| `npm run test:workbench` | 0 | [查看](../../../target/business-release-1407/workbench.log) |
| `node qa/compare-workbench.mjs workbench-2026-12-30T06-07-21-727Z-ZJyOw0` | 0 | [查看](../../../target/business-release-1407/business-pixels.log) |
| `npm run test:flows` | 0 | [查看](../../../target/business-release-1407/flows.log) |
| `npm run test:visual` | 0 | [查看](../../../target/business-release-1407/visual.log) |
| `node qa/check-layers.mjs visual-2026-12-30T06-08-42-875Z-eeFYIl` | 0 | [查看](../../../target/business-release-1407/layers.log) |
| `git diff --check -- .` | 0 | [查看](../../../target/business-release-1407/diff.log) |
| `node target/business-release-1407/devcheck.mjs` | 0 | [查看](../../../target/business-release-1407/devcheck-retry.log) |

本机 5173 入口另行验证了受保护深链、登录页、邀请注册说明和返回登录。附加检查首次未找到默认 headless shell，指定同一 Playwright 安装的 Chromium 后通过。初次静态检查发现组件命名及问答模板绑定问题，均已在源码修复并复测。此前各轮日志另存于 `target/business-pass-1`、`target/business-pass-2` 和 `target/business-release-1400`。
