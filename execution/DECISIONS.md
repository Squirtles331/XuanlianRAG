# 待决策与变更管理
冻结基线ADR见specs/02_ARCHITECTURE.md。尚未执行S00真实依赖验证/企业输入确认。
|ID|问题|可选方案/影响|责任方|授权或证据|结论/变更hash|
|---|---|---|---|---|---|
|D-001|tools/validate_starter.py 存在 Windows 平台缺陷（路径分隔符误判 + 绝对路径 parts[0] 判断失效），阻塞 STEP-001 静态校验|方案A：修复工具并同步更新 PACKAGE_MANIFEST.sha256 中该文件哈希（影响范围仅校验工具，不改任何规格、执行图、需求或用例）；方案B：改在 POSIX 环境运行（本机无 WSL/容器可用，不可行）；方案C：跳过校验（违反 STEP-001 规定动作，禁止）|研发负责人（按企业级规范"自主解决兼容问题"授权）|DEF-001 复测证据 evidence/step-001-spec-audit.md，命令退出码 0|已按方案A实施；变更文件 tools/validate_starter.py 与 PACKAGE_MANIFEST.sha256，git commit 见 LEDGER STEP-001|
|D-002|工作区存在非冻结包文件：uv.lock（依赖锁，requires-python>=3.11,<3.15）、.venv/.venv314（历史会话创建的虚拟环境）、.git（无提交历史）、.idea/.codebuddy（IDE 数据）|uv.lock 与虚拟环境纳入 WP-002/STEP-003 环境盘点真实核验后决策复用或重建；.git 现状在 STEP-011 入口审计中记录；其余 IDE 数据不纳入研发范围|研发负责人|STEP-003 环境盘点证据|已盘点：.venv/.venv314 均为 CPython 3.14.5（uv 创建），保留作参考；权威虚拟环境与 uv.lock 于 S01 重建（见 D-003）|
|D-003|Python 版本与依赖锁决策（STEP-003/004 规定动作）|实测结论：Python 3.14.5 下 ADR02/ADR09 全量候选 24 个直接包/104 个锁定版本安装成功，功能冒烟 12/12 通过，锁定清单在第二个隔离环境完全复现；不回退 3.13。工程约束：ORM 模块禁用 from __future__ import annotations（SQLAlchemy 2.1.10 实测 MappedAnnotationError）；psycopg 3.3 使用 conninfo_to_dict。S01 以 pyproject.toml+uv.lock 重建权威锁|研发负责人（版本决策已在企业级规范中获得条件授权，无需再次确认）|evidence/step-003-env-version.md、evidence/s00_requirements_lock.txt、docs/adr/ADR-S00-001-python-baseline.md、TC-002-INTEGRATION-1 PASS|已按实测定版 3.14.5；Docker 未安装使容器真实轨 BLOCKED，已隔离登记|
