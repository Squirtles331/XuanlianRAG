# KB-0205 · 首期 Web 页面需求与 WorkBuddy 对标

状态：产品自检稿；待 A06/A08 评审、A01 核准。范围为既有本地知识库问答切片，不构成对 WorkBuddy 未验证行为的声明。

## 决策摘要

首期固定六个可直达路由：接入 `/login`、知识库 `/spaces`、详情 `/spaces/:kbId`、问答 `/spaces/:kbId/chat`、历史 `/spaces/:kbId/history`、设置 `/spaces/:kbId/settings`。顺序同时是开发顺序。P0：接入、列表、详情、问答；P1：历史、设置。引用内容是问答页的侧栏，不单独成页。只保留契约八项业务操作：listSpaces、getSpace、listSessions、createSession、listMessages、askQuestion、getSettings、saveSettings。没有上传、解析进度、删除、分享、持久会话搜索或独立检索接口；不提供相应假按钮、假状态或接口。

产品优先级理由：P0 构成“安全进入→找到可见库→确认库可问→获得带出处回答”的最短闭环；P1 支持已有会话连续使用及受控调整检索参数，但不阻断闭环。用户：获得本机授权的企业知识库使用者；当前接口不含管理员或库维护角色能力。

## WorkBuddy 对标证据与边界

本地 `research/workbuddy-ia/workbuddy-ia-overview.md` 记录从本机应用中文语言包提取 6419 条键值对、100 个一级域；其中 27 个带产品区域描述，73 个未归类。另一个 307 是独立索引的数据行数，不能与语言包条数或导航数量混用。本地 `workbuddy-kb-strings.md` 中 `ima.auth.*`、`ima.dirSelector.*`、`ima.fileSelector.*`、`knowledgeBase.search.*` 等文案可支持“授权接入、选择/浏览知识库、搜索筛选、空结果提示”等功能线索；文案键不证明其页面数、布局或交互。

视觉参考为 A01 交付的官方静态示例 `Library.png` 与 `Right-Sidebar.png`，来源登记在同目录 `public-refs.txt`。它们仅供观察知识库区域与右侧栏的静态呈现；本轮没有实机运行观察，不能推断状态流、响应式、键盘交互或页面路由。本文的六路由、优先级、错误处理、问答分段呈现及侧栏信息架构均是本项目产品方案，不是 WorkBuddy 复制结论；不复用其图像或资源。

## 页面需求

### 1. 接入

- 优先级/开发顺序：P0 / 1。
- 用户与任务：本机授权用户输入个人开发凭据，完成身份验证并进入可见知识库。
- 主操作：掩码输入凭据→提交并请求库列表验证→进入 `/spaces`。凭据仅内存保存；刷新、401 或登出清除并重新输入；不提供自动登录、身份选择器或匿名账户。
- API：`GET /api/v1/kb/knowledge-spaces`（listSpaces，分页）。200 空页代表已认证但无可见库，可继续至空列表；不得把空页显示成登录失败。
- 状态：初始为未连接登录表单；加载禁用重复提交并显示进行中；错误区分 401 凭据无效/已失效、503 上游不可用、网络/超时与其他错误，保留可编辑输入但不回显凭据；无权/被拒绝时清凭据并提示重新认证。无需数据型空态。
- 验收：未提交时无业务请求；提交有效凭据只发同源请求并成功到 `/spaces`；空列表仍视为已认证；401 后内存凭据及页面业务数据清空；刷新后不从存储恢复凭据；任何 UI、URL、日志均不呈现凭据。
- WorkBuddy 对照键：`ima.auth.title`、`ima.auth.subtitle`、`ima.dirSelector.noKbs`。只借鉴授权连接概念与措辞线索；本项目手工凭据表单是契约要求。

### 2. 知识库列表

- 优先级/开发顺序：P0 / 2。
- 用户与任务：已接入用户浏览其被授权可见的库，选择一个继续工作。
- 主操作：查看服务返回的库名/状态，选择卡片或行进入 `/spaces/:kbId`；分页只按契约支持的游标/limit。
- API：`GET /api/v1/kb/knowledge-spaces`（listSpaces，分页）；列表先授权过滤后分页。
- 状态：首次加载骨架；200 空页显示“暂无可访问知识库”，不提供无后端支持的创建/上传 CTA；错误可重试且展示 traceId（如响应提供）；401 清会话回 `/login`；无权数据不可展示，直接访问不可见对象由服务返回 404。
- 验收：只显示 API 返回的可见库；空页与错误可区分；分页不重复已显示条目；点库进入对应 UUID 路由；401 清除身份状态；不显示未授权库或猜测状态。
- WorkBuddy 对照键：`ima.dirSelector.category.personal`、`ima.dirSelector.category.shared`、`ima.dirSelector.category.subscribed`、`ima.dirSelector.noKbs`。这些类别文案不等于本项目 API 已提供类别字段，列表不据此造筛选器。

### 3. 知识库详情

- 优先级/开发顺序：P0 / 3。
- 用户与任务：用户确认目标库名称、服务实际状态和可用操作，决定开始提问或查看既有会话。
- 主操作：进入问答页 `/spaces/:kbId/chat`；进入历史 `/spaces/:kbId/history`；查看库信息。页面只读展示契约中的真实字段。
- API：`GET /api/v1/kb/knowledge-spaces/{kbId}`（getSpace）。会话入口按需调用 `GET .../{kbId}/sessions`（listSessions）。
- 状态：加载骨架；错误区分 404 不存在/无权、403 已知可见库缺动作、409 SPACE_UNAVAILABLE、503/504 上游故障；不可用库详情仍可说明实际状态，但禁用新建/提问入口；无权对象显示统一不可访问页并返回列表。若会话列表为空，显示暂无会话并提供“开始提问”（有 ask 权限时）。
- 验收：有效 UUID 的可见库显示 API 字段；未知和无权均呈现相同不可访问结果；SPACE_UNAVAILABLE 时不能创建会话；会话空态只在 listSessions 200 空页时出现；导航保持同库 ID。
- WorkBuddy 对照键：`ima.fileSelector.knowledgeBases`、`ima.fileSelector.empty`、`ima.fileSelector.selectWholeKb`。文件浏览文案只说明参考产品存在浏览相关文案；本项目详情不声称存在文件列表 API。

### 4. 问答工作台

- 优先级/开发顺序：P0 / 4。
- 用户与任务：有库 view/ask 权限的用户在选定库提问，阅读回答段落并核对引用来源。
- 主操作：创建会话（`{}` + Idempotency-Key）后提交问题（`question` + Idempotency-Key）；获取历史消息；点击引用在当前页打开右侧来源侧栏。发送后呈现完整响应，不模拟 token 流或后台进度。
- API：`POST /api/v1/kb/knowledge-spaces/{kbId}/sessions`（createSession）；`POST .../{kbId}/sessions/{sessionId}/messages`（askQuestion）；`GET .../{kbId}/sessions/{sessionId}/messages`（listMessages）。
- 状态：无会话时为问题输入欢迎空态；会话无消息时提示开始提问；提交时显示本次请求忙碌态并防重复提交；自动重试 0 次，手动最多 1 次。提交结果未知或遇 409 REQUEST_IN_PROGRESS 时，先 GET 历史核查是否已生成记录；只有确认未提交后才可重试，并对同一问答 POST 使用原 Idempotency-Key 与原请求内容。零命中仍为 201，明确显示“未找到可引用内容”，不编造答案；引用缺失/无权时不渲染其内容并说明不可访问；错误按契约呈现可理解恢复方式；401 清除凭据与全部页面业务状态并回接入页。
- 验收：会话创建和提问各对应一次契约调用；响应消息段落顺序与来源定位按 API 原样展示；纯文本渲染，不解释 HTML/脚本；零命中区别于服务错误；引用侧栏在当前 URL 内开合；无 SSE、模型流、文档上传、解析进度及独立引用 API；拒绝/超时不伪造成功消息。
- WorkBuddy 对照键：`ima.auth.subtitle`（搜索与引用知识库文件的概念）、`knowledgeBase.search.emptyTitle`、`knowledgeBase.search.emptyDescription`。问答工作台及回答分段是本项目原创方案；没有据 WorkBuddy 文案推导其问答布局。

### 5. 历史

- 优先级/开发顺序：P1 / 5。
- 用户与任务：用户查看本人在当前库的已有会话和消息，恢复一次已授权的问答。
- 主操作：从会话列表选会话并查看消息；选择后进入 `/spaces/:kbId/chat?sessionId=:sessionId`（同一问答页面，不新增路由）；引用仍以侧栏显示。
- API：`GET /api/v1/kb/knowledge-spaces/{kbId}/sessions`（listSessions）；选中会话后 `GET .../{kbId}/sessions/{sessionId}/messages`（listMessages），分页按契约执行。
- 状态：加载中显示骨架；空会话列表显示“暂无历史”，可去问答；空消息页显示会话尚无消息；无权或未知会话同为 404 不可访问；403/503/504 显示错误与有限重试；401 回 `/login`。不提供删除、重命名或全文搜索。
- 验收：只展示 API 授权分页返回会话；选中项的消息属于该用户和该库；被撤权条目不显示；从历史恢复后问答页呈现对应消息；无持久化 API 的页面本地选择不承诺跨刷新保留。
- WorkBuddy 对照键：`knowledgeBase.search.emptyTitle`、`knowledgeBase.search.emptyDescription`、`common.loadingMore`。仅作为空结果/加载文案线索；会话历史为本项目按契约设计。

### 6. 检索设置

- 优先级/开发顺序：P1 / 6。
- 用户与任务：拥有 view/configure 权限的用户查看并调整当前库已支持的检索参数。
- 主操作：读取服务端设置；topK 为整数 1–20，服务端默认 5；修改草稿后以当前 expectedRevision 乐观并发 PUT 保存。PUT 成功后必须再次 GET，以读回的 topK 与 revision 作为唯一已生效值。
- API：`GET /api/v1/kb/knowledge-spaces/{kbId}/retrieval-settings`（getSettings）；`PUT .../{kbId}/retrieval-settings`（saveSettings，`topK`、`expectedRevision`）。
- 状态：加载骨架；初始值必须由 GET 返回（首次读取时服务端应给默认 5），前端不得自行写默认；范围外值显示契约错误。保存期间禁重复提交；PUT 200 后重新 GET 并展示读回值与版本。409 REVISION_CONFLICT 时 GET 最新服务端值、保留用户草稿供比较与再次编辑；PUT 失败或冲突均不得宣称已生效。PUT 超时先 GET 核对，不盲目重发。403 隐藏/禁用编辑但保留有权查看的值；404 统一不可访问；503/504 保留草稿并提示未保存；无设置值显示错误/未配置，不伪造默认成功配置。
- 验收：getSettings 首次返回 topK=5；只接受整数 1–20，0、21 和非整数不可提交；PUT 只发送 topK 与当前 expectedRevision。PUT 200 后必须再次 GET，界面显示回读 topK/revision；冲突与失败保留草稿且标注未生效，不覆盖服务器新值。用足够候选的授权样例保存 topK=2，再发起后续提问，核对 Message.appliedTopK=2 且 settingsRevision 等于回读 revision（段数不超过 2）；无 configure 权限时不发 PUT。
- WorkBuddy 对照键：`settings.*`（仅在 overview 域名录中识别为设置中心线索）、`knowledgeBase.search.filter*`。WorkBuddy 文案键未证明其检索参数设置页，本页字段与并发行为完全来自本项目契约。

## 统一边界与评审项

1. 所有调用仅走同源 BFF `/api/v1/kb`，不得从前端直连 Python 或接收自定上游地址；Bearer 仅内存态，不写浏览器持久存储。
2. 路由参数按 UUID 校验；改变库/用户时取消或忽略旧请求响应，避免跨库污染。所有业务响应 no-store。
3. 错误状态以 API 契约为准：未知与无权对象统一 404；已知可见库缺动作 403。权限判断不由前端替代。
4. 视觉：深浅色保持现有项目主题能力。官方静态示例仅作信息区域和侧栏参考；原创页面不依赖示例图像。
5. 需要 A06 确认会话创建后提问的流程及失败恢复；需要 A08 确认 OpenAPI 字段、分页、错误码和引用字段可直接支撑页面。本文按现有契约编写，不申请新增 API。

## 自检清单

- [x] 六个独立任务页面，顺序明确，优先级由产品定义。
- [x] 每页含用户、核心任务、主操作、加载/空/错误/无权、可判定验收、路由、API 与 WorkBuddy 对照键。
- [x] 引用为问答侧栏，无独立页面；不虚构现有八操作之外能力。
- [x] 明确静态参考/语言包事实与本项目原创设计边界；未声称进行实机观察。
- [x] 仅目标文档路径变更；无代码、API、配置或模型变更。
