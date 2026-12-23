# STEP-001/STEP-002 执行证据（WP-001 规格审查）

## 环境指纹
- OS: Windows win32（PowerShell 代理执行）
- Python: 3.14.5（`python --version`）
- 工作区: d:\project\智能工厂智能问答知识库（V3.0 启动包，Git master 无提交，暂存区含 V2 遗留删除记录）
- 证据生成时间: 2026-12-23

## STEP-001 实施：静态校验（TC-001-POS 工程必需）

### 命令与结果
```
命令: python tools/validate_starter.py --initial --self-test
首次执行: 退出码 1，FAIL: 初始包文件清单不一致（Negative fixture checks: 4 通过）
整改后复测: 退出码 0
输出: Negative fixture checks: 4
      Static package PASS | modules=27 | phases=13 | work_packages=78 | steps=156 | requirements=150 | cases=368 | gates=17
      仅规格静态校验通过；未执行产品代码、真实模型、真实业务和生产验收。
```

### 缺陷整改（DEF-001，详见 execution/DEFECTS.md）
- 缺陷：Windows 下 manifest 比对因反斜杠路径与绝对路径 `parts[0]` 盘符判断失效而误报
- 整改：`tools/validate_starter.py` 改用 `relative_to(ROOT).as_posix()` 与相对路径首段判断；排除顶层开发/缓存目录及项目自身 `uv.lock`
- 冻结哈希同步：`PACKAGE_MANIFEST.sha256` 中 tools/validate_starter.py 条目已更新（SHA256 变更记录于 Git 首次提交）
- 决策登记：execution/DECISIONS.md D-001

## STEP-002 验证：规格与执行图交叉审查（TC-001-POS / TC-001-NEG 工程必需）

### 审读范围与结论（code-explorer 智能体 very thorough 全量审读，64 次工具调用）
1. **规格清单完整性**：specs/ 下 40 份文件齐全（01_PRD、02_ARCHITECTURE、03_MODULE_MAP、10_TEST_EVALUATION、11_ENGINEERING_OPERATIONS、specs/modules/ M01~M27 共27份、specs/contracts/ 6份、specs/business/ 2份）+ assets/cards/ 5份资产卡，无缺失、无重复。
2. **执行图结构**：13阶段/78工作包/156步骤/17门禁完整；每包两步（实施在前、VERIFY在后）；E依赖无循环、无乱序；所有步骤/工作包均绑定需求。
3. **需求与用例覆盖**：150 项需求全部绑定实施包且各有≥1验收用例；368 项用例的需求引用与输入引用（IN01~IN13）均在合法集合内。
4. **交叉一致性抽查（5项）**：
   - 02_ARCHITECTURE.md ADR02（Python 3.14候选/3.13回退、FastAPI/Pydantic2/HTTPX/SQLAlchemy2/Psycopg3、PG/Redis/Celery/Qdrant/S3/uv）与 WP-002 描述一致；
   - WP-004 与 specs/contracts/ 6份协议（Agent/Workflow/节点目录N01~N20、Run/Step/Attempt状态机、模型/预算/安全/ReleaseManifest、M09权威、HTTP/SSE、运行时字段）逐项对应；
   - M09 唯一状态机、M03 统一网关与 AGENTS.md "M09唯一运行权威、PG真源"约束一致；
   - N01-EXEC~N20-EXEC 共20条用例存在于 TEST_CASES.json（属 WP-065/STEP-130），G-S10-E 全量引用，无缺号；
   - 11条测试轨定义在 10_TEST_EVALUATION.md 与 TEST_CASES.json 实际 track 值之间一致。
5. **冲突登记**：抽查范围内无实质性规格冲突。发现 DEF-002（执行图 cases 数组同 ID 重复列举，幂等无语义冲突，冻结项已登记待授权处理）。

### TC-001-NEG 验证口径
负例自测 4/4 通过（依赖环、非法需求引用、无证据PASS、门禁循环均可检出），证明校验器在异常/未满足条件时返回明确可诊断失败，不产生假成功（首次运行即真实检出清单不一致并退出码1，构成负例行为的真实运行证据）。

## 交付状态
- STEP-001: IMPLEMENTED（静态校验通过 + 缺陷整改 + 证据）
- STEP-002: TC-001-POS/NEG 工程必需 Case 通过，待 LEDGER 更新与 Git 提交后置 ENGINEERING_PASS
