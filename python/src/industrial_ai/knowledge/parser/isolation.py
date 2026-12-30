"""单次解析的子进程边界。

不传递服务凭据、原件路径或数据库连接。只在标准输入传递有界的原件字节，
标准输出使用严格 JSON 或固定错误码。父进程执行墙钟超时和取消。
"""

import json
import math
import os
import subprocess
import sys
from collections.abc import Callable
from threading import BoundedSemaphore
from time import monotonic

from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.parser.contracts import MAX_RESULT, ParsedContent

_SLOTS = BoundedSemaphore(2)
MAX_TIME = 15.0
MAX_MEMORY = 384 * 1024 * 1024
type Checkpoint = Callable[[], None]


def restrict_memory() -> None:
    """在读取原件前限制当前解析进程的内存，失败则拒绝继续。

    Windows 使用进程内存限额，Linux 使用地址空间上限。父服务不加入该限制。
    """
    if sys.platform == "win32":
        import ctypes as ct
        from ctypes import wintypes as wt

        class _Basic(ct.Structure):
            """按系统 ABI 定义作业的基本限额。

            长度和对齐由本机指针宽度决定。
            """

            _fields_ = [
                ("per_process", ct.c_longlong),
                ("per_job", ct.c_longlong),
                ("flags", wt.DWORD),
                ("minimum", ct.c_size_t),
                ("maximum", ct.c_size_t),
                ("active", wt.DWORD),
                ("affinity", ct.c_size_t),
                ("priority", wt.DWORD),
                ("scheduling", wt.DWORD),
            ]

        class _Extended(ct.Structure):
            """扩展限额包含六个输入输出计数及四个内存字段。

            单进程上限约束本机库分配的内存和解释器堆。
            """

            _fields_ = [
                ("basic", _Basic),
                ("io", ct.c_ulonglong * 6),
                ("process_memory", ct.c_size_t),
                ("job_memory", ct.c_size_t),
                ("peak_process", ct.c_size_t),
                ("peak_job", ct.c_size_t),
            ]

        kernel = ct.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateJobObjectW
        create.argtypes = [ct.c_void_p, wt.LPCWSTR]
        create.restype = wt.HANDLE
        configure = kernel.SetInformationJobObject
        configure.argtypes = [wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD]
        configure.restype = wt.BOOL
        assign = kernel.AssignProcessToJobObject
        assign.argtypes = [wt.HANDLE, wt.HANDLE]
        assign.restype = wt.BOOL
        current = kernel.GetCurrentProcess
        current.restype = wt.HANDLE
        job = create(None, None)
        limits = _Extended()
        limits.basic.flags = 0x100
        limits.process_memory = MAX_MEMORY
        # 作业句柄由这个短命子进程持有到退出。不能在父服务上设置该限制。
        if (
            not job
            or not configure(job, 9, ct.byref(limits), ct.sizeof(limits))
            or not assign(job, current())
        ):
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "无法启用解析内存限制")
    elif sys.platform == "linux":
        import resource

        limits = resource.getrlimit(resource.RLIMIT_AS)
        limit = min([MAX_MEMORY, *(v for v in limits if v != resource.RLIM_INFINITY)])
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    else:
        raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "当前平台不支持隔离解析")


def _exchange(payload: bytes, timeout: float, checkpoint: Checkpoint | None) -> bytes:
    """子进程仅装入当前锁定环境的解析入口。

    父进程不会解析库的日志或异常。检查点由上层任务引擎提供，取消必须回收子进程。
    """
    env = {
        k: os.environ[k] for k in ("SystemRoot", "WINDIR", "TEMP", "TMP", "LANG") if k in os.environ
    }
    end = monotonic() + timeout
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.CREATE_NO_WINDOW
    try:
        with subprocess.Popen(
            [sys.executable, "-I", "-B", "-m", "industrial_ai.bootstrap.parse_worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            creationflags=flags,
        ) as process:
            try:
                request: bytes | None = payload
                while True:
                    if checkpoint is not None:
                        checkpoint()
                    remaining = end - monotonic()
                    if remaining <= 0:
                        raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "解析达到时间上限")
                    try:
                        result, _ = process.communicate(request, timeout=min(0.2, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        # 输入管道已经交给首次通信，后续只等待，不得重复传入原件。
                        request = None
                if process.returncode or not result:
                    raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "解析进程中断")
                return result
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
    except OSError:
        raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "隔离解析不可用") from None


def parse_isolated(
    filename: str,
    media_type: str,
    data: bytes,
    *,
    timeout: float = MAX_TIME,
    checkpoint: Checkpoint | None = None,
) -> ParsedContent:
    """对已通过目录安全审核的原件进行一次限额解析。

    输入是服务端读取的字节。任务时限可以缩短，不允许扩大平台上限。
    """
    if not math.isfinite(timeout) or not 0 < timeout <= MAX_TIME or len(data) > 8 * 1024 * 1024:
        raise DomainError(ErrorCode.DOC_LIMIT, "解析请求超限")
    header = json.dumps([filename, media_type], ensure_ascii=True).encode("ascii")
    if len(header) > 4096:
        raise DomainError(ErrorCode.DOC_LIMIT, "原件元数据超限")
    if checkpoint is not None:
        checkpoint()
    if not _SLOTS.acquire(blocking=False):
        raise DomainError(ErrorCode.QUOTA_EXCEEDED, "并发解析已满")
    try:
        reply = _exchange(header + b"\n" + data, timeout, checkpoint)
        if len(reply) > MAX_RESULT:
            raise DomainError(ErrorCode.DOC_LIMIT, "解析输出超限")
        if checkpoint is not None:
            checkpoint()
        if reply.startswith(b"!"):
            code = ErrorCode(reply[1:].decode("ascii"))
            raise DomainError(code, "文档无法完成解析")
        return ParsedContent.model_validate_json(reply)
    except (ValidationError, ValueError):
        raise DomainError(ErrorCode.DOC_CORRUPT, "解析返回结构无效") from None
    finally:
        _SLOTS.release()
