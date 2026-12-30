"""有界的本地隔离对象存储、文本扫描和合成二进制预检。

约束：只有 UTF-8 文本政策可扫描通过；二进制预检默认关闭，不解压、不执行、不联网。
边界：原件只用 UUID 落盘；预检仅继续隔离，不声称杀毒或 PDF/Office 安全解析。
"""

import hashlib
import os
import re
import stat
from datetime import datetime
from pathlib import Path
from typing import Never
from uuid import UUID, uuid4

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.models import DocumentVersion, Upload
from industrial_ai.knowledge.catalog.domain.precheck import (
    BINARY_TYPES,
    PrecheckReport,
    precheck_binary,
)
from industrial_ai.knowledge.catalog.domain.scan_result import (
    RESULT_LIFETIME,
    TEXT_POLICY,
    ScanResult,
)

MAX_BYTES = 1024 * 1024
SCANNER_REVISION = TEXT_POLICY
_MEDIA = {".txt": "text/plain", ".md": "text/markdown", ".csv": "text/csv"}
_ACTIVE = re.compile(
    r"<\s*(?:script|iframe|object|embed|svg|html)\b|javascript\s*:|data\s*:|"
    r"file\s*:|https?\s*://|!\[[^\]]*\]\(|EICAR-STANDARD-ANTIVIRUS-TEST-FILE",
    re.IGNORECASE,
)


def validate_upload(
    command: Upload, content: bytes, *, allow_binary_precheck: bool = False
) -> None:
    """校验上传尺寸、文件名、后缀与声明类型。

    约束：1 MiB 硬上限、非空、无路径/控制字符、未知类型拒绝。
    边界：本步骤不授予读取权，内容扫描仍须独立执行。
    """
    if not isinstance(content, bytes) or not content or len(content) > MAX_BYTES:
        raise DomainError(ErrorCode.DOC_LIMIT, "原件为空或超过本地安全上限")
    name = command.filename
    if (
        name != name.strip()
        or name.endswith(".")
        or name in {".", ".."}
        or any(c in name for c in '/\\:<>"|?*')
        or any(ord(c) < 32 or 0x202A <= ord(c) <= 0x202E for c in name)
        or name.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL"}
        or re.match(r"(?i)^(COM|LPT)[1-9](\.|$)", name)
    ):
        raise DomainError(ErrorCode.DOC_UNSUPPORTED, "不安全的原件名称")
    suffix = Path(name).suffix.lower()
    if allow_binary_precheck and BINARY_TYPES.get(suffix) == command.media_type:
        precheck_binary(suffix, content)
    elif _MEDIA.get(suffix) != command.media_type:
        raise DomainError(ErrorCode.DOC_UNSUPPORTED, "当前扫描政策不支持该类型")


class ContentRejected(ValueError):
    """标记实际字节检查得出的否决结论。

    约束：仅在取得字节并判定其完整性或文本政策不合格时生成。
    边界：缺文件、端口拒绝、预检和读取故障均不构成内容结论。
    """


def _reject_content(code: ErrorCode, message: str) -> Never:
    """为实际字节判定保留本地异常原因。

    约束：对象端口仍只抛出冻结的 DomainError，调用方无需识别新错误码。
    边界：只在内容检查点使用，错误文案不包含原件数据。
    """
    raise DomainError(code, message) from ContentRejected(message)


def scan_text(version: DocumentVersion, content: bytes) -> str:
    """扫描原件内容并绑定版本摘要。

    约束：严格 UTF-8，拒绝压缩/二进制、主动内容、外链和公式入口。
    边界：失败返回冻结错误码，不提取正文或修改分级；无后台任务和重试。
    """
    if len(content) != version.size or hashlib.sha256(content).hexdigest() != version.sha256:
        _reject_content(ErrorCode.DOC_CORRUPT, "原件校验失败")
    if content.startswith((b"PK", b"MZ", b"%PDF", b"\x1f\x8b", b"Rar!", b"7z")):
        _reject_content(ErrorCode.DOC_UNSUPPORTED, "原件内容与文本类型不匹配")
    try:
        text = content.decode("utf-8-sig", errors="strict")
    except UnicodeError:
        _reject_content(ErrorCode.DOC_CORRUPT, "原件编码无效")
    if not text.strip() or any(ord(c) < 32 and c not in "\t\r\n" for c in text):
        _reject_content(ErrorCode.DOC_CORRUPT, "原件不是有效文本")
    if _ACTIVE.search(text):
        _reject_content(ErrorCode.DATA_RESTRICTED, "原件命中主动内容政策")
    if version.media_type == "text/csv" and re.search(r'(^|[,;\r\n])\s*["\']?[=+@-]', text):
        _reject_content(ErrorCode.DATA_RESTRICTED, "表格原件包含需人工核验的公式入口")
    return SCANNER_REVISION


class QuarantineObjects:
    """保存隔离原件，永不生成可公开访问的 URL。

    约束：根目录由可信装配方提供，内部仅使用 UUID；文件写入排他且 fsync。
    边界：部署方必须限制根目录 OS 权限；本类不抵御同权限进程操控整个文件系统。
    """

    def __init__(self, root: Path, *, allow_binary_precheck: bool = False) -> None:
        """固定隔离根并拒绝链接路径。

        约束：根必须独立私有，无目录链接；合成二进制准入须可信装配显式启用。
        边界：不扫描或清理任意其他目录。
        """
        self.root = root.absolute()
        self._allow_binary_precheck = allow_binary_precheck is True
        self._check_parents(self.root)
        try:
            self.root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "隔离根目录不可用") from exc

    @staticmethod
    def _check_parents(path: Path) -> None:
        """拒绝目录链接和 Windows reparse point。

        约束：创建和打开时重新检查已存在路径。
        边界：只读元数据，不跟随目标、不尝试删除攻击路径。
        """
        for part in (path, *path.parents):
            if part.is_symlink() or part.is_junction():
                raise DomainError(ErrorCode.DOC_CORRUPT, "隔离路径包含链接")

    def _path(self, tenant_id: UUID, blob_id: UUID) -> Path:
        """从内部 UUID 生成限定路径。

        约束：禁止传递字符串路径及复用用户文件名。
        边界：每次访问重新核对父目录链接。
        """
        if not isinstance(tenant_id, UUID) or not isinstance(blob_id, UUID):
            raise DomainError(ErrorCode.DOC_CORRUPT, "无效隔离对象引用")
        path = self.root / tenant_id.hex / blob_id.hex
        self._check_parents(path)
        return path

    def put(self, tenant_id: UUID, content: bytes) -> UUID:
        """排他创建一份独立原件。

        约束：先写独占 pending 并 fsync，再以排他链接发布，不覆盖既有定位。
        边界：失败遗留 pending 或双链接只供只读对账，不返回成功，不自动清理。
        """
        if not isinstance(content, bytes) or not content or len(content) > MAX_BYTES:
            raise DomainError(ErrorCode.DOC_LIMIT, "隔离对象超过安全上限")
        blob_id = uuid4()
        path = self._path(tenant_id, blob_id)
        pending = path.with_name(path.name + ".pending")
        try:
            path.parent.mkdir(exist_ok=True)
            self._check_parents(path)
            self._check_parents(pending)
            with pending.open("xb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.link(pending, path)
            pending.unlink()
        except OSError as exc:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "隔离对象写入失败") from exc
        return blob_id

    def get(self, version: DocumentVersion) -> bytes:
        """读取并核验实际原件字节。

        约束：文件必须常规、单链接、有限大小，打开前后身份一致且 hash 匹配。
        边界：这是内部扫描/读取原语；对外必须先经目录权限与状态检查。
        """
        content, _ = self._verified_object(
            version.tenant_id,
            version.blob_id,
            version.sha256,
            version.size,
        )
        return content

    def scan_result(self, version: DocumentVersion, now: datetime) -> ScanResult | None:
        """从实际隔离字节执行已有文本政策并返回绑定结果。

        约束：业务服务不能传入结果或自行填写扫描通过；原文本扫描规则复用。
        边界：只证明本地文本政策，非杀毒结论；真实扫描服务尚未授权。
        """
        if Path(version.filename).suffix.lower() in BINARY_TYPES:
            self.precheck(version)
            return None
        revision = scan_text(version, self.get(version))
        return ScanResult(
            uuid4(), version.model_dump_json(), revision, now, now, now + RESULT_LIFETIME, True
        )

    def validate_upload(self, command: Upload, content: bytes) -> None:
        """按装配的本机准入开关执行上传检查。

        约束：默认仅原文本；开关只允许元信息合格的二进制继续隔离。
        边界：开关不是病毒扫描或内容解析授权，不改变发布资格。
        """
        validate_upload(command, content, allow_binary_precheck=self._allow_binary_precheck)

    def precheck(self, version: DocumentVersion) -> PrecheckReport:
        """在实际隔离对象上执行只读元信息预检。

        约束：必须显式启用本机合成政策，先核验实际文件身份、尺寸和摘要。
        边界：预检记录不是 ScanResult，不能提交为扫描通过。
        """
        suffix = Path(version.filename).suffix.lower()
        if not self._allow_binary_precheck or BINARY_TYPES.get(suffix) != version.media_type:
            raise DomainError(ErrorCode.DOC_UNSUPPORTED, "本地二进制预检未准入")
        return precheck_binary(suffix, self.get(version))

    def _verified_object(
        self,
        tenant_id: UUID,
        blob_id: UUID,
        digest: str,
        size: int,
        *,
        propagate_timeout: bool = False,
    ) -> tuple[bytes, os.stat_result]:
        """供读取和只读对账共用同一套字节及物理身份检查。

        约束：打开前、打开后和读取后均核对身份/时间/链接数，不重试变化的文件。
        边界：同权限恶意进程和掉电持久性不由本地适配器保证，部署仍需私有目录。
        """
        if type(size) is not int or not 0 < size <= MAX_BYTES:
            raise DomainError(ErrorCode.DOC_LIMIT, "登记原件尺寸无效")
        path = self._path(tenant_id, blob_id)
        try:
            before = path.lstat()
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise DomainError(ErrorCode.DOC_CORRUPT, "隔离对象类型不安全")
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
            with os.fdopen(os.open(path, flags), "rb") as handle:
                opened = os.fstat(handle.fileno())
                if (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
                    raise DomainError(ErrorCode.DOC_CORRUPT, "隔离对象发生替换")
                content = handle.read(MAX_BYTES + 1)
                finished = os.fstat(handle.fileno())
            self._check_parents(path)
            after = path.lstat()
            expected = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, 1)
            for current in (opened, finished, after):
                if (
                    current.st_dev,
                    current.st_ino,
                    current.st_size,
                    current.st_mtime_ns,
                    current.st_nlink,
                ) != expected:
                    raise DomainError(ErrorCode.DOC_CORRUPT, "读取期间对象发生变化")
        except FileNotFoundError as exc:
            raise DomainError(ErrorCode.DOC_CORRUPT, "登记原件缺失") from exc
        except OSError as exc:
            # 仅恢复计划交由目录事务处理超时，get 和 precheck 仍返回脱敏的领域错误。
            if propagate_timeout and isinstance(exc, TimeoutError):
                raise
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "隔离对象读取失败") from exc
        if len(content) != size or hashlib.sha256(content).hexdigest() != digest:
            _reject_content(ErrorCode.DOC_CORRUPT, "登记原件校验失败")
        return content, after
