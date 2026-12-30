"""四轨专属测试共用的临时配置构造器。

目的：产生本次独立凭据；约束：无硬编码秘密或公网；边界：文件仅在测试临时目录。
"""

import json
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from tests.unit.kb_slice.private_support import protect_private

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Environment, Settings
from industrial_ai.kb_slice.corpus import SAMPLE_PATH
from industrial_ai.kb_slice.service import KnowledgeService

KB = "10000000-0000-4000-8000-000000000001"
PRIVATE_KB = "10000000-0000-4000-8000-000000000002"
UNAVAILABLE_KB = "10000000-0000-4000-8000-000000000003"
SUBJECTS = ("aaaaaaaa-0000-4000-8000-000000000001", "bbbbbbbb-0000-4000-8000-000000000002")
BASE = "/api/v1/dev-kb/knowledge-spaces"


class Harness:
    """真实应用与私有登记的隔离测试夹具。

    目的：四轨复用安全装配；约束：每实例随机凭据；边界：不替代真实两端联调。
    """

    def __init__(self, directory: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        protect_private(directory)
        now = datetime.now(UTC)
        self.registry_path = directory / "delegation.json"
        self.corpus_path = directory / "corpus.json"
        self.corpus_path.write_bytes(SAMPLE_PATH.read_bytes())
        self.tokens = (secrets.token_urlsafe(32), secrets.token_urlsafe(32))
        self.data: dict[str, Any] = {"version": 1, "credentials": [], "spaces": []}
        for index, subject in enumerate(SUBJECTS):
            grants = []
            for kb, sources in ((KB, [1, 2, 3]), (PRIVATE_KB, [4]), (UNAVAILABLE_KB, [5])):
                if index == 1 and kb == PRIVATE_KB:
                    continue
                grants.append(
                    {
                        "kbId": kb,
                        "actions": ["view", "ask", "configure"],
                        "sourceIds": [f"30000000-0000-4000-8000-{s:012d}" for s in sources],
                    }
                )
            self.data["credentials"].append(
                {
                    "token": self.tokens[index],
                    "subject": subject,
                    "developmentSpace": "eeeeeeee-0000-4000-8000-000000000001",
                    "audience": "kb-python",
                    "purpose": "kb-local-development",
                    "enabled": True,
                    "validFrom": (now - timedelta(minutes=1)).isoformat(),
                    "expiresAt": (now + timedelta(hours=1)).isoformat(),
                    "grants": grants,
                }
            )
        self.data["spaces"] = [
            {"kbId": KB, "status": "AVAILABLE"},
            {"kbId": PRIVATE_KB, "status": "AVAILABLE"},
            {"kbId": UNAVAILABLE_KB, "status": "UNAVAILABLE"},
        ]
        self.save()
        monkeypatch.setenv("KB_DEV_ENABLED", "true")
        monkeypatch.setenv("KB_DEV_REGISTRY_PATH", str(self.registry_path))
        self.app = create_app(
            Settings(
                environment=Environment.DEV,
                database_url="sqlite:///:memory:",
                broker_url="memory://",
            )
        )
        self.service: KnowledgeService = self.app.state.kb_service
        self.service.corpus_path = self.corpus_path
        self.client = TestClient(
            self.app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 54321)
        )

    def save(self) -> None:
        """原子替换本次临时登记。

        目的：模拟运行期撤权；约束：不输出内容；边界：仅本测试目录。
        """
        temporary = self.registry_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.data), encoding="utf-8")
        temporary.replace(self.registry_path)

    def auth(self, index: int = 0) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """提供服务调用所需双头。

        目的：避免测试透传自报身份；约束：与私有登记配对；边界：不日志化返回值。
        """
        return (f"Bearer {self.tokens[index]}",), (SUBJECTS[index],)

    def headers(self, index: int = 0, key: str | None = None) -> dict[str, str]:
        """构造一次独立 HTTP 请求头。

        目的：验证 trace 回传；约束：每次新 trace；边界：不落入测试报告。
        """
        authorization, expected = self.auth(index)
        headers = {
            "Authorization": authorization[0],
            "X-KB-Expected-Subject": expected[0],
            "X-Trace-Id": str(uuid4()),
        }
        if key is not None:
            headers["Idempotency-Key"] = key
        return headers

    def create(self, kb: str = KB, index: int = 0) -> str:
        """用真实应用创建本人的会话。

        目的：提供后续用例资源；约束：必须201；边界：不预置会话状态。
        """
        response = self.client.post(
            f"{BASE}/{kb}/sessions", json={}, headers=self.headers(index, str(uuid4()))
        )
        assert response.status_code == 201
        return response.json()["sessionId"]

    def counts(self) -> tuple[Any, ...]:
        """生成无敏感值的副作用快照。

        目的：验证认证失败无写入；约束：只计数和版本；边界：不导出消息或主体。
        """
        return (
            len(self.service._sessions),
            sum(map(len, self.service._messages.values())),
            tuple(s.revision for s in self.service._settings.values()),
            len(self.service._receipts),
            len(self.service._pending),
            len(self.service._cursors),
        )
