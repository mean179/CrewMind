# CrewMind

用 **Aries** 做任务与项目记忆的协调底座，用 **Tailscale** 连接多台电脑，用 **GitHub** 承载代码事实，把 Claude Code、Codex、DSH 等异构 Agent 编排成一个轻量、可审核的协作团队。

```text
各种 Agent 会话（Claude Code / Codex / DSH）
        │  MCP: prime / start / handoff / remember
        ▼
Tailscale HTTPS ──► ariesd serve（CachyOS 笔记本）──► 本地 PostgreSQL
        │
        └──► 各机器独立 clone GitHub 仓库 ──► 分支 / 提交 / PR ──► 人类合并
                                                              │
                                                              └──► aries land
```

## 初版包含什么

- **协调节点部署**：用户态本地 PostgreSQL、受限数据库角色、`ariesd serve`、Tailscale Serve HTTPS 代理、一键启停与状态检查。
- **独立身份**：每个 Agent 实例一把密钥和一个 Aries principal；人类、Agent、CI service 的权限边界由 Aries 原生模型约束。
- **Harness 接入**：Claude Code / Codex 用 `aries setup`；DSH 生成手动 MCP 配置片段。
- **协作工作流**：拆任务 prompt、Agent 工作协议、PR 模板、Aries workflow、`Aries: <id>` 提交 trailer 约定。
- **验证与演示**：预检脚本、端到端演示 runbook、共享记忆与跨 Agent 交接场景。

初版刻意不做 Web 前端、额外守护进程、自研队列/记忆库或跨机进程唤醒。

## 快速开始

以下命令在协调节点（CachyOS）执行：

```bash
cd /home/aaa/Documents/Task/CrewMind
cp .env.example .env
bin/crewmind doctor
bin/crewmind init
bin/crewmind up
bin/crewmind status
```

`init` 会从仓库内置的 `third_party/aries/` 构建 `aries` / `ariesd`，初始化 `.runtime/` 下的 PostgreSQL 与 Aries 项目，并生成一个 bootstrap 管理员密钥。默认访问路径是：

```text
https://<tailscale-magicdns-name>  ──►  127.0.0.1:8443 (ariesd proxy mode)
```

为同机 Agent 创建独立身份：

```bash
bin/crewmind identity create agent-claude --kind agent --owner human-admin
bin/crewmind identity create agent-codex  --kind agent --owner human-admin
```

给另一个队友/电脑分配身份时，让对方在本地运行 `keygen`，最后只把 `.pub` 文件交给你注册：

```bash
# 对方机器
bin/crewmind identity keygen agent-dsh

# 协调节点
bin/crewmind identity register agent-dsh --kind agent --owner human-admin --pubkey agent-dsh.pub
```

详细步骤见 [docs/quickstart.md](docs/quickstart.md)。

## 端到端演示

1. 人类在 Aries 中录入需求。
2. Planner Agent 使用 [prompts/split-task-plan.md](prompts/split-task-plan.md) 建 Epic、子任务、依赖、验收项和人工 gate。
3. 人类在 `aries tui` / CLI 审核并放行计划。
4. 各机器上的 Agent 启动后调用 `prime`，再用 `start` 认领任务。
5. 遇到阻塞时用 `handoff` 交接；可复用事实用 `remember` 写入、用 `recall` 读取。
6. Agent 提交带 `Aries: <issue-id>` trailer 的分支与 PR，并以 `handoff(state=done)` 表示“待审/待合并”。
7. 人类审核并合并 PR，在默认分支运行 `aries land`。
8. `aries tui` 展示从可认领、进行中、交接、阻塞到 `landed` 的流转。

完整操作与口播顺序见 [docs/demo-runbook.md](docs/demo-runbook.md)。

## 与构想对齐时确认的三处 Aries 0.12 行为

1. **落地依据是提交上的 trailer。** `aries land` 从默认分支提交的 `Aries: <id>` trailer（或合并提交的源分支）识别 Issue；PR 描述仍应包含 ID，但仅写 PR 描述不够。
2. **Agent 不能替人类确认 gate 或 `landed`。** Aries 0.12 会拒绝 Agent principal 执行 `gate pass`、`workflow set` 和 `landed` 上报。Agent 完成实现后应 `handoff(state=done)`；人类合并后运行 `aries land`，或后续接 CI service principal。
3. **Tailscale Serve 必须走 Aries 的 `tls.mode: proxy`。** Aries 直接接收代理后的明文 HTTP，只信任 `127.0.0.1`，并在 `public_urls` 中校验客户端使用的 HTTPS 地址。

这些边界让“人类在环”成为 Aries 的真实权限约束，而不是演示约定。

## 目录

```text
bin/crewmind                     统一入口
config/                          ariesd、.aries、workflow 参考配置
deploy/                           DSH MCP 片段、PR 模板、Agent 指令
docs/                            架构、快速开始、演示 runbook、运维
prompts/                          Planner prompt 与 Agent 工作协议
scripts/                          初始化、启停、身份、接入、验证脚本
tests/                            静态一致性检查
third_party/aries/               vendored Aries 0.12.0 源码
```

## 当前边界

- DSH 的 MCP 配置因不同版本而异，脚本生成一份可直接合并的 JSON 片段，不自动改写其配置。
- 初版使用“人类合并后运行 `aries land`”完成落地；GitHub Actions 的 `ci-landed` service principal 留作下一阶段。
- 多机演示依赖同一 tailnet 的 MagicDNS 与 HTTPS 证书；外部 TLS 代理可通过 `CREWMIND_TAILSCALE_SERVE=0` 和 `CREWMIND_PUBLIC_URL` 接入。

## 许可

CrewMind 使用 GNU AGPL v3，见 [LICENSE](LICENSE)。Aries 0.12.0 的原始源码及其 `AGPL-3.0-only` 许可与版权声明完整保留在 [third_party/aries/LICENSE](third_party/aries/LICENSE)，版权归 Ariesworx LLC 及贡献者所有。

