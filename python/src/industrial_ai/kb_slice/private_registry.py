"""Windows 私有登记的受限句柄读取。

目的：每次重载复核实际权限；约束：无路径检查后另行打开；边界：不影响未启用切片的平台。
"""

import ctypes as c
import os
import re
import sys
from contextlib import ExitStack
from ctypes import wintypes as w
from pathlib import Path
from typing import Any

LIMIT = 1_048_576
_UNSUPPORTED = 0x40 | 0x400 | 0x1000 | 0x40000 | 0x400000


class _FileInfo(c.Structure):
    _fields_ = [
        ("attributes", w.DWORD),
        ("created", w.FILETIME),
        ("accessed", w.FILETIME),
        ("written", w.FILETIME),
        ("volume", w.DWORD),
        ("size_high", w.DWORD),
        ("size_low", w.DWORD),
        ("links", w.DWORD),
        ("index_high", w.DWORD),
        ("index_low", w.DWORD),
    ]


class _AclInfo(c.Structure):
    _fields_ = [("count", w.DWORD), ("used", w.DWORD), ("free", w.DWORD)]


def _require(value: Any) -> None:
    if not value:
        raise OSError("private registry boundary rejected")


def _system_library(name: str) -> c.CDLL:
    """仅在 Windows 加载固定的系统库。

    让其他平台在访问平台特有接口之前明确拒绝，不改变句柄校验。
    """
    if sys.platform == "win32":
        return c.WinDLL(name, use_last_error=True)
    raise OSError("private registry boundary rejected")


class _Windows:
    """封装私有登记文件所需的 Windows 系统调用。

    只支持逐次校验文件句柄权限的平台。
    """

    def __init__(self) -> None:
        """装配系统接口并核对平台。

        库名称来自固定代码，不接收外部路径。
        """
        _require(os.name == "nt")
        self.kernel = _system_library("kernel32")
        self.security = _system_library("advapi32")
        declarations: tuple[tuple[Any, str, list[Any], Any], ...] = (
            (self.kernel, "GetDriveTypeW", [w.LPCWSTR], w.UINT),
            (self.kernel, "GetCurrentProcess", [], w.HANDLE),
            (self.kernel, "CloseHandle", [w.HANDLE], w.BOOL),
            (self.kernel, "LocalFree", [c.c_void_p], c.c_void_p),
            (self.kernel, "GetFileType", [w.HANDLE], w.DWORD),
            (
                self.kernel,
                "CreateFileW",
                [w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE],
                w.HANDLE,
            ),
            (self.kernel, "GetFileInformationByHandle", [w.HANDLE, c.POINTER(_FileInfo)], w.BOOL),
            (
                self.kernel,
                "GetFinalPathNameByHandleW",
                [w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD],
                w.DWORD,
            ),
            (
                self.kernel,
                "ReadFile",
                [w.HANDLE, c.c_void_p, w.DWORD, c.POINTER(w.DWORD), c.c_void_p],
                w.BOOL,
            ),
            (self.security, "OpenProcessToken", [w.HANDLE, w.DWORD, c.POINTER(w.HANDLE)], w.BOOL),
            (
                self.security,
                "GetTokenInformation",
                [w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.POINTER(w.DWORD)],
                w.BOOL,
            ),
            (
                self.security,
                "GetSecurityInfo",
                [
                    w.HANDLE,
                    c.c_int,
                    w.DWORD,
                    c.POINTER(c.c_void_p),
                    c.c_void_p,
                    c.POINTER(c.c_void_p),
                    c.c_void_p,
                    c.POINTER(c.c_void_p),
                ],
                w.DWORD,
            ),
            (self.security, "EqualSid", [c.c_void_p, c.c_void_p], w.BOOL),
            (self.security, "IsValidSid", [c.c_void_p], w.BOOL),
            (
                self.security,
                "GetAclInformation",
                [c.c_void_p, c.c_void_p, w.DWORD, c.c_int],
                w.BOOL,
            ),
            (self.security, "GetAce", [c.c_void_p, w.DWORD, c.POINTER(c.c_void_p)], w.BOOL),
        )
        for library, name, arguments, result in declarations:
            function = getattr(library, name)
            function.argtypes = arguments
            function.restype = result

    def _identity(self) -> Any:
        token = w.HANDLE()
        _require(self.security.OpenProcessToken(self.kernel.GetCurrentProcess(), 8, c.byref(token)))
        try:
            size = w.DWORD()
            self.security.GetTokenInformation(token, 1, None, 0, c.byref(size))
            _require(0 < size.value <= 65536)
            data = c.create_string_buffer(size.value)
            _require(self.security.GetTokenInformation(token, 1, data, size, c.byref(size)))
            return data
        finally:
            self.kernel.CloseHandle(token)

    def _open(self, path: str, access: int, share: int, stack: ExitStack) -> Any:
        handle = self.kernel.CreateFileW(
            "\\\\?\\" + path, access, share, None, 3, 0x02000000 | 0x00200000, None
        )
        _require(handle not in (None, c.c_void_p(-1).value))
        stack.callback(self.kernel.CloseHandle, handle)
        return handle

    def _inspect(self, handle: Any, directory: bool, path: str) -> _FileInfo:
        info = _FileInfo()
        _require(self.kernel.GetFileType(handle) == 1)
        _require(self.kernel.GetFileInformationByHandle(handle, c.byref(info)))
        _require(not info.attributes & _UNSUPPORTED)
        _require(bool(info.attributes & 0x10) == directory)
        actual = c.create_unicode_buffer(len(path) + 8)
        length = self.kernel.GetFinalPathNameByHandleW(handle, actual, len(actual), 0)
        _require(0 < length < len(actual))
        _require(actual.value.casefold().rstrip("\\") == ("\\\\?\\" + path).casefold().rstrip("\\"))
        return info

    def _private(self, handle: Any, user: Any) -> None:
        owner, acl, descriptor = c.c_void_p(), c.c_void_p(), c.c_void_p()
        result = self.security.GetSecurityInfo(
            handle, 1, 5, c.byref(owner), None, c.byref(acl), None, c.byref(descriptor)
        )
        try:
            _require(result == 0 and owner.value and acl.value and descriptor.value)
            _require(self.security.EqualSid(owner, user))
            info = _AclInfo()
            _require(self.security.GetAclInformation(acl, c.byref(info), c.sizeof(info), 2))
            _require(0 < info.count <= 1024)
            allowed = False
            for index in range(info.count):
                ace = c.c_void_p()
                _require(self.security.GetAce(acl, index, c.byref(ace)))
                address = ace.value
                if address is None:
                    raise OSError("missing ACL entry")
                kind = c.c_ubyte.from_address(address).value
                size = c.c_ushort.from_address(address + 2).value
                _require(kind in (0, 1) and size >= 16)
                sid = address + 8
                _require(self.security.IsValidSid(sid))
                if kind == 0:
                    _require(self.security.EqualSid(sid, user))
                    allowed = True
            _require(allowed)
        finally:
            if descriptor.value:
                self.kernel.LocalFree(descriptor)

    def _read(self, handle: Any, size: int) -> bytes:
        buffer = c.create_string_buffer(size + 1)
        count = w.DWORD()
        _require(self.kernel.ReadFile(handle, buffer, size + 1, c.byref(count), None))
        _require(count.value == size)
        return buffer.raw[:size]


def read_private_registry(path: Path) -> bytes:
    """从同一已核验句柄读取本机专用目录内的登记。

    目的：封闭网络路径、ACL及重解析替换；约束：只支持固定卷Windows且文件限一兆；
    边界：祖先句柄不共享删除，末端允许原子替换但每次重新核验，无旧配置回退。
    """
    name = str(path)
    _require(bool(re.fullmatch(r"[A-Za-z]:\\[^\x00-\x1f]+", name)))
    parts = name[3:].split("\\")
    _require(len(parts) >= 2 and len(parts) <= 128)
    _require(
        all(
            p not in ("", ".", "..")
            and not p.endswith((".", " "))
            and not any(char in p for char in ':<>"|?*/')
            for p in parts
        )
    )
    api = _Windows()
    _require(api.kernel.GetDriveTypeW(name[:3]) == 3)
    identity = api._identity()
    user = c.c_void_p.from_buffer(identity)
    with ExitStack() as stack:
        directory = name[:3]
        volume = None
        for index in range(len(parts)):
            if index:
                directory = str(Path(directory) / parts[index - 1])
            private = index == len(parts) - 1
            handle = api._open(directory, 0x80 | (0x20000 if private else 0), 1, stack)
            info = api._inspect(handle, True, directory)
            _require(volume is None or volume == info.volume)
            volume = info.volume
            if private:
                api._private(handle, user)
        handle = api._open(name, 0x80000000 | 0x20000, 1 | 4, stack)
        info = api._inspect(handle, False, name)
        _require(info.volume == volume and info.links == 1)
        api._private(handle, user)
        _require(info.size_high == 0 and 0 < info.size_low <= LIMIT)
        return api._read(handle, info.size_low)
