# Docker 容器化规划

[返回平台首页](../README.md) · [工程与运维规范](../specs/11_ENGINEERING_OPERATIONS.md) · [本机三端边界](../docs/adr/ADR-KB-0208-workspace.md)

当前暂缓容器化。本目录仅记录规划，尚未提供 Dockerfile、Compose 配置或启动脚本。开发时按 [Python](../python/README.md)、[Java](../java/README.md)、[前台](../web/frontend/README.md) 和 [后台](../web/admin/README.md) 的说明在本机运行。

## 规划中的目录和文件

| 路径 | 职责 |
| --- | --- |
| `compose.yaml` | 定义基础服务、网络和健康检查 |
| `compose.dev.yaml` | 本地开发配置和回环端口映射 |
| `compose.test.yaml` | 隔离的测试服务和临时数据卷 |
| `compose.prod.yaml` | 生产环境配置规划，实际部署需独立授权 |
| `.env.example` | 记录变量名、用途和无敏感信息的示例 |
| `python/`、`java/`、`web/` | 三端镜像构建。前台从仓库的 `web/frontend/` 构建，后台从 `web/admin/` 构建后随 Java 服务打包。Python API、Worker 和调度进程使用独立入口 |
| `nginx/` | 静态资源、同源反向代理与访问边界 |
| `postgres/`、`redis/` | PostgreSQL、Redis 的运行配置和健康检查 |
| `qdrant/`、`storage/` | 向量检索与 S3 兼容对象存储 |
| `monitoring/`、`scripts/` | 监控、诊断和运维脚本 |

## 恢复实施前的约束

- 现有 Web 代理、Java 上游和 Python 请求校验均依赖环回地址。容器间通信需要重新核验服务身份、同源代理、Host、Origin 和内部接口可见性。
- Java 和 Python 的本机开发登记依赖 Windows 文件句柄及 ACL 校验。容器方案需要等效的凭据保护和撤权测试，继续执行最小权限、拒绝越权和失效关闭。
- 开发、测试和生产使用独立的数据库、数据卷、网络与凭据。镜像使用非 root 用户，控制构建上下文，排除虚拟环境、本机登记、密钥和客户数据。

容器验收状态以[执行台账](../execution/LEDGER.json)为准。恢复后仍需按 `TC-024-E2E-1` 验证双智能体、慢请求、取消、幂等和进程重启。
