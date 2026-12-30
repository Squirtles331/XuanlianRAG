"""领域层包：纯业务契约与值对象，禁止框架/ORM/HTTP 依赖。

分层约束（specs/02_ARCHITECTURE.md）：Domain 只依赖标准库与公共值对象，
通过应用服务 port 注入实现；本包由架构门禁 check_architecture 强制校验。
"""
