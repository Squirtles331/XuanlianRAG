# 本地知识库工作台

KB-0111 / KB-0111-dev，A11。基线 `ddfbd302e7ca47c2d86e06ae77f1b0783fbe7209`。
遵循 CR-20261226-01、G1/G2、ADR-KB-0108、A12 冻结 OpenAPI 和 A07 交互视觉规格。

## 范围与运行

Vue 3、Vite、TypeScript、Vue Router、Pinia；使用原生可访问控件，不新增组件库。
业务仅请求同源 Java BFF，没有生产 mock、静态答案、模型调用、外链资源或遥测。
知识库列表/详情、本人会话/历史、逐段抽取和来源、独立检索设置均由服务端数据驱动。

先由 A12 按集成约定装配本机 Python 与 Java，并提供本次运行的浏览器专用开发凭据。
前端无需、也不接收内部委派凭据。Node 需要 `>=22.12.0`，本任务实测 `24.24.0`、npm `11.19.1`。

在此 `web/` 目录执行：

```powershell
npm ci --ignore-scripts --no-audit --no-fund
npm run dev
```

开发入口为 `http://127.0.0.1:5173`，严格占用该端口；冲突时失败，不自动换端口。
仅 `/api/v1/kb/` 代理到 ADR 核准的固定 Java 环回入口 `http://127.0.0.1:8080`。
浏览器不可直连 Python。通过登录页掩码输入框手工输入本次开发凭据。
前端凭据只在内存闭包中使用；刷新、退出或 401 后重新认证。不得将凭据加入命令行、构建变量、截图或仓库。
服务端没有提供身份显示名，界面只显示“已认证”，不推测用户身份。

```powershell
npm run test
npm run lint
npm run build
```

构建产物为 `dist/`；`npm run preview` 仅供静态产物预览，不承诺业务代理可用。
运行中的开发服务器用原启动终端 Ctrl+C 停止。未经另行授权不得发布生产。
2026-12-26 本次启动/HTTP 探测/停服组合命令被工具自动审批审查拒绝，原因仅为 `blocked by policy`；实际启动未验证。

## 页面与数据

| 路由 | 功能 |
| --- | --- |
| `/knowledge` | 授权库、可用状态、客户端筛选已加载页、游标加载更多 |
| `/knowledge/:kbId` | 库详情、会话列表、新建会话 |
| `/knowledge/:kbId/sessions/:sessionId` | 问答、服务端历史、逐段来源及实际设置快照 |
| `/settings` | 选择当前有权库查看设置 |
| `/settings/:kbId` | 独立 topK 编辑、CAS 保存、回读确认和冲突恢复 |

历史列表按契约的服务端倒序展示；会话接口没有首问摘要，因此展示会话短标识及创建时间。
Python 运行期内保留历史和设置；Python 重启清空本轮记录、配置及幂等回执。前端不承诺永久保存。

## 八项接口

下表前缀均为 `/api/v1/kb/knowledge-spaces`。成功外层为 `code/message/data/traceId`。
GET 列表固定 `limit=20`，后续页使用服务端 `nextCursor`；前端不构造游标或推测总数。

| 操作 | 方法与后缀 | 请求/响应 |
| --- | --- | --- |
| listSpaces | GET 空后缀 | `Page<Space>` |
| getSpace | GET `/{kbId}` | `Space` |
| listSessions | GET `/{kbId}/sessions` | `Page<Session>` |
| createSession | POST `/{kbId}/sessions` | `{}` + UUID `Idempotency-Key` → 201 `Session` |
| listMessages | GET `/{kbId}/sessions/{sessionId}/messages` | `Page<Message>` |
| askQuestion | POST `/{kbId}/sessions/{sessionId}/messages` | `{question}` + UUID `Idempotency-Key` → 201 `Message` |
| getSettings | GET `/{kbId}/retrieval-settings` | `Settings` |
| saveSettings | PUT `/{kbId}/retrieval-settings` | `{topK,expectedRevision}` → `Settings`，随后 GET 回读 |

所有问题按去首尾空白后的 Unicode 码点计数，长度 1–2000。topK 仅接受十进制整数 1–20。
不发送客户端身份、tenant、role、内部主体头、自定义上游或问答级 topK 覆盖。
段落只以纯文本渲染；每段必须有 documentId、documentVersion、chunkId、locator。
不合约、错库/会话、缺来源或段数越界的成功响应不展示为答案。NO_RESULTS 必须是空段和空引用。

## 超时、权限与恢复

- 浏览器请求时限 8 秒；自动重试 0。切用户、库、会话取消旧请求并递增代次，迟到响应不得回填。
- 401 清除凭据及页面状态。403/404 不展示残留内容。服务端错误正文不直接回显，使用本地安全提示及 traceId。
- 两个 POST 保留一次意图的原 UUID 和规范参数。超时或不确定结果先读取历史；用户确认身份/库/服务运行期不变后，最多同键手动重试一次。429 必须等待 Retry-After，无等待值的容量满不提供重放。
- 不同运行期不可重放未知写入。结束恢复仅清理本地意图，不撤销可能已提交的服务端记录；新操作前应核查历史。
- PUT 冲突或超时保留草稿并锁住保存，用户重读后比较。成功 PUT 也必须 GET 回读；回读失败只显示待确认。
- 下次提问显示实际 appliedTopK、settingsRevision 和段数；历史保留原快照，不会按新设置改写。

## 验证与限制

实现提交 `b56fcdb1a642aa3043624995fa1a915a05c82953` 的 49 项测试、lint、类型检查与构建自检通过。
测试使用隔离的受控 HTTP 夹具；组件采用 Vue SSR 实际转义和渲染测试。它们不是浏览器→Java→Python 实接证据。
干净锁定安装后两次构建的路径、字节数和 SHA-256 全部一致。npm audit 最终 0 告警。
ESLint 9.39.2 的维护状态弃用提示已登记，未隐藏，现有 lint 规则和断言没有降级。

本轮 App browser frozen context 为 null；没有借用其他会话、浏览器配置或调试端口。
真实页面截图、1440/768 视口、200% 缩放、键盘全流程和端到端实接均未验证。
具备绑定浏览器和 A12 联调环境后，按 A07 V01–V12 取证；尤其核对 topK=1→2 时真实片段数、零命中、撤权、历史隔离和版本冲突。
截图不得包含凭据输入值、请求头、内部地址或真实客户资料。
原 Python 四轨及全量门禁由同一集成快照的责任席复跑，不能以本前端自测替代。A04 未验收，不标记项目完成。

## 变更与回退

### KB-0130 同一轮 R1 增量整改

- B2：历史读取与普通/同键写入共用互斥条件，并按通道序号拒绝失效结果；成功写入撤掉旧历史错误。原键、原参数及最多一次人工重试不变。
- H1：401 的本地安全提示与校验后的 trace 独立保留到重新认证；旧身份响应不能清除新身份。403/404 清除失效会话及业务数据、禁止写入并引导返回授权列表。重试按钮和动作共用同一条件。
- H2：每次设置重读先撤掉旧确认，成功展示本次值与版本；失败保留草稿并标记当前值未确认。外部改值和冲突恢复都须人工比较，不自动 PUT。
- 回归共 73 项：保留原 49 项，增加 13 项状态时序、4 项认证客户端及 7 项实际页面 SSR 用例。SSR 不替代真实浏览器。R1 原始失败复现与修复证据位于 A11 `deliverables/KB-0130/R1/`。
- H3 仍阻塞：不重试此前被自动审批审查拒绝的启动命令，不绕过浏览器授权；真实浏览器截图、交互与统一快照实接仍未验证。冻结契约、依赖锁和门禁未改。

所有仓库改动位于 `web/**`。根 `.gitignore` 默认忽略新增顶层目录，因此首次入库仅显式加入已检查的源码清单；根规则、master、保护和钩子保持不变。
不提交 `node_modules/`、`dist/`、运行配置或凭据。不改 Java/Python 契约、数据库及原 CI。
关闭前端及新路由即可撤回本切片入口；服务端停服/凭据撤销按 A12/A13 运行手册执行。
