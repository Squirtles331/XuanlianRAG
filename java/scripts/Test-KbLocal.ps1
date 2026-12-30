#Requires -Version 7.2
# 在独立的本机开发进程中使用仓库虚构语料，不读取用户的开发登记或 .env。
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if (!$IsWindows) { throw '需要 Windows 与本机 NTFS 权限检查。' }
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$python = Join-Path $root 'python/.venv/Scripts/python.exe'
$target = Join-Path $root 'java/target'
$jar = Join-Path $target 'kb-bff-1.0.0.jar'
$session = Join-Path $target ('private-' + [guid]::NewGuid().ToString('N'))
$javaRegistry = Join-Path $session 'java.json'
$pyRegistry = Join-Path $session 'python.json'
$pyReplacement = Join-Path $session 'next.json'
$operationLog = Join-Path $session 'application.log'
$snapshot = Join-Path $session 'stats.json'
$pythonPort = 8000
$javaPort = 18546
$base = "http://127.0.0.1:$javaPort/api/v1/kb/knowledge-spaces"
$workers = [Collections.Generic.List[Diagnostics.Process]]::new()
$report = [ordered]@{
    startedUtc = [DateTime]::UtcNow.ToString('o')
    status = 'FAIL'
    stage = 'preflight'
    probes = 0
    requests = 0
    http = @{}
    checks = [ordered]@{}
    cleanup = [ordered]@{processesStopped=$false; privateDirectoryRemoved=$false}
}
$handler = [Net.Http.HttpClientHandler]::new()
$handler.UseProxy = $false
$handler.UseCookies = $false
$handler.AllowAutoRedirect = $false
$http = [Net.Http.HttpClient]::new($handler)
$http.Timeout = [TimeSpan]::FromSeconds(8)
$created = $false

function Start-LocalKbChild([string]$Executable, [string[]]$Options, [hashtable]$Variables) {
    $settings = [Diagnostics.ProcessStartInfo]::new()
    $settings.FileName = $Executable
    $settings.WorkingDirectory = $session
    $settings.UseShellExecute = $false
    $settings.CreateNoWindow = $true
    $settings.WindowStyle = 'Hidden'
    $settings.RedirectStandardOutput = $true
    $settings.RedirectStandardError = $true
    foreach ($option in $Options) { $settings.ArgumentList.Add($option) }
    $settings.Environment.Clear()
    foreach ($name in 'SystemRoot','windir','SystemDrive','TEMP','TMP','COMSPEC','USERPROFILE','APPDATA','LOCALAPPDATA','PATH','PATHEXT','HOMEDRIVE','HOMEPATH','ProgramFiles','ProgramData','OS','PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS','USERNAME','USERDOMAIN') {
        $value = [Environment]::GetEnvironmentVariable($name)
        if ($value) { $settings.Environment[$name] = $value }
    }
    foreach ($entry in $Variables.GetEnumerator()) { $settings.Environment[$entry.Key] = $entry.Value }
    $child = [Diagnostics.Process]::Start($settings)
    $workers.Add($child)
    # 丢弃子进程输出。故障记录只使用固定的阶段标记、HTTP 状态与异常类型。
    $null = $child.StandardOutput.BaseStream.CopyToAsync([IO.Stream]::Null)
    $null = $child.StandardError.BaseStream.CopyToAsync([IO.Stream]::Null)
    return $child
}

function Wait-LocalKbHealth($Child, [int]$Port, [string]$Route, [string]$Expected) {
    $until = [DateTime]::UtcNow.AddSeconds(60)
    do {
        if ($Child.HasExited) { throw 'child stopped' }
        $ready = $false
        try {
            $body = $http.GetStringAsync("http://127.0.0.1:$Port$Route").GetAwaiter().GetResult()
            $ready = (($body | ConvertFrom-Json).status -ceq $Expected)
        } catch { }
        if ($ready) {
            $listeners = @(Get-NetTCPConnection -State Listen -LocalPort $Port)
            if ($listeners.Count -ne 1 -or $listeners[0].LocalAddress -ne '127.0.0.1') { throw 'unexpected listener' }
            $owner = $listeners[0].OwningProcess
            if ($owner -ne $Child.Id -and (Get-Process -Id $owner).Parent.Id -ne $Child.Id) { throw 'not owned' }
            $report.probes++
            return
        }
        Start-Sleep -Milliseconds 300
    } while ([DateTime]::UtcNow -lt $until)
    throw 'health timeout'
}

function New-LocalKbCredential([string]$Audience) {
    return @{
        token=[Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(36)).Replace('+','-').Replace('/','_')
        audience=$Audience; purpose='kb-local-development'; active=$true; notBefore=$before; expiresAt=$after
    }
}

function Invoke-LocalKbRequest {
    param([string]$Path, [int]$UserIndex=0, [string]$Key, [string]$Json,
        [int]$ExpectedStatus=200, [string]$ExpectedCode='OK')
    if ($api.HasExited -or $bff.HasExited) { throw 'child stopped' }
    $method = if ($Key) { [Net.Http.HttpMethod]::Post } else { [Net.Http.HttpMethod]::Get }
    $request = [Net.Http.HttpRequestMessage]::new($method, ($base + $Path))
    $response = $null
    try {
        $request.Headers.Authorization = [Net.Http.Headers.AuthenticationHeaderValue]::new('Bearer', $users[$UserIndex].browser.token)
        $request.Headers.Add('Origin', 'http://127.0.0.1:18543')
        if ($Key) {
            $request.Headers.Add('Idempotency-Key', $Key)
            $request.Content = [Net.Http.StringContent]::new($Json, [Text.Encoding]::UTF8, 'application/json')
        }
        $response = $http.SendAsync($request).GetAwaiter().GetResult()
        $status = [int]$response.StatusCode
        $report.requests++
        $report.http[[string]$status]++
        if ($status -ne $ExpectedStatus -or !$response.Headers.CacheControl.NoStore) { throw 'unexpected response' }
        $data = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult() | ConvertFrom-Json
        if ($data.code -cne $ExpectedCode -or ($null -eq $data.data) -ne ($status -ge 400)) { throw 'unexpected envelope' }
        return $data.data
    } finally {
        if ($response) { $response.Dispose() }
        $request.Dispose()
    }
}

function Test-LocalKbPages([string]$Path, [string]$Field, [string[]]$ExpectedIds) {
    # 每页两条，三条记录恰好跨页。检查本页及翻页边界的顺序、唯一性和实际创建的 ID 集。
    $seen = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    $previousId = $null
    $previousTime = $null
    $cursor = $null
    $pages = 0
    do {
        $query = '?limit=2'
        if ($cursor) { $query += '&cursor=' + [Uri]::EscapeDataString($cursor) }
        $page = Invoke-LocalKbRequest -Path ($Path + $query)
        $pages++
        if ($pages -gt 2 -or $page.items.Count -ne (3 - $pages)) { throw 'unexpected page length' }
        foreach ($item in $page.items) {
            $id = $item.$Field
            if (!$seen.Add($id)) { throw 'duplicate id' }
            if ($Field -eq 'kbId') {
                if ($previousId -and [string]::CompareOrdinal($previousId,$id) -ge 0) { throw 'space order' }
            } else {
                $currentTime = ([datetimeoffset]$item.createdAt).UtcDateTime.Ticks
                if ($previousId -and ($previousTime -lt $currentTime -or
                    ($previousTime -eq $currentTime -and [string]::CompareOrdinal($previousId,$id) -le 0))) {
                    throw 'history order'
                }
                $previousTime = $currentTime
            }
            $previousId = $id
        }
        $cursor = $page.nextCursor
    } while ($cursor)
    if ($pages -ne 2 -or !$seen.SetEquals($ExpectedIds)) { throw 'page set mismatch' }
    $null = Invoke-LocalKbRequest -Path ($Path + '?limit=01') -ExpectedStatus 422 -ExpectedCode 'PARAM_INVALID'
    return @{pages=$pages; uniqueItems=$seen.Count; ordered=$true; leadingZeroRejected=$true}
}

try {
    $listeners = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
    if ($listeners.Port -contains $pythonPort -or $listeners.Port -contains $javaPort) { throw 'port occupied' }
    $java = if ($env:JAVA_HOME -and (Test-Path -LiteralPath "$env:JAVA_HOME/bin/java.exe")) {
        Join-Path $env:JAVA_HOME 'bin/java.exe'
    } else {
        # 优先直接启动 JDK，避免 Windows 的转发程序与实际监听进程不一致。
        $available = @(Get-Command -All java.exe -CommandType Application)
        $jdk = $available | Where-Object { $_.Source -match '\\bin\\java\.exe$' } | Select-Object -First 1
        if ($jdk) { $jdk.Source } else { $available[0].Source }
    }
    if (!$java -or !(Test-Path -LiteralPath $python -PathType Leaf)) { throw 'runtime missing' }
    if ((Get-Item -LiteralPath $target -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'unexpected target' }
    $report['jarSha256'] = (Get-FileHash -LiteralPath $jar -Algorithm SHA256).Hash
    $report.stage = 'privateDirectory'
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetOwner($sid)
    $acl.SetAccessRuleProtection($true,$false)
    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($sid,'FullControl','ContainerInherit, ObjectInherit','None','Allow'))
    if (Test-Path -LiteralPath $session) { throw 'unexpected directory' }
    $null = [IO.FileSystemAclExtensions]::CreateDirectory($acl, $session)
    $created = $true
    $report.stage = 'registries'
    $fixture = Get-Content -Raw -Encoding utf8 -LiteralPath (Join-Path $root 'python/src/industrial_ai/kb_slice/sample_corpus.json') | ConvertFrom-Json
    $kb = $fixture.spaces[0].kbId
    $sources = @($fixture.documents[0].chunks.chunkId)
    $before = [DateTime]::UtcNow.AddMinutes(-1).ToString('yyyy-MM-ddTHH:mm:ssZ')
    $after = [DateTime]::UtcNow.AddMinutes(8).ToString('yyyy-MM-ddTHH:mm:ssZ')
    $tenant = [guid]::NewGuid().ToString()
    $users = @()
    $credentials = @()
    $spaces = @(
        @{kbId=$kb; status='AVAILABLE'}
        @{kbId=$fixture.spaces[1].kbId; status='AVAILABLE'}
        @{kbId=$fixture.spaces[2].kbId; status='UNAVAILABLE'}
    )
    foreach ($index in 0,1) {
        $subject = [guid]::NewGuid().ToString()
        $browser = New-LocalKbCredential 'kb-bff'
        $delegate = New-LocalKbCredential 'kb-python'
        $users += @{subject=$subject; browser=$browser; delegation=$delegate}
        $grants = @(@{kbId=$kb; actions=@('view'); sourceIds=@()})
        if ($index -eq 0) {
            $grants[0].actions += 'ask'
            $grants[0].sourceIds = $sources
            foreach ($n in 2,1) { $grants += @{kbId=$spaces[$n].kbId; actions=@('view'); sourceIds=@()} }
        }
        $credentials += @{
            subject=$subject; token=$delegate.token; developmentSpace=$tenant; validFrom=$before; expiresAt=$after
            audience=$delegate.audience; purpose=$delegate.purpose; enabled=$true; grants=$grants
        }
    }
    $registry = @{version=1; credentials=$credentials; spaces=$spaces}
    [IO.File]::WriteAllText($javaRegistry, (@{users=$users} | ConvertTo-Json -Depth 12 -Compress))
    [IO.File]::WriteAllText($pyRegistry, ($registry | ConvertTo-Json -Depth 12 -Compress))
    $report.stage = 'python'
    $api = Start-LocalKbChild $python @('-B','-m','industrial_ai.kb_slice') @{
        KB_DEV_ENABLED='true'; INDUSTRIAL_ENVIRONMENT='dev'; INDUSTRIAL_DATABASE_URL='sqlite:///:memory:'
        INDUSTRIAL_BROKER_URL='memory://'; KB_DEV_REGISTRY_PATH=$pyRegistry; PYTHONUTF8='1'
    }
    Wait-LocalKbHealth $api $pythonPort '/healthz' 'alive'
    Wait-LocalKbHealth $api $pythonPort '/readyz' 'ready'
    $report.stage = 'java'
    $bff = Start-LocalKbChild $java @('-jar',$jar,'--logging.file.name=application.log') @{
        KB_DEV_ENABLED='true'; SPRING_PROFILES_ACTIVE='dev'; KB_JAVA_RUNTIME_DIR=$session
        KB_JAVA_REGISTRY_FILE=$javaRegistry; KB_BROWSER_PORT='18543'; SERVER_PORT=[string]$javaPort
    }
    Wait-LocalKbHealth $bff $javaPort '/actuator/health' 'UP'
    $report.stage = 'listSpaces'
    $report.checks['spaces'] = Test-LocalKbPages '' 'kbId' $fixture.spaces.kbId
    $report.stage = 'createSession'
    $sessionPath = "/$kb/sessions"
    $sessions = @(foreach ($n in 1..3) {
        Invoke-LocalKbRequest -Path $sessionPath -Key ([guid]::NewGuid().ToString()) -Json '{}' -ExpectedStatus 201
    })
    $report.stage = 'listSessions'
    $report.checks['sessions'] = Test-LocalKbPages $sessionPath 'sessionId' $sessions.sessionId
    $report.stage = 'askQuestion'
    $messagePath = "$sessionPath/$($sessions[0].sessionId)/messages"
    $question = @{question='冷却检查'} | ConvertTo-Json -Compress
    $messages = @()
    foreach ($n in 1..3) {
        $key = [guid]::NewGuid().ToString()
        $entry = Invoke-LocalKbRequest -Path $messagePath -Key $key -Json $question -ExpectedStatus 201
        if ($entry.resultStatus -cne 'ANSWERED' -or $entry.segments.Count -ne 3) { throw 'unexpected answer' }
        $messages += $entry
    }
    $report.stage = 'replay'
    $replayed = Invoke-LocalKbRequest -Path $messagePath -Key $key -Json $question -ExpectedStatus 201
    if ($replayed.messageId -cne $messages[-1].messageId) { throw 'duplicate write' }
    $report.checks['sameKeyReplay'] = $true
    $report.stage = 'listMessages'
    $report.checks['messages'] = Test-LocalKbPages $messagePath 'messageId' $messages.messageId
    $report.stage = 'isolation'
    $other = Invoke-LocalKbRequest -Path $sessionPath -UserIndex 1
    if ($other.items.Count -ne 0 -or $null -ne $other.nextCursor) { throw 'cross-user history' }
    $null = Invoke-LocalKbRequest -Path $messagePath -UserIndex 1 -ExpectedStatus 404 -ExpectedCode 'NOT_FOUND'
    $report.checks['otherUserIsolated'] = $true
    $report.stage = 'revocation'
    # 只收回一处原文授权。复核历史及旧回执均须按现有来源范围过滤。
    $registry.credentials[0].grants[0].sourceIds = @($sources[0],$sources[1])
    [IO.File]::WriteAllText($pyReplacement, ($registry | ConvertTo-Json -Depth 12 -Compress))
    [IO.File]::Move($pyReplacement, $pyRegistry, $true)
    $filtered = Invoke-LocalKbRequest -Path ($messagePath + '?limit=2')
    if ($filtered.items.Count -ne 0 -or $null -ne $filtered.nextCursor) { throw 'revoked history' }
    $null = Invoke-LocalKbRequest -Path $messagePath -Key $key -Json $question -ExpectedStatus 404 -ExpectedCode 'NOT_FOUND'
    $report.checks['revokedHistoryAndReplayHidden'] = $true
    $report.stage = 'access-report'
    # 先关闭日志写入进程，避免 Windows 文件共享模式影响离线核验。
    $bff.Kill($true)
    if (!$bff.WaitForExit(12000)) { throw 'wait for log close' }
    $summary = Start-LocalKbChild $java @('-jar',$jar,'access-report',$operationLog,$snapshot) @{}
    if (!$summary.WaitForExit(15000)) { throw 'report timeout' }
    $report.exitCode = $summary.ExitCode
    if ($summary.ExitCode -ne 0) { throw 'report unavailable' }
    $result = Get-Content -Raw -LiteralPath $snapshot -Encoding utf8 | ConvertFrom-Json
    if ($result.validEntries -ne $report.requests -or $result.summary.total -ne $report.requests -or
        $result.byDecision.PARAM_INVALID -ne 3 -or $result.byDecision.NOT_FOUND -ne 2 -or
        $result.summary.clientErrors -ne 5 -or $result.summary.serverErrors -ne 0) { throw 'report mismatch' }
    $report.checks['logSummary'] = $result.summary
    $report.stage = 'complete'
    $report.status = 'PASS'
} catch {
    $report['failureLine'] = $_.InvocationInfo.ScriptLineNumber
    $report['failureType'] = $_.Exception.GetType().Name
} finally {
    $http.Dispose()
    $stopped = $true
    for ($i=$workers.Count-1; $i -ge 0; $i--) {
        $child = $workers[$i]
        try {
            if (!$child.HasExited) {
                $child.Kill($true)
                if (!$child.WaitForExit(12000)) { $stopped=$false }
            }
        } catch { $stopped=$false }
        $child.Dispose()
    }
    $report.cleanup.processesStopped = $stopped
    try {
        if ($created -and (Test-Path -LiteralPath $session)) {
            $private = Get-Item -LiteralPath $session -Force
            if ($private.Parent.FullName -ne (Resolve-Path -LiteralPath $target).Path -or $private.Name -notmatch '^private-[0-9a-f]{32}$' -or
                ($private.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'unexpected directory' }
            foreach ($file in $javaRegistry,$pyRegistry,$pyReplacement,$operationLog,$snapshot) {
                if (Test-Path -LiteralPath $file -PathType Leaf) { Remove-Item -LiteralPath $file -Force }
            }
            if (!(Get-ChildItem -LiteralPath $session -Force)) { Remove-Item -LiteralPath $session }
        }
        $report.cleanup.privateDirectoryRemoved = !(Test-Path -LiteralPath $session)
    } catch { $report.cleanup.privateDirectoryRemoved = $false }
    if (!$report.cleanup.processesStopped -or !$report.cleanup.privateDirectoryRemoved) { $report.status='FAIL' }
    $report['finishedUtc'] = [DateTime]::UtcNow.ToString('o')
    $report | ConvertTo-Json -Depth 8
}
if ($report.status -ne 'PASS') { exit 1 }
