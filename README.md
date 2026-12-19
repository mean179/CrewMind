# CrewMind

用 **Aries** 做任务与项目记忆的协调底座，用 **Tailscale** 连接多台电脑，用 **GitHub** 承载代码事实，把 Claude Code、Codex、DSH 等异构 Agent 编排成一个轻量、可审核的协作团队。

```text
各种 Agent 会话（Claude Code / Codex / DSH）
        │  MCP: prime / start / handoff / remember
        ▼
Tailscale HTTPS :443 ──► ariesd serve ──► 本地 PostgreSQL
        │
        └──► 各机器独立 clone GitHub ──► 分支 / PR ──► 人类合并 ──► aries land

人类 / 成员机浏览器
        ▼
Tailscale HTTPS :9443 ──► 发布工作台 BFF ──只读──► Aries
                                  └──► 兼容测试、组件、发布候选（workbench.json）
```

## 初版包含什么

- **协调节点部署**：用户态本地 PostgreSQL、受限数据库角色、`ariesd serve`、Tailscale Serve HTTPS 代理、一键启停与状态检查。
- **内置 Aries 源码**：完整的 Aries 0.12.0 源码位于 `third_party/aries/`，不依赖外部源码目录。
- **独立身份**：每个 Agent 实例一把密钥和一个 Aries principal；人类、Agent、CI service 的权限边界由 Aries 原生模型约束。
- **Harness 接入**：Claude Code / Codex 用 `aries setup`；DSH 自动合并现有 profile，已有未标记配置时拒绝覆盖。
- **协作工作流**：拆任务 prompt、Agent 工作协议、PR 模板、Aries workflow、`Aries: <id>` 提交 trailer 约定。
- **发布工作台**：协调机 BFF 之上的单文件页面，实时投影 Agent、任务、人类 gate、兼容测试和发布建议。
- **验证与演示**：预检脚本、端到端演示 runbook、共享记忆与跨 Agent 交接场景。

初版不引入通用 Web 框架、自研队列/记忆库或跨机进程唤醒。发布工作台只增加一个由 `crewmind up/down` 管理的协调机 BFF，不提供任意 Aries 命令代理。

## 简化命令版使用教程（第二版）

这是推荐的日常使用流程。协调节点负责 Aries 服务、身份签发和任务状态；每台成员机只持有自己的私钥；GitHub 继续负责分支、PR 和合并事实。

### 快速总览

完整演示只需要下面四类入口：

```text
协调机：初始化 Aries → 初始化发布工作台 → invite 一个 Agent
成员机：join 邀请 → 重启 Harness → 会话先 prime
人类：  request 录入需求 → plan 拆分 → review/approve
Agent： prime → start → 实现 → PR → 人类合并 → land
```

对应的最短命令顺序：

```bash
# 1. 协调机：初始化并启动
bin/crewmind doctor
bin/crewmind build
bin/crewmind init
bin/crewmind up
bin/crewmind repo-init /path/to/demo-repo
bin/crewmind web-init --repo /path/to/demo-repo
bin/crewmind web start

# 2. 协调机：为成员机创建一次性邀请
bin/crewmind invite --harness dsh --principal agent-dsh-member

# 3. 成员机：兑换邀请并自动配置
bin/crewmind join '<邀请URL>' --repo /path/to/demo-repo

# 4. 人类终端：录入、拆解、审核和批准需求
export ARIES_KEY_FILE=~/.ssh/crewmind_human-admin_ed25519
bin/crewmind request "实现 GitHub OAuth 登录" --repo /path/to/demo-repo
bin/crewmind plan cm-xxxxxxxx --repo /path/to/demo-repo --planner codex --planner-key ~/.ssh/crewmind_agent-codex_ed25519
bin/crewmind review cm-xxxxxxxx --repo /path/to/demo-repo
```

演示期间在浏览器打开协调机的 `9443` 地址查看实时状态。下面各节解释每一步做了什么以及失败时如何排查。

### 1. 初始化协调节点

协调节点需要 PostgreSQL 16+、Go 1.27、Python 3.10+、Git、Tailscale、OpenSSH 和 curl，并启用 Tailscale 的 MagicDNS 与 HTTPS Certificates。

```bash
git clone https://github.com/mean179/CrewMind.git
cd CrewMind
cp .env.example .env

bin/crewmind doctor
bin/crewmind build
bin/crewmind init
bin/crewmind up
bin/crewmind status
```

准备一个 GitHub 演示仓库，并让协调节点连接它：

```bash
bin/crewmind repo-init /path/to/demo-repo

cd /path/to/demo-repo
git add .aries.yaml .aries/workflow.yaml .github/PULL_REQUEST_TEMPLATE.md
git commit -m "chore: connect repository to CrewMind"
git push

export ARIES_KEY_FILE=~/.ssh/crewmind_human-admin_ed25519
/path/to/CrewMind/.runtime/bin/aries -C /path/to/demo-repo workflow diff .aries/workflow.yaml
/path/to/CrewMind/.runtime/bin/aries -C /path/to/demo-repo workflow set .aries/workflow.yaml
```

这里最关键的是上线 `.aries/workflow.yaml` 中的 `epic.approve`。它会让人类审核前的新需求和子任务保持 held，Agent 无法提前认领。

### 2. 用邀请接入成员机

成员机需要：

1. 能访问协调节点的 Tailscale HTTPS 地址；
2. 已安装对应的 Claude Code、Codex 或 DSH；
3. 已 clone CrewMind 和同一个项目仓库，并准备好 `aries` 客户端。

在协调节点为**一个 Agent 实例**启动邀请：

```bash
cd /path/to/CrewMind
bin/crewmind invite --harness dsh --principal agent-dsh-member
```

终端会输出一个类似下面的地址，并保持等待：

```text
https://<coordinator>.<tailnet>.ts.net:8543/invite/<one-time-token>
```

`invite` 只在前台运行一次性兑换服务，并临时通过 Tailscale Serve 的 `8543` 端口提供 HTTPS。兑换成功、过期或按 `Ctrl-C` 后临时服务退出，不留下常驻进程。邀请默认 10 分钟有效，只能注册指定的 principal、Owner 和 Harness。

在成员机执行：

```bash
cd /path/to/CrewMind
bin/crewmind join '<协调节点输出的完整邀请URL>' --repo /path/to/demo-repo
```

`join` 会依次完成：

1. 验证邀请中的目标项目、principal 和 Harness；
2. 在本机生成 Ed25519 密钥，只向协调节点提交公钥；
3. 等待协调节点创建 Agent principal、项目成员关系和限时公钥；
4. 写入或校验仓库 `.aries.yaml`；
5. 写入对应 Harness 的 MCP 配置；
6. 使用新身份运行 `whoami`、`ready` 后退出。

私钥默认位于 `~/.ssh/crewmind_<principal>_ed25519`，不会发送给协调节点。需要指定位置时使用 `--key PATH`。

各 Harness 的行为：

- **Codex** 自动执行 `aries setup codex --write`；
- **Claude Code** 自动执行 `aries setup claude-code --write`；
- **DSH** 向 `~/.dsh/profiles/*/cordis.patch.yml` 合并带 CrewMind 标记的 `mcp-aries` 块。

DSH 如果已经存在手工写入、没有 CrewMind 标记的 `mcp-aries`，`join` 会在兑换邀请前拒绝，避免把新身份误写成旧身份。处理这个旧配置后重新启动邀请即可，也可以先让 DSH 启动一次以生成 profile。

完成后重启 Harness。新会话的第一个 Aries 动作应是 MCP `prime`，用于获取当前任务、交接、收件箱和项目记忆。

可以在成员机只读验证：

```bash
ARIES_KEY_FILE=~/.ssh/crewmind_agent-dsh-member_ed25519 /path/to/CrewMind/.runtime/bin/aries -C /path/to/demo-repo whoami

ARIES_KEY_FILE=~/.ssh/crewmind_agent-dsh-member_ed25519 /path/to/CrewMind/.runtime/bin/aries -C /path/to/demo-repo ready -n 3
```

### 3. 录入需求

人类在自己的终端使用人类密钥执行：

```bash
export ARIES_KEY_FILE=~/.ssh/crewmind_human-admin_ed25519

bin/crewmind request "实现 GitHub OAuth 登录" --body "使用 GitHub OAuth 登录现有 Web 应用，并保护登录后的页面。" --repo /path/to/demo-repo
```

命令会：

1. 创建一个类型为 `epic` 的顶层需求；
2. 保存原始需求正文；
3. 添加 `requirement`、`needs-plan` 标签；
4. 创建或复用人类审批 gate；
5. 输出需求 ID，例如 `cm-xxxxxxxx`。

此时需求及其未来子任务都处于 held，Agent 无法认领。可以先检查命令将做什么：

```bash
bin/crewmind request "新需求标题" --repo /path/to/demo-repo --dry-run
```

### 4. 生成拆解任务方案

`plan` 会读取顶层需求，并生成包含当前 Issue ID、仓库路径和 Aries MCP 规则的 Planner prompt。最小用法：

```bash
bin/crewmind plan cm-xxxxxxxx --repo /path/to/demo-repo
```

这不会自动启动模型，而是打印 prompt 文件位置和后续命令，便于把内容粘贴到已经打开的 Harness 会话：

```bash
bin/crewmind plan cm-xxxxxxxx --repo /path/to/demo-repo --print-prompt
```

也可以直接启动无界面 Planner。命令必须在同时持有 Planner Harness、Agent 私钥和项目 clone 的机器上运行：

```bash
bin/crewmind plan cm-xxxxxxxx --repo /path/to/demo-repo --planner dsh --planner-key ~/.ssh/crewmind_agent-dsh-member_ed25519
```

`--planner` 支持 `codex`、`claude-code` 和 `dsh`。Planner 的 Agent 密钥必须通过 `--planner-key` 或 `CREWMIND_PLANNER_KEY` 提供；人类用来读取需求的密钥不会传给模型。

Planner 只通过 Aries MCP 创建可认领子任务、依赖、验收项、标签和优先级，不写实现代码、不认领任务，也不能通过人类 gate。任务拆分通常会包含 3–7 个可在一个或两个会话内完成的子任务。

需要修改已生成的方案时，可附加人类意见：

```bash
bin/crewmind plan cm-xxxxxxxx --repo /path/to/demo-repo --feedback "把后端认证和前端页面拆成两个独立任务"
```

### 5. 审核并批准方案

打开交互式审核：

```bash
bin/crewmind review cm-xxxxxxxx --repo /path/to/demo-repo
```

界面会显示需求正文、审批 gate、子任务、依赖、认领状态和验收项摘要。可用操作：

| 操作 | 行为 |
|---|---|
| `a` | 校验方案并通过 Aries 原生 human gate，释放可认领任务 |
| `e` | 修改任务的标题、优先级、正文或验收项 |
| `n` | 增加一个子任务 |
| `d` | 增加或删除任务阻塞依赖 |
| `x` | 在审核阶段关闭不需要的任务 |
| `r` | 根据修改意见生成 Planner 修订 prompt |
| `q` | 退出，保持未批准状态 |

只读检查和自动化批准：

```bash
bin/crewmind review cm-xxxxxxxx --summary --repo /path/to/demo-repo
bin/crewmind approve cm-xxxxxxxx --dry-run --repo /path/to/demo-repo
bin/crewmind approve cm-xxxxxxxx --repo /path/to/demo-repo
```

批准前程序会检查：

- 至少有一个开放子任务；
- 每个开放子任务都有验收项；
- 子任务没有在方案批准前被认领；
- 存在可识别的待审批 human gate。

批准动作最终调用 Aries `gate pass`。它只能由有权限的人类 principal 在自己的终端完成；Agent 即使持有工具调用能力，也会被 Aries 拒绝。默认审批人为 `@admins`；如果需求由普通成员创建并需要指定审批人，可在 `request` 时使用 `--approver <person>`。

### 6. Agent 认领、实现和 PR 落地

批准后，子任务按其依赖关系进入 ready。每个 Agent 会话按以下顺序工作：

```text
prime → ready → start → 实现 → handoff/remember → PR → 人类合并 → land
```

通过 Harness 的 Aries MCP 调用：

1. `prime`：启动时读取任务、交接、收件箱和记忆；
2. `ready`：查看当前可认领任务；
3. `start`：认领任务并获得带租约的 claim；
4. `remember` / `recall`：记录和复用项目约束、决策原因与踩坑；
5. `handoff`：遇到阻塞或需要换人时显式交接；完成实现后使用 `handoff(state=done)`。

Agent 在已认领任务下创建分支、提交、推送并创建 PR。提交和 PR 都要关联 Aries Issue ID：

```bash
git commit --trailer "Aries: cm-xxxxxxxx" -m "feat: describe the change"
```

人类审核并合并 PR，然后更新默认分支并上报落地：

```bash
git switch main
git pull
aries -C /path/to/demo-repo land
```

`land` 根据提交中的 Aries trailer 上报 landed 检查。检查通过且验收项结清后，Aries 会自动关闭 Issue；状态随之变成 closed/landed。

### 7. 观察状态和排查

```bash
export ARIES_KEY_FILE=~/.ssh/crewmind_human-admin_ed25519

# 只读实时看板
aries -C /path/to/demo-repo tui

# 查看当前任务、认领者和租约
aries -C /path/to/demo-repo show cm-xxxxxxxx

# 查看各 Agent 会话和最近活动
aries -C /path/to/demo-repo who

# 协调节点健康检查
bin/crewmind status
bin/crewmind verify

# 不依赖协调节点的语法、单元和集成测试
bin/crewmind test
```

`who` 显示的是 Aries 会话活动和任务持有情况，不是成员机的 CPU 或操作系统状态。成员机只要向协调节点发出请求，其 principal、Harness、session 和最近活动就能被本地观察。

### 8. 发布工作台与 Web BFF

发布工作台是协调机托管的单文件页面，默认使用独立 HTTPS 端口 `9443`。浏览器只连接 BFF，不直接连接 `ariesd`，也拿不到任何 Aries 私钥。

初始化并启动：

```bash
bin/crewmind web-init --repo /path/to/demo-repo
bin/crewmind web start
bin/crewmind web status
```

`web-init` 会创建一个 Owner 为管理员的 `crewmind-web-reader` **service principal**，并生成本机密钥 `~/.ssh/crewmind_crewmind-web-reader_ed25519`。该身份只用于 BFF 只读查询 Aries，不能通过人类 gate。

启动后访问：

```text
https://<coordinator>.<tailnet>.ts.net:9443/
```

成员机浏览器直接访问同一个协调机地址，不在成员机上启动 Web 后端。当前单向 Tailscale 共享已经支持这种成员机到协调机的出站访问。

页面提供以下区域：

- **今日待办与人类动作**：合并 Aries 待审批 gate、等待落地的任务和本机个人待办，并给出可复制的终端命令。
- **Agent 协作状态**：显示 principal、Harness、session、最近活动和当前持有的任务。
- **兼容测试**：只统计当前发布候选，记录机型、浏览器、分辨率、通过率、阻塞缺陷、commit、测试人和证据链接。
- **需求看板**：只读展示 Aries 的任务、认领、租约、依赖、验收和 gate；阶段由 Aries 状态计算。
- **组件库**：保存组件版本、依赖、使用频次和变更情况。
- **发布建议**：结合 Aries P0/P1 状态和当前候选的兼容测试结果，给出暂缓、有条件或建议上线。
- **数据与备份**：可导出 JSON 快照；连接模式导入时不会覆盖 Aries 任务。

工作台的数据边界：

| 数据 | 事实源 |
|---|---|
| 需求、任务、claim、租约、依赖、验收、gate、交接 | Aries，网页只读 |
| Agent principal、Harness、session、最近活动 | Aries `who`，网页只读 |
| 兼容测试、组件库、当前发布候选 | 协调机 `.runtime/web/workbench.json` |
| 个人待办 | 浏览器 localStorage |
| PR、分支和合并 | GitHub |

页面中的需求看板不会提供推进阶段、删除任务或修改 Aries 字段的按钮。需求审核和批准仍在人类终端执行；网页提供可复制的 `crewmind review`、`aries show`、落地命令。Aries 状态变化通过 `/api/events` 的 SSE 事件推送到页面。

兼容测试和组件表单会在连接模式下通过同源 `PUT /api/workbench` 保存到协调机，并带 revision 检查避免静默覆盖。网页改变发布候选、测试通过率或阻塞缺陷时，只影响工作台自身的发布建议，不会修改 Aries 任务。

如果已经运行过 `bin/crewmind up`，协调节点的 `up`/`down` 会自动启停已初始化的 Web BFF；也可以单独执行：

```bash
bin/crewmind web start
bin/crewmind web stop
bin/crewmind web stop --clear-tailscale
bin/crewmind web serve   # 前台运行，便于开发调试
```

主要后端接口：

- `GET /api/health`：BFF 与 Aries 连接状态；
- `GET /api/snapshot`：页面首次加载和刷新使用的聚合快照；
- `GET /api/events`：SSE 变化通知；
- `PUT /api/workbench`：保存兼容测试、组件库和发布候选；
- `GET /`：工作台静态页面。

当前版本不提供“网页直接通过人类 gate”的接口。这样 Agent、普通 tailnet 用户和浏览器脚本都不能借用 BFF 获得人类审批权。

## 手工部署与排障教程（备用）

这套教程从零开始跑通：**一个协调节点 + 一个 GitHub 演示仓库 + 多个独立 Agent**。下面的协调节点命令面向 CachyOS/Linux；其他机器上的 Agent 只要能运行 `aries` 客户端并使用自己的私钥即可接入，但 CrewMind 的安装与维护脚本目前只在 Linux 上验证过。

### 0. 准备基础环境

协调节点需要 PostgreSQL 16+、Go 1.27、Python 3.10+、Git、Tailscale、OpenSSH 和 curl。CachyOS 可以直接安装：

```bash
sudo pacman -S --needed postgresql go python git tailscale openssh curl jq
sudo tailscale up
sudo tailscale set --operator="$USER"
```

如果准备使用 `gh pr create` 提交 PR，再安装 `github-cli`：

```bash
sudo pacman -S --needed github-cli
```

在 Tailscale 管理控制台确认该 tailnet 已启用 **MagicDNS** 和 **HTTPS Certificates**。Aries 源码已经内置在 `third_party/aries/`；首次构建需要 Go 工具链和模块缓存（或一次联网下载依赖），不需要额外的 `aries-0.12.0` 目录。

### 1. 获取 CrewMind 并配置

```bash
git clone https://github.com/mean179/CrewMind.git
cd CrewMind
cp .env.example .env
```

`.env` 已被 `.gitignore` 忽略，不会提交。绝大多数情况下无需改动；如果无法通过 Tailscale MagicDNS 自动发现节点地址，请设置：

```bash
# .env
CREWMIND_PUBLIC_URL=https://<你的节点名>.<你的tailnet>.ts.net
```

默认配置使用 `third_party/aries/` 源码、本地用户态 PostgreSQL（端口 `55432`）、Aries 代理端口 `8443`，以及 `human-admin` 作为 bootstrap 管理员 principal。

### 2. 初始化并启动协调节点

```bash
bin/crewmind doctor
bin/crewmind build
export PATH="$PWD/.runtime/bin:$PATH"
aries version
bin/crewmind init
bin/crewmind up
bin/crewmind status
```

各命令的作用：

- `doctor`：检查 Go、PostgreSQL、Tailscale、SSH 工具和公共 HTTPS 地址。
- `build`：从仓库内置的 `third_party/aries/` 构建 `.runtime/bin/aries` 和 `.runtime/bin/ariesd`。`init` 在缺少二进制时也会自动执行这一步。
- `init`：创建 `.runtime/pg/` 下的本地 PostgreSQL、受限数据库角色、`.runtime/ariesd.yaml`、Aries 控制库，以及 bootstrap 管理员密钥。
- `up`：启动 PostgreSQL 和 `ariesd`，并配置：

```text
tailscale serve --bg --https=443 http://127.0.0.1:8443
```

- `status`：检查进程、代理、Tailscale 和管理员认证。

新开终端后，重新执行 `export PATH="$PWD/.runtime/bin:$PATH"` 即可直接使用 `aries` 和 `ariesd`；如果不想每次设置，可以把 `.runtime/bin/aries` 软链接到 `~/.local/bin/aries`。

启动后，默认的访问路径是：

```text
https://<tailscale-magicdns-name>  ──►  127.0.0.1:8443 (ariesd proxy mode)
```

管理员密钥默认位于 `~/.ssh/crewmind_human-admin_ed25519`。`CREWMIND_INHIBIT_SLEEP=1` 时，脚本会尝试通过 `systemd-inhibit` 阻止空闲休眠；演示期间仍建议接通电源。

### 3. 准备演示代码仓库

在 GitHub 创建一个代码仓库并 clone 到本机，例如 `/path/to/demo-repo`。然后在协调节点执行：

```bash
bin/crewmind repo-init /path/to/demo-repo
```

它会写入三个文件：

- `.aries.yaml`：指向协调节点和 Aries 项目 UUID。
- `.github/PULL_REQUEST_TEMPLATE.md`：要求填写 Aries Issue ID、验证证据和交接信息。
- `.aries/workflow.yaml`：默认要求 `landed` 检查，并为 Epic 配置人类审批 gate。

提交并推送这些文件：

```bash
cd /path/to/demo-repo
git add .aries.yaml .aries/workflow.yaml .github/PULL_REQUEST_TEMPLATE.md
git commit -m "chore: connect repository to CrewMind"
git push
```

以管理员身份上线 workflow（`ci: ["@admins"]` 允许管理员在合并后上报 `landed`）：

```bash
export ARIES_KEY_FILE=~/.ssh/crewmind_human-admin_ed25519
aries -C /path/to/demo-repo workflow diff .aries/workflow.yaml
aries -C /path/to/demo-repo workflow set .aries/workflow.yaml
```

### 4. 手工创建 Agent 身份（备用）

每个 Claude Code、Codex 或 DSH 实例都应使用独立 principal。若 Agent 与协调节点在同一台机器：

```bash
bin/crewmind identity create agent-claude --kind agent --owner human-admin
bin/crewmind identity create agent-codex  --kind agent --owner human-admin
```

脚本会生成 `~/.ssh/crewmind_<principal>_ed25519`，并把公钥注册到 Aries。Agent 密钥默认 30 天过期。

若 Agent 在另一台机器，私钥不要离开该机器。先在 Agent 机器上 clone CrewMind，再执行：

```bash
cd /path/to/CrewMind
bin/crewmind identity keygen agent-dsh
```

把输出的 `~/.ssh/crewmind_agent-dsh_ed25519.pub` 交给协调节点管理员，再在协调节点注册：

```bash
bin/crewmind identity register agent-dsh --kind agent --owner human-admin --pubkey /path/to/crewmind_agent-dsh_ed25519.pub
```

查看和撤销身份：

```bash
bin/crewmind identity list
bin/crewmind identity show agent-claude
bin/crewmind identity revoke agent-claude
```

### 5. 接入 Harness（手工方式）

在每台 Agent 机器上：

1. clone CrewMind 和同一个演示仓库，例如 `/path/to/CrewMind` 与 `/path/to/demo-repo`。
2. 准备 `aries` 客户端：如果架构相同，可以从协调节点复制 `.runtime/bin/aries` 到 `~/.local/bin/aries`、`chmod +x` 并确认 `~/.local/bin` 在 `PATH` 中；也可以在该机器执行 `bin/crewmind build`，然后把 `/path/to/CrewMind/.runtime/bin` 加入 `PATH`。
3. 使用该机器自己的私钥运行 `setup-agent`。

Claude Code：

```bash
bin/crewmind setup-agent --harness claude-code --repo /path/to/demo-repo --principal agent-claude --key ~/.ssh/crewmind_agent-claude_ed25519
```

Codex：

```bash
bin/crewmind setup-agent --harness codex --repo /path/to/demo-repo --principal agent-codex --key ~/.ssh/crewmind_agent-codex_ed25519
```

DSH：

```bash
bin/crewmind setup-agent --harness dsh --repo /path/to/demo-repo --principal agent-dsh --key ~/.ssh/crewmind_agent-dsh_ed25519
```

Claude Code 和 Codex 会由 `aries setup` 写入项目级 MCP 配置。启动 Harness 的进程需要能看到该 Agent 的私钥路径：

```bash
export ARIES_KEY_FILE=~/.ssh/crewmind_agent-claude_ed25519
export ARIES_HARNESS=claude-code
```

DSH 会由 `setup-agent` 尝试写入现有 profile 的 `cordis.patch.yml`，同时保留 `.runtime/dsh-aries.mcp.json` 作为手工合并备用。如果 profile 中已有未标记的 `mcp-aries`，脚本会跳过自动修改并提示冲突；处理冲突后重启 DSH，并让每个新会话显式调用 Aries MCP 的 `prime` 工具。

在 Agent 仓库中手动验证：

```bash
ARIES_KEY_FILE=~/.ssh/crewmind_agent-dsh_ed25519 aries -C /path/to/demo-repo whoami
ARIES_KEY_FILE=~/.ssh/crewmind_agent-dsh_ed25519 aries -C /path/to/demo-repo ready -n 3
ARIES_KEY_FILE=~/.ssh/crewmind_agent-dsh_ed25519 aries -C /path/to/demo-repo prime
```

### 6. 验证整套环境

回到协调节点运行：

```bash
bin/crewmind verify --principal agent-claude
bin/crewmind verify --smoke
```

`verify --principal` 会验证基础设施、公共 HTTPS 端点和管理员身份，并用独立 Agent 身份执行 `whoami`、`ready` 和 `prime`。`--smoke` 会创建并清理一条临时 chore Issue，验证认领、交接、共享记忆写入和召回。

### 7. 手工协作流程

1. **人类录入需求**：

```bash
ARIES_KEY_FILE=~/.ssh/crewmind_human-admin_ed25519 aries -C /path/to/demo-repo create "实现 CrewMind 端到端演示" -t epic -p 1 --label crewmind --label demo --body "目标：跑通拆任务、认领、交接、共享记忆、PR 落地闭环。"
```

2. **Planner 拆任务**：在 Claude Code / Codex 会话中粘贴 [prompts/split-task-plan.md](prompts/split-task-plan.md)，填入原始需求 ID。Planner 只创建 Epic、子任务、依赖、验收项和人工 gate，不实现代码。

3. **人类审核**：

```bash
ARIES_KEY_FILE=~/.ssh/crewmind_human-admin_ed25519 aries -C /path/to/demo-repo tui
```

在 `aries tui` 中审阅任务拆分，必要时调整；确认计划后通过人工 gate。

4. **Agent 认领工作**：Agent 每个会话先调用 Aries MCP 的 `prime`，再对目标任务调用 `start`。所有实现都在已认领任务下进行。

5. **交接与共享记忆**：遇到阻塞或需要换人时用 `handoff`，写入 `state`、`next` 和分支；可复用事实用 `remember` 写入，后续 Agent 用 `recall` 读取。

6. **提交 PR**：每个提交带上当前任务 ID：

```bash
git commit --trailer "Aries: cm-xxxxxxxx" -m "feat: describe the change"
```

PR 使用 `.github/PULL_REQUEST_TEMPLATE.md`，正文也要写明同一个 Issue ID。代码完成但尚未合并时，Agent 调用 `handoff(state=done)`，不要伪造 `landed`。

7. **人类合并与落地**：维护者审核并合并 PR 后，在默认分支执行：

```bash
git switch main
git pull
ARIES_KEY_FILE=~/.ssh/crewmind_human-admin_ed25519 aries land
```

8. **查看结果**：回到 `aries tui` 查看任务从 ready、in_progress、handoff、awaiting landing 到 closed/landed 的流转。

完整的演示顺序和口播提示见 [docs/demo-runbook.md](docs/demo-runbook.md)。

### 8. 启停与排障

```bash
bin/crewmind status
bin/crewmind down
bin/crewmind down --keep-postgres
bin/crewmind down --clear-tailscale
bin/crewmind up
```

- 日志：`.runtime/logs/ariesd.log`、`.runtime/logs/web.log` 与 `.runtime/logs/postgres.log`。
- 快速检查：`bin/crewmind verify`。
- 详细排障：见 [docs/operations.md](docs/operations.md)。

## 协作流程概览

`人类录入需求 → Planner 拆任务 → 人类审核 → Agent prime/start → 交接与共享记忆 → 提交 PR → 人类合并并运行 aries land → aries tui 展示流转`

完整的演示顺序、命令和口播提示见 [docs/demo-runbook.md](docs/demo-runbook.md)。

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
web/index.html                    发布工作台单文件前端
third_party/aries/               vendored Aries 0.12.0 源码
```

## 当前边界

- DSH 的 profile 结构因版本而异。脚本只改写带 CrewMind 标记的 `mcp-aries` 块，并继续生成独立的 JSON 片段；检测到未标记的同名配置时会拒绝覆盖，需要先人工处理冲突。
- 邀请兑换需要协调节点短暂运行一个前台 Python 服务，并通过临时 Tailscale Serve 端口提供 HTTPS；它会在兑换成功或取消时退出，不是常驻守护进程。
- 发布工作台的 Aries 数据通过只读 `crewmind-web-reader` service principal 获取；兼容测试、组件和发布候选写入协调机 JSON。当前工作台写接口通过同源检查和动作头阻止浏览器跨站写入，但不提供独立用户登录，不能通过 Tailscale Funnel 暴露到公网。
- 初版使用“人类合并后运行 `aries land`”完成落地；GitHub Actions 的 `ci-landed` service principal 留作下一阶段。
- 多机演示依赖同一 tailnet 的 MagicDNS 与 HTTPS 证书；外部 TLS 代理可通过 `CREWMIND_TAILSCALE_SERVE=0` 和 `CREWMIND_PUBLIC_URL` 接入。

## 许可

CrewMind 使用 GNU AGPL v3，见 [LICENSE](LICENSE)。Aries 0.12.0 的原始源码及其 `AGPL-3.0-only` 许可与版权声明完整保留在 [third_party/aries/LICENSE](third_party/aries/LICENSE)，版权归 Ariesworx LLC 及贡献者所有。

