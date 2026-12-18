# 端到端演示 Runbook

建议时长：8–12 分钟。演示前运行 `bin/crewmind verify --smoke`，打开一个终端准备 `aries tui`。

## 0. 演示前检查

协调节点：

```bash
cd /home/aaa/Documents/Task/CrewMind
bin/crewmind status
bin/crewmind verify --principal agent-claude
```

确认：

- PostgreSQL、`ariesd`、Tailscale Serve 正常；
- `https://<coordinator>/.well-known/aries` 可达；
- 至少两台机器登入同一 tailnet 并 clone 同一个 GitHub 仓库；
- 各机器 `ARIES_KEY_FILE` 指向不同 Agent 的私钥；
- PR 模板和 `.aries/workflow.yaml` 已提交到默认分支并应用；
- `aries tui` 已在投屏终端打开：`ARIES_KEY_FILE=~/.ssh/crewmind_human-admin_ed25519 aries -C /path/to/demo-repo tui`。

## 1. 人类录入原始需求

在任意已连接仓库的终端：

```bash
aries create "为团队协作增加任务交接与共享记忆演示" \
  -t epic -p 1 --label crewmind --label demo \
  --body "目标：跑通多 Agent 认领、交接、共享记忆、PR 落地闭环。"
```

记录输出的 Issue ID，例如 `cm-xxxx`。如果 workflow 已生效，Epic 会带一个人工审批 gate。

## 2. Planner 拆任务

打开一个 Claude Code 或 Codex 会话，粘贴 [prompts/split-task-plan.md](../prompts/split-task-plan.md)，填入原始需求 ID。

Planner 会通过 Aries MCP：

- 创建 3–7 个可认领子任务；
- 写入验收项；
- 用 `dep` 建立阻塞关系；
- 对高风险工作加人类 gate；
- 不认领、不实现代码。

## 3. 人类审核并放行

```bash
aries -C /path/to/demo-repo tui
```

检查：

- 子任务粒度是否适合一个 Agent 会话；
- 依赖是否只表达真实阻塞；
- 验收项是否可验证；
- 是否有不必要的任务或缺失的演示步骤。

放行 Epic gate：

```bash
aries gate list
aries gate pass <gate-id> --reason "计划已审核"
```

## 4. 多 Agent 认领

在机器 A 的 Claude Code 会话中：

```text
调用 Aries MCP: prime
选择一个 ready 任务，调用 start
```

在机器 B 的 Codex 会话中执行同样操作；在机器 C 的 DSH 会话中，先显式调用 `prime`，再 `start`。

展示点：`aries who` 和 `aries tui` 中，同一个项目的任务由不同 principal、不同 Harness、不同机器持有。

## 5. 交接与共享记忆场景

预先设计一个跨 Agent 任务：Agent A 发现一个跨模块约束或踩坑，完成前置工作后交给 Agent B。

Agent A：

```text
remember key="tailscale-proxy-boundary"
  body="ariesd 在 TLS proxy 模式下不接受二次 TLS；公开 URL 必须与 public_urls 一致"
  tags=["deploy", "tailscale", "aries"]
  issue=<current-issue-id>

handoff id=<issue-id>, state="partial", release=true,
  branch="feature/<issue-id>-proxy",
  note="环境脚本已完成，剩余是端到端验证",
  next="复用该分支，先 recall tailscale-proxy-boundary"
```

Agent B：

```text
prime
inbox
recall "tailscale proxy"
start <issue-id>
```

展示点：`aries tui` 的交接记录和 `aries recall` 的结果说明知识没有只留在某个聊天窗口里。

## 6. 提交与 PR

Agent 在分支提交时使用 trailer：

```bash
git commit --trailer "Aries: <issue-id>" -m "feat: finish proxy verification"
git push -u origin HEAD
gh pr create --fill
```

PR 正文必须包含：Issue ID、验证命令、剩余风险、分支、共享 memory；结尾保留：

```text
Aries: <issue-id>
```

此时实现已完成但尚未合并。Agent 不能声称任务已经落地，而应调用：

```text
handoff id=<issue-id>, state="done", release=true,
  branch="feature/<issue-id>-...",
  note="PR #12 已创建；本地检查通过",
  next="维护者审核并合并 PR，然后在默认分支运行 aries land",
  ticked=[...]
```

展示点：任务进入 `awaiting landing`；Agent 没有权限冒充人类通过检查。

## 7. 维护者合并与落地

人类在 GitHub 审核并合并 PR。随后在默认分支：

```bash
git switch main
git pull
aries land
```

如果提交包含正确的 `Aries: <issue-id>` trailer，Aries 会：

- 为该 Issue 创建/通过 `landed` 检查；
- 自动勾选绑定到 `landed` 的验收项；
- 当所有必需检查通过且没有未结验收项时，自动关闭 Issue，原因为 `landed`。

若还有未结验收项，`handoff(state=done)` 中的 `ticked` / `waived` 应已经结清；否则 Aries 会在 Agent 的 inbox 中提示剩余项。

## 8. 收尾展示

回到 `aries tui` 展示：

- ready → in progress → handoff → awaiting landing → closed/landed 的完整流转；
- 不同 Agent principal 的认领和交接；
- 共享 memory 被后续 Agent 使用；
- GitHub PR 上的同一个 Issue ID 与 `Aries:` trailer。

收尾时：

```bash
bin/crewmind verify
```

## 9. 如果现场网络/Tailscale 不稳定

- 协调节点与客户端切到同一热点，Tailscale 仍走 tailnet，不依赖公网 IP；
- 关闭笔记本休眠：确认 `CREWMIND_INHIBIT_SLEEP=1` 或手动在系统设置中设为演示期间不睡眠；
- 若 Tailscale Serve 证书尚未就绪，先运行 `bin/crewmind up` 并等待控制台确认 HTTPS 已启用；
- 若某台 Agent 临时不可达，提前录好该机器的 `prime`、`start`、`handoff` 输出，但不要伪造在线状态。

