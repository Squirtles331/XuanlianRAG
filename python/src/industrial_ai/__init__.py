"""工业 Python 智能体单体工程包（V3.0）。

分层结构（specs/02_ARCHITECTURE.md）：
- contracts/  跨模块公共契约：ID、错误、信封、时钟、schema 工具
- domain/     领域逻辑与纯契约，禁止框架/ORM/HTTP 依赖
- application/ 用例编排（后续模块逐步建立）
- infrastructure/ PG/Redis/队列/对象存储适配器
- interfaces/  HTTP/SSE/CLI 入口，只做输入校验与身份传递
- bootstrap/  组合根：配置装配、进程入口（api/worker/scheduler）

约束：本包内任何模块不得使用 `from __future__ import annotations`，
SQLAlchemy 2.1 于 Python 3.14 需要 PEP 649 原生注解（S00 实测约束）。
"""
