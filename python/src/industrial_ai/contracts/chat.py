"""上下文计量和对话调用共用的消息封装。

只构造无凭据的模型输入。运行权限、目的地和费用由网关独立复核。
"""

import json
from hashlib import sha256
from typing import Any


def encode(value: object) -> str:
    """按外层请求采用的紧凑 JSON 编码，不转换原有 Unicode 字面。

    保留字段顺序，拒绝非有限数，不用对象的调试字符串补造输入。
    """
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def chat_payload(
    instructions: str,
    task: dict[str, Any],
    content: str,
    *,
    max_tokens: int | None = None,
) -> dict[str, Any]:
    """复用已有对话的双消息结构，用户数据只出现在用户消息内。

    内层 JSON 保留历史分隔符，计量时同样计算二次转义的开销。
    只有已分配输出预算的调用才显式限制输出长度。
    """
    user = json.dumps({"input": task, "context": content}, ensure_ascii=False, allow_nan=False)
    payload: dict[str, Any] = {
        "messages": [
            {"role": "system", "content": instructions},
            {"role": "user", "content": user},
        ]
    }
    if max_tokens is not None:
        if type(max_tokens) is not int or max_tokens <= 0:
            raise ValueError("输出上限无效")
        payload["max_tokens"] = max_tokens
    return payload


def chat_digest(payload: dict[str, Any], output_schema: dict[str, Any]) -> str:
    """绑定已经计量的消息、输出上限和结构约束。

    调用前按相同顺序重算，发现原地修改的任务或结构后必须停止。
    """
    return sha256(encode([payload, output_schema]).encode()).hexdigest()
