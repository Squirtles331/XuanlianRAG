# KB 本地开发 API 契约 v1

适用 CR-20261226-01 / KB-0108，指定基线 `ddfbd302e7ca47c2d86e06ae77f1b0783fbe7209`。本文定义 A12 OpenAPI 与 A11/A13 联调所需的同一组操作，状态为待 G2 审查。部署与回滚见 [ADR-KB-0108](../adr/ADR-KB-0108-local-knowledge-bff.md)。

## 两跳鉴权与登录

1. 开发操作者在本机为本次运行配置两名互相隔离的虚构用户 A/B。每人一枚浏览器专用不透明 Bearer 和一枚独立的 Java→Python 委派 Bearer，四者均独立随机生成，经进程环境或仅操作者可读的本机配置注入。示例、仓库、构建变量 `VITE_*`、命令行参数、请求路径及日志均不得含凭据值。服务端登记受众、主体、用途、有效起止和启停状态；凭据到期、重复、缺失、受众错配时拒绝。无默认口令、自动登录、身份选择器或匿名测试账户。
2. 用户在开发登录页的掩码输入框手工输入本人的开发凭据。浏览器仅对同源 BFF 相对路由设置 `Authorization: Bearer <本人的开发凭据>`，首次调用库列表即验证登录；列表为空的 200 也表示认证成功。仅内存持有，登出、401 或刷新后清除并重新输入。禁存 URL、cookie、localStorage、sessionStorage、IndexedDB、截图或请求日志。切换身份前清除全部页面状态及未决请求。前端没有内部凭据。
3. `X-KB-Expected-Subject` 为保留内部头。公开请求的 HTTP 头、查询参数或 JSON 字段中一旦出现同名项（名称按 ASCII 大小写不敏感匹配，包括空值），Java 直接返回 400 BAD_REQUEST，不向 Python 发请求。Java 验证浏览器凭据，从已验证的用户登记取得主体 UUID，独立选取对应的委派凭据。每次向固定 Python 路由新建出站请求，应用头白名单为内部 `Authorization`（委派 Bearer）、恰好一个 Java 生成的 `X-KB-Expected-Subject`、`X-Trace-Id`，以及适用的 `Content-Type` 和 `Idempotency-Key`。预期主体来自用户登记，禁止从选中的委派凭据反推，禁止透传浏览器的 Bearer、Cookie 或身份头。
4. Python 每次独立验证委派凭据的受众、有效期、活动状态和用途，从内部登记取出绑定主体及允许动作。读取全部同名头，要求恰好一个值，格式为 8-4-4-4-12 个小写十六进制字符、组间以连字符分隔。拒绝多行重复、逗号合并多值及非规范写法，禁止取首值或转换大小写后放行。该值必须与委派登记主体的规范小写 UUID 逐字符相等。此头仅用于一致性检查。缺失、重复、非法或错配一律返回内部 401 INTERNAL_AUTH_FAILED，BFF 返回 503 UPSTREAM_UNAVAILABLE、data=null。失败路径不进行任何业务权限决策、业务读写或幂等回执查询、预占、重放，无业务数据和副作用。内部授权有效期不超过对应用户授权期，撤销用户时同时撤销委派。独立服务 credential 对应 [05 安全模型](../../specs/contracts/05_MODEL_SECURITY_RELEASE.md)；本期不签发企业身份，也不解析客户端自报 claims。
5. 比对成功后，Python 仅以委派登记的开发空间、主体、动作、库、会话归属及来源 ACL 取交。客户端提交 tenant/user/role、检索目的、代理身份或自定上游 URL 的请求拒绝。列表先授权后分页；点查未知与无权对象同为 404。已知可见库缺某项动作返回 403。创建/提交前复查库状态，读历史及幂等重放逐条复核当前引用权限、版本有效性；不可见消息从授权分页结果剔除，重放被撤权的记录返回 404。无权限服务时失败关闭。所有业务响应 `Cache-Control: no-store`，日志只记服务名、操作、决定、耗时、traceId。段和来源按纯文本渲染。

**本机复验配置。** 两个服务各自显式选择开发 profile，且均要求服务端开关 `KB_DEV_ENABLED=true`；缺省关闭。Java 的私有登记对每名用户关联浏览器凭据、主体和对应的出站凭据；Python 的私有登记只持内部凭据与该主体的作用域、有效期、允许动作及来源授权。两端只配置自己需要的数据。活动状态和 ACL 以本机受限登记为准，逐请求读取或原子重载，解析或重载失败关闭授权；复验撤权时先收紧 Python 登记，再收紧 Java 登记。前端只需要 BFF 相对地址。对照测试分别使用不共享的浏览器上下文；仅保存状态码、资源是否可见、段数、设置版本与 traceId。主体核对结果仅记通过或拒绝。禁止记录或回显预期主体值、登记主体值和凭据，禁止采集原始头、请求转储或含敏感值的截图。

## 操作矩阵

前端前缀 `/api/v1/kb`，内部前缀 `/api/v1/dev-kb`。下表后缀、方法、路径参数值相同。Java 调用同名内部操作，不拼接来自客户端的整段 URL。所有有 body 的请求为 UTF-8 JSON，GET 无 body。路径参数 `{kbId}`、`{sessionId}` 均为 UUID。两层均拒绝未知请求字段、未知或重复查询参数。Python 成功体直接使用下表所示 data 类型；业务字段两跳同为 camelCase，避免二次重塑。Python 在成功及失败响应头回传 Java 提供的 `X-Trace-Id`。BFF 对每次调用生成新的 UUID traceId，校验内部响应后包装；失败结构见后表。

| 操作 ID | 方法与后缀 | 入参 | 成功 HTTP / data | Python 必查 |
| --- | --- | --- | --- | --- |
| listSpaces | GET `/knowledge-spaces` | 分页 | 200 / Page<Space> | 已认证，列出可见库及实际状态 |
| getSpace | GET `/knowledge-spaces/{kbId}` | 无 | 200 / Space | view |
| listSessions | GET `/knowledge-spaces/{kbId}/sessions` | 分页 | 200 / Page<Session> | view，限本人本库 |
| createSession | POST `/knowledge-spaces/{kbId}/sessions` | 空对象 `{}`，必带 Idempotency-Key | 201 / Session | ask、库可用 |
| listMessages | GET `/knowledge-spaces/{kbId}/sessions/{sessionId}/messages` | 分页 | 200 / Page<Message> | view、本人本库、逐条核来源 |
| askQuestion | POST `/knowledge-spaces/{kbId}/sessions/{sessionId}/messages` | `{"question":"冷却检查"}`，必带 Idempotency-Key | 201 / Message，零命中同为 201 | ask、本人本库、库可用、来源权限 |
| getSettings | GET `/knowledge-spaces/{kbId}/retrieval-settings` | 无 | 200 / Settings | view，本人本库 |
| saveSettings | PUT `/knowledge-spaces/{kbId}/retrieval-settings` | `{"topK":3,"expectedRevision":1}` | 200 / Settings | configure、本人本库、库可用、CAS |

`GET /actuator/health` 为本机 Java 探针，最小原生体仅 status（UP 或 DOWN，200 或 503），无需用户凭据，无详情，无 Python 业务调用。Python 原有 /healthz、/readyz 仍是基础探针。API 描述文件由 A12 管理，列明业务两个 POST 的必需 header、列表分页、两种 Message 结果、用户 Bearer 及探针例外。内部 Bearer 的受众及 X-KB-Expected-Subject 的要求仅在机器契约的内部约定中描述，公开操作不声明该头或任何同名入参。

## 字段字典

除明确可空处外，以下列举的字段全部必有、非 null。ID 为 UUID 字符串；时间为 UTC ISO-8601 字符串（Z）。整数为 JSON 整数，不接受布尔、字符串或小数；文本长度以 Unicode 码点计算。两跳对入参执行同一边界校验。

| 类型 | 字段 / 语义 |
| --- | --- |
| Envelope | `code` 字符串，成功固定 OK；`message` 字符串，成功固定 success，失败为固定安全提示；`data` 见操作矩阵，失败为 null；`traceId` UUID |
| Page<T> | `items` 数组，空集为 []；`nextCursor` 字符串或 null。GET 列表可选 `cursor`（不透明，1–512 字符）与 `limit`（十进制正整数，默认 20，1–100）。按已授权范围做键集分页；库按 kbId 升序，会话和问答按 createdAt、对应 ID 均倒序。游标绑定本运行、主体、库/会话、操作及排序末键，过期或错域 400；使用游标仍需重新鉴权。 |
| Space | `kbId`、`name`（1–120 字）、`status` 为 AVAILABLE 或 UNAVAILABLE、`canAsk` 与 `canConfigure` 为布尔；后两者分别为可见、可用且具有 ask 或 configure 权限的计算值。不可用但可见的库仍可看状态与本人已授权历史。 |
| Session | `sessionId`、`kbId`、`createdAt`。新会话历史为空，列表可按创建时间展示；归属由服务端绑定，无用户字段。 |
| Settings | `kbId`、`topK` 整数 1–20 默认 5、`revision` 正整数，初始 1。首次读取返回默认，不要求前端预建记录；PUT 的 expectedRevision 同为正整数。 |
| Message | `messageId`、`sessionId`、`kbId`、`createdAt`、`question`（去首尾空白，1–2000 字）、`answerMode` 固定 EXTRACTIVE、`resultStatus` 为 ANSWERED 或 NO_RESULTS、`appliedTopK` 和 `settingsRevision` 为本次检索快照、`segments` 为有序 Segment 数组。一次问答是一条完整记录。 |
| Segment | `text` 是来源中真实连续原文，1–2000 字；`source` 为该段必有的唯一 Source。数组顺序就是检索排名。引用直接取各段 source，无独立下载 URL 或全局引用列表。 |
| Source | `documentId` UUID、`documentVersion` 正整数、`chunkId` UUID、`locator` 非空文本（1–160 字，如样例文件中的行号范围）；版本和片段须可回查到授权样例，定位不含系统绝对路径。 |

ANSWERED 要求 1 至 appliedTopK 个段，每段有且只有一个可核验来源。NO_RESULTS 要求 segments 恰为 []，因此引用数为零；仅在 Python 实际完成检索后产生。缺失来源、非法枚举、超限段数或不一致的库/会话不得作为有效响应展示。全部业务失败使用 data=null。样例仅示意开发协议字段：

```json
{
  "code": "OK",
  "message": "success",
  "data": {
    "messageId": "00000000-0000-4000-8000-000000000001",
    "sessionId": "00000000-0000-4000-8000-000000000002",
    "kbId": "00000000-0000-4000-8000-000000000003",
    "createdAt": "2026-12-26T05:00:00Z",
    "question": "冷却检查",
    "answerMode": "EXTRACTIVE",
    "resultStatus": "NO_RESULTS",
    "appliedTopK": 5,
    "settingsRevision": 1,
    "segments": []
  },
  "traceId": "00000000-0000-4000-8000-000000000004"
}
```

## 原子写入、重放与时限

两个 POST 均要求 `Idempotency-Key`（客户端新建 UUID）。Python 负责去重，键域为运行实例、可信主体、方法、实际完整资源路径和该键；请求指纹按校验后的规范字段比较（问题去首尾空白），不含 traceId 或当前设置。首次问答在检索开始时读取一次已提交的 Settings，保存实际版本及 topK。相同请求重放使用原记录，不因设置改动重新检索。写入前复核权限。成功提交业务记录及幂等回执后才返回 201；合法重放返回同一资源 ID、原始结果和 201，新 traceId。同键异参 409；同键仍在执行时返回 409 REQUEST_IN_PROGRESS；未提交的失败释放占用。两个并发首写不能同时成功新建。Python 在运行期保留成功回执；重启开始新作用域，不跨重启自动重发未知结果的写请求。

设置按可信用户+kbId 做比较并交换。当前版本匹配才一次写入新值、revision 加一（同值有效写入亦加一），版本失配返回 409 REVISION_CONFLICT。前端重新 GET 后展示实际值，再由用户决定是否重改。PUT 超时先读回核对，不盲重发；问答不得传 topK 覆盖设置。QA 通过 appliedTopK、settingsRevision、实际段数和有足够候选的授权样例共同核实生效。

Java→Python 连接上限 1 秒，单次整请求总时限 5 秒（含连接）；浏览器请求时限 8 秒，服务端检索预算小于 5 秒。两跳自动重试均为 0。瞬时故障允许用户在原身份、原库、同一服务运行期手动重试一次，POST 沿用原键与原请求。遇到 429 先等待 Retry-After 指定的秒数；未结束的请求先查历史。Java 超时不推断 Python 未提交。切库、切会话、登出均递增页面请求代次并取消旧请求；仅身份、kbId、sessionId 与请求代次均匹配才更新视图。

## 错误对照

Python 使用 [07 HTTP 契约](../../specs/contracts/07_API_SSE.md) 的 problem 形状，包含 `code,message,trace_id,retryable,details`，details 在本切片为 []；无错误正文透传。BFF 返回下表状态和 code，使用固定安全文案及本次 traceId。消息中的 NO_RESULTS 属于成功业务状态。内部认证失败必须与用户未登录区分。

| HTTP / BFF code | 触发 / Python 对应 | 用户操作 |
| --- | --- | --- |
| 400 BAD_REQUEST | JSON/游标/UUID 格式错误、未知字段、缺幂等键或非法身份覆盖；浏览器提交保留主体头或同名字段由 BFF 直接拒绝 | 修正请求 |
| 401 UNAUTHENTICATED | BFF 浏览器凭据缺失、到期或无效；Java 在此终止 | 清除页面，重新认证 |
| 403 FORBIDDEN | 可见库缺动作，或页面来源不被允许；Python 403 同码 | 提示权限不足 |
| 404 NOT_FOUND | 不存在或不可见的库、非本人/错库会话、不可重放的来源，统一隐藏 | 回授权列表 |
| 409 SPACE_UNAVAILABLE | 可见库已不可用，禁止创建、提问及保存设置 | 刷新库状态 |
| 409 REVISION_CONFLICT | 设置版本冲突 | 重读并确认 |
| 409 IDEMPOTENCY_CONFLICT | 同键异参 | 新意图使用新键 |
| 409 REQUEST_IN_PROGRESS | 同键首次写入尚未结束 | 等待完成，同键核实 |
| 422 PARAM_INVALID | 空问题、越界、错误字段类型、非法 limit 或版本 | 修正输入 |
| 429 CAPACITY_LIMIT | 在处理新写入前运行容量/并发达上限；临时拥塞给 Retry-After（整数秒），记录满额提示本轮容量已满 | 等待或结束本轮，禁止循环提交 |
| 502 UPSTREAM_ERROR | Python 未约定错误/异常 5xx、成功体缺来源或 schema/trace 不符 | 展示 traceId，无答案 |
| 503 UPSTREAM_UNAVAILABLE | 拒绝连接、权限依赖或检索语料不可用、Python 503；内部凭据被拒，或内部主体头缺失、重复、非法、错配（Python 401 INTERNAL_AUTH_FAILED）也转此码 | 检查本机服务、凭据或授权配置 |
| 504 UPSTREAM_TIMEOUT | 本机上游调用超时或 Python 明确返回同码 | 结果未确认，按同键规则核实 |
| 500 INTERNAL_ERROR | Java 自身异常 | 展示 traceId，无答案 |

内部授权拒绝来自**有效委派主体**时，Python 403/404 原义保留。授权服务故障、配置缺失和明确内部认证错误不建议前端重试；可暂时恢复的连接失败/超时可按上述上限处理。服务端使用固定脱敏消息，禁止泄露堆栈、受限对象名称、令牌、内部地址或原文。

错误示例（版本冲突，HTTP 409）：

```json
{"code":"REVISION_CONFLICT","message":"设置已变更，请重新读取","data":null,"traceId":"00000000-0000-4000-8000-000000000005"}
```

## 冻结规格映射与复验清单

| 来源 | 本切片落实 | 对照证据（后续实施时采集） |
| --- | --- | --- |
| 05 安全、外发与发布 | 两跳独立 credential、最小委派和来源实时复核；固定本机环回，无外部模型、遥测、上传或工具执行 | 无认证访问 BFF 得 401；用浏览器凭据访问内部端得 401；委派和预期主体匹配后，A/B 分别访问本人和对方会话得 200/404；撤权后历史与重放均无原文 |
| SEC-G2-01 正常 | 浏览器仅提交自己的有效凭据；Java 生成的预期主体与 Python 委派登记匹配 | A、B 分别登录列库均为 200，各自按既有 ACL 访问；匹配后仍拒绝跨主体读历史 |
| SEC-G2-01 错配及无效内部头 | 本机测试将已验证用户 A 与有效的 B 委派配对；另分别测试缺头、同值重复、逗号多值及非法格式（含大写 UUID） | 对读、写及已有成功键重放，内部均为 401 INTERNAL_AUTH_FAILED，BFF 均为 503 UPSTREAM_UNAVAILABLE、data=null。比对操作前后两人会话数、消息数、设置版本及幂等回执，确认无变化且无回执内容返回 |
| SEC-G2-01 浏览器伪造 | 有效用户在请求头、查询或 JSON 中分别提交保留名称，包括大小写变体；无论值是否与本人相同 | BFF 均为 400 BAD_REQUEST、data=null，该 trace 的 Python 业务调用数为零。仅保存状态码、核对结果、计数差及 traceId |
| 07 knowledge / qa | knowledge-spaces、sessions、messages 收敛在同库路径，增加开发 settings；同步短操作 200/201，无 run、SSE 或模型 token 流 | BFF 与 Python 用同一 trace 对齐一笔真实 POST；对照版本原文、段顺序与定位，断开 Python 得错误，独立检查健康仍可返回 |
| 07 并发、错误与兼容 | Idempotency-Key、expectedRevision、cursor/limit、problem→Envelope；内部 DTO 只携本切片有权字段 | 双发同键仅一条历史，异参 409；并发更新最多一笔成功，失败者重读；源服务错误与空命中在 UI 可区分 |
| G1 AC14 / AC16 | A/B 至少一共享可见库供验证本人隔离，另设仅 A 可见库及可见不可用库；仅可用且获权时可问 | 共享库中 A 创建并提问；浏览器刷新、A 重新认证可读原记录，B 列表无该记录，B 直接访问会话与伪造 ID 同为 404；切库迟到响应不入新页 |
| G1 AC15 / AC17 | 个人按库 topK、版本快照、确定性词法检索 | 默认 5，保存 1 和 20 可重读，0/21 被拒；另用户及另库保留各自值；有至少两个授权匹配片段时把 topK 从 1 调至 2，比较实际一段/两段及各自来源；另问无匹配词应得 NO_RESULTS 与空数组 |
| 环境退出 | 关闭切片时路由不注册；生产 profile 启用开发开关拒启。Python 重启清本轮状态 | 检查原有探针、无开发入口、无外发，记录进程模式和脱敏请求结果；集成快照复跑原 CI 与独立审查 |

A05 修订 PRD 0.2 的 AC-14/15 对应 listSpaces/getSpace，AC-16 对应 createSession/listSessions/askQuestion/listMessages，AC-17/18/19 对应 saveSettings/getSettings 和 Message 的实际参数快照。列表加载失败、无权限、空集合分别呈现；打开历史会话重新请求其消息页，按 messageId 展开完整记录。前端在登录及详情标示本地开发和非模型抽取。设置保存后用 GET 重读，失败则显示待确认。A01 G1 增补 AC14–AC17 以同名文件中的业务含义为准。

版本 v1 仅适用于本地增量。冻结后兼容扩展只增加可选响应字段，读方忽略未知可选响应字段；破坏性变更先走 ADR、A18/A01 评审并升主版本，由 A12 同步 OpenAPI 与契约测试。正式平台授权、持久化、异步协议及模型轨仍遵循原规格。
