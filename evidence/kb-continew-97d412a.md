# 知识库 Java 与 Web 工程重构验证

以 `97d412a` 为重构基线。Java、Web 的源码树、制品摘要、测试输出、接口事件与逐页截图摘要见[脱敏验证记录](kb-continew-d21fb225b643.json)。记录的 SHA-256 为 `d21fb225b643f80dcee53e23ca6e7244122729f36b3271c59249a7c2a07b8b0e`。工作区同时存在独立的 Python 工作，本次使用两端 Git 目录树标识待提交的改动。

## 实现与验证

[Java](../services/java/README.md) 拆分启动、知识库、公共三个模块，引入 ContiNew Starter 2.17.0 Core 与 Validation，保留 Spring Boot 3.5.16、原启动类和 JAR 路径。[Web](../web/README.md) 按页面、布局、路由、状态、接口与工具分层。六页继续使用原生控件，运行时依赖不变。无数据库迁移，八项 OpenAPI 未改动。

| 本地检查 | 环境与方法 | 结果 |
| --- | --- | --- |
| 静态基线 | 仓库根目录运行 `.venv\Scripts\python.exe -B -X utf8 tools/validate_starter.py --self-test` | 退出 0，4 项反例 |
| Java 构建 | Windows 11、JDK 17.0.8、Maven 3.9.11，使用独立本地缓存及 HTTPS Maven Central，运行 `mvn -B -ntp -C clean verify` 和 `mvn -B -ntp -C dependency:tree` | 均退出 0，27 项通过，0 跳过，原 18 项保留 |
| JAR 启动 | 比对契约和校验脚本的字节，在临时端口运行 JAR | 退出 0，强制 IPv4 环回，健康 200，默认业务与环境端点 404，生产与开发混用或单独管理端口均拒启 |
| Web | `npm ci --no-audit --no-fund` 安装锁定包。Node 22.23.4 下执行 `npm run lint`、`npm test`、`npm run build` | 均退出 0，13 文件 270 项通过，含新增两项布局导航测试。类型检查覆盖测试与配置 |
| 浏览器 | Chrome 159，虚构 HTTP 夹具，桌面 1440×900、移动 390×844。比较登录、列表、详情、历史、问答、来源、设置、导航和深色模式 | 固定光栅化参数后退出 0，18 组全页 PNG 和 DOM 相同，两版各 16 次读取的序列一致，构建 CSS 摘要相同 |
| 本机联调 | 使用仓库 KB 合成夹具和临时私有登记，HTTP 经 Vite 5173、打包 JAR 8080、真实 FastAPI 8000 | 退出 0，八项操作、同键重放、异参冲突、版本冲突、设置回读、新问答使用 topK=2、跨用户隔离及撤权通过，已停服并清理登记 |

## 失败与复测

- 基线缺少 Node 声明，构建报 4 项类型错误。锁定开发依赖 `@types/node` 22.20.8 及间接依赖 `undici-types` 6.21.0，两者为 MIT 许可。调整挂载宿主的源码白名单，并为目录页显式声明组件名，复测通过。
- Java 首次测试编译仍引用旧请求类，HTTP 夹具已直接检查冻结的主体头。后续完整构建和真实服务联调通过。
- 首次联调业务断言完成后，Windows Java 启动器留下子进程，临时目录清理遇到文件占用。已核对进程来源并停止该 JVM，改用 JDK 的直接可执行文件复测，退出后确认临时登记目录已清除。
- Chrome 默认绘制下移动问答页曾出现 32 个像素差异，复跑前后版本的两个哈希互换，DOM 一致。两端统一使用 `--disable-partial-raster --num-raster-threads=1 --run-all-compositor-stages-before-draw` 后 18 组逐字节一致。
- Windows 上 Node 24.9.0 重复构建到已有输出目录时出现原生进程异常。使用与 CI 一致的 Node 22.23.4 连续构建通过。未改变 Vite 清理输出目录的行为。

## 验证边界

本次为本机工程回归。GitHub Java 作业已调整为 Windows，远程 CI 未运行。Gitee 执行环境能否提供 NTFS 与 PowerShell 仍待验证。浏览器使用隔离夹具，三端联调使用独立 HTTP 客户端。未使用企业资料、外发、付费模型或生产环境，未执行正式身份联调、产品验收或发布。Python 阶段、Case、Gate 及企业输入状态不因此变更。
