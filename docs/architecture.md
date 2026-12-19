# 架构

## 事实源分工

| 事实 | 权威来源 | 说明 |
|---|---|---|
| 需求、任务、依赖、验收项、认领、租约、交接、共享记忆 | Aries | 唯一任务状态源 |
| 代码、分支、提交、PR、评审、合并记录 | GitHub | Aries 不复制 PR 状态 |
| 跨设备网络、MagicDNS、可信 HTTPS 入口 | Tailscale | 不向公网暴露协调节点 |
| Agent 执行过程与代码编辑 | 各 Harness / 本地仓库 | 每个实例独立身份、独立工作区 |

## 组件与请求路径

```text
Agent 会话
  │ 需要 ARIES_KEY_FILE 和项目 .aries.yaml
  └─ aries mcp (stdio)
        │ HTTPS WebSocket /v1/connect
        ▼
Tailscale Serve (443, TLS)
        │ HTTP + WebSocket upgrade, loopback
        ▼
ariesd serve (127.0.0.1:8443, tls.mode=proxy)
        │ 校验 key proof、principal、membership
        ▼
本地 PostgreSQL
  ├─ aries_control：项目、principal、key、membership
  └─ project_*：任务、事件、认领、交接、memory
```

Tailscale Serve 负责终止 TLS；`ariesd` 的 `public_urls` 固定为协调节点的 tailnet HTTPS 地址。代理只来自本机回环地址，配置中 `trusted: [127.0.0.1]`。

## 身份与权限

- **人类维护者**：`human-admin`，server admin，kind 为 `person`。
- **Agent 实例**：如 `agent-claude`、`agent-codex`、`agent-dsh`，kind 为 `agent`，并绑定 sponsor（`--owner human-admin`）。
- **CI Service（可选）**：kind 为 `service`，用于后续 GitHub Actions 上报 `landed` 或 `build` 检查。

每个 Agent 实例使用独立私钥。公钥通过 `aries admin key add` 写入控制库；Agent 电脑上的 `.aries.yaml` 只保存项目 UUID 和服务地址，私钥路径由 `ARIES_KEY_FILE` 提供，不进入仓库。

Aries 0.12 的安全边界：

- Agent 不能通过、豁免或重开人类 gate。
- Agent 不能设置项目 workflow。
- Agent 不能上报 `landed` 等 CI check。
- 人类从本地终端执行这些动作；后续可由受信任的 CI service principal 上报 `landed`。

## 任务生命周期

```mermaid
flowchart LR
  A[原始需求] --> B[Planner 拆 Epic/子任务]
  B --> C[人类审核与 gate]
  C --> D[ready]
  D -->|start| E[in_progress / 带租约 claim]
  E -->|handoff partial/blocked| D
  E -->|handoff done + PR| F[awaiting landing]
  F -->|维护者合并 PR| G[默认分支 aries land]
  G -->|检查通过且验收完成| H[closed / landed]
```

父 Issue 在仍有未关闭子 Issue 时不会被关闭；带 `landed` 检查的任务在实现完成但尚未合并时，用 `handoff(state=done)` 表示等待落地，而不是虚假 `finish`。

## 代码关联

1. 分支名建议为 `feature/<issue-id>-<slug>`。
2. 每个提交最后包含 `Aries: <issue-id>` trailer。
3. PR 使用模板，正文也写明 Aries Issue ID。
4. 一个 PR 默认只对应一个任务，避免同一合并提交携带多个不同 Issue trailer。
5. 合并进入默认分支后，维护者在该 checkout 上运行 `aries land`；Aries 从提交 trailer 找到 Issue、创建/通过 `landed` 检查，并在条件满足时自动关闭任务。

## 交接与共享记忆

- **认领与租约**由 `start` 创建，租约到期后其他人可接手。
- **显式交接**由 `handoff` 写入状态、下一步和分支；`--release` 释放认领。
- **共享记忆**由 `remember` 写入、`recall` 检索、`prime` 自动带入相关项。
- Memory 只记录可复用事实、约束、决策原因和踩坑，不保存密钥或大段日志。

## 初版取舍

- 单协调节点 + 单 CrewMind 项目，使用 `control_schema` 管理多 principal。
- Aries 0.12.0 源码直接 vendoring 在 `third_party/aries/`，构建可复现，不需要额外的同级源码目录。
- 本地用户态 PostgreSQL，避免改系统服务；端口、数据与密码文件都在 `.runtime/`。
- `ariesd serve` 是唯一自建运行时进程，不增加守护进程或消息队列。
- 初版用人类 `aries land` 完成 GitHub 到 Aries 的落地确认。

