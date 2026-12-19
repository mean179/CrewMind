# 快速开始

## 1. 协调节点准备

目标机器：常开的 CachyOS 笔记本。

```bash
sudo pacman -S --needed postgresql go tailscale openssh curl jq
sudo tailscale up
sudo tailscale set --operator="$USER"
```

在 Tailscale 管理控制台确认：

- 已启用 MagicDNS；
- 已为该 tailnet 启用 HTTPS 证书。

把项目复制/克隆到 `/home/aaa/Documents/Task/CrewMind`，按需编辑 `.env`：

```bash
cd /home/aaa/Documents/Task/CrewMind
cp .env.example .env
```

仓库已内置 Aries 0.12.0 源码，默认从 `third_party/aries/` 构建。需要改用其他 checkout 时，在 `.env` 中设置 `ARIES_SRC`。若不想用自动发现，显式设置：

```bash
CREWMIND_PUBLIC_URL=https://<coordinator>.<tailnet>.ts.net
```

检查并初始化：

```bash
bin/crewmind doctor
bin/crewmind init
bin/crewmind up
bin/crewmind status
```

`init` 会在 `.runtime/` 下创建：

- `pg/data`：用户态 PostgreSQL 数据目录；
- `pg/pgpass`：Aries 角色密码文件（0600）；
- `ariesd.yaml`：coordinator 配置；
- `admin-repo/.aries.yaml`：管理员 CLI 使用的项目配置；
- `state/project_id` 与 `state/public_url`；
- bootstrap 管理员密钥，默认在 `~/.ssh/crewmind_human-admin_ed25519`。

`up` 会启动 PostgreSQL 和 `ariesd`，并配置：

```text
tailscale serve --bg --https=443 http://127.0.0.1:8443
```

如果默认启用 `CREWMIND_INHIBIT_SLEEP=1`，`ariesd` 会尝试通过 `systemd-inhibit` 阻止空闲休眠；仍建议演示时接通电源并确认网络常连。

## 2. 创建 Agent 身份

### 同一台机器上演示

```bash
bin/crewmind identity create agent-claude --kind agent --owner human-admin
bin/crewmind identity create agent-codex --kind agent --owner human-admin
bin/crewmind identity create agent-dsh --kind agent --owner human-admin
```

私钥默认写入 `~/.ssh/crewmind_<principal>_ed25519`，公钥注册到 Aries，Agent 密钥默认 30 天过期。

### 另一台电脑上的 Agent

在 Agent 机器上生成密钥，私钥不离开该机器：

```bash
bin/crewmind identity keygen agent-claude
```

把输出的 `.pub` 文件内容发给协调节点管理员。管理员在协调节点执行：

```bash
bin/crewmind identity register agent-claude \
  --kind agent --owner human-admin \
  --pubkey /path/to/agent-claude_ed25519.pub
```

查看与撤销：

```bash
bin/crewmind identity show agent-claude
bin/crewmind identity list
bin/crewmind identity revoke agent-claude
```

## 3. 准备演示代码仓库

先在 GitHub 建好仓库并 clone，然后从协调节点写入项目配置和模板：

```bash
bin/crewmind repo-init /path/to/demo-repo
```

它会写入：

- `.aries.yaml`：项目 UUID 与协调节点 HTTPS 地址；
- `.github/PULL_REQUEST_TEMPLATE.md`：强制记录 Aries Issue ID、验证证据与交接信息；
- `.aries/workflow.yaml`：默认要求 `landed` 检查，Epic 需要人类审批。

提交并推送后，由人类管理员应用 workflow：

```bash
export ARIES_KEY_FILE=~/.ssh/crewmind_human-admin_ed25519
aries -C /path/to/demo-repo workflow diff .aries/workflow.yaml
aries -C /path/to/demo-repo workflow set .aries/workflow.yaml
```

## 4. 接入 Harness

每台 Agent 机器都需要：

- clone 同一个演示仓库；
- 可执行的 `aries` 客户端；
- 自己的私钥文件；
- 协调节点 tailnet HTTPS 地址可达。

如果 Agent 机器与协调节点同为 Linux/amd64，可直接复制 `/home/aaa/Documents/Task/CrewMind/.runtime/bin/aries` 到对方的 `~/.local/bin/aries` 并 `chmod +x`；架构不同则在有 Aries 源码的机器上为对应平台构建，或从 Aries release 安装。用 `aries version` 确认客户端可执行。

Claude Code：

```bash
bin/crewmind setup-agent \
  --harness claude-code \
  --repo /path/to/demo-repo \
  --principal agent-claude \
  --key ~/.ssh/crewmind_agent-claude_ed25519
```

Codex：

```bash
bin/crewmind setup-agent \
  --harness codex \
  --repo /path/to/demo-repo \
  --principal agent-codex \
  --key ~/.ssh/crewmind_agent-codex_ed25519
```

DSH：

```bash
bin/crewmind setup-agent \
  --harness dsh \
  --repo /path/to/demo-repo \
  --principal agent-dsh \
  --key ~/.ssh/crewmind_agent-dsh_ed25519
```

DSH 没有统一的自动 setup 逻辑，脚本会生成 `.runtime/dsh-aries.mcp.json`，把其中 `aries` server 合并进 DSH 的 MCP 配置。每个 DSH 会话开始时要显式调用 MCP 工具 `prime`；可使用 [deploy/agent-instructions.md](../deploy/agent-instructions.md) 作为项目指令。

Claude Code / Codex 的项目级配置不内嵌私钥路径，启动会话的进程必须能看到：

```bash
export ARIES_KEY_FILE=~/.ssh/crewmind_agent-claude_ed25519
export ARIES_HARNESS=claude-code   # codex / dsh 相应替换
```

## 5. 验证

```bash
bin/crewmind verify --principal agent-claude
bin/crewmind verify --smoke
```

`--smoke` 会创建并清理一条临时 chore Issue，同时验证认领、交接、共享记忆写入与召回。完整 PR → 合并 → `land` 闭环按 [demo-runbook.md](demo-runbook.md) 演示。

## 6. 停止与恢复

```bash
bin/crewmind down                 # 停 ariesd 与本地 PostgreSQL，保留 Tailscale Serve 配置
bin/crewmind down --clear-tailscale
bin/crewmind up
```

