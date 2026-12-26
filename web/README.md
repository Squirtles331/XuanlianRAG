# 知库 · 六页本机知识工作台

KB-0211 / A11；CR-20261226-02。沿用前端基线 `7b78784ef4c11c1c82318165f8fce9da365161ea`，由 A01 指定 `feat/kb-KB-0211-workspace`；Git 提交与最终 SHA 由 A23 核验，本席未提交。仅变更本工作树 `web/**`，证据在本席 `deliverables/KB-0211/`。状态为开发自检，等待独立测试、审查与 A04 验收。

## 适用范围与前提

Vue 3 + Vite + TypeScript + Pinia + Vue Router，使用原生可访问控件，不新增第三方依赖。六页调用真实同源 Java BFF；生产代码没有 mock、静态答案、上传、模型调用、流式输出、假进度、外部字体、遥测或独立引用接口。测试中的 HTTP 夹具仅用于隔离回归。

依据 A01 `R-gate.md`、`D-gate.md`，A05 `web-pages.md`、A06 `web-ia.md`、A07 `web-visual.md`，A08 `ADR-KB-0208-workspace.md`、A18 `g2-security-review.md`，沿用 KB-0112 `services/java/openapi.yaml` 的八操作。本次不修改契约、后端、依赖清单/锁文件或模型。

WorkBuddy 对标限已核准的语言包功能线索和官方静态图参考。本项目六页、布局、配色与交互均为项目设计，不复用其图片资源；没有 WorkBuddy 实机测量证据。100 是语言包域数，27 是带区域说明的域数，307 是另一个筛选索引的数据行数，均不作为页面数。

## 本机启动与停止

前提：Node >=22.12.0；操作者按 A12/A13 手册启动本轮 Python 和 Java，仅用本次登记的虚构授权样例。Python 单 worker、关闭热重载；两个服务的开发开关与身份登记由责任席管理。前端仅接收浏览器专用开发凭据，不接收内部委派凭据，不从历史文件获取凭据。

在本目录执行：

```powershell
npm ci
npm run dev
```

固定入口 `http://127.0.0.1:5173/login`，`strictPort=true`，端口占用即失败。仅同源 `/api/v1/kb/` 代理到架构核准的 Java 环回入口 `http://127.0.0.1:8080`；浏览器不直连 Python，不接受自定义上游，不跟随重定向。只对 SPA 页面做前端路由，API 错误保持 HTTP 错误。

用户在掩码输入框手工输入本次凭据，`listSpaces` 验证成功后统一进入 `/spaces`，200 空列表同样成功。登录拿到的第一页复用至列表，不在挂载时无故重取。凭据仅在客户端闭包中，主题选择仅在内存；无 localStorage、sessionStorage、IndexedDB、Cookie 或刷新恢复。不得将凭据放入命令、URL、日志、截图、构建变量或仓库。

运行终端 Ctrl+C 停止 Web；后端停服按责任席手册执行。`npm run preview` 仅静态预览，不承诺业务代理。此次按派单不启动 Vite、浏览器、Java 或 Python，启动步骤与真实端到端效果均**未验证**。

## 六页逐项对标与验收入口

| 优先级/顺序 | 页面 | 已实现行为与状态 | 对标线索/边界 | 回归证据入口 |
| --- | --- | --- | --- | --- |
| P0/1 | `/login` 接入 | 独立掩码表单；未提交零业务请求；提交防重；200 空库成功；失败安全文案；401 清输入与全部业务态 | `ima.auth.*`，只取授权连接概念 | `six-pages.test.ts` P0/1、路由守卫；`client.test.ts`、`workspace-increment.test.ts` 401 时序 |
| P0/2 | `/spaces` 列表 | 仅授权 API 字段；忙碌、空页、错误分开；名称/ID/状态筛选明确仅已加载范围；游标分页按库 ID 去重 | `ima.dirSelector.*`；不造个人/共享分类、创建或上传入口 | P0/2；三个列表去重、空页认证用例 |
| P0/3 | `/spaces/:kbId` 详情 | getSpace 真实名称/标识/状态/能力；同库问答、历史、设置；不可用禁提问；404 未知/无权同一提示 | `ima.fileSelector.*` 的浏览概念；无文件列表 | P0/3；权限与不可用状态用例 |
| P0/4 | `/spaces/:kbId/chat` 问答 | 明确点击新建会话，导航不 POST；问题校验和 Enter/Shift+Enter；完整 JSON 按原序渲染段落；NO_RESULTS 零引用；引用为页内侧栏；未知写入先查历史 | `conversation.*`、`input.*`、`preview`；无 token 流、停止或服务步骤 | P0/4；原写入/转义/来源断言；未知写入和连续提问增量 |
| P1/5 | `/spaces/:kbId/history` 历史 | 本人本库会话按服务端倒序分页；ID/创建时间；空、忙碌、错误、无权；选中转同库 chat 查询项并 GET 消息 | `common.loadingMore` 与空态措辞；无删除/重命名/搜索/分享 | P1/5；旧书签 query、跨会话时序、分页用例 |
| P1/6 | `/spaces/:kbId/settings` 设置 | GET 初始化 topK/revision；1–20 整数及 configure 校验；PUT 后 GET 双重确认，只有值/版本匹配才返回详情；冲突/超时自动读现态且留页比较草稿 | `settings.*` 仅领域线索；实际字段完全来自契约 | P1/6；设置回执错值/错版本、只读403、冲突、超时与快照用例 |

引用侧栏只展示当前回答段的 `documentId/documentVersion/chunkId/locator` 与已授权片段文本，不编造文件名、页码或独立引用加载。侧栏关闭返回触发控件；Escape 关闭，撤权/切库/切会话清引用。纯文本渲染，不执行 HTML 或来源里的链接。

导航按 A06：接入→列表→详情；详情到问答/历史/设置；历史恢复同库问答；设置仅回读确认后自动返回详情；任何业务页退出或401回接入。详情页不臆造会话数量或“暂无会话”。历史空态只来自成功的 listSessions 空响应。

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
- 已返回历史仍按授权结果展示，但相同问题文本不能唯一关联某次提交，不据此自动结束恢复。创建结果未知时展示实际会话条目/空态/错误/trace及有限GET重试，保留原意图。结束恢复不等于服务端取消；未知意图跨页仍防重复：结果未核实时，同会话暂停所有新问题，创建未知则同库暂停创建；不保存问题指纹或原文来判断重复。任何无关 GET/PUT、同库其他会话403/404只清可见内容，不能解除原请求范围保护。只有对应 POST 的明确拒绝（以其幂等键关联）或成功能释放该笔；明确拒绝后重新独立获权可创建新意图，不影响其他范围未知保护。退出/401清全部身份态；不跨刷新/重启恢复，重新认证或刷新不构成未提交证明，也不应被用来补发未知请求。
- 两个 POST 新意图各用新 UUID，未知写入没有实际重放通路。GET 专用重试最多一次，按身份/资源保留预算；429等待有效Retry-After，503须先核查服务。普通刷新/分页在错误态禁用，专用重试保留失败的原游标。详情重试成功后的 sessions/messages/settings 请求由仍挂载页面监听已确认作用域衔接，不依赖已卸载按钮的emit。
- 设置 GET 初始化真实值，前端不伪造默认。保存要求库可用、有 configure 且草稿合法；PUT200 后只在回执 topK=目标、回执 revision=原版本+1，且 GET 的值和版本同时等于回执时成功返回详情。回读错误/不一致留页，不能仅因 GET 成功显示保存成功。
- PUT409/超时/网络错误在页面先 GET 当前值，保留有权草稿，无自动 PUT。PUT200后的确认GET失败保持原错误、trace、草稿与待确认，不再自动GET；仅允许一次人工重读，读取成功显示现态，不追认先前保存成功。无配置权限不PUT。消息显示真实 appliedTopK/settingsRevision；新问答若有旧消息，随后GET重新核权，只展示当前返回集合，失败不回填旧原文。
- HTTP403/404独立于正文立即清理失权资源；空体、非JSON、包体冲突也不能转成可恢复网络写入。后补信息只接受合法UUID trace，旧拒绝不影响新上下文。错误使用固定安全文案，不回显原始错误正文。生产代码不记录问题、来源或凭据。业务请求 `no-store`、同源、禁 Cookie、拒绝重定向。

## 视觉、响应式与键盘

采用 A07 原创令牌：浅色 #F7F8FA/#FFFFFF/#20242B，深色 #111318/#1B1E24/#E8EAF0；跟随系统并提供内存中的浅/深切换。字体用本地 Inter/Microsoft YaHei/sans-serif 回退，无字体下载。

≥1200px：12栏、32px外边距、24px沟槽、240px导航、主内容最大960px，引用360px侧栏使主区收缩。768–1199px：8栏、24px边距、72px图标导航，来源为可关闭模态侧栏。<768px：4栏、16px边距、导航抽屉、来源全屏、输入区贴近底部安全区，表格允许标明列头的局部横向滚动。折叠导航和来源不会生成额外路由。

使用语义标题/导航/表格/按钮、跳过链接、可见焦点、错误关联、aria-live、触控目标、减少动效。Enter 提交、Shift+Enter 换行，输入法组合时不提交；来源开合和断点转换管理焦点；用户上滚时保留阅读位置。以上为代码实现；320/768/1199/1200/1440视口、200%缩放、对比度实测、读屏/键盘全程与实际焦点效果**未验证**，留 A15/A16/A07 浏览器复验。

## 自检、证据与交接

```powershell
npm run lint
npm test
npm run build
```

本次 npm ci 使用本机离线缓存（npm_config_offline=true，audit/fund关闭），无新增依赖或外发。安装原始提示包含 ESLint 维护状态与 esbuild install-scripts 提示，完整保留，不据此声称依赖安全闭环。类型检查包含在 build；测试为 Pinia/真实客户端受控 HTTP 夹具、Vue SSR 和内存路由，不是浏览器或 Java/Python 实接。

原77项用例保留。R1按A01正式退回及G6-03裁定，将旧“无独立证据重放成功”预期收紧为“无第二个POST”，原件在 baseline-tests/ 和 initial-snapshot/ 封存；逐项变更依据见 R1/assertion-changes.md。读写互斥、原正文、请求次数、隔离和权限断言继续执行，不通过测试专属分支放宽正式安全语义。新增真实Vue客户端编译/对象宿主挂载测试覆盖 mounted、卸载、事件和路由生命周期；SSR与挂载测试都不是浏览器实测。最终数量、时间、原始输出、两次构建哈希见本席 `deliverables/KB-0211/R1/TEST-REPORT.md`、`test.log`、`build.log`、`build-repeat.log`、`artifact-hashes.csv`。不能以自检替代A17/A18复审或A04验收。

未验证：真实启动、Java/Python 联调、浏览器/视觉交互、真实权限撤销和服务重启、真实 topK=2检索、生产发布及新的依赖漏洞扫描。H3、E01、旧格式问题、PR #3冻结保持原门禁状态。

## R1 审查整改

本轮依据 A17 `review.md` R1-B01～B05、R1-H01～H03 和 A18 `g6-security-review.md` G6-01～03。初版源码与日志已封存，不覆盖初版证据。R1闭环对应：拒绝清库名/原问题、HTTP拒绝先失效、父页关联读取、原游标有界重试、PUT与确认GET失败分流、明确拒绝解除对应写入锁（R2收紧为按请求键关联）、未知会话核查结果可见、旧详情查询丢弃、当前授权消息页替换、无独立证明禁止重发。

A17原探针18项及设置定向4项单独留原始日志。新挂载测试首轮因误用SSR编译产物失败，已修正测试宿主为读取真实SFC客户端编译，失败输出完整保留；没有改业务实现迁就宿主或跳过测试。浏览器实测仍未验证。

## 变更与回退

新增 LoginView、SpaceDetailView、HistoryView；迁移路由与壳，复用同源客户端、消息/引用/错误/加载/读取重试组件；补状态隔离、设置确认和原生深浅主题。变更清单由本席 `deliverables/KB-0211/R1/change-manifest.csv` 与 `R1/A23-files.txt` 提供，包含被根忽略规则隐藏的新文件，不含 node_modules/dist。

回退由 A23/运行责任席在隔离树恢复前端基线7b78784，不修改共享 checkout、master、钩子或保护。不涉及数据库迁移。服务端同一运行期数据可继续使用；安全异常按 A01/A12/A13运行手册停入口并撤销本次凭据。回退演练本席**未验证**。本轮无提交、推送、PR变更、合并或发布。

## R2 独立复核整改

依据 A18 KB-0218-R1 与 A17 R1 edge：未知 POST 保护采用不含正文的请求范围 Map，值仅本次幂等键；与可见资源清理解耦。列表分页403/404在响应头阶段清列表、游标、加载标记，筛选计数随空集合归零。设置继续区分 PUT 失败的契约核查与 PUT 成功后确认 GET 失败；后者仅人工有限重读，不自动重复 GET。新增 security-r2.test.ts 覆盖跨会话/跨库/无关读写拒绝、在途取消、最小状态和列表慢体拒绝；保留原用例并明确纠正 R1 允许读拒绝解锁的错误预期。
