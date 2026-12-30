# 首批集成及切片边界复验

候选 881e322，2026-12-30。按工程前置先后接入 093、099、097。代码与认证入口位于 python/src/industrial_ai/bootstrap/app.py 及 memory.py、tools.py、skills.py。复用 [FastAPI 路由装配](https://github.com/fastapi/fastapi/blob/0.120.0/fastapi/applications.py) 和 [Alembic 版本图](https://github.com/sqlalchemy/alembic/blob/main/alembic/script/revision.py)，仅使用已锁定版本，身份验证和各自业务策略由服务器注入。没有有效配置时不安装对应路由。

[原始输出和命令](results.json)及[逐包结论](review.json)包括同一候选的 202 项测试以及静态检查。专用 PG16、Windows 和 Python 3.14.5，真实数据库事务及 FastAPI TestClient，数据均为合成。复现口径同[前置记录](../20261230-recovery-prerequisites/report.md)。PG 空库升级到 0020，回退到 0017，再次升级成功。升版仅新建本模块表和索引，未改既有大表。降版删除新表，仅用于空白隔离库。生产前仍需备份、新增数据保全、预发演练和授权。未作上线审批。

- WP040 共 103 项。见[既有逐项映射](../20261230-catalog/review.md)。新增 test_unit_after_blank_row_supersedes_inherited_unit、带空格公差及不间断连字符、MAX_RECORD_BYTES 和极小预览字节限额下继续分页。包含实际重建、父子 ACL、错位和旧版拒绝。人工 IN03 仍阻塞。
- [WP047 合同和安全](../20261230-memory/review.md)及实际应用确认、重放、删除、撤权共 27 项。无 IN02，提取模型尚未真实验证。召回 STEP-095 仍依赖 084 和 090。
- [WP050 目录和风险](../20261230-tools/review.md)以及应用端拒绝任意执行、撤回项目权限后拒绝同键重放，共 48 项。挂接提交前与入模前的工具描述复核，未配置端口即拒绝。
- [WP049 注册和执行](../20261230-skills/review.md)及应用工厂实时身份、代码字段拒绝和撤权，共 24 项。独立评测仍由后续质量轨负责。主智能体复核工程范围，未登记任何真实外部批准。
