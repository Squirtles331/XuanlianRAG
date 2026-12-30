# Java 应用管理、任务调度和代码生成复验

2026-12-30，代码版本 `389ee6e`。[逐次执行数据、文件摘要和用例分组](results.json)与[试用说明](../../java/kb-system/README.md)配套使用。以下结论适用于 Windows 本机开发模式、临时登记和虚构数据。

## 改动与参考

[ContiNew Admin v4.2.0](https://github.com/continew-org/continew-admin/blob/v4.2.0/README.md#系统功能) 的应用、调度、批次日志、代码生成模块用作功能参考。管理台沿用现有独立身份、版本检查及本机快照存储。管理员菜单新增四个入口，普通成员无这四项数据和写权限。快照从第 1 或 2 版升级为第 3 版时，首次成功写入才落盘。

- 应用按有效期和字典逐项授权。访问密钥只在签发时显示，持久化保存摘要。开放范围限于服务状态和已授权字典选项。
- 调度限本机单线程、内置只读巡检。支持固定频率、UTC 六段 Cron、启停和执行日志。手动和重试批次有 8 秒等待窗口，只能停止尚未执行的批次。
- 生成器可导入表结构 JSON、保留同名列属性映射、预览和打包。可选的 [PostgreSQL 元数据查询](../../java/scripts/Export-KbTable.sql)只提取结构，依据 [PostgreSQL 16 列元数据](https://www.postgresql.org/docs/16/infoschema-columns.html) 判断列类型。管理台不保管数据库密码、不执行 DDL。

## 构建与浏览器

Windows 11、NTFS、JDK 17.0.8、Maven 3.9.11，使用已缓存的 Central 依赖、空设置、离线严格校验，未新增项目依赖。执行命令、退出码、耗时和构建日志摘要在 `results.json`。早期开发测试的 HEAD 为上次提交，工作区含在建代码。最终工作区和独立副本对应本次提交。

| 检查 | 结果 |
| --- | --- |
| `./python/.venv/Scripts/python.exe -X utf8 tools/validate_starter.py --self-test` | 4 项负例和规格静态校验通过 |
| 在 `java/` 执行 `mvn -B -ntp clean verify` | common 9、knowledge 64、system 123、server 195，合计 391 项，失败、错误、跳过均为 0 |
| 提取提交内 Java 和虚构语料，逐一比对 118 个 Git 对象，再独立构建 | 391 项通过，两个 JAR 的 SHA-256 相同 |
| Chromium 145 主流程 | 28 个阶段、82 次管理请求，含管理员和普通用户，外部请求和页面错误均为 0 |
| 同一实例停止后重新启动 | 22 个阶段、40 次管理请求，外部请求和页面错误均为 0，完成测试数据删除及本轮登记文件清理 |

浏览器按[复验说明](../../java/kb-system/README.md#浏览器复验)启动全新 `check-admin-8`，端口 18576。运行 `node ./scripts/Test-KbSystem.cjs 8 main`，停止后重启同一实例再运行 `node ./scripts/Test-KbSystem.cjs 8 reopen`。再次执行应换未使用过的编号。浏览器实际验证了重置后旧密钥返回 401、新密钥读取授权选项成功、未授权字典返回 403、删除后访问返回 401。手动批次停止后重试完成，5 秒 Cron 按服务时钟实际触发。重启后仍可检索两条历史批次、查看应用和生成方案。

## 生成代码验证

浏览器将 `device_name` 对应的属性改为 `equipmentName`，同步结构后新增可空字段 `note`。重启前后下载的 `asset_device.zip` 字节相同，包含实体、仓储、控制器、SQL、TypeScript、Vue 页面和使用说明。SHA-256 为 `5BFE98450F4C281D422E6D95ECE46269FEADE71BB0BFACEEB275984E9D92088E`。

- 对解压的三个源文件执行 `javac -proc:none --release 17 -encoding UTF-8`，使用测试依赖类路径，退出码 0。
- 对解压的 Vue 3.5.48 和 TypeScript 文件运行 `vue-tsc 3.2.4 --noEmit` 等效严格配置，开启 `exactOptionalPropertyTypes` 和 `noUncheckedIndexedAccess`，退出码 0。
- 对解压的组件执行 11 个阶段的测试。Vue 编译器和 Chromium 加载真实组件，内存宿主处理 14 次虚构请求。覆盖大整数主键翻页、微秒、空值、转义、增改删、失败重试。组件浏览器没有网络访问和脚本错误。测试没有将该组件直接连接到后端。
- 在独立 PostgreSQL 16.14 本机实例执行下载包中的 SQL。PostgreSQL、JDBC 42.7.14、Spring MockMvc 及文件一致性检查全部 41 项通过。这一轮包含前期虚构表的 20 项基础检查。实际测试了生成仓储的数据库读写，控制器使用 MockMvc 和虚构权限实现。受限请求在五个路由均返回 403 且数据库无变化，另覆盖自定义属性绑定、大整数、Unicode、微秒、空值、游标、参数校验和删除后 404。数据库进程已停，临时数据目录已清理。
- 本机开发验证时分别运行 `pwsh -NoProfile -File ./deliverables/java-ops-20261230/verify-download.ps1 -Number 8`、`node ./deliverables/java-ops-20261230/verify-client.cjs` 和 `pwsh -NoProfile -File ./deliverables/java-ops-20261230/verify-postgres-jdbc.ps1 -Zip ./deliverables/java-ops-20261230/asset_device.zip`。这些辅助脚本仅用于当前机器的虚构样例，保留在本地工作目录，未引入项目依赖。

## 既有知识库接口

在仓库根目录运行 `pwsh -NoProfile -File ./java/scripts/Test-KbLocal.ps1`。使用已有虚构语料，3 次探测、20 次业务请求，成功 15 次，预期 422 有 3 次、404 有 2 次，无 5xx。验证分页、前导零拒绝、重复提交、用户隔离、撤权后的访问与回放限制。进程已停、私有临时目录已清理。

## 失败及整改

1. DEF-JAVA-009。初次模块测试通过 105 项，随后集成全量测试时测试源码缺少 `latest` 辅助方法和 `Arrays` 导入。补齐后执行 `ops-retest` 通过 391 项。此轮早于最终 Vue 模板，最终结论依据两次提交版本的构建。
2. DEF-JAVA-010。检查发现停止和重试弹窗没有收到批次行。补传所选行，再用浏览器核对原批次停止及重试批次成功。
3. DEF-JAVA-011。实例 7 重启后未在第一页找到原停止记录。按任务名检索全部批次后，在实例 8 执行两轮验证通过。
4. DEF-JAVA-012。`verify-local` 遇到两次系统休眠，登记进程测试 EOF，请求超时测试耗时 4154 秒后报错。系统唤醒记录只保留时间。EOF 直接原因未确定。未放宽时限或禁用用例，`verify-workspace` 和 `verify-isolated` 原样复验均通过。未验证服务跨系统休眠的连续性。
5. 额外组件测试首次启动默认浏览器失败，改用已安装 Chromium 的明确路径后通过。JDBC 辅助脚本首次将 Surefire 类路径末尾的分号识别为空路径，已移除末尾空项。第二次在核对数据库连接阶段退出，改用 PostgreSQL 的 `host(inet_server_addr())` 提取地址。原始失败摘要与复测分开保留。

## 适用范围

生成物须由宿主提供数据源、鉴权、请求保护、数据范围与业务校验。未接入企业身份、在线数据库连接管理、外部网关、分布式调度或任何生产系统。未调用模型或使用客户数据。本记录独立于 Python 工程关卡和正式业务验收。

`results.json` 的 SHA-256 为 `305BB7E4FA933299E2A33E31FB1E5A4F32D195D9F0D9461999413A0B902B12AD`。
