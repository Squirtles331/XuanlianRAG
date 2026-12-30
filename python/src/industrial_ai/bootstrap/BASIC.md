# 基础工作台与流程设计器

在完成项目数据库迁移并接好现有认证解析器后，在组合根显式选用基础装配。这里的 `settings` 和 `authenticate` 来自服务端受信配置。解析器接收数据库引擎、凭据和本次追踪号，返回与该请求绑定的 `PgAccess`。客户端不能指定租户或更换项目身份。

```python
from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.industrial import IndustrialPorts

app = create_app(settings, agent_access=authenticate, industrial=IndustrialPorts.basic())
```

1. 请求携带认证头。调用 `GET /api/v1/workbench?limit=20` 获取当前项目中本人的近期任务，窗口为 1 到 50。每个任务只展示最近一次根运行的定位信息。来源失效会导致结果少于窗口大小。操作前应根据 `run_id` 回查 M09，不能直接复用旧的 `revision`。
2. `GET /api/v1/node-types` 可查看 20 种节点。基础装配启用 6 个内置控制节点。保存、重开和编译步骤见[编辑器说明](../runtime/workflow_engine/EDITOR.md)。写请求需要 `Idempotency-Key`，保存和读取分别核权。此装配不开放调试、正式发布或回滚。
3. 接好受信的 `agent_runs` 工厂后，可用 `IndustrialPorts.basic(entries=entries)` 配置固定发布。入口使用 `Entry`，同一个智能体、发布、用途只能指向一个场景。服务端按配置挂载资料分析、诊断、规划、材料受理或会话提要。问答和提要还需要支持会话的运行服务及可核验的知识与引用配置。受理回执只表示任务已登记。
4. 仅在接好反馈来源核验后传入 `feedback_target`。端口必须在传入连接中核对当前主体对运行、答复版本、引用及纠错对象的权限与归属。反馈支持按运行或回答筛选及游标分页，撤权后历史对象也不可读。

默认调用 `create_app` 保持已有行为。需要业务节点、正式材料、签核、成果或经验审批时，按各模块合同显式组合服务并提供真实授权。不得用测试凭据、恒真回调或示例数据替代。
