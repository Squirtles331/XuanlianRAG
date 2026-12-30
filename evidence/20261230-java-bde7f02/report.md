# Java 操作日志与知识库分页复验

本地 `java` 分支基线 `45ad61c`，分页修复 `2a561a6`，离线日志报告 `d4e384d`，最终 Java 代码 `bde7f02`，本机双用户联调脚本 `813aa43`。命令、环境、退出码、日志摘要、JUnit 套件及复测记录见 [results.json](results.json)。

## 范围与复现

[Java 使用说明](../../java/README.md)提供操作日志查询和联调命令。参考 [ContiNew Admin 4.2.0 的操作日志查询](https://github.com/continew-org/continew-admin/blob/v4.2.0/continew-system/src/main/java/top/continew/admin/system/controller/LogController.java)，在 [KbApplication](../../java/kb-server/src/main/java/com/industrialai/kb/KbApplication.java) 中增加独立的 `access-report` 入口。[解析与汇总](../../java/kb-server/src/main/java/com/industrialai/kb/report/AccessReport.java)仅接受固定事件，[命令](../../java/kb-server/src/main/java/com/industrialai/kb/report/AccessReportCommand.java)输出 JSON 或[自包含 HTML](../../java/kb-server/src/main/resources/reports/access.html)。报告不保存原始日志、路径、请求头、凭据、主体或正文。仅在操作者指定的本机位置新建报告，未增加网络入口。

使用 Windows 11、NTFS、JDK 17.0.8 和 Maven 3.9.11。Maven 离线使用本机既有 Central 缓存，`-gs` 与 `-s` 指向空白 settings，`-C` 保留严格校验。无新依赖和迁移。两个目录分别运行 `mvn -o -B -ntp -C clean verify`，保留 Enforcer、编译警告即错误和全部测试。独立目录从 Git 导出 Java 与依赖的虚构语料，核对 67 份文件。原 [OpenAPI](../../java/openapi.yaml)、应用配置和登记检查脚本，以及新增模板均已与 JAR 内资源逐字节比对。

## 实测结果

| 测试范围 | 记录与结论 |
| --- | --- |
| 分页 | [PageQuery](../../java/kb-knowledge/src/main/java/com/industrialai/kb/knowledge/model/query/PageQuery.java) 按 Python 规则拒绝前导零，[UpstreamData](../../java/kb-knowledge/src/main/java/com/industrialai/kb/knowledge/client/UpstreamData.java) 核验页内顺序和 ID 唯一性。定向复测 51 项通过。覆盖同刻不同时间精度、跨 UUID 最高位、非相邻重复、游标保留和错误整页隐藏 |
| 报告 | [16 项测试](../../java/kb-server/src/test/java/com/industrialai/kb/report/AccessReportCommandTest.java)全部通过，覆盖组合筛选、最近秩 P95、无匹配、无有效日志、超长输入、2 万条限制、非法参数、原文隔离与已有文件保护 |
| 完整构建 | `serial-1` 和 `serial-2` 各 251 项，公共模块 9、知识库 64、服务端 178 项。失败、错误与跳过均为零。两次 JAR 的 SHA-256 均为 `BEE5C48A016785F2F2233153E8544A4CD631A71A961CB1A70E5DE734F117287D` |
| 离线浏览器 | 首轮串行测试日志中 207 条 BFF 事件与报告一致。Chromium 离线测试核对成功和失败数量、P95、翻页、排序、追踪号搜索、组合筛选和清空，320、390、768、960、1360 像素下均无页面横向溢出。无网络请求和脚本异常。失败请求来自反例与故障测试，不能用作服务质量指标 |
| Java 与 Python | [Test-KbLocal.ps1](../../java/scripts/Test-KbLocal.ps1) 使用两名虚构用户和本机语料，3 个探针和 20 个业务请求符合预期。三类列表各 3 条记录、2 页，顺序和唯一性通过。重放未增记录，另一用户无法读取原会话，撤权后历史与重放均无原文。实际文件报告共 15 次成功、3 次 422、2 次 404。进程和临时私有目录均已清理 |
| 仓库 | 初始静态自检 4 个负例通过。使用 Java 分支提交内的台账核查 50 份既有证据，避免将并行 Python 分支的工作区记录计入本轮 |

## 失败与修复

1. DEF-JAVA-001、DEF-JAVA-002。旧版在三类列表上均把前导零参数转为有效请求，并放行逆序页。首次 6 项 HTTP 断言及补充的 2 项单元断言失败。调整校验，并给两处成功夹具设置明确时间，复测时保留逐条顺序断言。
2. DEF-JAVA-003。初版两次全量各 249 项通过，但双用户联调末尾的日志分析以 1 退出。第二次诊断用 PowerShell 打开仍在写入的文件，触发共享错误。第三次先关闭本轮 Java 进程，确认文件含 20 行操作事件且并非 UTF-8。相同合成日志换用 GBK 后也复现。补充两项失败测试，改为逐行筛选 ASCII 事件并仅在文件开头接受 UTF-8 BOM，最终通过本机文件和合成日志复测。
3. DEF-JAVA-004。两套 Maven 同时运行时，两个进程在相同时间段出现约 2 秒或更慢的 503，部分请求未到达夹具。两轮分别失败 7 项与 4 项。表现符合 Windows 私有登记检查超时，未隔离证明具体主机争用来源。未调整 2 秒时限、放宽访问控制或跳过用例。分开执行的两次构建用于交付复验，并行负载下的可用性风险保留。

## 边界与接续

本轮是本机 Java 开发验证，独立于 Python 正式工作包。未修改执行图、台账、Web 或 Python 代码。未启动 Docker 或远端 CI，未使用付费 API、客户资料、企业身份或生产环境。未运行新的在线依赖扫描、SBOM 或覆盖率统计。IN01 仍缺，正式身份联调与上线无通过结论。后续如需并发容量承诺，应在授权的隔离负载环境复测 Windows 登记检查与请求时限。
