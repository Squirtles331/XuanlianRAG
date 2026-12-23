# STEP-011/STEP-012 执行证据（WP-006 阶段规划与审计）

## 证据生成时间
- 2026-12-23，d:\project\智能工厂智能问答知识库

## STEP-011 实施：入口审计（TC-006-POS）

### 代码路径现状
- 产品代码：0 行（S00 为审计阶段，符合"不提前建立假业务表/空壳"约束）
- 既有工具（全部经真实运行验证）：
  - tools/validate_starter.py（静态校验，双模式 + 负例自测 4/4）
  - tools/verify_s00_environment.py（依赖隔离冒烟 12/12）
  - tools/report_s00_licenses.py（许可报告）
  - tools/verify_s00_protocol_matrix.py（协议决策表 16/16）
  - tools/verify_s00_test_baseline.py（测试基线核验 6/6）

### Git 现状
```
master: 675bf48（S00: LEDGER commit绑定/HANDOFF更新/DEF-003登记）
        b8c5723（S00: WP-001~003 基线，首个提交）
- V2 遗留文件从未进入提交历史（首个提交即 V3.0 基线），符合"不兼容V2"
- .codebuddy/.idea/.venv*/缓存经 .gitignore 排除，不入库
```

### 依赖可行性
- Python 3.14.5 基线经真实实测确认（ADR-S00-001、TC-002-INTEGRATION-1 PASS）
- 依赖锁定过渡基线：evidence/s00_requirements_lock.txt（104 固定版本，可复现）
- 工程约束：ORM 模块禁用 future annotations（SQLAlchemy 2.1.10 实测）

### 安全开始清单（S01 准入）
- WP-007~WP-012（STEP-013~024，工程与质量底座）：pyproject/uv.lock 权威锁、
  分层骨架、Alembic、check_comments（AST+tokenize）/check_architecture 门禁、
  CI、真实约束/索引/回滚测试 —— E 依赖 S00 工程门禁，全部可安全开始
- 真实容器类验证（PG/Redis/Qdrant 服务端）：Docker 未安装 → BLOCKED 隔离，
  待环境具备后按图执行，不阻塞 S01 工程轨

## STEP-012 验证：冻结包 hash、E/V 图、门禁、状态源核验（TC-006-NEG 口径）

### 真实执行核验链
```
1. python tools/validate_starter.py --self-test
   → Static package PASS | ...156 steps...368 cases...17 gates
   → 负例自测 4/4（依赖环/非法引用/无证据PASS/门禁循环均可检出）
   退出码 0
2. python tools/verify_s00_protocol_matrix.py → 16/16 退出码 0
3. python tools/verify_s00_test_baseline.py → 6/6 退出码 0
4. python tools/verify_s00_environment.py（.venv-s00）→ 12/12 退出码 0
```

### 核验结论
- **冻结包 hash**：PACKAGE_MANIFEST.sha256 全部条目校验通过（含本阶段对
  validate_starter.py 的两次授权整改及哈希同步，见 DEF-001/DEF-003）
- **E/V 图**：156 步实施→验证顺序、E 依赖 DAG、门禁引用无环（校验器拓扑判定）
- **阶段门禁**：G-S00-E 13 项必需 Case 全部 PASS（本文件及前序证据）
- **状态源**：execution/LEDGER.json 为唯一状态真源，步骤/Case/门禁/输入/
  部署状态与实际证据一一对应，无陈旧 PASS

### 剩余风险登记（不阻塞安全独立工程）
| 风险 | 影响 | 状态 |
|---|---|---|
| Docker 未安装 | 容器真实轨（PG/Redis/Qdrant 服务端）BLOCKED | 隔离，待环境 |
| IN01~IN13 未提供 | MODEL/HUMAN/APPROVAL/PERFORMANCE/部分E2E/RECOVERY 轨 BLOCKED | 隔离，待企业输入 |
| DEF-002 执行图引用冗余 | 无语义影响 | 非阻塞，冻结项待授权 |
| SQLAlchemy PEP 649 约束 | ORM 模块禁用 future annotations | S01 门禁固化 |
| starlette TestClient 弃用告警 | 测试客户端上游演进 | 观察项 |

### 判定
- TC-006-POS：阶段0退出仅证明审查完成，外部缺项已登记且不阻塞安全工程 → PASS
- TC-006-NEG：所有核验失败路径（负例自测、清单不一致、决策表违规、基线缺失）
  均有真实可诊断失败证据，无假成功 → PASS
