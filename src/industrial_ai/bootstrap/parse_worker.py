"""单文档解析子进程的受控入口。

读取前设置内存限制。文件标识仅用于受限格式路由，不能用于访问本地路径。
标准输出只传递经过校验的内容或固定错误码，不返回异常详情。
"""

import json
import logging
import sys
from typing import cast

from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.scanning import MAX_BYTES, validate_upload
from industrial_ai.knowledge.parser.contracts import MAX_RESULT, Builder, Format, ParsedContent
from industrial_ai.knowledge.parser.isolation import restrict_memory


def extract(filename: str, media_type: str, data: bytes) -> ParsedContent:
    """按注册格式解析已经过可信扫描的原件。

    在解析库接触字节之前再次检查容器结构和安全限制。按需加载对应格式实现。
    """
    validate_upload(filename, media_type, data)
    kind = cast(Format, filename.rsplit(".", 1)[-1].lower())
    out = Builder()
    if kind == "pdf":
        from industrial_ai.knowledge.parser.pdf import parse_pdf

        parse_pdf(data, out)
    elif kind in ("docx", "xlsx"):
        from industrial_ai.knowledge.parser.office import parse_docx, parse_xlsx

        (parse_docx if kind == "docx" else parse_xlsx)(data, out)
    else:
        from industrial_ai.knowledge.parser.text import parse_csv, parse_md, parse_txt

        {"csv": parse_csv, "md": parse_md, "txt": parse_txt}[kind](data, out)
    return out.finish(kind)


def main() -> None:
    """执行一次受限的解析，所有失败均丢弃中间结果。

    禁止第三方库的诊断日志携带原始内容。进程不会重用或加载外部配置。
    """
    logging.disable(logging.CRITICAL)
    try:
        restrict_memory()
        header = sys.stdin.buffer.readline(4098)
        if not header.endswith(b"\n"):
            raise DomainError(ErrorCode.DOC_LIMIT, "元数据超限")
        filename, media = json.loads(header)
        content = extract(filename, media, sys.stdin.buffer.read(MAX_BYTES + 1))
        encoded = content.model_dump_json(exclude_none=True).encode()
        if len(encoded) > MAX_RESULT:
            raise DomainError(ErrorCode.DOC_LIMIT, "解析输出超限")
    except DomainError as error:
        code = error.code
    except (MemoryError, RecursionError, OverflowError):
        code = ErrorCode.DOC_LIMIT
    except (ImportError, OSError):
        code = ErrorCode.DEPENDENCY_UNAVAILABLE
    except ValidationError as error:
        # 仅区分资源限制和损坏，无需将输入值或错误详情返回调用方。
        code = (
            ErrorCode.DOC_LIMIT
            if any(
                e["type"] in {"too_long", "string_too_long"}
                for e in error.errors(include_input=False)
            )
            else ErrorCode.DOC_CORRUPT
        )
    except Exception:
        code = ErrorCode.DOC_CORRUPT
    else:
        sys.stdout.buffer.write(encoded)
        return
    sys.stdout.buffer.write(b"!" + code.value.encode("ascii"))


if __name__ == "__main__":
    main()
