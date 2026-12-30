# 知库助手 · 本机工作台与设计验收

前端使用 Vue 3、Vite、TypeScript、原生 CSS、Pinia 和 Vue Router。六个业务页面通过同源 Java BFF 调用[八项知识库接口](../services/java/openapi.yaml)。服务边界和交互约定见[工作台架构决策](../docs/adr/ADR-KB-0208-workspace.md)。

## 查看定稿

[Ardot 定稿](https://ardot.tencent.com/file/762439363313813?node_id=4%3A1) 的验收窗口为 2560 × 1392 CSS 像素、浏览器缩放 100%。业务界面与独立验收页共用品牌插画、图标、侧栏和基础样式。业务入口仅提供已有八项 API 支持的行为，使用单个掩码凭据接入。桌面菜单与原生窗口按钮在验收入口中用于对照版式。

使用 Node 22.23.4，在 `web/` 安装锁定依赖后运行以下命令。

```powershell
npm ci
npm run design
```

打开 [工作台](http://127.0.0.1:5174/#/B01.01)、[企业登录](http://127.0.0.1:5174/#/A01.01)、[问答与来源](http://127.0.0.1:5174/#/B02.04) 或 [工作流画布](http://127.0.0.1:5174/#/B14.03)。按 `/` 或 `Ctrl+K` 查找画框、切换角色和流程。目录可按 Ardot 节点 ID 检索、打开对应原稿，也可以勾选“只看已取得 Ardot 控件树的画框”。按 `Alt+↑` 或 `Alt+↓` 依次查看。验收入口仅包含虚构样例，不连接业务服务，不接收真实资料、密码或凭据。刷新后清空交互状态。流程中的申请、复核、签核、执行结果均为独立样例，不会产生实际授权或外发。

`acceptance/manifest.json` 记录 263 张定稿界面与节点的映射，另有 10 张规范页作为设计依据。已取得 A01.01 至 B08.02 共 112 张的控件树，见 `acceptance/scenes/`。项目导航来自 Ardot 主组件 [4:4072](https://ardot.tencent.com/file/762439363313813?node_id=4%3A4072)，由转换脚本生成 `src/assets/v3/navigation.json`。B01.05、B01.10、B01.11 和 B01.12 使用 [7:190](https://ardot.tencent.com/file/762439363313813?node_id=7%3A190) 的审核员导航。B14.03 的画布依据单独量取的节点和连接实现。其余 150 张按已读取的结构、标题及流程编写，完整控件仍待核对。验收入口的“全部功能”目录会显示当前画框的核对范围。没有原图基准时无法给出像素还原结论。

## 工程目录

目录参考 [ContiNew Admin UI](https://github.com/continew-org/continew-admin-ui) 的分层方式。`@/` 指向 `src/`，由 Vite 和 TypeScript 同步解析。页面、业务状态与传输逻辑依次分层。

| 目录 | 职责 |
| --- | --- |
| `config/vite` | 开发代理和预览服务器的环回地址 |
| `src/config`、`src/layout` | 导航链接、侧栏、顶栏和移动抽屉 |
| `src/router` | 路由注册、知识库页面和身份守卫 |
| `src/views` | 接入页和 `knowledge` 下的列表、详情、问答、历史、检索设置。回答与来源组件归入问答页 |
| `src/components`、`src/hooks` | 跨页面控件、主题、库详情与关联读取的生命周期 |
| `src/stores/modules/workspace` | 对外提供 `useWorkspace()`，内部按认证、库、会话、消息、设置、重试和写入管理拆分 |
| `src/apis/knowledge` | 组装八个操作的路径、参数与响应校验 |
| `src/types`、`src/utils` | 类型声明、运行时校验、同源客户端和安全错误映射 |
| `src/assets/styles` | 按 `index.css` 中的顺序加载样式，保留主题、覆盖规则和断点优先级 |
| `acceptance` | 独立入口、画框清单、交互场景与虚构样例。构建输出位于 `target/acceptance-dist/` |
| `qa` | 浏览器回归、视觉检查和离线图层转换 |
| `tests` | API、状态、路由、服务端渲染与组件挂载测试。测试中的 HTTP 夹具仅用于隔离回归 |

运行时依赖和 UI 组件体系保持不变。`@types/node` 22 为构建配置与测试宿主提供开发期类型，版本及其依赖由 `package-lock.json` 锁定。页面只使用工作区实例管理请求与身份状态，避免切换账号或库后复用旧数据。

## 本机启动与停止

使用与 CI 及 `.nvmrc` 一致的 Node 22.23.4。项目要求 Node ≥22.12.0。在当前 Windows 环境中，Node 24.9.0 对已存在的 `dist/` 重复构建时会异常退出，Node 22.23.4 已通过连续构建。

操作者按 A12/A13 手册启动本轮 Python 和 Java，仅用本次登记的虚构授权样例。Python 单 worker、关闭热重载；两个服务的开发开关与身份登记由责任席管理。前端仅接收浏览器专用开发凭据，不接收内部委派凭据，不从历史文件获取凭据。

在本目录执行：

```powershell
npm ci
npm run dev
```

固定入口 `http://127.0.0.1:5173/login`，`strictPort=true`，端口占用即失败。仅同源 `/api/v1/kb/` 代理到架构核准的 Java 环回入口 `http://127.0.0.1:8080`；浏览器不直连 Python，不接受自定义上游，不跟随重定向。只对 SPA 页面做前端路由，API 错误保持 HTTP 错误。

用户在掩码输入框手工输入本次凭据，`listSpaces` 验证成功后统一进入 `/spaces`，200 空列表同样成功。登录拿到的第一页复用至列表，不在挂载时无故重取。凭据仅在客户端闭包中，主题选择仅在内存；无 localStorage、sessionStorage、IndexedDB、Cookie 或刷新恢复。不得将凭据放入命令、URL、日志、截图、构建变量或仓库。

在启动终端按 Ctrl+C 停止 Web。后端停服按运行手册执行。`npm run preview` 仅用于静态预览。

## 六页逐项对标与验收入口

| 优先级/顺序 | 页面 | 已实现行为与状态 | 对标线索/边界 | 回归证据入口 |
| --- | --- | --- | --- | --- |
| P0/1 | `/login` 接入 | 独立掩码表单；未提交零业务请求；提交防重；200 空库成功；失败安全文案；401 清输入与全部业务态 | `ima.auth.*`，只取授权连接概念 | `six-pages.test.ts` P0/1、路由守卫；`client.test.ts`、`workspace-increment.test.ts` 401 时序 |
| P0/2 | `/spaces` 列表 | 仅授权 API 字段；忙碌、空页、错误分开；名称/ID/状态筛选明确仅已加载范围；游标分页按库 ID 去重 | `ima.dirSelector.*`；不造个人/共享分类、创建或上传入口 | P0/2；三个列表去重、空页认证用例 |
| P0/3 | `/spaces/:kbId` 详情 | getSpace 真实名称/标识/状态/能力；同库问答、历史、设置；不可用禁提问；404 未知/无权同一提示 | `ima.fileSelector.*` 的浏览概念；无文件列表 | P0/3；权限与不可用状态用例 |
| P0/4 | `/spaces/:kbId/chat` 问答 | 明确点击新建会话，导航不 POST；问题校验和 Enter/Shift+Enter；完整 JSON 按原序渲染段落；NO_RESULTS 零引用；引用为页内侧栏；未知写入先查历史 | `conversation.*`、`input.*`、`preview`；无 token 流、停止或服务步骤 | P0/4；原写入/转义/来源断言；未知写入和连续提问增量 |
| P1/5 | `/spaces/:kbId/history` 历史 | 本人本库会话按服务端倒序分页；ID/创建时间；空、忙碌、错误、无权；选中转同库 chat 查询项并 GET 消息 | `common.loadingMore` 与空态措辞；无删除/重命名/搜索/分享 | P1/5；旧书签 query、跨会话时序、分页用例 |
| P1/6 | `/spaces/:kbId/settings` 设置 | GET 初始化 topK/revision；1–20 整数及 configure 校验；PUT 后 GET 双重确认，只有值和版本匹配才在原页显示生效结果；冲突/超时自动读现态且留页比较草稿 | `settings.*` 仅领域线索；实际字段完全来自契约 | P1/6；设置回执错值/错版本、只读403、冲突、超时与快照用例 |

引用侧栏只展示当前回答段的 `documentId/documentVersion/chunkId/locator` 与已授权片段文本，不编造文件名、页码或独立引用加载。侧栏关闭返回触发控件；Escape 关闭，撤权/切库/切会话清引用。纯文本渲染，不执行 HTML 或来源里的链接。

导航按 A06：接入→列表→详情；详情到问答/历史/设置；历史恢复同库问答；设置回读确认后留在结果页，由使用者选择继续提问或返回知识库；任何业务页退出或401回接入。详情页不臆造会话数量或“暂无会话”。历史空态只来自成功的 listSessions 空响应。

## 旧书签兼容

所有新旧路由先走身份守卫。未登录统一 replace `/login`；重新登录始终进入 `/spaces`，不恢复返回地址。已登录时按以下规则 replace：

| 旧地址 | 规范地址 |
| --- | --- |
| `/`、`/knowledge`、`/settings` | `/spaces` |
| `/knowledge/:kbId` | `/spaces/:kbId` |
| `/settings/:kbId` | `/spaces/:kbId/settings` |
| `/knowledge/:kbId/sessions/:sessionId` | `/spaces/:kbId/chat?sessionId=:sessionId` |

库/会话必须是有效 UUID，重复/数组/空 sessionId 被拒绝回安全入口；未知页面回列表。只保留 chat 的单值 sessionId，其余 query/hash 丢弃，无任意 returnUrl。前端校验不替代服务端归属与权限检查。

## 八项接口与数据

前缀 `S=/api/v1/kb/knowledge-spaces`；成功外层 `code/message/data/traceId`。三个列表 `limit=20`，后续页用服务端 `nextCursor`，前端编码游标并按 ID 去重，不推测总数。消息分页仅显示本次重新获权的一页，前页只保留不透明游标，返回前页重新 GET，不缓存原文恢复。

| 操作 | 方法与路径 | 入参/结果 |
| --- | --- | --- |
| listSpaces | GET S | 授权 `Page<Space>` |
| getSpace | GET S/{kbId} | `Space` |
| listSessions | GET S/{kbId}/sessions | 本人本库 `Page<Session>` |
| createSession | POST S/{kbId}/sessions | `{}` + 新 UUID `Idempotency-Key` → 201 Session |
| listMessages | GET S/{kbId}/sessions/{sessionId}/messages | 授权复核后的 `Page<Message>` |
| askQuestion | POST 同消息路径 | `{question}` + 新 UUID `Idempotency-Key` → 201 Message |
| getSettings | GET S/{kbId}/retrieval-settings | `Settings` |
| saveSettings | PUT 同设置路径 | `{topK,expectedRevision}` → Settings，之后 GET 回读 |

问题去首尾空白，按 Unicode 码点 1–2000；topK 只接受十进制整数 1–20。请求不发送 tenant、role、内部主体头、自定义上游、问答级 topK。段落保持返回顺序；缺来源、错库/错会话、非法快照、段数超限、错误 HTTP/响应形状均不展示为成功。当前为确定性抽取，模型调用数为零。

## G2 安全、恢复与失败分流

- 请求 8 秒超时，自动重试0。身份/库/会话变化取消请求并递增代次；通道序号防止迟到 finally 解锁新请求。收到当前401状态即清身份和全部业务态，不等待响应体；合法 trace 随后补充，旧身份迟到401不得清新身份。
- 退出/401 清库、会话、消息、引用、设置、草稿、游标、幂等键、恢复证明与重试预算。脏表单守卫不能阻断该清理。403/404 停止失权写入、清受影响内容；设置 PUT403 单独撤 configure、清草稿，再经独立 GET 展示仍有权读取的值。
- 未知 POST 结果在页面先 GET 历史。空页、读成功、操作者勾选均不是独立证明。冻结 API 没有运行实例/未提交证明能力，因此正式页面没有勾选或写入重发入口，实际写入重发一律禁止；没有测试专属验证器、环境判断或放行分支。恢复视图保留原键及当前上下文供核查；结束恢复、切页或读拒绝清除原文，只在内存保留操作/库/会话范围及幂等键，不能换键补发同一未知意图。
- 已返回历史仍按授权结果展示，但相同问题文本不能唯一关联某次提交，不据此自动结束恢复。创建结果未知时展示实际会话条目/空态/错误/trace及有限GET重试，保留原意图。结束恢复不等于服务端取消；未知意图跨页仍防重复：结果未核实时，同会话暂停所有新问题，创建未知则同库暂停创建；未知保护不保存问题指纹或原文。只有契约有效429+CAPACITY_LIMIT且Retry-After为可安全表示的非负整数秒，才将已明确临时拒绝的问题转为本身份运行期HMAC-SHA256指纹保护：随机不可导出内存密钥、操作/库/会话/规范正文参与签名，原文在指纹成功后立即清除。等待期跨页保留，到期仅允许不同的新问题；提交前核验签名，原意图不分配新键或POST。签名失败保持保护，不持久化密钥/指纹。任何无关 GET/PUT、同库其他会话403/404只清可见内容，不能解除原请求范围保护。只有对应 POST 的明确拒绝（以其幂等键关联）或成功能释放该笔的未知保护；临时拒绝的原意图指纹仍保留，不能据此重放；明确拒绝后重新独立获权可创建新意图，不影响其他范围未知保护。退出/401清全部身份态；不跨刷新/重启恢复，重新认证或刷新不构成未提交证明，也不应被用来补发未知请求。
- 两个 POST 新意图各用新 UUID，未知写入没有实际重放通路。GET 专用重试最多一次，按身份/资源保留预算；429等待有效Retry-After，503须先核查服务。普通刷新/分页在错误态禁用，专用重试保留失败的原游标。详情重试成功后的 sessions/messages/settings 请求由仍挂载页面监听已确认作用域衔接，不依赖已卸载按钮的emit。
- 设置 GET 初始化真实值，前端不伪造默认。保存要求库可用、有 configure 且草稿合法；PUT200 后只在回执 topK=目标、回执 revision=原版本+1，且 GET 的值和版本同时等于回执时显示“设置已生效”。回读错误/不一致留页，不能仅因 GET 成功显示保存成功。
- PUT409/超时/网络错误在页面先 GET 当前值，保留有权草稿，无自动 PUT。PUT200后的确认GET失败保持原错误、trace、草稿与待确认，不再自动GET；仅允许一次人工重读，读取成功显示现态，不追认先前保存成功。无配置权限不PUT。消息显示真实 appliedTopK/settingsRevision；新问答若有旧消息，随后GET重新核权，只展示当前返回集合，失败不回填旧原文。
- HTTP403/404独立于正文立即清理失权资源；空体、非JSON、包体冲突也不能转成可恢复网络写入。后补信息只接受合法UUID trace，旧拒绝不影响新上下文。错误使用固定安全文案，不回显原始错误正文。生产代码不记录问题、来源或凭据。业务请求 `no-store`、同源、禁 Cookie、拒绝重定向。

## 视觉、响应式与键盘

业务入口的色彩与字号变量集中在 `src/assets/styles/variables.css` 和 `dark.css`。默认跟随系统，也可在内存中切换浅色或深色。中文字体使用本地 Noto Sans SC、Microsoft YaHei 和 sans-serif 回退。验收页使用定稿的浅色外观。

在 2560px 宽度下，业务页侧栏宽 280px，顶栏高 30px，页面标题栏高 149px。目录、设置等页面采用 1472∶808 双栏，问答在打开来源时采用 417∶1217∶646 三栏。1200–1799px 的侧栏缩至 232px，768–1199px 改用 72px 图标栏，低于 768px 使用抽屉。低于 1200px 的业务来源阅读器使用可关闭对话框，不新增路由。

使用语义标题、导航、表格和按钮，支持跳过链接、可见焦点、错误关联、aria-live 和减少动效。Enter 提交，Shift+Enter 换行，输入法组合时不提交。来源开合和断点转换管理焦点，用户上滚时保留阅读位置。浏览器脚本通过 CSS 视口减半并配合 2 倍设备像素比模拟 200% 缩放重排。浏览器真实缩放、对比度、读屏和纯键盘全程操作仍需独立验收。

## 自检

```powershell
npm run lint
npm test
npm run build
npm run build:design
node qa/check-build.mjs
```

浏览器回归使用 Playwright 1.58.2。首次运行时如缺 Chromium，在 `web/` 执行 `npx playwright install chromium`。保持 `npm run design` 的本机端口 5174 可用，在另一个终端执行以下命令。

```powershell
npm run test:product -- --screenshots
npm run test:flows
npm run test:visual
```

- `test:product` 自行启停 18542 端口，拦截浏览器请求并使用内存夹具，覆盖登录、目录、问答、历史、来源和检索设置。可省略截图参数。
- `test:flows` 点击验收页按钮，检查 8 条业务路径、10 组审批的确认和退回、7 个角色，以及登录、检索设置、画布、段落合并、目录与会话筛选。
- `test:visual` 在 `target/visual-*/` 留存桌面截图、实际位置、哈希、错误、环境和统计。全量检查 263 张，并抽取 20 张在 7 个宽度和模拟 200% 环境中检查。可附带 `-- B02.04 B14.03` 做定向复测。位置容差为 4 CSS 像素，只核对有来源的坐标。仅有外层容器的页面单独统计，`UNMEASURED` 表示无可测坐标。原尺寸基准放在 `target/v3-reference/<编号>.png`，缺失时记为 `NO_REFERENCE`。有图时输出逐像素统计和差异图，需另行复核。
- 本机已有完整图层时，运行 `node qa/check-layers.mjs <visual-开头的目录名>`，以 Ardot 原始节点和项目导航主组件为坐标基准重新核查浏览器实测结果。
- 补充 Ardot 导出的单画框完整节点 JSON 时，将文件按画框编号放入 `target/v3-input/`，再运行 `node qa/compile-design.mjs`。核查受影响的交互绑定后重新执行全部检查。导出物和本机截图均不进入正式构建。

`npm run build` 先执行 `vue-tsc --noEmit`，覆盖源码、配置和测试，再由 Vite 生成 `dist/`。组件挂载宿主在 Node 内编译真实 Vue 文件，新增组件运行时依赖时需同步核对 `tests/mountHarness.ts` 的导入白名单。本次浏览器检查使用虚构数据。早期版本的八项业务操作联调见[历史重构报告](../evidence/kb-continew-97d412a.md)。

## KB-0211 历史交接记录

以下记录对应 CR-20261226-02 的原始开发与审查，各轮测试数量、交付路径和回退基线均指相应历史版本。

原77项用例保留。R1按A01正式退回及G6-03裁定，将旧“无独立证据重放成功”预期收紧为“无第二个POST”，原件在 baseline-tests/ 和 initial-snapshot/ 封存；逐项变更依据见 R1/assertion-changes.md。读写互斥、原正文、请求次数、隔离和权限断言继续执行，不通过测试专属分支放宽正式安全语义。新增真实Vue客户端编译/对象宿主挂载测试覆盖 mounted、卸载、事件和路由生命周期；SSR与挂载测试都不是浏览器实测。最终数量、时间、原始输出、两次构建哈希见本席 `deliverables/KB-0211/R1/TEST-REPORT.md`、`test.log`、`build.log`、`build-repeat.log`、`artifact-hashes.csv`。不能以自检替代A17/A18复审或A04验收。

未验证：真实启动、Java/Python 联调、浏览器/视觉交互、真实权限撤销和服务重启、真实 topK=2检索、生产发布及新的依赖漏洞扫描。H3、E01、旧格式问题、PR #3冻结保持原门禁状态。

## R1 审查整改

本轮依据 A17 `review.md` R1-B01～B05、R1-H01～H03 和 A18 `g6-security-review.md` G6-01～03。初版源码与日志已封存，不覆盖初版证据。R1闭环对应：拒绝清库名/原问题、HTTP拒绝先失效、父页关联读取、原游标有界重试、PUT与确认GET失败分流、明确拒绝解除对应写入锁（R2收紧为按请求键关联）、未知会话核查结果可见、旧详情查询丢弃、当前授权消息页替换、无独立证明禁止重发。

A17原探针18项及设置定向4项单独留原始日志。新挂载测试首轮因误用SSR编译产物失败，已修正测试宿主为读取真实SFC客户端编译，失败输出完整保留；没有改业务实现迁就宿主或跳过测试。浏览器实测仍未验证。

## 变更与回退

新增 LoginView、SpaceDetailView、HistoryView；迁移路由与壳，复用同源客户端、消息/引用/错误/加载/读取重试组件；补状态隔离、设置确认和原生深浅主题。变更清单由本席 `deliverables/KB-0211/R1/change-manifest.csv` 与 `R1/A23-files.txt` 提供，包含被根忽略规则隐藏的新文件，不含 node_modules/dist。

回退由 A23/运行责任席在隔离树恢复前端基线7b78784，不修改共享 checkout、master、钩子或保护。不涉及数据库迁移。服务端同一运行期数据可继续使用；安全异常按 A01/A12/A13运行手册停入口并撤销本次凭据。回退演练本席**未验证**。本轮无提交、推送、PR变更、合并或发布。

## R2 独立复核整改

依据 A18 KB-0218-R1 与 A17 R1 edge：未知 POST 保护采用不含正文的请求范围 Map，值仅本次幂等键与保护原因；与可见资源清理解耦。列表分页403/404在响应头阶段清列表、游标、加载标记，筛选计数随空集合归零。设置继续区分 PUT 失败的契约核查与 PUT 成功后确认 GET 失败；后者仅人工有限重读，不自动重复 GET。新增 security-r2.test.ts 覆盖跨会话/跨库/无关读写拒绝、在途取消、最小状态和列表慢体拒绝；保留原用例并明确纠正 R1 允许读拒绝解锁的错误预期。

## R3 临时拒绝与确定拒绝

A17-R2-01：响应状态、code、message类型、data=null、合法trace及等待秒数均校验。HTTP429临时拥塞带有效Retry-After（包括0秒）时，仍须结束恢复并等待截止时间，再提交同会话确实不同的问题。超大安全等待值分段计时，避免浏览器定时器溢出提前解锁；切页与成功GET不能重置等待。相同规范正文始终被指纹拒绝，无同键重放入口。创建正文恒为{}，没有可区分的不同正文，故创建临时拒绝仍保持范围保护。未知、504、断网、409 REQUEST_IN_PROGRESS、满额无等待头、异常/冲突包体及不合法等待值均不得放开；分别显示未知、在途、满额或异常提示。

A17-R2-02：400 BAD_REQUEST、422 PARAM_INVALID、409 SPACE_UNAVAILABLE须匹配实际HTTP状态才作为确定拒绝；结束恢复清原文后提示可按当前权限修正输入。403/404沿用先按HTTP即时清理的安全行为。异步指纹核验采用原身份/页面代次及独立序号，切页、401、退出、权限失效或期间编辑正文均不会发送旧问题；核验失败不分配新键、不发POST。凭据仍仅内存；新的随机指纹密钥与拒绝记录在身份清理或store销毁时清除。

此修复不开放无独立运行期/未提交证据的原写重放，不以空历史或公开错误状态赋值解除保护；保留R1/R2全部用例和断言。R3四组A17探针中denial原脚本固定读历史Git；本席证据目录副本只改工作树读取及标识，全部判据保留，不调用Git。实际浏览器及双端联调仍未验证。
