"""证据问答的受限模型输出协议。

模型只能生成逐条断言及对应的入选片段引文。展示编号、原始坐标、
最终文案和核验状态由服务端生成，不能从自由文本中猜测。
"""

from typing import Any


def answer_schema() -> dict[str, Any]:
    """为发布登记、模型校验和运行交付生成相同的独立结构。

    仅使用 M05 支持的结构子集。偏移必须成对提供、引文必须唯一或明确定位、
    拒答不能携带断言等跨字段约束由 M17 在交付前执行。
    """
    citation = {
        "type": "object",
        "properties": {
            "evidence_id": {"type": "string", "minLength": 36, "maxLength": 36},
            "quote": {"type": "string", "minLength": 1, "maxLength": 8192},
            "start": {"type": "integer", "minimum": 0, "maximum": 8191},
            "end": {"type": "integer", "minimum": 1, "maximum": 8192},
        },
        "required": ["evidence_id", "quote"],
        "additionalProperties": False,
    }
    claim = {
        "type": "object",
        "properties": {
            "text": {"type": "string", "minLength": 1, "maxLength": 4096},
            "citations": {"type": "array", "items": citation, "minItems": 1, "maxItems": 10},
        },
        "required": ["text", "citations"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "outcome": {"type": "string", "enum": ["ANSWER", "CONFLICT", "NO_ANSWER"]},
            "claims": {"type": "array", "items": claim, "maxItems": 32},
        },
        "required": ["outcome", "claims"],
        "additionalProperties": False,
    }
