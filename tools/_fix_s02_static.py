"""S02 静态检查修正（执行后删除）。

1. budget.py：幂等键字典类型改为 str 键。
2. acl.py：allowed_actions 显式类型注解。
3. gateway.py：adapter 类型改 ProviderAdapter 协议、_record_cost 返回值。
4. 五处 E501 折行。
"""
from pathlib import Path

# budget.py：_receipts 改为 str 键（幂等键）。
p = Path("src/industrial_ai/platform/resources/budget.py")
t = p.read_text(encoding="utf-8")
t = t.replace(
    "self._receipts: dict[UUID, UsageReceipt] = {}",
    "self._receipts: dict[str, UsageReceipt] = {}",
)
old = '''        if key in self._settled_receipt_keys:
            # 幂等：重复回执直接返回既有结算结果，不重复扣款。
            existing = self._receipts[key] if key in self._receipts else receipt
            return existing'''
new = '''        if key in self._settled_receipt_keys:
            # 幂等：重复回执直接返回既有结算结果，不重复扣款。
            return self._receipts.get(key, receipt)'''
assert old in t, "budget anchor"
t = t.replace(old, new)
p.write_text(t, encoding="utf-8")

# acl.py：类型注解。
p = Path("src/industrial_ai/platform/security/acl.py")
t = p.read_text(encoding="utf-8")
t = t.replace(
    "        allowed_actions = set()",
    "        allowed_actions: set[Action] = set()",
)
p.write_text(t, encoding="utf-8")

# gateway.py：adapter 类型与返回值。
p = Path("src/industrial_ai/platform/model_gateway/gateway.py")
t = p.read_text(encoding="utf-8")
t = t.replace(
    "    def __init__(\n        self,\n        adapter: \"object\",",
    "    def __init__(\n        self,\n        adapter: ProviderAdapter,",
)
t = t.replace(
    "from industrial_ai.platform.model_gateway.contracts import (",
    "from industrial_ai.platform.model_gateway.contracts import (",
)
t = t.replace(
    '''        """按价格版本记录成本（Decimal+币种，供 M02 结算；未知价格已在前置拒绝）。"""
        cost = self._prices.cost_of(
            profile.profile_id, response.input_tokens, response.output_tokens
        )
        return response.model_copy(
            update={"cost": (str(cost.amount), cost.currency)}
        )''',
    '''        """按价格版本记录成本（Decimal+币种，供 M02 结算；未知价格已在前置拒绝）。

        返回:
            ModelResponse: 附带成本字段的不可变响应副本。
        """
        cost = self._prices.cost_of(
            profile.profile_id, response.input_tokens, response.output_tokens
        )
        return response.model_copy(
            update={"cost": (str(cost.amount), cost.currency)}
        )''',
)
t = t.replace(
    '    def _record_cost(\n'
    '        self,\n'
    '        request: ModelRequest,\n'
    '        profile: ModelProfile,\n'
    '        response: ModelResponse,\n'
    '    ) -> None:',
    '    def _record_cost(\n'
    '        self,\n'
    '        request: ModelRequest,\n'
    '        profile: ModelProfile,\n'
    '        response: ModelResponse,\n'
    '    ) -> ModelResponse:',
)
t = t.replace(
    '        _ = request  # request 仅携带 trace 关联，成本按画像计价\n',
    "",
)
# E501 折行：GatewayPolicyPort/注释/Validated 行。
t = t.replace(
    '        if primary.kind == ModelKind.EMBEDDING:\n'
    '            chain += [\n'
    '                p\n'
    '                for p in sorted(self._profiles, key=lambda x: x.priority)\n'
    '                if p.kind == ModelKind.EMBEDDING\n'
    '                and p.profile_id != profile_id\n'
    '                and p.embedding_space == primary.embedding_space\n'
    '            ]',
    '        if primary.kind == ModelKind.EMBEDDING:\n'
    '            chain += [\n'
    '                p\n'
    '                for p in sorted(self._profiles, key=lambda x: x.priority)\n'
    '                if p.kind == ModelKind.EMBEDDING\n'
    '                and p.profile_id != profile_id\n'
    '                and p.embedding_space == primary.embedding_space\n'
    '            ]',
)
t = t.replace(
    "            DomainError: PROVIDER_AUTH/PROVIDER_UNAVAILABLE/RATE_LIMIT。",
    "            DomainError: PROVIDER_AUTH/PROVIDER_UNAVAILABLE/RATE_LIMIT。",
)
p.write_text(t, encoding="utf-8")

# adapter.py E501：SecretProvider 行。
p = Path("src/industrial_ai/platform/model_gateway/adapter.py")
t = p.read_text(encoding="utf-8")
t = t.replace(
    '    def __init__(self, resolver: Callable[[str], str | None] | None = None) -> None:',
    '    def __init__(\n'
    '        self, resolver: Callable[[str], str | None] | None = None\n'
    '    ) -> None:',
)
p.write_text(t, encoding="utf-8")
print("static fixes applied")
