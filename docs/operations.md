# 运维与排障

## 文件与权限

运行状态全部位于 `.runtime/`，已由 `.gitignore` 排除：

| 路径 | 用途 | 权限 |
|---|---|---|
| `.runtime/pg/data` | 用户态 PostgreSQL 数据 | 0700 |
| `.runtime/pg/pgpass` | Aries 数据库角色密码 | 0600 |
| `.runtime/ariesd.yaml` | Aries 协调节点配置 | 0600 |
| `.runtime/auth/authorized_keys` | bootstrap 管理员公钥行 | 0600 |
| `.runtime/state/project_id` | Aries 项目 UUID | 0600 |
| `.runtime/identities/*.env` | 本机身份元数据，不含私钥正文 | 0600 |
| `.runtime/logs/` | PostgreSQL 与 ariesd 日志 | 仅当前用户 |

私钥默认位于 `~/.ssh/crewmind_<principal>_ed25519`，不得提交到 Git。

## 日常命令

```bash
bin/crewmind status
bin/crewmind up
bin/crewmind down
bin/crewmind verify
bin/crewmind identity list
```

`down` 默认保留 Tailscale Serve 配置，避免误删同一节点上的其他服务；需要清理本项目的 HTTPS 代理时使用：

```bash
bin/crewmind down --clear-tailscale
```

## 日志

```bash
tail -f .runtime/logs/ariesd.log
tail -f .runtime/logs/postgres.log
```

## 备份与恢复

停止 Aries 写入前先停 `ariesd`，备份 PostgreSQL：

```bash
bin/crewmind down --keep-postgres
pg_dump "$(grep '^dsn:' .runtime/ariesd.yaml | sed 's/^dsn: *//')" -Fc -f crewmind.dump
```

恢复时创建空库后使用 `pg_restore`。演示环境至少应在演示开始前保留一份 dump。

## 身份轮换与撤销

- 撤销一个 Agent：`bin/crewmind identity revoke agent-claude`。Aries 会禁用它、关闭连接并释放它持有的认领。
- 轮换：在 Agent 机器运行 `bin/crewmind identity keygen agent-claude --key ~/.ssh/crewmind_agent-claude_v2`，管理员注册新公钥；验证新身份后再移除旧 key：

```bash
aries admin key list agent-claude
aries admin key remove <old-fingerprint>
```

- Agent 密钥默认带过期时间（`CREWMIND_AGENT_KEY_EXPIRY=30d`）。到期后连接关闭，需要重新添加。

## 常见问题

### `tailscale serve failed` 或 `permission denied`

给当前用户 operator 权限：

```bash
sudo tailscale set --operator="$USER"
```

### 公网地址不可达或证书错误

确认：

1. `tailscale status` 显示节点在线；
2. Tailscale 管理控制台已启用 MagicDNS 和 HTTPS Certificates；
3. `.runtime/ariesd.yaml` 的 `public_urls` 与各仓库 `.aries.yaml` 的 `server.url` 完全一致（包括端口，若有）。

### Agent 认证失败

在 Agent 仓库中运行：

```bash
ARIES_KEY_FILE=~/.ssh/crewmind_agent-codex_ed25519 aries whoami
ARIES_KEY_FILE=~/.ssh/crewmind_agent-codex_ed25519 aries doctor
```

检查路径是否正确、私钥权限是否为 0600、key 是否已注册以及是否过期：

```bash
aries admin key list agent-codex
```

### `finish` 被拒绝，提示 `landed` 或 acceptance 未完成

这是预期行为。Agent 不应伪造完成：

- 若仍缺验收项，继续补齐，或在 `handoff(state=done)` 中 `ticked` / `waived`；
- 若等待 PR 合并，使用 `handoff(state=done)`，由维护者合并后运行 `aries land`；
- Agent 不能通过 gate 或上报 `landed`。

### `aries land` 跳过了合并提交

检查提交是否在默认分支，并包含标准 trailer：

```bash
git log -1 --format=%B
```

最后一行应为：

```text
Aries: cm-xxxxxxxx
```

如果 GitHub 使用 squash merge，请把 `Aries: <id>` 保留在 PR 描述或 squash commit message 中。

### PostgreSQL 端口冲突或角色错误

默认本地端口是 `55432`，不会占用系统默认的 `5432`。查看：

```bash
pg_isready -h 127.0.0.1 -p 55432
tail -n 50 .runtime/logs/postgres.log
```

Aries 会拒绝 superuser 或带 `CREATEDB`、`CREATEROLE`、`REPLICATION`、`BYPASSRLS` 的角色；`init-postgres.sh` 创建的 `crewmind_aries` 已关闭这些权限。

