# 自动合并到 master

向 `master` 创建同仓库的 Pull Request（PR）后，GitHub Actions 会在 PR 的 `ci` 成功时自动检查是否可以合并。保留分支原有提交，使用合并提交更新主分支。单独推送开发分支不会自动创建 PR。

## 操作方法

1. 需要继续开发时，将 PR 标记为草稿。准备合并时，选择 **Ready for review** 触发检查。
2. 在 PR 中查看 `quality`、`windows-tests`、`supply-chain`、`integration`、`coverage`、`Web CI` 和 `Java CI`。七项均须成功，任何缺失、跳过或失败的检查都会阻止自动合并。
3. 在 [Auto-merge to master](https://github.com/Squirtles331/XuanlianRAG/actions/workflows/auto-merge.yml) 的合并步骤查看结果。只有 PR 仍然打开、无冲突、没有待处理的评审请求或修改意见，且两端提交与测试时一致，才会合并。

## PR 仍然处于打开状态时

- **代码或主分支有更新**。将最新的 `master` 合入开发分支，解决冲突后推送，等待新的 PR 检查。过期结果不能用于新代码。
- **评审在 CI 结束后才完成**。在对应的 `pull_request` 类型 `ci` 运行中选择 **Re-run all jobs**。单独重跑 `push` 检查不会触发合并。
- **需要人工处理**。外部派生仓库、共享契约、迁移、注册表、`.github`、规格及冻结的执行图和需求测试文件，保留人工评审与合并。重命名文件会同时检查新旧路径。

自动合并使用仓库内置的 `GITHUB_TOKEN`，只从默认分支运行合并脚本。需要暂停时，可在 **Actions → Auto-merge to master** 的菜单中禁用该工作流，原有 CI 仍会运行。
