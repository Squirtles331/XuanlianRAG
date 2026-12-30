# 业务前端回归记录 · 2026-12-30

本轮在 `web/frontend/` 增量实现 19 个模块、263 条业务路径。已从本机 Ardot 读回文件 `762439363313813` 的 263 个节点，逐一校验编号和 2560 × 1392 尺寸。[路由与逐页截图](PAGES.md)包括所有入口、可用范围和差异图。[机器可读结果](results.json)保存路径、测试环境、命令、退出码、源文件和图像摘要。仓库基线为 `650f572e400ee2bf1211f04d311b05cef31ca443`，改动保留在工作区。

## 业务验证

在[登录页](http://127.0.0.1:5173/login)输入本次授权的浏览器开发凭据，通过后进入知识库目录。从工作台或“全部功能”进入各模块。桌面按 `Ctrl+K`，移动端打开导航。菜单搜索支持页面名和字段。访问需要登录的页面时，刷新会清空登录状态和本次草稿。

| 检查 | 本次结果 |
| --- | --- |
| Node 与浏览器 | v22.23.4 · Chromium 145.0.7632.6 |
| 代码与构建 | ESLint、Vue 类型检查、业务及验收构建、两套产物隔离检查、依赖树和 Git 差异检查通过 |
| Vitest | 16 个文件，312 项通过 |
| 业务页面 | 263 / 263，含登录、10 个公开帮助入口、252 个需认证入口 |
| 业务布局 | 2560、1440、375、320 四档宽度共 1052 次，未检测到页面级横向溢出 |
| 业务交互 | 31 个场景，宽度 2560、1440、1200、1199、768、375、320，无违规请求或脚本异常 |
| 与定稿逐图比较 | 263 张业务截图，平均异色像素占比 11.17% |

浏览器交互使用本机隔离夹具，实测了 登录、授权目录、知识库详情、设置编辑、保存冲突、采用最新值、重新编辑、输入校验、设置生效、新建问答、问答、历史会话、零命中、工作台问题交接、预算测算、校对切片、知识发布前核对、共享复核草稿、工作流条件变更、权限申请、分期排期、协同任务树、样例脱敏、版本评测、实验对比、助手回滚、子任务重试范围、拟外发字段审核、本地资料清单、工作流校验、草稿快照比较。额外核对了菜单和键盘进入、问题带入但不自动发送、共享申请与复核意见互相关联、未接通的提交按钮禁用、退出重登后草稿清空。截图可在[业务交互目录](../../../target/product-2026-12-30T09-13-28-277Z-jojnQ0/)查看。

## 能力边界

- 现有 [Java BFF 契约](../../../../../java/openapi.yaml)提供授权知识库、会话、消息、检索设置共八个业务操作。另有带知识库 ID 的详情、问答、历史、设置四种资源路径。保留单个掩码凭据。生产包不含验收场景和测试夹具。
- 已接入 [Headless UI for Vue](https://headlessui.com/v1/vue/dialog) 的弹窗、单选组、选择列表、开关、折叠区域和标签页。Vue 3、TypeScript、Pinia 与原生 CSS 延续原工程。
- 121 个表单、复核和计算入口支持本次登录的本地草稿。可核对文件元数据、从校对文本预览切片、逐台计算联网率、分批测算预算、编辑章节并比较和恢复快照，以及连接与校验工作流节点。所有这些操作均未向项目写入数据。
- 61 个记录入口、12 个执行前确认入口以及运行指标页保留服务端未接通提示和关联操作。账号管理、审批签核、上传、执行、上线、治理等需要相应服务支持。本轮未对真实企业服务、真实审批、客户资料或生产部署做验收。

## Ardot 视觉差异

业务截图以空白输入、未接通状态及受控测试库为准。按同尺寸原图逐像素比较，任一 RGBA 通道不同即计为差异，包含文字、抗锯齿、数据和控件状态变化。[上轮业务截图](../20261230-1400/REPORT.md)为 20.00%。本轮按差异从大到小修正，前一批为 13.17%。针对回滚双栏、历史来源、审批对照、评测、时间轴与草稿交接再次调整后为 11.17%。263 张业务图仍有差异。该指标不代表功能完成度，也不作为像素一致性通过的证明。

与上轮逐页比较，213 张差异下降，26 张差异上升，24 张不变。变化同时受控件布局、空白输入、状态提示、文字与渲染差异影响。业务画面保留未获取、未接通和未审批的实际状态。没有把定稿中的示例值补入业务页面。

### 上轮差异最大的十页

| 页面 | 业务入口 | 上轮 | 首轮 | 二轮 | 三轮 | 最终 |
| --- | --- | --- | --- | --- | --- | --- |
| [B14.06](https://ardot.tencent.com/file/762439363313813?node_id=4%3A3056) | [隔离调试](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B14.06.png) | 50.74% | 5.38% | 5.38% | 5.38% | [5.38%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B14.06.png) |
| [B01.08](https://ardot.tencent.com/file/762439363313813?node_id=4%3A5596) | [会话状态](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B01.08.png) | 49.39% | 4.46% | 4.46% | 4.46% | [4.46%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B01.08.png) |
| [B08.02](https://ardot.tencent.com/file/762439363313813?node_id=4%3A7868) | [提纲确认](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B08.02.png) | 47.65% | 6.91% | 6.91% | 6.91% | [6.91%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B08.02.png) |
| [B10.02](https://ardot.tencent.com/file/762439363313813?node_id=4%3A8555) | [草稿预览](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B10.02.png) | 47.57% | 5.56% | 5.56% | 5.56% | [5.56%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B10.02.png) |
| [B14.07](https://ardot.tencent.com/file/762439363313813?node_id=4%3A10387) | [校验结果](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B14.07.png) | 47.41% | 14.11% | 14.11% | 14.11% | [14.11%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B14.07.png) |
| [B08.08](https://ardot.tencent.com/file/762439363313813?node_id=4%3A1984) | [核对草稿与恢复编辑](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B08.08.png) | 46.03% | 13.28% | 13.28% | 13.28% | [13.28%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B08.08.png) |
| [B08.05](https://ardot.tencent.com/file/762439363313813?node_id=4%3A1877) | [比较修改](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B08.05.png) | 45.96% | 16.29% | 16.29% | 16.29% | [16.29%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B08.05.png) |
| [A01.22](https://ardot.tencent.com/file/762439363313813?node_id=4%3A5234) | [消息中心](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/A01.22.png) | 43.34% | 2.81% | 2.81% | 2.81% | [2.81%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/A01.22.png) |
| [A01.16](https://ardot.tencent.com/file/762439363313813?node_id=4%3A4866) | [登录设备](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/A01.16.png) | 43.31% | 2.53% | 2.53% | 2.53% | [2.53%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/A01.16.png) |
| [A01.27](https://ardot.tencent.com/file/762439363313813?node_id=4%3A13437) | [设备注销记录](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/A01.27.png) | 43.29% | 2.59% | 2.59% | 2.59% | [2.59%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/A01.27.png) |

### 第二轮优先修正的十页

| 页面 | 业务入口 | 上轮 | 首轮 | 二轮 | 三轮 | 最终 |
| --- | --- | --- | --- | --- | --- | --- |
| [B14.11](https://ardot.tencent.com/file/762439363313813?node_id=4%3A3290) | [确认回滚](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B14.11.png) | 29.90% | 37.29% | 6.12% | 6.12% | [6.12%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B14.11.png) |
| [B04.10](https://ardot.tencent.com/file/762439363313813?node_id=4%3A1354) | [知识版本回滚](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B04.10.png) | 30.11% | 35.63% | 6.38% | 6.38% | [6.38%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B04.10.png) |
| [B02.12](https://ardot.tencent.com/file/762439363313813?node_id=4%3A645) | [历史来源可用性](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B02.12.png) | 25.03% | 30.44% | 6.17% | 6.17% | [6.17%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B02.12.png) |
| [B17.12](https://ardot.tencent.com/file/762439363313813?node_id=4%3A12186) | [治理回滚](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B17.12.png) | 20.99% | 30.08% | 12.64% | 12.64% | [12.64%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B17.12.png) |
| [B02.10](https://ardot.tencent.com/file/762439363313813?node_id=4%3A533) | [引用撤回核对](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B02.10.png) | 18.10% | 29.75% | 5.38% | 5.38% | [5.38%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B02.10.png) |
| [B18.04](https://ardot.tencent.com/file/762439363313813?node_id=4%3A12364) | [用例入库](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B18.04.png) | 21.03% | 29.00% | 12.63% | 12.63% | [12.63%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B18.04.png) |
| [B16.05](https://ardot.tencent.com/file/762439363313813?node_id=4%3A3498) | [订阅更新](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B16.05.png) | 20.30% | 28.56% | 19.09% | 19.09% | [19.09%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B16.05.png) |
| [B15.07](https://ardot.tencent.com/file/762439363313813?node_id=4%3A10810) | [预算拦截](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B15.07.png) | 21.76% | 27.92% | 14.09% | 14.09% | [14.09%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B15.07.png) |
| [B04.04](https://ardot.tencent.com/file/762439363313813?node_id=4%3A1119) | [审核知识发布申请](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B04.04.png) | 20.09% | 26.55% | 9.33% | 9.33% | [9.33%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B04.04.png) |
| [B17.07](https://ardot.tencent.com/file/762439363313813?node_id=4%3A3743) | [重新申请外发授权](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B17.07.png) | 14.61% | 25.56% | 10.23% | 10.23% | [10.23%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B17.07.png) |

### 追加修正的业务页

| 页面 | 业务入口 | 上轮 | 首轮 | 二轮 | 三轮 | 最终 |
| --- | --- | --- | --- | --- | --- | --- |
| [B01.03](https://ardot.tencent.com/file/762439363313813?node_id=4%3A118) | [我的待办](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B01.03.png) | 14.21% | 22.80% | 22.80% | 4.69% | [4.69%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B01.03.png) |
| [B02.14](https://ardot.tencent.com/file/762439363313813?node_id=4%3A13543) | [保存冲突](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B02.14.png) | 19.22% | 19.22% | 19.22% | 19.22% | [6.12%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B02.14.png) |
| [B02.15](https://ardot.tencent.com/file/762439363313813?node_id=4%3A13600) | [生效设置](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B02.15.png) | 21.41% | 21.41% | 21.41% | 21.41% | [3.93%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B02.15.png) |
| [B02.16](https://ardot.tencent.com/file/762439363313813?node_id=7%3A5) | [项目最新设置](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B02.16.png) | 21.39% | 21.39% | 21.39% | 21.39% | [4.07%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B02.16.png) |
| [B10.06](https://ardot.tencent.com/file/762439363313813?node_id=4%3A2245) | [作废正式成果](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B10.06.png) | 16.70% | 22.45% | 20.38% | 20.38% | [11.12%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B10.06.png) |
| [B11.06](https://ardot.tencent.com/file/762439363313813?node_id=4%3A9121) | [技能版本](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B11.06.png) | 17.61% | 20.09% | 20.09% | 20.09% | [11.70%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B11.06.png) |
| [B12.02](https://ardot.tencent.com/file/762439363313813?node_id=4%3A2357) | [运行详情](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B12.02.png) | 19.34% | 23.27% | 23.27% | 6.81% | [6.81%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B12.02.png) |
| [B12.05](https://ardot.tencent.com/file/762439363313813?node_id=4%3A2427) | [重试失败子任务](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B12.05.png) | 14.52% | 22.35% | 22.35% | 22.35% | [6.07%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B12.05.png) |
| [B13.05](https://ardot.tencent.com/file/762439363313813?node_id=4%3A2903) | [版本评测](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B13.05.png) | 13.75% | 23.37% | 22.51% | 22.51% | [11.17%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B13.05.png) |
| [B13.14](https://ardot.tencent.com/file/762439363313813?node_id=7%3A159) | [回滚申请](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B13.14.png) | 13.94% | 20.87% | 40.31% | 11.64% | [11.64%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B13.14.png) |
| [B14.20](https://ardot.tencent.com/file/762439363313813?node_id=7%3A172) | [发布前对比](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B14.20.png) | 13.65% | 21.17% | 21.92% | 11.88% | [11.88%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B14.20.png) |
| [B17.04](https://ardot.tencent.com/file/762439363313813?node_id=4%3A11547) | [权限矩阵](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B17.04.png) | 20.84% | 21.74% | 21.74% | 21.74% | [12.96%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B17.04.png) |
| [B17.05](https://ardot.tencent.com/file/762439363313813?node_id=4%3A3618) | [授权审核](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B17.05.png) | 21.27% | 21.99% | 21.99% | 21.99% | [6.69%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B17.05.png) |
| [B18.05](https://ardot.tencent.com/file/762439363313813?node_id=4%3A12425) | [实验对比](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B18.05.png) | 12.88% | 20.50% | 41.69% | 13.69% | [13.69%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B18.05.png) |

### 当前差异最大的页面

| 页面 | 业务入口 | 上轮 | 首轮 | 二轮 | 三轮 | 最终 |
| --- | --- | --- | --- | --- | --- | --- |
| [B12.11](https://ardot.tencent.com/file/762439363313813?node_id=4%3A2545) | [外发回执](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B12.11.png) | 17.14% | 19.94% | 19.94% | 19.94% | [19.94%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B12.11.png) |
| [B12.12](https://ardot.tencent.com/file/762439363313813?node_id=4%3A2619) | [未发送记录](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B12.12.png) | 17.10% | 19.89% | 19.89% | 19.89% | [19.89%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B12.12.png) |
| [B03.05](https://ardot.tencent.com/file/762439363313813?node_id=4%3A878) | [撤回项目共享](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B03.05.png) | 14.02% | 19.86% | 19.86% | 19.86% | [19.86%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B03.05.png) |
| [B15.03](https://ardot.tencent.com/file/762439363313813?node_id=4%3A3433) | [协同计划](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B15.03.png) | 27.54% | 19.61% | 19.61% | 19.61% | [19.61%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B15.03.png) |
| [B16.05](https://ardot.tencent.com/file/762439363313813?node_id=4%3A3498) | [订阅更新](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B16.05.png) | 20.30% | 28.56% | 19.09% | 19.09% | [19.09%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B16.05.png) |
| [B09.06](https://ardot.tencent.com/file/762439363313813?node_id=4%3A2119) | [整改复审](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B09.06.png) | 22.90% | 19.01% | 19.01% | 19.01% | [19.01%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B09.06.png) |
| [B04.05](https://ardot.tencent.com/file/762439363313813?node_id=4%3A1209) | [索引构建异常](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B04.05.png) | 16.65% | 18.98% | 18.98% | 18.98% | [18.98%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B04.05.png) |
| [B01.11](https://ardot.tencent.com/file/762439363313813?node_id=7%3A3) | [验收附件](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B01.11.png) | 18.78% | 18.78% | 18.78% | 18.78% | [18.78%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B01.11.png) |
| [B04.02](https://ardot.tencent.com/file/762439363313813?node_id=4%3A940) | [校对提取结果](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B04.02.png) | 21.02% | 21.62% | 18.64% | 18.64% | [18.64%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B04.02.png) |
| [B15.02](https://ardot.tencent.com/file/762439363313813?node_id=4%3A10570) | [委派预览](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B15.02.png) | 18.85% | 18.46% | 18.46% | 18.46% | [18.46%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B15.02.png) |
| [B07.02](https://ardot.tencent.com/file/762439363313813?node_id=4%3A1727) | [分期路线](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B07.02.png) | 16.07% | 24.51% | 18.30% | 18.30% | [18.30%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B07.02.png) |
| [B17.06](https://ardot.tencent.com/file/762439363313813?node_id=4%3A3679) | [审批超时记录](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B17.06.png) | 16.43% | 18.22% | 18.22% | 18.22% | [18.22%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B17.06.png) |
| [B06.06](https://ardot.tencent.com/file/762439363313813?node_id=4%3A7292) | [独立复核](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B06.06.png) | 26.18% | 18.11% | 18.11% | 18.11% | [18.11%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B06.06.png) |
| [B05.01](https://ardot.tencent.com/file/762439363313813?node_id=4%3A6636) | [企业画像](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B05.01.png) | 15.29% | 17.72% | 17.72% | 17.72% | [17.72%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B05.01.png) |

### 相比上轮差异增大的页面

本表列出全部差异增加的业务界面。可点击标题查看实际画面，点击末列打开差异图。颜色或布局变化和业务状态变化均会影响统计。

| 页面 | 业务入口 | 上轮 | 首轮 | 二轮 | 三轮 | 最终 |
| --- | --- | --- | --- | --- | --- | --- |
| [B03.05](https://ardot.tencent.com/file/762439363313813?node_id=4%3A878) | [撤回项目共享](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B03.05.png) | 14.02% | 19.86% | 19.86% | 19.86% | [19.86%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B03.05.png) |
| [B01.04](https://ardot.tencent.com/file/762439363313813?node_id=4%3A5414) | [异常处理](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B01.04.png) | 12.28% | 15.86% | 15.86% | 15.86% | [15.86%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B01.04.png) |
| [B12.11](https://ardot.tencent.com/file/762439363313813?node_id=4%3A2545) | [外发回执](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B12.11.png) | 17.14% | 19.94% | 19.94% | 19.94% | [19.94%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B12.11.png) |
| [B12.12](https://ardot.tencent.com/file/762439363313813?node_id=4%3A2619) | [未发送记录](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B12.12.png) | 17.10% | 19.89% | 19.89% | 19.89% | [19.89%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B12.12.png) |
| [B16.01](https://ardot.tencent.com/file/762439363313813?node_id=4%3A11447) | [资产目录](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B16.01.png) | 13.34% | 16.04% | 16.04% | 16.04% | [16.04%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B16.01.png) |
| [B13.02](https://ardot.tencent.com/file/762439363313813?node_id=4%3A9934) | [注册助手](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B13.02.png) | 10.21% | 12.84% | 12.84% | 12.84% | [12.84%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B13.02.png) |
| [B08.01](https://ardot.tencent.com/file/762439363313813?node_id=4%3A7795) | [材料创建](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B08.01.png) | 11.68% | 14.28% | 14.28% | 14.28% | [14.28%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B08.01.png) |
| [B05.01](https://ardot.tencent.com/file/762439363313813?node_id=4%3A6636) | [企业画像](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B05.01.png) | 15.29% | 17.72% | 17.72% | 17.72% | [17.72%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B05.01.png) |
| [B12.10](https://ardot.tencent.com/file/762439363313813?node_id=4%3A2477) | [核查外发回执](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B12.10.png) | 14.65% | 17.07% | 17.07% | 17.07% | [17.07%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B12.10.png) |
| [B12.03](https://ardot.tencent.com/file/762439363313813?node_id=4%3A9425) | [重新连接](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B12.03.png) | 12.77% | 15.14% | 15.14% | 15.14% | [15.14%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B12.03.png) |
| [B04.05](https://ardot.tencent.com/file/762439363313813?node_id=4%3A1209) | [索引构建异常](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B04.05.png) | 16.65% | 18.98% | 18.98% | 18.98% | [18.98%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B04.05.png) |
| [B07.02](https://ardot.tencent.com/file/762439363313813?node_id=4%3A1727) | [分期路线](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B07.02.png) | 16.07% | 24.51% | 18.30% | 18.30% | [18.30%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B07.02.png) |
| [B03.07](https://ardot.tencent.com/file/762439363313813?node_id=4%3A6168) | [处理进度](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B03.07.png) | 12.85% | 14.82% | 14.82% | 14.82% | [14.82%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B03.07.png) |
| [B13.01](https://ardot.tencent.com/file/762439363313813?node_id=4%3A9865) | [助手列表](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B13.01.png) | 9.40% | 11.37% | 11.37% | 11.37% | [11.37%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B13.01.png) |
| [B15.08](https://ardot.tencent.com/file/762439363313813?node_id=4%3A10865) | [重新执行](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B15.08.png) | 13.15% | 15.11% | 15.11% | 15.11% | [15.11%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B15.08.png) |
| [B11.08](https://ardot.tencent.com/file/762439363313813?node_id=4%3A9248) | [工具回执](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B11.08.png) | 12.78% | 14.66% | 14.66% | 14.66% | [14.66%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B11.08.png) |
| [B08.04](https://ardot.tencent.com/file/762439363313813?node_id=4%3A7925) | [章节生成](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B08.04.png) | 11.98% | 13.79% | 13.79% | 13.79% | [13.79%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B08.04.png) |
| [B17.06](https://ardot.tencent.com/file/762439363313813?node_id=4%3A3679) | [审批超时记录](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B17.06.png) | 16.43% | 18.22% | 18.22% | 18.22% | [18.22%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B17.06.png) |
| [B07.01](https://ardot.tencent.com/file/762439363313813?node_id=4%3A7510) | [目标差距](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B07.01.png) | 13.82% | 15.08% | 15.08% | 15.08% | [15.08%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B07.01.png) |
| [B12.17](https://ardot.tencent.com/file/762439363313813?node_id=4%3A13891) | [重新调度](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B12.17.png) | 11.32% | 12.44% | 12.44% | 12.44% | [12.44%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B12.17.png) |
| [B12.07](https://ardot.tencent.com/file/762439363313813?node_id=4%3A9598) | [暂停任务](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B12.07.png) | 12.11% | 13.12% | 13.12% | 13.12% | [13.12%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B12.07.png) |
| [B18.05](https://ardot.tencent.com/file/762439363313813?node_id=4%3A12425) | [实验对比](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B18.05.png) | 12.88% | 20.50% | 41.69% | 13.69% | [13.69%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B18.05.png) |
| [B04.12](https://ardot.tencent.com/file/762439363313813?node_id=4%3A6573) | [发布退回与修订](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B04.12.png) | 13.97% | 14.66% | 14.66% | 14.66% | [14.66%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B04.12.png) |
| [B01.07](https://ardot.tencent.com/file/762439363313813?node_id=4%3A5536) | [身份与工作场景](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B01.07.png) | 14.07% | 14.42% | 14.42% | 14.42% | [14.42%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B01.07.png) |
| [B11.02](https://ardot.tencent.com/file/762439363313813?node_id=4%3A2294) | [核查偏好来源](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B11.02.png) | 16.94% | 23.31% | 17.13% | 17.13% | [17.13%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B11.02.png) |
| [B15.06](https://ardot.tencent.com/file/762439363313813?node_id=4%3A10748) | [调整计划](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/B15.06.png) | 17.04% | 17.06% | 17.06% | 17.06% | [17.06%](../../../target/workbench-2026-12-30T09-10-13-088Z-1SqOnP/comparison-muZRFV/B15.06.png) |

独立验收入口单列核查，后续业务组件调整未修改验收入口。41 个流程场景通过，原尺寸位置检查 263 页，额外重排 2104 次通过。单独检查了验收入口的原始图层，覆盖 11130 个标记点，最大偏差 1 CSS 像素。这组位置结果只适用于独立验收入口。

## 复测与证据

命令从 `web/frontend/` 执行。验收回归依赖本机 5174 服务及原始 Ardot 导出。详细准备步骤见[前端说明](../../../README.md)。日志及 PNG 在本机 `target` 保存，清理构建目录会删除这些文件。此报告和 results.json 保留摘要。

| 命令 | 退出码 | 日志 |
| --- | --- | --- |
| `npm run lint` | 0 | [查看](../../../target/business-visual-1417/lint-release.log) |
| `npm test` | 0 | [查看](../../../target/business-visual-1417/tests-isolated.log) |
| `npm run build` | 0 | [查看](../../../target/business-visual-1417/build-release.log) |
| `npm run build:design` | 0 | [查看](../../../target/business-visual-1417/design-release.log) |
| `node qa/check-build.mjs` | 0 | [查看](../../../target/business-visual-1417/isolation-release.log) |
| `npm ls @headlessui/vue @tanstack/vue-virtual @tanstack/virtual-core` | 0 | [查看](../../../target/business-visual-1417/deps-release.log) |
| `npm run test:product -- --screenshots` | 0 | [查看](../../../target/business-visual-1417/product-release.log) |
| `npm run test:workbench` | 0 | [查看](../../../target/business-visual-1417/workbench-release.log) |
| `node qa/compare-workbench.mjs workbench-2026-12-30T09-10-13-088Z-1SqOnP` | 0 | [查看](../../../target/business-visual-1417/pixels-release.log) |
| `npm run test:flows` | 0 | [查看](../../../target/business-visual-1417/flows-post.log) |
| `npm run test:visual` | 0 | [查看](../../../target/business-visual-1417/visual-post.log) |
| `node qa/check-layers.mjs visual-2026-12-30T07-29-39-258Z-Oj83DF` | 0 | [查看](../../../target/business-visual-1417/layers-post.log) |
| `git diff --check -- .` | 0 | [查看](../../../target/business-visual-1417/diff-release.log) |
| `node target/business-release-1407/devcheck.mjs` | 0 | [查看](../../../target/business-visual-1417/devcheck-release.log) |

本机 5173 入口另行验证了受保护深链、登录页、邀请注册说明和返回登录。中途发现历史页错误对象可能为空，已修正并通过类型检查。与浏览器并行运行时，访客路由保护用例超过 5 秒，保留[超时日志](../../../target/business-visual-1417/tests-release.log)。结束并行任务后在相同断言和时间限制下完整重跑，312 项通过。排期回读测试最初点到了表头，现按阶段按钮选取。增加了清空后重置选中阶段、授权草稿隔离、复核标记失效与脱敏撤销测试。中间失败日志保留在[历史页类型检查](../../../target/business-visual-1417/interbuild.log)和[排期定位](../../../target/business-visual-1417/product.log)。
