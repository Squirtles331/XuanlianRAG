"""在原始解析修订上执行有界、确定性的清洗。

只生成新的结构化内容和可逆日志。没有目录写权限，也不访问外部模型。
"""

from time import monotonic

from pydantic import ValidationError

from industrial_ai.contracts.document import DocumentIR
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.cleaning.contracts import CleanIR
from industrial_ai.knowledge.cleaning.records import clean_identifier, digest
from industrial_ai.knowledge.cleaning.rules import Checkpoint, derive

MAX_CLEAN_BYTES = 48 * 1024 * 1024


def _apply(doc: DocumentIR, check: Checkpoint) -> CleanIR:
    """将确定性处理结果绑定至不可变输入。

    在写入前校验所有字段与结构，拒绝无血缘的结果。
    """
    projection = derive(doc, check)
    parsed_hash = digest(doc.model_dump_json())
    result = CleanIR.model_validate(
        {
            **{key: getattr(doc, key) for key in DocumentIR.model_fields},
            "clean_id": clean_identifier(doc.parse_id, parsed_hash),
            "parse_digest": parsed_hash,
            "blocks": projection.blocks,
            "changes": projection.changes,
            "mappings": projection.mappings,
            "issues": projection.issues,
        }
    )
    if len(result.model_dump_json().encode()) > MAX_CLEAN_BYTES:
        raise DomainError(ErrorCode.DOC_LIMIT, "清洗输出超限")
    check()
    return result


def transform(document: DocumentIR, *, checkpoint: Checkpoint | None = None) -> CleanIR:
    """按固定版本执行纯内存转换，支持取消并限制单次计算时间。

    对输入重新验证，防止未经校验的对象副本绕过解析配额。失败时不产生部分修订。
    """
    deadline = monotonic() + 15

    def check() -> None:
        """在长循环和交付前检查调用方租约与本地时限。

        检查点错误必须原样交由上层任务处理，禁止隐式重试。
        """
        if checkpoint is not None:
            checkpoint()
        if monotonic() >= deadline:
            raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "清洗时间超限")

    check()
    try:
        doc = DocumentIR.model_validate(document.model_dump())
        return _apply(doc, check)
    except TimeoutError:
        raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "清洗复验超时") from None
    except (MemoryError, OverflowError, RecursionError):
        raise DomainError(ErrorCode.DOC_LIMIT, "清洗资源超限") from None
    except (ValidationError, ValueError, UnicodeError):
        raise DomainError(ErrorCode.DOC_CORRUPT, "无法建立可靠的转换血缘") from None
