"""发布安全停用的 Redis 派生信号通道（PG 仍为权威，Redis 仅做快速通知）。

约定：
- ``revoke`` 一旦提交 PG 状态，立即向 Redis set ``industrial_ai:releases:revoked:<tenant>``
  写入 manifest_id，并 PUBLISH 到固定频道，供其他实例的缓存/监听器失效；
- 解析路径仍以 PostgreSQL 的实时行状态为准（每次解析重读），因此 Redis
  不可用不会导致撤权失效；Redis 信号只是跨实例的加速通知（派生数据）；
- 信号载荷只含 tenant/manifest 标识与时间，不含任何配置原文或 secret。
"""

import json
from datetime import UTC, datetime
from uuid import UUID

import redis

REVOCATION_CHANNEL = "industrial_ai:releases:revoked"
_REVOKED_SET_PREFIX = "industrial_ai:releases:revoked:"


class RevocationSignalChannel:
    """Redis 撤销广播：SADD 集合 + PUBLISH 频道（派生、可重建）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self, client: redis.Redis) -> None:
        """绑定真实 Redis 客户端（由调用方按隔离库 URL 构建）。"""
        self._client = client

    @staticmethod
    def revoked_set_key(tenant_id: UUID) -> str:
        """返回某租户的已撤销清单集合键。

        参数与返回签名见本方法；事务与异常约束按既有冻结契约。
        """
        return f"{_REVOKED_SET_PREFIX}{tenant_id}"

    def announce(self, tenant_id: UUID, manifest_id: UUID, *, reason: str = "revoked") -> None:
        """登记撤销并广播：SADD 幂等，PUBLISH 通知订阅者失效缓存。

        异常:
            redis.RedisError: 由调用方（PgReleaseService）按 best-effort 记录，
                不得阻断已提交的 PG 撤销生效。
        """
        payload = {
            "tenant_id": str(tenant_id),
            "manifest_id": str(manifest_id),
            "reason": reason,
            "occurred_at": datetime.now(UTC).isoformat(),
        }
        pipe = self._client.pipeline()
        pipe.sadd(self.revoked_set_key(tenant_id), str(manifest_id))
        pipe.publish(REVOCATION_CHANNEL, json.dumps(payload, ensure_ascii=False))
        pipe.execute()

    def is_announced(self, tenant_id: UUID, manifest_id: UUID) -> bool:
        """查询是否已广播过撤销（仅用于诊断/集成验证，非授权真源）。

        参数与返回签名见本方法；事务与异常约束按既有冻结契约。
        """
        return bool(self._client.sismember(self.revoked_set_key(tenant_id), str(manifest_id)))
