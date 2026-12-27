# 工业知识库本地 Java BFF

仅用于 KB-0112 本机开发。使用 Java 17、Spring Boot 3.5.16 和 Maven。Tomcat、HttpClient、HttpCore、Jackson、Logback 和 Log4j 的安全补丁由 `pom.xml` 统一锁定。冻结的 [OpenAPI](openapi.yaml) 随 JAR 打包。

## 离线工程自测

```powershell
java -version
mvn -version
mvn -o -B -ntp clean test '-Dtest=KbStartupValidationTest,KbAccessLoggingTest'
mvn -o -B -ntp test '-Dtest=KbHttpTest#pagination*+openApiMatchesAllEightRegisteredBusinessOperations+healthDoesNotUseCredentialsOrCallPython'
```

在 `services/java` 执行，使用已校验、依赖齐备的本机 Maven 缓存。任务私有缓存可用 `-Dmaven.repo.local=<缓存绝对路径>` 指定。Enforcer 在 `validate` 检查 Java 17、Maven 版本和依赖收敛。编译开启 `-Xlint:all`，警告视为失败。上述定向检查覆盖启动配置、业务决策日志、分页与健康探针，使用本机合成登记和上游夹具。真实 Python 联调及全量构建另按原门禁执行。E01 复测使用 Azul Zulu `17.0.21.1+2`。

## 仅启动 Java 健康探针

在一个独立 PowerShell 终端运行以下命令，并在另一终端检查环回地址。结束后在启动终端停止 Java 进程。

```powershell
$env:KB_DEV_ENABLED = 'false'
mvn -o -B -ntp spring-boot:run
curl.exe --fail http://127.0.0.1:8080/actuator/health
```

## 开启开发模式

默认只提供环回健康探针。Windows 上为 Java 凭据指定专用本机运行目录及其直接子文件，两者都只给当前进程用户访问权限，目录选用本机固定盘绝对路径。按 A13 runbook 单独装配 Python 登记。使用本轮生成的两名虚构用户和四枚独立随机凭据。

Java 在启动及每次读取时校验本机卷、各级路径及已打开文件的 ACL。映射盘、UNC、重解析点、硬链接和权限不明均会失败关闭。替换时在同一私有目录创建具有相同受限权限的新文件，再原子替换登记文件。校验助手使用 Windows 自带的 PowerShell 5.1；无法执行检查时业务不可用。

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

Java 登记根字段为 `users`，数组恰含两条记录。每条包含 `subject`、`browser`、`delegation`。

| 字段 | 值 |
| --- | --- |
| `subject` | 本轮用户的规范小写 UUID，与对应 Python 委派登记主体一致 |
| `browser.token`、`delegation.token` | 各自的随机 URL-safe 不透明凭据，32–256 字符 |
| `browser.audience`、`delegation.audience` | 分别为 `kb-bff` 和 `kb-python` |
| 两套 `purpose` | `kb-local-development` |
| 两套 `active` | 布尔值 |
| 两套 `notBefore`、`expiresAt` | UTC ISO-8601，委派有效期包含在浏览器授权有效期内 |

```powershell
$env:SPRING_PROFILES_ACTIVE = 'dev'
$env:KB_DEV_ENABLED = 'true'
$env:KB_JAVA_RUNTIME_DIR = '<仅操作者可读的本机私有目录的绝对路径>'
$env:KB_JAVA_REGISTRY_FILE = '<仅操作者可读的本机登记文件的绝对路径>'
java -jar target/kb-bff-1.0.0.jar
curl.exe --fail-with-body http://127.0.0.1:8080/actuator/health
```

默认地址为 Java `127.0.0.1:8080`、Python `127.0.0.1:8000`、浏览器同源代理 `127.0.0.1:5173`。若端口冲突，由本机操作者同步调整 Java `SERVER_PORT`、`KB_PYTHON_PORT` 或 `KB_BROWSER_PORT` 以及对应进程配置。`SERVER_PORT=0` 可由本机测试使用随机环回端口。Python 和浏览器端口要求 1–65535。业务开关缺省关闭，只接受 `true` 或 `false`，大小写不敏感。Java 主机固定为 IPv4 环回，健康探针共用监听。启用业务需要显式 `dev`，与 `prod`、`production` 混用会拒绝启动。

业务决策日志由 `com.industrialai.kb.KbAccessLog` 输出，字段只包含固定服务名、操作、决定、服务端生成的 traceId 和耗时。用同一个 traceId 关联客户端错误和上游调用。日志不记录头、路径参数、正文或异常对象。

浏览器只提交自己的 Bearer。同源代理转发 `/api/v1/kb/**`。临时凭据只在进程内存和私有运行文件内使用，停服后清除。Python 进程结束清除本轮知识库问答状态。
