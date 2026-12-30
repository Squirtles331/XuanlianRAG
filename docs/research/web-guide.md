# 本机知识库工作台使用指南

**任务：** KB-0221-R3（WorkBuddy 对标增量）　**依据：** KB-0208 增量 ADR、KB-0211 最终冻结源码 `c7b04fd583521700c813cf7abed98c834dd9ded8`、KB-0212 Java/Python 本机联调记录及已核准三份研究稿　**状态：** 指南按 R3 最终源码更新；未获 A04 验收

## 1. 适用范围与六页导航

本指南说明本机合成数据工作台。前端经同源 Vite 代理调用 Java BFF，再由 Java 调用 Python。页面只组合现有八项业务操作；不代表新增 WorkBuddy 功能或生产部署能力。页面标签、布局和配色是本项目设计；WorkBuddy 区域映射是研究对标，不是本项目已接入 WorkBuddy。

| 页序 | 本项目路由 | 页面任务 | WorkBuddy 区域映射（研究对标） |
| --- | --- | --- | --- |
| 1 · P0 | `/login` | 手工输入本次开发凭据；提交后验证可见知识库。凭据只留在页面运行内存。 | 账号接入／授权入口；不代表 WorkBuddy 登录或企业身份集成。 |
| 2 · P0 | `/spaces` | 浏览当前身份获授权的知识库，区分空结果、加载和错误；选择知识库。 | 知识库区域／知识空间导航。 |
| 3 · P0 | `/spaces/:kbId` | 查看真实知识库名称、状态和 `canAsk`、`canConfigure`；从同库进入问答、历史或设置。 | 知识库详情／空间概览。 |
| 4 · P0 | `/spaces/:kbId/chat` | 新建会话、提问、查看会话消息；回答按服务端分段显示，点段落可打开当前页内的来源侧栏。 | 知识问答工作台；来源侧栏属于本项目页面内交互，不是第七页。 |
| 5 · P1 | `/spaces/:kbId/history` | 分页查看本人本库会话；选择会话返回同库问答并回读消息。 | 会话／问答历史。 |
| 6 · P1 | `/spaces/:kbId/settings` | 查看并修改本用户本库 `topK`，以版本比较和 GET 回读确认写入。 | 检索设置／知识库查询配置。 |

按 P0 1–4 的顺序使用和检查，之后再检查 P1 5–6。只有具有相应权限且库状态可用时，页面才允许问答或保存设置。无上传入口、解析进度、会话删除/分享、独立引用页或模型生成入口。

## 2. 旧地址和安全导航

已登录时，旧书签由路由守卫以 replace 方式归一化；导航本身不会新建会话。未登录访问业务路由统一转到 `/login`。旧地址映射如下：

| 旧地址 | 归一化结果 |
| --- | --- |
| `/`、`/knowledge`、`/settings` | `/spaces` |
| `/knowledge/:kbId` | `/spaces/:kbId` |
| `/settings/:kbId` | `/spaces/:kbId/settings` |
| `/knowledge/:kbId/sessions/:sessionId` | `/spaces/:kbId/chat?sessionId=:sessionId` |

知识库和会话 ID 必须是 UUID。非法 ID 回到 `/spaces` 且不发资源请求；未知路由也回到安全入口。旧会话书签会在问答页回读消息。不会转传任意查询参数、hash 或外部返回地址。退出、刷新或 401 后需重新认证；身份清理会清除当前页面的凭据、知识库/会话数据、草稿与未决写入上下文。

## 3. 八项真实业务操作

路径前缀为 `/api/v1/kb/knowledge-spaces`。浏览器只请求同源相对路径；不直连 Python。成功外层响应为 `code/message/data/traceId`。列表使用服务端游标，页面请求 `limit=20` 并仅在有 `nextCursor` 时继续。

| 操作 | HTTP 与路径后缀 | 页面用途／成功结果 |
| --- | --- | --- |
| `listSpaces` | `GET` 空后缀 | 接入验证及知识库列表，`200 Page<Space>`。空列表仍表示认证成功。 |
| `getSpace` | `GET /{kbId}` | 知识库详情，`200 Space`。 |
| `listSessions` | `GET /{kbId}/sessions` | 本人、本库会话分页，`200 Page<Session>`。 |
| `createSession` | `POST /{kbId}/sessions`，正文 `{}`，UUID `Idempotency-Key` | 新建会话，`201 Session`。 |
| `listMessages` | `GET /{kbId}/sessions/{sessionId}/messages` | 本人、本库会话消息分页，`200 Page<Message>`。 |
| `askQuestion` | `POST /{kbId}/sessions/{sessionId}/messages`，正文 `{question}`，UUID `Idempotency-Key` | 提问并取得完整消息，`201 Message`。 |
| `getSettings` | `GET /{kbId}/retrieval-settings` | 读取本用户、本库设置，`200 Settings`。 |
| `saveSettings` | `PUT /{kbId}/retrieval-settings`，正文 `{topK,expectedRevision}` | CAS 保存，`200 Settings`；前端随后必须 GET 回读。 |

提问按去首尾空白后的 Unicode 码点计数，长度 1–2000；`topK` 为整数 1–20。回答为 `EXTRACTIVE` 完整响应，不是流式输出；每个 `segments[]` 项带一处来源定位信息。`NO_RESULTS` 是合法的 `201` 空段结果，不等同服务失败。历史和设置只在 Python 当前运行期保留；Python 重启会清除本轮记录、设置和幂等回执。

## 4. 本机启动与环境

### 前置条件

- Python 3.14.5 任务虚拟环境；Java 使用已核准 Zulu 17.0.21.1；Java 构建由 Maven 3.9.11 和本任务离线缓存完成。A12 联调使用从冻结提交归档并逐 blob 校验的源码、任务私有运行目录及合成 A/B 临时登记。Python 数据库为内存 SQLite，消息代理为内存实现。
- 先确认环回端口 8000、8080 空闲；Web 开发入口固定 5173，端口冲突即失败，不自动换端口。不要复用既有运行目录或凭据。
- 仅启用开发模式 `KB_DEV_ENABLED=true`，同时设置 `INDUSTRIAL_ENVIRONMENT=dev`（Python）或 `SPRING_PROFILES_ACTIVE=dev`（Java）。`KB_DEV_REGISTRY_PATH` 和 `KB_JAVA_REGISTRY_FILE` 指向本轮私有合成登记文件；`KB_JAVA_RUNTIME_DIR` 指向本轮私有运行目录。不要把登记文件内容、Bearer 或本机私有路径复制到文档、命令记录或截图。

### 按序启动

以下是 A12 经记录的真实进程入口，尖括号项必须指向获准的本轮私有环境；不含凭据值。先启动 Python 并确认健康/就绪，再启动 Java 并确认健康，最后才可启动 Web。单条命令成功不代表全链路通过。

```powershell
# Python；在任务隔离运行环境中设置本轮路径与合成登记后执行
$env:PYTHONPATH = '<冻结 Python src 目录>'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:INDUSTRIAL_ENVIRONMENT = 'dev'
$env:INDUSTRIAL_DATABASE_URL = 'sqlite:///:memory:'
$env:INDUSTRIAL_BROKER_URL = 'memory://'
$env:KB_DEV_ENABLED = 'true'
$env:KB_DEV_REGISTRY_PATH = '<本轮私有合成登记文件>'
& '<Python 3.14.5 任务虚拟环境>\Scripts\python.exe' -m industrial_ai.kb_slice
```

Python 健康探针为 `GET http://127.0.0.1:8000/healthz`（预期 JSON `{"status":"alive"}`）和 `/readyz`（`{"status":"ready"}`）。确认 Python 就绪后，启动 Java：

```powershell
$env:SPRING_PROFILES_ACTIVE = 'dev'
$env:KB_DEV_ENABLED = 'true'
$env:KB_JAVA_RUNTIME_DIR = '<本轮私有运行目录>'
$env:KB_JAVA_REGISTRY_FILE = '<本轮私有合成登记文件>'
& '<Zulu JDK 17.0.21.1>\bin\java.exe' -jar '<KB-0212 本轮构建的 kb-bff-1.0.0.jar>'
```

Java 健康探针为 `GET http://127.0.0.1:8080/actuator/health`（预期 JSON `{"status":"UP"}`）。两端就绪后，在当前仓库的[前台目录](../../web/frontend/README.md) `web/frontend/` 运行以下命令。

```powershell
npm ci
npm run dev
```

前端要求 Node.js `>=22.12.0`；A11 R3 最终报告记录 Node `24.24.0`、npm `11.19.1`。Vite 监听 `127.0.0.1:5173`，将 `/api/v1/kb/` 代理到固定 Java 环回地址 `http://127.0.0.1:8080`。Python 不对浏览器开放。

### 证据状态

A12 R3 同源实测于 2026-12-26 16:38:01–16:38:19（UTC+08:00）经 A20 的 Vite、Java BFF 和 Python 服务执行：终稿 TypeScript 客户端完成 12 次成功请求，覆盖八项业务操作；12 个 traceId 在 Java 与 Python 两端各匹配一次，健康/就绪探针均为 200。该记录证明当次同源客户端链路，不代表浏览器页面验收。运行结束后 A20 在原终端用 Vite 内置 `q` 正常退出；16:39:53 复核确认 Vite PID 不存在、5173 无监听。Java/Python 测试进程和验证入口已退出，临时登记与运行目录清理。以上仅说明当次停服记录；当前服务状态未验证。A11 R3 自动化测试没有启动 Vite；不得复试被拒的探测/停服组合，不操作其他浏览器、无头 Chrome 或 CDP。

## 5. 组合基线与版本识别

本轮组合按证据中的提交标识记录，不授权切换或修改任何分支。

| 组件 | 证据基线 |
| --- | --- |
| 项目基线 | `ddfbd302e7ca47c2d86e06ae77f1b0783fbe7209` |
| Web 初始基线 | `7b78784ef4c11c1c82318165f8fce9da365161ea` |
| Web R1 前次快照 | `d0ab182daf23d884aeae006ab65678acfd5c4bbb` |
| Web R2 实现基线 | `e12bf10ba857453693d33f88601cd8d2ad75e098` |
| Web R2 A23 测试增量提交 | `8a403c89859699a7dbe334965c0f2dea21276e7f` |
| Web R3 最终冻结提交 | `c7b04fd583521700c813cf7abed98c834dd9ded8` |
| Java | `babb61f039acd4b485ca87c62061ab3a9690402f` |
| Python | `f9f675d94ce73a672218a1ea0d1a6cacc51bfb4d` |
| KB-0212 本轮 Java JAR | SHA-256 `FEDF0428E89D4A253D71DC95D2BB2B53A08A1B5A73FE841BEA3B320046BE97EE` |

A11 记录的工作分支为 `feat/kb-KB-0211-workspace`；Git 提交由 A23 负责，本指南任务不提交、不推送、不合并。PR #3 冻结；不得触碰 `master`、受保护分支、hooks 或共享 checkout。

## 6. 错误、授权变化、重试与回读

所有有效业务响应都应通过契约校验。错误以本地安全提示呈现；可用时保留 UUID `traceId` 供诊断，不把原始异常、凭据或响应正文直接放进页面。

| 情形 | 页面处理 |
| --- | --- |
| `400 BAD_REQUEST` | 本次写入被明确拒绝；结束恢复后检查输入，再按当前权限发起新的操作。 |
| `401 UNAUTHENTICATED` | 清除凭据、身份页面数据、缓存、等待记录和未决状态，回接入页重新认证；旧代次迟到响应丢弃。重新认证不证明旧写入未提交，也不授权重发。 |
| `403 FORBIDDEN`、`404 NOT_FOUND` | 拒绝结果不进入业务内容。拒绝的 POST 只释放与该原请求键匹配的未决范围；其他会话/操作的未知写入保护、临时等待及指纹仍保留。读请求拒绝会阻断当前访问上下文并清敏感显示内容；库列表拒绝还清列表、游标、加载标记与筛选结果。 |
| 设置 PUT `403 FORBIDDEN` | 清设置草稿并撤销当前库配置写权限；允许另行发起只读 GET 核查。不会自动重发 PUT。 |
| `422 PARAM_INVALID` | 仅当 HTTP 状态与错误码匹配时作为明确拒绝；结束恢复会清除原文，可修正输入并按当前权限发起新操作。单次场景可恢复编辑，但 A17 R3 连续 429→422 场景的提示检查为 8 项中 7 项通过、1 项失败，不能据此宣称连续拒绝提示已闭环。 |
| `409 SPACE_UNAVAILABLE` | 返回列表选择可用知识库；该 POST 明确拒绝后可在当前授权下另行操作。 |
| `409 IDEMPOTENCY_CONFLICT`、`REQUEST_IN_PROGRESS` | 先核查本人会话/消息；不能换新键重复发送未知写入。 |
| `409 REVISION_CONFLICT` | 保留设置草稿；该状态触发一次 GET 核查当前值与版本，之后由操作者比较并决定是否保存。 |
| `UPSTREAM_UNAVAILABLE`、`UPSTREAM_TIMEOUT`、`NETWORK_ERROR` | 明示依赖错误或写入结果待确认；不显示成功回答。设置 PUT 遇到 `UPSTREAM_TIMEOUT` 或 `NETWORK_ERROR` 时触发一次 GET 核查。 |
| HTTP `429 CAPACITY_LIMIT` | 仅合法错误包和可安全表示的非负整秒 `Retry-After`（含 0）建立等待。等待未结束前不能提交新问题；到期并结束恢复后，只允许真正不同的新问题，原意图永不换键补发。缺少/无效等待头或状态与错误码冲突时保持容量/异常保护。 |
| `INVALID_RESPONSE`、`UPSTREAM_ERROR` | 不渲染为成功回答；有效时保留诊断 traceId。 |

### 429 临时拒绝与等待

只有 HTTP 429、`CAPACITY_LIMIT` 与完整合法错误包相符，且 `Retry-After` 是可安全表示的非负整数秒时，问答 POST 才建立本会话等待；0 秒有效。成功记录该拒绝后会清除原问题正文，内存中只保留按操作/知识库/会话/规范正文计算的非明文意图指纹。等待结束并退出本次恢复后，可提交确实不同的新问题；同一规范正文仍被拒绝，不分配新键也不发送 POST。缺少或无效等待头、响应异常/状态码冲突、429 创建会话（固定正文 `{}`）都不开放替代写入。退出、401、身份切换或 store 销毁会清等待、密钥与指纹；这些清理不证明原请求未提交。
### 写入结果未知时

写入没有自动重试，也没有可用的独立运行期/未提交证明 API 或重发入口。历史 GET 空页、读取失败、公开错误状态、切页或重新认证都不能证明原写入未提交；保留按操作/知识库/会话和原键关联的保护，不换键补发。无关会话的 403/404 或 GET/PUT 不清除该保护。只有该 POST 对应的明确拒绝会释放该笔未决范围；退出或 401 清除本地身份态不构成未提交证明。有效 429 例外只允许等待期后发起确实不同的新问题，仍禁止原意图重放。

### 检索设置失败与回读

设置 PUT **本身失败**时，契约中的 `REVISION_CONFLICT`、`UPSTREAM_TIMEOUT`、`NETWORK_ERROR` 和 `FORBIDDEN` 分支会触发一次 GET 核查；403 会撤销写权限，但只读 GET 仍是独立请求。该 GET 不是 PUT 重试；不会自动重复 PUT。其他 PUT 失败状态不由该分支触发此核查。

设置 PUT **成功**后，代码立即 GET 同一设置资源；仅回读的 `topK` 与目标一致且版本与 PUT 回执一致才显示已生效。若这个成功 PUT 后的确认 GET 失败，代码不自动再发第二个 GET；草稿和待确认状态保留。操作者可通过“重新读取当前值”显式发起后续读取，仍受读请求重试预算约束。该场景也不会自动重复 PUT。

## 7. 测试边界与证据

本节引用已有留档，不代表本任务重新执行测试或服务。测试数据为隔离任务目录内的合成身份和合成语料。

- **A11 R2 历史范围：** R2 最终测试增量提交为 `8a403c89859699a7dbe334965c0f2dea21276e7f`，相对 `e12bf10ba857453693d33f88601cd8d2ad75e098` 仅在 `web/tests/security-r2.test.ts` 增加 13 行、覆盖两项迟到分页拒绝场景。R3 的基线复核重新确认 8a 对应的 40 项均匹配，最终 42 项清单与冻结工作树逐项匹配；R2 阶段的工作树观察不再表示当前状态。
- **A17 R2 历史探针：** R2 留有 18/18、9/9、4/4 定向探针及输入哈希核对；本轮终稿审查状态以 A17 R3 `review.md` 和下述 R3 结果为准。
- **A11 R3 最终测试：** `R3/TEST-REPORT.md`、`R3/test.log` 记录 13 个测试文件、268 项通过、0 失败、0 跳过；最终命令组于 2026-12-26 16:33 左右结束，`final-freeze.log` 标记 16:36:27 冻结。原 12 个测试文件字节级保留（222 项），新增 46 项定向拒绝/等待/组件提示测试。A11 最终命令为 `npm ci`、`npm run lint`、`npm test -- --reporter=verbose`、`npm run build`（两次）。这些是自动化/构建证据；未执行 `npm run dev`，未启动真实浏览器或后端。A21 仅核读既有证据，没有重跑测试。
- **A11 R3 冻结快照：** HEAD 为 `c7b04fd583521700c813cf7abed98c834dd9ded8`，父提交为 `8a403c89859699a7dbe334965c0f2dea21276e7f`。相对 8a 六个 web 文件变更（四修改、两新增、无删除）；最终清单 42 项与当前工作树 42/42 匹配，Git 工作树无未提交项。`final-freeze.log` 记录全部九组最终命令退出 0、268 测试通过且冻结后无进一步源码/测试更改。
- **A17 R3 复核：** 四组定向探针分别为 18/18、4/4、9/9、3/3，denial 组使用工作树读取适配副本。A17 `review.md` 建议 G5 代码审查通过，但保留一项一般问题：连续有效 429 后新问题收到 422，恢复提示检查为 8 项中 7 项通过、1 项失败（见 `sequence.log`）；单次 422 用例通过并不能代表连续场景闭环。该问题按审查结论保留，未宣称全部通过。
- **A12 R3 同源联调及验收边界：** `KB-0200-evidence/delivery/R3/R3-report.md` 记录 12 次真实 TypeScript 客户端成功请求覆盖八操作；`R3-stop-record.md` 记录 A20 正常停止 Vite并复核 PID 不存在、5173 无监听。真实浏览器页面行为、真实截图、WorkBuddy 实机、回退演练及 A04 验收仍未验证。A17 连续 429→422 提示问题检查为 8 项中 7 项通过、1 项失败；H3 仍未验，E01 仍为独立发布阻断。A18 R3 `g6-r3-recheck.md` 未发现新增实现阻断，G6-01/02/03 维持闭环；这不替代 A04 验收或解除 E01。

截图只可来自获准本机专用环境的真实采集并完成脱敏；当前没有截图。不得把 SSR/挂载测试、静态页面、A17 探针或 A12 服务端联调描述成浏览器端到端验收。

## 8. 合成数据、停用与回滚

本轮数据仅限本机合成身份、合成知识库及合成语料。凭据只由操作者在专用接入页临时输入，禁止写进指南、URL、命令行、环境日志、截图或浏览器持久存储；不访问生产，不向外发送，不触及付费服务。Java 的用户凭据与内部委派凭据分属不同信任边界，前端不得持有内部委派凭据。

停用时先在专用终端以 Ctrl+C 停止 Web、Java、Python；关闭本轮开发开关并撤销本轮临时合成身份授权。Python 进程结束会清除其内存会话、设置和幂等回执。A12 的该次进程已在报告收尾时停止；当前是否有服务运行未验证。检查本机环回端口不再监听、开发业务入口不可用；该检查不需要操作其他浏览器或调试端口。

若新版页面异常，停止新版 Web 并由有权的开发负责人在其隔离工作树恢复前端基线 `7b78784`，再按批准范围复核旧书签及既有八操作。出现越权、来源泄漏或重复写入时，立即停用入口、关闭开发开关、撤销本轮临时授权并停止继续操作；保存脱敏 traceId、时间和制品版本供复核。回到基线后核对开发路由关闭和旧凭据失效。服务端是否回滚、如何清理进程由各自运行负责人执行；本指南不授权修改共享 checkout、Git 元数据、保护设置或钩子。

---

**交付说明：** 本文件是使用指南草稿和自检依据；未验证项如上标出。文档自检不等于 A04 验收，也不代表可发布。
