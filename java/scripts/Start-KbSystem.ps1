#Requires -Version 7.2
# 在当前终端运行本机 Java 管理后台。Ctrl+C 结束服务并清除本轮登记。
param(
    [ValidateRange(1, 65535)] [int]$Port = 8080,
    [string]$Instance = 'system'
)

$ErrorActionPreference = 'Stop'
if (!$IsWindows) { throw '本机系统管理需要 Windows、NTFS 和 Java 17。' }
if ($Instance -cnotmatch '\A[a-z][a-z0-9-]{0,47}\z' -or $Instance -match '^(con|prn|aux|nul|com\d|lpt\d)$') {
    throw '实例名须以小写字母开头，只能包含小写字母、数字和连字符，最多 48 个字符，不能使用设备名。'
}
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$run = Join-Path $root '.run'
$directory = Join-Path $run $Instance
$jar = Join-Path $root 'target/kb-bff-1.0.0.jar'
$subjects = Join-Path $directory 'subjects.txt'
$registry = Join-Path $directory ('registry-' + [guid]::NewGuid().ToString('N') + '.json')
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User

function Assert-KbLocalPath([string]$Path) {
    if ($Path -notmatch '^[A-Za-z]:\\') { throw '请使用本机固定盘上的工程目录。' }
    $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($Path))
    if ($drive.DriveType -ne 'Fixed' -or $drive.DriveFormat -ne 'NTFS') { throw '请使用本机 NTFS 固定盘。' }
    $current = $drive.Name
    foreach ($part in $Path.Substring(3).Split('\')) {
        $current = Join-Path $current $part
        if ([IO.File]::GetAttributes($current) -band [IO.FileAttributes]::ReparsePoint) {
            throw '运行路径不能包含符号链接或目录联接。'
        }
    }
}

function Assert-KbOwnerOnly($Item) {
    $acl = [IO.FileSystemAclExtensions]::GetAccessControl($Item)
    $rules = $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])
    $allows = @($rules | Where-Object { $_.AccessControlType -eq 'Allow' })
    if ($acl.GetOwner($sid.GetType()) -ne $sid -or !$allows.Count -or
            @($allows | Where-Object { $_.IdentityReference -ne $sid }).Count) {
        throw '运行目录和登记文件必须归当前用户所有，并仅允许当前用户访问。'
    }
}

function Assert-KbPrivatePath([string]$Path, [bool]$Folder) {
    Assert-KbLocalPath $Path
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.PSIsContainer -ne $Folder -or $item.LinkType) { throw '私有路径的文件类型异常。' }
    Assert-KbOwnerOnly $item
}

function New-KbCredential([string]$Audience) {
    return @{
        token = [Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(36)).Replace('+','-').Replace('/','_')
        audience = $Audience; purpose = 'kb-local-development'; active = $true
        notBefore = $before; expiresAt = $after
    }
}

Assert-KbLocalPath $root
$buildHint = '请先在 java 目录运行 pwsh -NoProfile -File ./scripts/Build-KbSystem.ps1。'
if (!(Test-Path -LiteralPath $jar -PathType Leaf)) { throw $buildHint }
Assert-KbLocalPath $jar
# 单独构建 Java 后端可以不含网页。启动管理台前检查实际打包结果，避免为缺页的实例创建登记。
$archive = [IO.Compression.ZipFile]::OpenRead($jar)
try {
    $module = $archive.GetEntry('BOOT-INF/lib/kb-system-1.0.0.jar')
    if (!$module) { throw $buildHint }
    $bundle = [IO.Compression.ZipArchive]::new($module.Open(), [IO.Compression.ZipArchiveMode]::Read)
    try {
        if (!$bundle.GetEntry('admin-ui/index.html')) { throw $buildHint }
    } finally { $bundle.Dispose() }
} finally { $archive.Dispose() }
$candidates = @(
    if ($env:JAVA_HOME) { Join-Path $env:JAVA_HOME 'bin/java.exe' }
    (Get-Command -All java.exe -CommandType Application -ErrorAction SilentlyContinue).Source
)
$java = $candidates | Where-Object {
    $_ -match '^[A-Za-z]:\\.*\\bin\\java\.exe$' -and (Test-Path -LiteralPath $_ -PathType Leaf) -and
        [Diagnostics.FileVersionInfo]::GetVersionInfo($_).FileMajorPart -eq 17
} | Select-Object -First 1
if (!$java) { throw '请将 JAVA_HOME 指向本机 JDK 17。' }
Assert-KbLocalPath $java
if ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $Port) {
    throw '端口已占用，请用 -Port 指定空闲端口。'
}

# 创建时即限制权限，拒绝接管已有的共享目录或修改其访问规则。
$acl = [Security.AccessControl.DirectorySecurity]::new()
$acl.SetOwner($sid)
$acl.SetAccessRuleProtection($true, $false)
$acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
    $sid, 'FullControl', 'ContainerInherit, ObjectInherit', 'None', 'Allow'))
foreach ($path in $run, $directory) {
    if (!(Test-Path -LiteralPath $path)) { $null = [IO.FileSystemAclExtensions]::CreateDirectory($acl, $path) }
    Assert-KbPrivatePath $path $true
}
foreach ($name in 'system-state.json', 'system-state.lock') {
    $path = Join-Path $directory $name
    if (Test-Path -LiteralPath $path) { Assert-KbPrivatePath $path $false }
}

# 保留原始两个虚构主体。已有管理快照缺失关联主体时不能重新指定管理员。
if (!(Test-Path -LiteralPath $subjects)) {
    if (Test-Path -LiteralPath (Join-Path $directory 'system-state.json')) {
        throw '已有管理数据缺少 subjects.txt，请恢复该实例原有的主体文件。'
    }
    $file = [IO.File]::Open($subjects, 'CreateNew', 'Write', 'None')
    try {
        Assert-KbOwnerOnly $file
        $bytes = [Text.Encoding]::ASCII.GetBytes(([guid]::NewGuid(), [guid]::NewGuid() -join [Environment]::NewLine))
        $file.Write($bytes, 0, $bytes.Length)
        $file.Flush($true)
    } finally { $file.Dispose() }
}
Assert-KbPrivatePath $subjects $false
if ((Get-Item -LiteralPath $subjects).Length -gt 128) { throw '主体文件格式无效。' }
$ids = [IO.File]::ReadAllLines($subjects)
if ($ids.Count -ne 2 -or $ids[0] -eq $ids[1] -or
        @($ids | Where-Object { $_ -cnotmatch '^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$' }).Count) {
    throw '主体文件必须包含两行互不相同的小写 UUID。'
}
# 保留原有两名知识库身份。额外主体只登录管理台，不持有知识库委派令牌。
$management = Join-Path $directory 'management-subjects.txt'
if (!(Test-Path -LiteralPath $management)) {
    # 旧实例首次升级时尚无管理台独立主体。新版主体丢失时不能重新分配，否则原租户将无法登录。
    $snapshot = Join-Path $directory 'system-state.json'
    if (Test-Path -LiteralPath $snapshot) {
        $legacy = $false
        if ((Get-Item -LiteralPath $snapshot).Length -le 4MB) {
            try {
                $state = [IO.File]::ReadAllText($snapshot) | ConvertFrom-Json -AsHashtable -Depth 64 -ErrorAction Stop
                $legacy = $state.schema -in 1, 2, 3 -and !$state.ContainsKey('tenancy')
            } catch { $legacy = $false }
        }
        if (!$legacy) { throw '已有管理数据缺少 management-subjects.txt，请恢复该实例原有的主体文件。' }
    }
    $file = [IO.File]::Open($management, 'CreateNew', 'Write', 'None')
    try {
        Assert-KbOwnerOnly $file
        $extra = @(1..8 | ForEach-Object { [guid]::NewGuid().ToString() })
        $bytes = [Text.Encoding]::ASCII.GetBytes(($extra -join [Environment]::NewLine))
        $file.Write($bytes, 0, $bytes.Length)
        $file.Flush($true)
    } finally { $file.Dispose() }
}
Assert-KbPrivatePath $management $false
if ((Get-Item -LiteralPath $management).Length -gt 384) { throw '管理台主体文件格式无效。' }
$extra = [IO.File]::ReadAllLines($management)
if ($extra.Count -ne 8 -or @(($ids + $extra) | Sort-Object -Unique).Count -ne 10 -or
        @($extra | Where-Object { $_ -cnotmatch '^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$' }).Count) {
    throw '请恢复该实例原有的 management-subjects.txt。'
}
$before = [DateTime]::UtcNow.AddMinutes(-1).ToString('yyyy-MM-ddTHH:mm:ssZ')
$after = [DateTime]::UtcNow.AddHours(8).ToString('yyyy-MM-ddTHH:mm:ssZ')
$users = foreach ($id in $ids) {
    [ordered]@{subject=$id; browser=(New-KbCredential 'kb-bff'); delegation=(New-KbCredential 'kb-python')}
}

$systemUsers = foreach ($id in $extra) {
    [ordered]@{subject=$id; browser=(New-KbCredential 'kb-system')
        mobile=(New-KbCredential 'kb-system-mobile'); terminal=(New-KbCredential 'kb-system-terminal')}
}
$child = $null
$created = $false
$guard = $null
try {
    $file = [IO.File]::Open($registry, 'CreateNew', 'Write', 'None')
    $created = $true
    try {
        Assert-KbOwnerOnly $file
        $bytes = [Text.Encoding]::UTF8.GetBytes((@{users=$users;systemUsers=$systemUsers} | ConvertTo-Json -Depth 8))
        $file.Write($bytes, 0, $bytes.Length)
        $file.Flush($true)
    } finally { $file.Dispose() }
    # Java 和操作者只需读取本轮登记，运行期间禁止覆盖或替换。
    $guard = [IO.File]::Open($registry, 'Open', 'Read', 'Read')

    $start = [Diagnostics.ProcessStartInfo]::new()
    $start.FileName = $java
    $start.WorkingDirectory = $directory
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.WindowStyle = 'Hidden'
    foreach ($arg in '-Dfile.encoding=UTF-8', '-Dsun.stdout.encoding=UTF-8', '-Dsun.stderr.encoding=UTF-8',
            '-jar', $jar, '--spring.config.location=classpath:/config/application.properties') {
        $start.ArgumentList.Add($arg)
    }
    # 不继承宿主 JVM 参数、Spring 配置、代理或模型凭据。只有子进程启用本机开发模式。
    $start.Environment.Clear()
    foreach ($name in 'SystemRoot','windir','SystemDrive','TEMP','TMP','USERPROFILE','APPDATA','LOCALAPPDATA','ProgramData','ProgramFiles','OS','PROCESSOR_ARCHITECTURE') {
        $value = [Environment]::GetEnvironmentVariable($name)
        if ($value) { $start.Environment[$name] = $value }
    }
    $start.Environment['SPRING_PROFILES_ACTIVE'] = 'dev'
    $start.Environment['KB_DEV_ENABLED'] = 'true'
    $start.Environment['KB_SYSTEM_ADMIN'] = $ids[0]
    $start.Environment['KB_JAVA_RUNTIME_DIR'] = $directory
    $start.Environment['KB_JAVA_REGISTRY_FILE'] = $registry
    $start.Environment['SERVER_PORT'] = [string]$Port
    $child = [Diagnostics.Process]::Start($start)
    $until = [DateTime]::UtcNow.AddSeconds(60)
    do {
        if ($child.WaitForExit(400)) { throw 'Java 启动失败，请检查实例是否已运行以及文件权限。' }
        if ([DateTime]::UtcNow -gt $until) { throw '等待本机管理服务启动超时。' }
        $listeners = @([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
            Where-Object { $_.Port -eq $Port })
    } until ($listeners.Count)
    # 首次加载 Windows 管理服务可能耗时较长。仅在已监听后核对一次本机端口所属的进程。
    $binding = "^\s*TCP\s+127\.0\.0\.1:${Port}\s+0\.0\.0\.0:0\s+\S+\s+$($child.Id)\s*$"
    $matchesOwner = & "$env:SystemRoot/System32/netstat.exe" -ano -p tcp | Select-String -Pattern $binding
    if ($listeners.Count -ne 1 -or $listeners[0].Address.ToString() -ne '127.0.0.1' -or !$matchesOwner -or $child.HasExited) {
        throw '监听地址或进程不符合本机开发要求。'
    }
    Write-Host "管理后台 http://127.0.0.1:$Port/admin/"
    Write-Host "接口文档 http://127.0.0.1:$Port/swagger-ui/index.html"
    Write-Host "请在本机打开私有登记文件 $registry"
    Write-Host '首次用「凭据登录」输入 users[0].browser.token。在个人中心设置账号密码后，可直接用平台账号登录。'
    Write-Host '租户管理员可绑定 systemUsers[0].subject，首次用对应的 browser.token 开通，之后使用租户编码和账号密码登录。'
    Write-Host '本轮凭据有效期 8 小时。请勿分享登记文件或使用委派凭据。按 Ctrl+C 停止。'
    while (!$child.WaitForExit(500)) { }
} finally {
    try {
        if ($child) {
            if (!$child.HasExited) { $child.Kill($true); $child.WaitForExit() }
            $child.Dispose()
        }
    } finally {
        if ($guard) { $guard.Dispose() }
        if ($created -and (Test-Path -LiteralPath $registry)) {
            Assert-KbPrivatePath $directory $true
            Assert-KbPrivatePath $registry $false
            Remove-Item -LiteralPath $registry -Force
        }
    }
}
