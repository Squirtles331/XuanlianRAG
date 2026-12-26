# 工业知识库本地 Java BFF

仅用于 KB-0112 本机开发。使用 Java 17、Spring Boot 3.5.16 和 Maven。Tomcat、HttpClient、HttpCore、Jackson、Logback 和 Log4j 的安全补丁由 `pom.xml` 统一锁定。冻结的 [OpenAPI](openapi.yaml) 随 JAR 打包。

## 构建和自测

```powershell
mvn -B -ntp clean test
mvn -q -DskipTests package
```

先单独执行测试，再打包。编译开启 `-Xlint:all`，警告视为失败。自测通过真实 HTTP 进入 Java，并使用本机协议夹具。真实检索验证使用 A13 的开发切片。依赖从 HTTPS Maven Central 解析。构建和运行可为当前进程指定任务专用的 Java 17。E01 复测使用 Azul Zulu `17.0.21.1+2`。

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

默认地址为 Java `127.0.0.1:8080`、Python `127.0.0.1:8000`、浏览器同源代理 `127.0.0.1:5173`。若端口冲突，由本机操作者同步调整 Java `SERVER_PORT`、`KB_PYTHON_PORT` 或 `KB_BROWSER_PORT` 以及对应进程配置。Java 主机固定为 IPv4 环回。生产 profile 与业务开关同时启用会拒绝启动。

浏览器只提交自己的 Bearer。同源代理转发 `/api/v1/kb/**`。临时凭据只在进程内存和私有运行文件内使用，停服后清除。Python 进程结束清除本轮知识库问答状态。
