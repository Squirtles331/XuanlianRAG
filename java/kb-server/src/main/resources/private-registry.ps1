$ErrorActionPreference = 'Stop'
try {
    # 只从系统 PowerShell 加载 Add-Type，避免在精简环境中遍历所有已安装模块。
    Import-Module -Name "$PSHOME\Modules\Microsoft.PowerShell.Utility\Microsoft.PowerShell.Utility.psd1" -ErrorAction Stop
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using Microsoft.Win32.SafeHandles;

public static class PrivateRegistryReader {
    private const uint ReadAttributes = 0x80;
    private const uint ReadControl = 0x20000;
    private const uint ReadData = 0x80000000;
    private const uint BackupSemantics = 0x02000000;
    private const uint OpenReparsePoint = 0x00200000;
    private const uint DirectoryAttribute = 0x10;
    private const uint UnsupportedAttributes = 0x40 | 0x400 | 0x1000 | 0x40000 | 0x400000;
    private const uint FixedDrive = 3;
    private const int Limit = 16384;

    [StructLayout(LayoutKind.Sequential)]
    private struct FileInformation {
        internal uint Attributes;
        internal System.Runtime.InteropServices.ComTypes.FILETIME Created;
        internal System.Runtime.InteropServices.ComTypes.FILETIME Accessed;
        internal System.Runtime.InteropServices.ComTypes.FILETIME Written;
        internal uint Volume;
        internal uint SizeHigh;
        internal uint SizeLow;
        internal uint Links;
        internal uint IndexHigh;
        internal uint IndexLow;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern uint GetDriveTypeW(string path);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern SafeFileHandle CreateFileW(string name, uint access, uint share,
        IntPtr security, uint disposition, uint flags, IntPtr template);

    [DllImport("kernel32.dll")]
    private static extern bool GetFileInformationByHandle(SafeFileHandle file, out FileInformation info);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern uint GetFinalPathNameByHandleW(SafeFileHandle file, StringBuilder path,
        uint length, uint flags);

    [DllImport("advapi32.dll")]
    private static extern uint GetSecurityInfo(SafeFileHandle file, uint objectType, uint securityInformation,
        out IntPtr owner, IntPtr group, out IntPtr dacl, IntPtr sacl, out IntPtr descriptor);

    [DllImport("advapi32.dll")]
    private static extern uint GetSecurityDescriptorLength(IntPtr descriptor);

    [DllImport("kernel32.dll")]
    private static extern IntPtr LocalFree(IntPtr memory);

    // Keep each ancestor open without delete sharing and open each next component without following reparse points.
    // The final file's ACL and payload are checked using the same handle, even across an atomic replacement.
    private static int Read(string directory, string file, out byte[] payload) {
        payload = null;
        string drive = Path.GetPathRoot(directory);
        if (drive == null || drive.Length != 3 || GetDriveTypeW(drive) != FixedDrive
                || !String.Equals(Path.GetDirectoryName(file), directory, StringComparison.OrdinalIgnoreCase)) {
            return 64;
        }

        using (WindowsIdentity processOwner = WindowsIdentity.GetCurrent()) {
            if (processOwner.User == null) {
                return 66;
            }

            var parents = new List<SafeFileHandle>();
            try {
                string path = drive;
                uint? volume = null;
                string[] components = directory.Substring(drive.Length).Split('\\');
                for (int index = 0; index <= components.Length; index++) {
                    bool isPrivate = index == components.Length;
                    if (index > 0) {
                        path = Path.Combine(path, components[index - 1]);
                    }
                    SafeFileHandle parent = Open(path, ReadAttributes | (isPrivate ? ReadControl : 0u), 1);
                    parents.Add(parent);
                    FileInformation info;
                    if (!Inspect(parent, true, out info) || (volume.HasValue && volume.Value != info.Volume)) {
                        return 65;
                    }
                    volume = info.Volume;
                    if (isPrivate && !OnlyOwner(parent, processOwner.User)) {
                        return 66;
                    }
                }

                using (SafeFileHandle credential = Open(file, ReadData | ReadControl, 1 | 4)) {
                    FileInformation info;
                    if (!Inspect(credential, false, out info) || info.Volume != volume.Value || info.Links != 1
                            || !MatchesOpenedPath(credential, file)) {
                        return 65;
                    }
                    if (!OnlyOwner(credential, processOwner.User)) {
                        return 66;
                    }
                    if (info.SizeHigh != 0 || info.SizeLow == 0 || info.SizeLow > Limit) {
                        return 67;
                    }
                    using (var stream = new FileStream(credential, FileAccess.Read)) {
                        byte[] bytes = payload = new byte[info.SizeLow];
                        int count = 0;
                        while (count < bytes.Length) {
                            int read = stream.Read(bytes, count, bytes.Length - count);
                            if (read == 0) {
                                return 67;
                            }
                            count += read;
                        }
                        if (stream.ReadByte() != -1) {
                            return 67;
                        }
                        return 0;
                    }
                }
            } finally {
                for (int index = parents.Count - 1; index >= 0; index--) {
                    parents[index].Dispose();
                }
            }
        }
    }

    // 同一进程只接收固定的单字节读取指令。每次重新打开全部句柄并复核权限，
    // 释放句柄后才回传长度和字节。负数为错误状态，不回传任何失败请求的数据。
    public static int Serve(string directory, string file, Stream input, Stream output) {
        // 路径在进程启动后不再改变。越界时须立即拒绝，不能等调用方写入第一条指令。
        // 实际读取仍由 Read 逐次复核路径、文件句柄和权限。
        if (!String.Equals(Path.GetDirectoryName(file), directory, StringComparison.OrdinalIgnoreCase)) {
            return 64;
        }
        int command;
        while ((command = input.ReadByte()) != -1) {
            if (command != 1) {
                return 70;
            }
            byte[] payload = null;
            try {
                int status = Read(directory, file, out payload);
                int size = status == 0 ? payload.Length : -status;
                byte[] header = BitConverter.GetBytes(System.Net.IPAddress.HostToNetworkOrder(size));
                output.Write(header, 0, header.Length);
                if (size > 0) {
                    output.Write(payload, 0, size);
                }
                output.Flush();
            } finally {
                if (payload != null) {
                    Array.Clear(payload, 0, payload.Length);
                }
            }
        }
        return 0;
    }

    private static SafeFileHandle Open(string path, uint access, uint share) {
        return CreateFileW(@"\\?\" + path, access, share, IntPtr.Zero, 3,
            BackupSemantics | OpenReparsePoint, IntPtr.Zero);
    }

    private static bool Inspect(SafeFileHandle file, bool directory, out FileInformation info) {
        info = new FileInformation();
        return !file.IsInvalid && GetFileInformationByHandle(file, out info)
            && (info.Attributes & UnsupportedAttributes) == 0
            && ((info.Attributes & DirectoryAttribute) != 0) == directory;
    }

    private static bool MatchesOpenedPath(SafeFileHandle file, string expected) {
        var actual = new StringBuilder(expected.Length + 8);
        uint length = GetFinalPathNameByHandleW(file, actual, (uint)actual.Capacity, 0);
        return length > 0 && length < actual.Capacity
            && String.Equals(actual.ToString(), @"\\?\" + expected, StringComparison.OrdinalIgnoreCase);
    }

    private static bool OnlyOwner(SafeFileHandle file, SecurityIdentifier user) {
        IntPtr owner, dacl, descriptor;
        uint status = GetSecurityInfo(file, 1, 1 | 4, out owner, IntPtr.Zero, out dacl, IntPtr.Zero, out descriptor);
        try {
            if (status != 0 || owner == IntPtr.Zero || dacl == IntPtr.Zero || descriptor == IntPtr.Zero) {
                return false;
            }
            byte[] bytes = new byte[GetSecurityDescriptorLength(descriptor)];
            Marshal.Copy(descriptor, bytes, 0, bytes.Length);
            var security = new RawSecurityDescriptor(bytes, 0);
            if (!user.Equals(security.Owner) || security.DiscretionaryAcl == null) {
                return false;
            }
            bool ownerAllowed = false;
            foreach (GenericAce value in security.DiscretionaryAcl) {
                CommonAce entry = value as CommonAce;
                if (entry == null || entry.IsCallback) {
                    return false;
                }
                if (entry.AceQualifier == AceQualifier.AccessAllowed) {
                    if (!user.Equals(entry.SecurityIdentifier)) {
                        return false;
                    }
                    ownerAllowed = true;
                } else if (entry.AceQualifier != AceQualifier.AccessDenied) {
                    return false;
                }
            }
            return ownerAllowed;
        } finally {
            if (descriptor != IntPtr.Zero) {
                LocalFree(descriptor);
            }
        }
    }
}
'@
    exit [PrivateRegistryReader]::Serve($env:KB_PRIVATE_DIRECTORY, $env:KB_PRIVATE_REGISTRY,
        [Console]::OpenStandardInput(), [Console]::OpenStandardOutput())
} catch {
    exit 70
}
