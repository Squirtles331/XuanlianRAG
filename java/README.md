# 工业知识库本地 Java BFF

本机开发服务使用 Java 17、Spring Boot 3.5.16 和 Maven 3.9。浏览器经同源代理调用 [八项知识库操作](openapi.yaml)。Python 负责知识库授权复核、检索、历史和设置版本。Java 的[系统管理台](kb-system/README.md)独立保存本机管理资料，默认关闭，由同一服务托管 [Vue 管理后台](../web/admin/README.md)。

## 运行系统管理台

在 Windows 的 NTFS 工作区使用 Node.js 22.12 及以上、PowerShell 7.2 及以上、JDK 17 和 Maven 3.9。从仓库根目录先构建后台，再打包并启动 Java。已有本轮完整 JAR 时，进入 `java/` 只运行启动命令。

```powershell
Set-Location web/admin
npm ci
npm run build
Set-Location ../../java
mvn -B -ntp clean verify
pwsh -NoProfile -File ./scripts/Start-KbSystem.ps1
```

打开 [玄链知库管理后台](http://127.0.0.1:8080/admin/)，在脚本提示的私有文件内取 `users[0].browser.token` 登录。脚本每次生成新的限时虚构凭据，按 Ctrl+C 停止。只使用管理后台时无需另起 Python 或 Vite。前端更新后请重新构建后台和 Java，再重启服务。

管理员可进入工作台、组织与权限、公告、个人文件、登录安全、客户端管理、在线用户、系统日志和数据分析等 27 个页面。可在角色中设置用户与部门数据范围、细分字典和站点操作，在个人中心设置管理密码、裁剪头像及刷新会话。文件管理支持分片续传、PDF 翻页和 Office 文本预览。在「租户中心」创建套餐，再用登记中的 `systemUsers[0].subject` 绑定租户管理员，另开标签页用对应的 `browser.token` 登录。短信与邮件可按租户导入配置文件并离线预览。短信日志支持导入脱敏记录。对象存储可配置 S3 参数。本机实例不外发消息或上传对象。在「开发管理」可管理应用密钥、配置固定频率或 Cron 任务、查看批次日志，以及按表结构生成 Java 和 Vue 源码。同一实例重启后保留资料、配置、公告、阅读状态、文件、应用授权、调度批次及生成方案，会话和近期管理请求日志重新开始。管理接口调用方需先用 `POST /api/v1/system/login` 建立会话。详见[授权流程、接口和功能对照](kb-system/README.md)。

## 工程目录与依赖

模块依赖沿用 [ContiNew Admin 4.2.0](https://github.com/continew-org/continew-admin/tree/v4.2.0) 的组织方式。启动模块装配业务服务和公共能力，业务模块只依赖公共模块，公共模块独立于业务。

| Maven 模块 | 职责 | 测试入口 |
| --- | --- | --- |
| [kb-server](kb-server/) | 保留 `com.industrialai.kb.KbApplication` 启动类。由 `config` 管理环回绑定、开发门禁与依赖装配 | 默认关闭业务、Starter 自动配置、Windows 凭据文件和真实 HTTP 请求 |
| [kb-knowledge](kb-knowledge/) | 三个 Controller 分管知识库、会话消息和设置。统一入口校验请求，Service 验证身份，Client 调用 Python 并核对响应 | 严格解码、追踪号和设置回执校验 |
| [kb-system](kb-system/) | 工作台、分析页、组织权限、租户套餐、公告消息、文件、通信配置、客户端会话、应用授权、任务调度与代码生成 | 跨用户与租户隔离、定时发布、批量授权、版本升级、并发写入、NTFS 权限和重启恢复 |
| [kb-common](kb-common/) | 通用响应、身份与委派、私有登记、严格 JSON 和文本校验 | 非法编码、重复字段、长度上限和标识符校验 |

根 [pom.xml](pom.xml) 导入 [ContiNew Starter BOM 2.17.0](https://github.com/continew-org/continew-starter/tree/v2.17.0)，使用 Core 的应用元数据和 Validation 的快速失败校验器。分页和设置先验证输入类型，再进行数值约束校验。只保留原有的有界上游执行器，避免自动线程池改变排队和超时行为。Tomcat、HttpClient、HttpCore、Jackson、Hibernate Validator、Logback 和 Log4j 补丁继续由父工程锁定。Starter 的许可见 [LGPL-3.0](https://github.com/continew-org/continew-starter/blob/v2.17.0/LICENSE)。

新增知识库操作时先核对冻结的 OpenAPI 和授权范围。操作枚举定义上游方法与路径，`model` 定义入参和响应，`validation` 处理请求约束。知识库 Controller 共用 `KbEndpoint` 返回固定错误码、追踪号和禁止缓存的响应。任何改动都要覆盖输入拒绝和错误上游返回两类用例。

## 构建和自测

从仓库根目录按顺序执行前端检查和 Java 测试。管理后台的[浏览器复验](kb-system/README.md#浏览器复验)单独使用本机虚构实例。跨端兼容性测试直接读取相邻 Python 工程中的[虚构语料](../python/src/industrial_ai/kb_slice/sample_corpus.json)，请保留两个工程的相对位置。运行这些测试无需启动 Python 服务。

```powershell
Set-Location web/admin
npm ci
npm run lint
npm test
npm run build
Set-Location ../../java
mvn -B -ntp clean verify
mvn -B -ntp dependency:tree
```

Enforcer 在 `validate` 阶段检查 Java 17、Maven 3.6.3 及以上版本与依赖收敛。完整测试需要 Windows、NTFS 和 Windows PowerShell 5.1，GitHub Java 作业采用 Windows 运行器。使用 HTTPS Maven Central 解析依赖。编译开启 `-Xlint:all` 和 `-Werror`。HTTP 测试通过真实本机端口进入 Java，测试中的上游协议夹具只验证转发行为。检索联调另行接入本机 Python 开发切片。

只有 `kb-server` 生成可执行制品。聚合根目录的 `target/kb-bff-1.0.0.jar` 包含唯一的 `openapi.yaml`、私有登记校验脚本和配置资源，以及从 `web/admin/dist/` 打包的管理后台。默认启动可用 `java -jar target/kb-bff-1.0.0.jar`，检查 `GET /actuator/health` 返回 200，并确认知识库业务路径返回 404。

### 定向自测和健康探针

完整构建通过且本机已有全部依赖后，可在聚合根目录离线重跑启动、日志、分页、接口定义和探针检查。下列命令只选择指定测试，完整回归仍使用上方的 `clean verify`。

```powershell
mvn -o -B -ntp -pl kb-server -am test '-Dsurefire.failIfNoSpecifiedTests=false' '-Dtest=KbStartupValidationTest,KbAccessLoggingTest,AccessReportCommandTest,UpstreamDataTest,KbHttpTest#pagination*+openApiMatchesAllEightRegisteredBusinessOperations+healthDoesNotUseCredentialsOrCallPython'
```

在独立终端启动探针，另开终端执行 `curl.exe --fail http://127.0.0.1:8080/actuator/health`。

```powershell
$env:KB_DEV_ENABLED = 'false'
java -jar target/kb-bff-1.0.0.jar
```

## 操作日志与离线看板

参考 ContiNew Admin 4.2.0 的[操作日志查询](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/LogController.java)，在本机通过 `access-report` 查询已有 BFF 日志。此命令直接运行，无需开发开关、用户登记或 Python，不启动 Spring 和网络监听。

在 `java/` 下完成构建后，可用一次本机分页测试生成示例。测试会故意触发拒绝和上游错误，统计值仅用于核对功能。

```powershell
$run = Get-Date -Format yyyyMMdd-HHmmss
$log = "target/requests-$run.log"
mvn -o -B -ntp -pl kb-server -am test '-Dsurefire.failIfNoSpecifiedTests=false' '-Dtest=KbHttpTest#pagination*' 2>&1 | Out-File -Encoding utf8 $log
if ($LASTEXITCODE -ne 0) { throw '测试失败，请检查测试日志' }
java -jar target/kb-bff-1.0.0.jar access-report $log "target/requests-$run.html"
java -jar target/kb-bff-1.0.0.jar access-report $log "target/rejected-$run.json" --decision=PARAM_INVALID
```

要分析自己的本机联调，按下文启用开发模式，在服务启动命令末尾加 `--logging.file.name=<私有目录中的日志路径>`。完成请求后，用该文件替换上面两条报告命令的 `$log`。无需开启 Tomcat 访问日志或 HTTP 客户端调试日志。

直接打开生成的 HTML。概览按本次报告收录的全部记录计算成功率、4xx、5xx、最长耗时和 P95。点击图表筛选明细，输入完整或部分 `traceId` 查找一次调用，点击耗时列可把慢请求排到最前。HTTP 状态由操作和结果码推算。时间统一为 UTC，P95 取排序后第 ⌈0.95 × 记录数⌉ 条，空集耗时保留为 `null`。

命令行条件在统计和导出前取交集，网页内的筛选只改变明细视图。以下选项各可使用一次。

| 选项 | 用途 |
| --- | --- |
| `--operation=ASK_QUESTION` | 匹配[业务操作](kb-knowledge/src/main/java/com/industrialai/kb/knowledge/enums/KbOperation.java) |
| `--decision=UPSTREAM_TIMEOUT` | 匹配 `OK` 或[失败码](kb-knowledge/src/main/java/com/industrialai/kb/knowledge/exception/KbFailure.java) |
| `--trace-id=<完整 UUID>` | 精确匹配服务端追踪号 |
| `--min-ms=1000` | 仅收录至少 1000 毫秒的请求 |

读取本机 UTF-8 日志，也能识别 Windows 默认 GBK 日志中的 ASCII 操作行。只识别 Spring Boot 默认无色格式中来自 `KbAccessLog` 的完整事件。忽略其他日志、未知枚举、额外字段和超过 1024 字符的行，报告中显示跳过行数。只收录时间、操作、决定、推算状态、追踪号与耗时。报告含追踪号，请在本机受限目录保存。筛选后超过 20,000 条、没有可识别的日志或目标已存在时返回 1，参数错误返回 2。请用新的文件名，避免覆盖已有记录。

## 列表分页校验

三个列表的 `limit` 只接受 1 到 100 的十进制正整数，省略时取 20。带前导零的值直接返回 422。知识库按规范 UUID 文本升序，会话和消息按 UTC 创建时刻倒序，同刻按各自 ID 倒序。页内重复 ID 或顺序不符时返回 502，整页数据和游标都不下发。Java 保持上游顺序，不缓存历史页，跨页授权与游标仍由 Python 核验。

### 本机双用户联调

在 Windows 上完成 Maven 构建，并按 [Python 说明](../python/README.md) 准备好 `python/.venv` 后，从 `java/` 运行 [Test-KbLocal.ps1](scripts/Test-KbLocal.ps1)。需要 PowerShell 7.2 及以上、NTFS 和空闲的本机端口 8000、18546。请与构建分开运行。

```powershell
pwsh -NoProfile -File ./scripts/Test-KbLocal.ps1
```

脚本为两名虚构用户创建本次专用的受限登记，启动本机 Python 切片及 Java JAR。它检查三类列表的两页数据、同键重放、跨用户隔离、撤权后的历史与回执，并用 `access-report` 对照操作计数。退出时只关闭本次进程并清理临时登记及报告。结果以 JSON 输出，任一检查或清理失败均返回非零。

## 开启开发模式

默认只提供环回健康探针。Windows 上为 Java 凭据指定专用本机运行目录及其直接子文件，两者都只给当前进程用户访问权限，目录选用本机固定盘绝对路径。按 A13 runbook 单独装配 Python 登记。使用本轮生成的两名虚构用户和四枚独立随机凭据。

Java 在启动及每次读取时校验本机卷、各级路径及已打开文件的 ACL。映射盘、UNC、重解析点、硬链接和权限不明均会失败关闭。替换时在同一私有目录创建具有相同受限权限的新文件，再原子替换登记文件。

每个登记实例复用独立的 Windows PowerShell 5.1 检查进程，同一管道串行读写，最多允许八个请求参与检查和排队。每次认证都重新打开登记文件，校验权限并读取最新内容，不缓存身份或授权结果。两秒内未完成检查、响应不完整或文件权限不符都会拒绝访问。进程异常时销毁管道，后续请求重新启动助手。关闭应用时一并释放检查进程。

可先用以下 PowerShell 在已授权的本机目录下新建私有子目录，再在其中写入登记文件。

```powershell
$private = New-Item -ItemType Directory -Path '<本机私有运行目录的绝对路径>'
$sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
$acl = [System.Security.AccessControl.DirectorySecurity]::new()
$acl.SetOwner($sid)
$acl.SetAccessRuleProtection($true, $false)
$acl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new(
    $sid, 'FullControl', 'ContainerInherit, ObjectInherit', 'None', 'Allow'))
Set-Acl -LiteralPath $private.FullName -AclObject $acl
```

知识库开发登记中的 `users` 恰含两条记录。每条包含 `subject`、`browser`、`delegation`。

| 字段 | 值 |
| --- | --- |
| `subject` | 本轮用户的规范小写 UUID，与对应 Python 委派登记主体一致 |
| `browser.token`、`delegation.token` | 各自的随机 URL-safe 不透明凭据，32–256 字符 |
| `browser.audience`、`delegation.audience` | 分别为 `kb-bff` 和 `kb-python` |
| 两套 `purpose` | `kb-local-development` |
| 两套 `active` | 布尔值 |
| 两套 `notBefore`、`expiresAt` | UTC ISO-8601，委派有效期包含在浏览器授权有效期内 |

仅在启用管理台时，启动器还会生成 `systemUsers`，供本机租户测试使用。每项有独立的 `subject`、`browser`、`mobile`、`terminal`。三种客户端的 `audience` 依次为 `kb-system`、`kb-system-mobile`、`kb-system-terminal`。这些主体没有知识库委派凭据，不能访问知识库接口。

```powershell
$env:SPRING_PROFILES_ACTIVE = 'dev'
$env:KB_DEV_ENABLED = 'true'
$env:KB_JAVA_RUNTIME_DIR = '<仅操作者可读的本机私有目录的绝对路径>'
$env:KB_JAVA_REGISTRY_FILE = '<仅操作者可读的本机登记文件的绝对路径>'
java -jar target/kb-bff-1.0.0.jar
curl.exe --fail-with-body http://127.0.0.1:8080/actuator/health
```

默认地址为 Java `127.0.0.1:8080`、Python `127.0.0.1:8000`、浏览器同源代理 `127.0.0.1:5173`。若端口冲突，由本机操作者同步调整 Java `SERVER_PORT`、`KB_PYTHON_PORT` 或 `KB_BROWSER_PORT` 以及对应进程配置。本机测试可以设置 `SERVER_PORT=0` 让系统分配端口，Python 和浏览器端口限定为 1–65535。Java 主机固定为 IPv4 环回，健康探针共用监听。开发开关缺省关闭，只接受不区分大小写的 `true` 或 `false`。开启时必须指定 `dev`，与 `prod` 或 `production` 并用会拒绝启动。

`com.industrialai.kb.knowledge.controller.KbAccessLog` 只记录固定服务名、业务操作、决定、服务端生成的 traceId 和耗时。通过 traceId 关联客户端错误和上游调用，禁止记录请求头、路径参数、正文或异常对象。上游响应按操作校验允许的错误码，限流之外的错误不转发等待提示。

浏览器只提交自己的 Bearer。同源代理转发 `/api/v1/kb/**`。临时凭据只在进程内存和私有运行文件内使用，停服后清除。Python 进程结束清除本轮知识库问答状态。
