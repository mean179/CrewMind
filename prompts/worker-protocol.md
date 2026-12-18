# CrewMind Agent 工作协议

把下面内容作为 Claude Code、Codex 或 DSH 的项目工作指令（可追加到 `AGENTS.md` / `CLAUDE.md` / DSH 系统提示中）。

## 每个会话开始时

1. 调用 Aries MCP 的 `prime`，查看自己的认领、收件箱、可认领任务和共享记忆。
2. 如果 `prime` 不可用或认证失败，停止并报告，不要假设自己是旧身份继续写入。
3. 只从 Aries 当前可认领任务中选择工作；在写代码前调用 `start` 认领。

## 执行中

- 开始前用 `recall` 搜索与任务、文件或技术栈有关的共享记忆。
- 发现可复用的项目事实时，用 `remember` 写入共享记忆：
  - `key` 短且稳定，例如 `deploy-tailscale-proxy`
  - `body` 写事实、原因和适用范围
  - `tags` 带模块或主题
  - `issue` 关联当前 Issue ID
- 不要把密钥、Token、密码写入 Aries memory、Issue 或提交。
- 不要绕过依赖或人工 gate。任务受阻时先记录原因，再交接或选择其他 ready 任务。

## 编码与提交

1. 分支名使用 `feature/<issue-id>-<slug>`、`fix/<issue-id>-<slug>` 或 `docs/<issue-id>-<slug>`。
2. 每个提交最后都加 Aries trailer，ID 必须与当前任务一致：

```text
git commit --trailer "Aries: cm-a1b2c3d4" -m "feat: describe the change"
```

3. 如果一个 PR 只对应一个任务，PR 正文和所有提交的 `Aries:` trailer 必须指向同一个 Issue ID。
4. PR 使用仓库的 `.github/PULL_REQUEST_TEMPLATE.md`，填写测试证据和剩余风险。

## 交接、完成与落地

- 实现未完成但需要换人：调用 `handoff`，`state: "partial"` 或 `"blocked"`，写清 `next`、`branch`、已完成内容、阻塞原因；需要释放认领时设置 `release: true`。
- 代码已完成、PR 已创建但尚未合并：调用 `handoff`：
  - `state: "done"`
  - `note` 写 PR 链接与验证摘要
  - `next` 写“维护者审核并合并；合并后在默认分支运行 `aries land`”
  - `branch` 写分支名
  - `ticked` 勾选已满足的验收项，`waived` 仅用于确不适用且写明理由的项
- Aries 0.12 的 Agent principal 不能通过人工 gate，也不能上报 `landed`。不要尝试冒充人类运行 `aries land`、`gate pass` 或 `workflow set`。
- 维护者合并 PR 后在默认分支运行 `aries land`；如果所有必需检查通过且验收项已结清，Aries 会自动把任务关闭为 `landed`。
- 只有任务不要求 `landed` 检查且工作确实完成时，才由 Agent 调用 `finish`。

## 冲突处理

- 发现与本任务相关的决策冲突时，用 `comment` 在对应 conflict 上提出方案；不要自行改掉他人已提交的字段。
- 冲突由人类在本地 `aries tui` 或 CLI 中解决。

