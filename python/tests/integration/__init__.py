"""集成测试包：真实容器/服务环境（默认不随离线门禁执行）。

运行前提：
- 真实 PostgreSQL 实例（本地测试端口 54329，或经 INDUSTRIAL_TEST_PG_URL 指定）；
- 真实 Redis 实例（本地测试端口 6399，或经 INDUSTRIAL_TEST_REDIS_URL 指定）；
实例不可达时用例显式 skip（等价 BLOCKED），不产生假成功。
"""
