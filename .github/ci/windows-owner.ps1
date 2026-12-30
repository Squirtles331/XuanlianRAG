# 仅在临时 Windows 执行器上运行。提升的 runner 默认以管理员组作为新文件所有者。
# 让本次测试进程创建的文件归当前用户，保留生产端对所有者和 DACL 的完整检查。
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_OS -ne 'Windows') { throw 'Windows CI runner required' }

$access = [System.Security.Principal.TokenAccessLevels]'Query, AdjustDefault'
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent($access)
if ($identity.Owner -ne $identity.User) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

public static class TestFileOwner {
    [DllImport("advapi32.dll", SetLastError = true)]
    public static extern bool SetTokenInformation(
        SafeAccessTokenHandle token, int infoClass, ref IntPtr owner, int length);
}
'@
    $sid = [byte[]]::new($identity.User.BinaryLength)
    $identity.User.GetBinaryForm($sid, 0)
    $owner = [Runtime.InteropServices.Marshal]::AllocHGlobal($sid.Length)
    try {
        [Runtime.InteropServices.Marshal]::Copy($sid, 0, $owner, $sid.Length)
        # TokenOwner (4) 只指定已有用户 SID，不增减任何身份或权限。
        if (![TestFileOwner]::SetTokenInformation($identity.AccessToken, 4, [ref]$owner, [IntPtr]::Size)) {
            throw [ComponentModel.Win32Exception]::new([Runtime.InteropServices.Marshal]::GetLastWin32Error())
        }
    } finally {
        [Runtime.InteropServices.Marshal]::FreeHGlobal($owner)
    }
}
$identity.Dispose()
if ([System.Security.Principal.WindowsIdentity]::GetCurrent().Owner -ne [System.Security.Principal.WindowsIdentity]::GetCurrent().User) {
    throw 'Test file owner must be the runner user'
}
