"""本轮测试私有目录和文件权限装配。

目的：显式创建真实owner-only夹具；约束：只修改测试临时路径；边界：不绕过生产检查。
"""

import ctypes as c
from ctypes import wintypes as w
from pathlib import Path

from industrial_ai.kb_slice.private_registry import _Windows


def protect_private(path: Path, *, public: bool = False, null_acl: bool = False) -> None:
    """为临时文件或目录设置明确的测试DACL。

    约束：默认仅当前用户且目录向子对象继承；边界：public/null_acl仅构造拒绝负例。
    """
    api = _Windows()
    adv = api.security
    adv.ConvertSidToStringSidW.argtypes = [c.c_void_p, c.POINTER(w.LPWSTR)]
    adv.ConvertSidToStringSidW.restype = w.BOOL
    adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        w.LPCWSTR,
        w.DWORD,
        c.POINTER(c.c_void_p),
        c.c_void_p,
    ]
    adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = w.BOOL
    adv.GetSecurityDescriptorDacl.argtypes = [
        c.c_void_p,
        c.POINTER(w.BOOL),
        c.POINTER(c.c_void_p),
        c.POINTER(w.BOOL),
    ]
    adv.GetSecurityDescriptorDacl.restype = w.BOOL
    adv.SetNamedSecurityInfoW.argtypes = [
        w.LPWSTR,
        c.c_int,
        w.DWORD,
        c.c_void_p,
        c.c_void_p,
        c.c_void_p,
        c.c_void_p,
    ]
    adv.SetNamedSecurityInfoW.restype = w.DWORD
    identity = api._identity()
    text = w.LPWSTR()
    assert adv.ConvertSidToStringSidW(c.c_void_p.from_buffer(identity), c.byref(text))
    try:
        flags = "OICI" if path.is_dir() else ""
        sddl = f"D:P(A;{flags};FA;;;{text.value})"
        if public:
            sddl += f"(A;{flags};GR;;;WD)"
    finally:
        api.kernel.LocalFree(text)
    descriptor, acl = c.c_void_p(), c.c_void_p()
    assert adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, 1, c.byref(descriptor), None
    )
    try:
        present, defaulted = w.BOOL(), w.BOOL()
        assert adv.GetSecurityDescriptorDacl(
            descriptor, c.byref(present), c.byref(acl), c.byref(defaulted)
        )
        assert (
            adv.SetNamedSecurityInfoW(
                str(path), 1, 4 | 0x80000000, None, None, None if null_acl else acl, None
            )
            == 0
        )
    finally:
        api.kernel.LocalFree(descriptor)
