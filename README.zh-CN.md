<div align="center">

<img src="assets/banner.svg" alt="AGY-run — 面向 Antigravity / Claude Code / Kiro / Codex 的配额感知多 CLI 桥接工具" width="100%">

<p>
  <a href="README.md">English</a> · <b>简体中文</b>
</p>

<p>
  <a href="https://github.com/eesyfep/AGY-run/actions/workflows/ci.yml"><img src="https://github.com/eesyfep/AGY-run/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-%3E%3D3.10-3776AB?logo=python&logoColor=white" alt="Python >= 3.10">
  <img src="https://img.shields.io/badge/dependencies-zero-2ea44f" alt="零依赖">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-6f42c1" alt="跨平台">
  <img src="https://img.shields.io/badge/MCP-compatible-ff6f00" alt="MCP 兼容">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT 许可证"></a>
</p>

<p><b>让你的 AI 编程 CLI 互相调用——并且在账号配额耗尽时自动切号、无缝续跑。</b></p>

</div>

---

**AGY-run** 是一个零第三方依赖的 Python 工具集（纯 Python ≥ 3.10 标准库）：它通过防套娃 stdio MCP Server
打通你已经订阅的官方 CLI——**Antigravity（`agy`）**、**Claude Code（`claude`）**、**Kiro（`kiro-cli`）**
与 **Codex（`codex`）**——同时为 `agy` 提供**配额感知的自动切号运行器**。遇到 HTTP 429 或"配额耗尽"时，
AGY-run 通过 [`agy-swap`](https://github.com/aklkbqx/agy-swap) 自动切换到同一模型族的下一个账号，并用
`--conversation` **续跑同一个会话**。

高并发场景下的核心保障：本机上的**所有 `agy-mcp` 服务与所有后台 `agy-run` worker 共用同一把跨进程互斥锁
和同一个按模型族单调递增的切号序号（`family_seqs`）**。4 个并发 worker 同时撞上 429，只会触发 **1 次**切号
而不是连跳 4 个号；同时遇到连续空号也不会被固定冷却卡死。

## 目录

- [为什么需要 AGY-run](#为什么需要-agy-run)
- [功能特性](#功能特性)
- [工作原理](#工作原理)
- [安装](#安装)
- [快速上手](#快速上手)
- [`agy-run`：自动切号运行器](#agy-run自动切号运行器)
- [MCP Server](#mcp-server)
- [防套娃宿主配置](#防套娃宿主配置)
- [单写者（Single Writer）协作原则](#单写者single-writer协作原则)
- [环境变量速查](#环境变量速查)
- [与 agy-swap 联动](#与-agy-swap-联动)
- [方案对比](#方案对比)
- [开发与测试](#开发与测试)
- [常见问题](#常见问题)
- [致谢](#致谢)
- [许可证](#许可证)

## 为什么需要 AGY-run

| 痛点 | AGY-run 的做法 |
| --- | --- |
| 各个编程 CLI 彼此孤立，想在 Antigravity、Claude Code、Kiro、Codex 之间交叉审查只能手动复制粘贴。 | 将 `agy`、`claude`、`kiro-cli` 封装为 stdio **MCP Server**（`ask_agy`、`ask_claude`、`ask_kiro`），并与 `codex mcp-server` 无缝配合。 |
| 长时间运行的 `agy` 任务半夜报 `429 RESOURCE_EXHAUSTED` 直接中断。 | `agy-run` 与 `agy-mcp` 精准识别真实配额错误，按**模型族**自动切号，并**续跑原会话**而非从头重来。 |
| 多个并发 worker 同时撞 429，各自切号，瞬间把整个账号池跳光。 | **跨进程文件锁** + 按模型族单调递增的 `family_seqs` 计数器，把并发失败合并为**一次切号**。 |
| API 反代脆弱、需要从官方客户端抠 Token，还引入第三方依赖风险。 | **不走反代，不碰 Token。** AGY-run 只以子进程方式调用官方 CLI，完全沿用本机登录态。 |
| Windows 上的 `.cmd` / `.bat` 包装脚本容易触发 *BatBadBut* 类参数注入漏洞。 | 安装后在 Windows 直接生成**原生 `.exe` 启动器**；对 `claude.cmd` 等 npm 包装脚本自动改写为 `node <cli.js>` 直调，全程不经 `cmd.exe`。 |
| Agent 调 Agent 再调 Agent……无限递归套娃。 | 每个宿主只注册*其他* CLI；被委派方默认**只读**，Claude 子进程默认**禁用所有子 MCP**。 |

## 功能特性

- 🔒 **共享跨进程互斥锁**：Windows 使用 `msvcrt.LK_NBLCK` 字节区间锁，macOS/Linux 使用 `fcntl.flock`；`agy-mcp` 与任意数量的后台 `agy-run` worker 共用同一把锁。
- 🔢 **基于 `family_seqs` 的因果去重**：每次尝试前对所属模型族的单调序号拍快照；若失败时序号已经前进，说明已有其他进程完成切号，直接复用新号重试。
- 🧭 **按模型族隔离切号**：根据 `--model` 自动推断 `claude` / `gemini` / `gpt` / `argon` 族（也可用 `--family` 强制指定），各族完全隔离、互不干扰。
- ⏱️ **免疫墙钟回拨的防抖**：两次真实切号之间仅保留有上限的短暂防抖（默认 5 秒），不受系统时间跳变影响，也绝不是会卡死连续空号的固定冷却期。
- 🎯 **精准 429 与配额识别**：只扫描错误通道（stderr、JSON `error` 字段或失败响应正文），搭配带边界正则，时间戳、端口号、行号里的 `429` 绝不误触发切号。
- ♻️ **智能续跑**：持久跟踪 `active_conv_id`；已有实质进展（`num_turns > 0`）则用 `--conversation` + 续跑提示词接续，首轮瞬时 429 则保留原始提示词重放。
- 🗂️ **双运行模式**：面向批量并发 worker 的*归档模式*（`--out` / `--err` + `.attemptN` 快照留存）与直接替代 `agy` 的*透明直通模式*。
- 📄 **`--prompt-file` 与管道 stdin 复放**：从 UTF-8 文件注入超长提示词，绕开 Windows 命令行长度限制；管道 stdin 缓存一次并在重试时复放，且不会因空闲非交互管道阻塞。
- 🧹 **进程树清理与原子写入**：超时与 Ctrl+C 清理整棵子进程树（Windows `taskkill /T /F`，Unix 进程组 `SIGKILL`）；状态文件与 `--out` 使用 `fsync` + `os.replace` 及 Windows 退避重试原子落盘。
- 🪶 **零运行时依赖**：纯 Python ≥ 3.10 标准库，无任何第三方包。

## 工作原理

### 多宿主防套娃拓扑

<p align="center">
  <img src="assets/architecture.svg" alt="AGY-run 架构：宿主、MCP 桥接与共享切号守卫" width="94%">
</p>

```mermaid
flowchart LR
    subgraph Hosts["MCP 宿主（唯一写者在这里）"]
        AG["Antigravity"]
        CC["Claude Code"]
        CX["Codex"]
    end

    subgraph Bridges["AGY-run stdio MCP Server（默认只读）"]
        AM["agy-mcp: ask_agy"]
        CM["claude-cli-mcp: ask_claude"]
        KM["kiro-cli-mcp: ask_kiro"]
    end

    subgraph Workers["并发后台任务"]
        W1["agy-run worker 1"]
        W2["agy-run worker 2"]
        WN["agy-run worker N"]
    end

    subgraph CLIs["官方 CLI（沿用本机订阅登录态）"]
        AGY["agy"]
        CL["claude"]
        KR["kiro-cli"]
    end

    AG -->|"注册"| CM
    AG -->|"注册"| KM
    CC -->|"注册"| AM
    CC -->|"注册"| KM
    CX -->|"注册"| AM
    CX -->|"注册"| CM

    AM --> AGY
    CM -->|"disable_mcp=true"| CL
    KM -->|"只读工具白名单"| KR
    W1 --> AGY
    W2 --> AGY
    WN --> AGY

    AM -.->|"429 / 配额"| G
    W1 -.->|"429 / 配额"| G
    W2 -.->|"429 / 配额"| G
    WN -.->|"429 / 配额"| G

    G[("swap_guard：swap.lock + family_seqs")] -->|"agy-swap next --family"| SW["agy-swap"]
```

宿主绝不注册指向自己的桥（Antigravity 不加载 `agy-mcp`，Claude Code 不加载 `claude-cli-mcp`），
且 `claude-cli-mcp` 默认以 `--strict-mcp-config --mcp-config '{"mcpServers":{}}'` 启动子进程——
既杜绝递归互调，又避免子进程加载外部 MCP Schema 导致 Prompt Cache 膨胀。

### 跨进程互斥切号时序

当 4 个并发 `gemini` 族 worker 几乎同时命中 HTTP 429 时：

```mermaid
sequenceDiagram
    autonumber
    participant W1 as Worker 1
    participant W2 as Worker 2
    participant W3 as Worker 3
    participant W4 as Worker 4
    participant L as swap.lock
    participant S as last_swap.json (family_seqs)
    participant X as agy-swap

    Note over W1,W4: 每次尝试前先拍快照 family_seqs.gemini = 7
    W1->>L: 获取锁（非阻塞轮询）
    W2-->>L: 被占用，等待
    W3-->>L: 被占用，等待
    W4-->>L: 被占用，等待
    W1->>S: 读取 gemini = 7（等于快照）
    W1->>X: agy-swap next --family gemini
    X-->>W1: 已切换到账号 B
    W1->>S: 原子写入 gemini = 8
    W1->>L: 释放锁
    W2->>L: 获取锁
    W2->>S: 读取 gemini = 8 大于快照 7
    Note right of W2: reused_recent_swap，跳过切号
    W2->>L: 释放锁
    W3->>S: 8 大于 7，复用
    W4->>S: 8 大于 7，复用
    Note over W1,W4: 结果：只切 1 次号而不是 4 次，全部 worker 用 --conversation 续跑
    Note over W1,W4: 若账号 B 也是空号，下次 429 快照为 8、读到 8，立即再切下一个号
```

由于切号协调比较的是按模型族单调递增的因果序号（`cur_fam_seq > snap_fam_seq`），而非写死的冷却时间窗口：

- **消除惊群效应**：N 个并发 worker 在同一个耗尽账号上失败，只会触发 **1 次**真实切号。
- **连续空号不卡死**：如果切到的新账号同样额度见底，下一次尝试拍到的快照已是 `8`，进锁后看到 `cur == snap`，立即继续切下一个号（仅受有上限的 5 秒防抖保护，且免疫墙钟回拨）。
- **模型族严格隔离**：`gemini` 族切号绝不会干扰或错误满足 `claude`、`gpt`、`argon` 族的 worker。

更深入的锁语义、状态文件格式、错误面提取与续跑细节，请参阅 [docs/architecture.md](docs/architecture.md)。

## 安装

环境要求：**Python 3.10+** 以及你想桥接的官方 CLI（`agy`、`claude`、`kiro-cli`，可选 `codex`）。
自动切号另需安装 [`agy-swap`](https://github.com/aklkbqx/agy-swap)。

```bash
# 推荐：使用 uv 隔离安装为全局命令
uv tool install git+https://github.com/eesyfep/AGY-run.git

# 或使用 pipx
pipx install git+https://github.com/eesyfep/AGY-run.git

# 或直接使用 pip
pip install git+https://github.com/eesyfep/AGY-run.git
```

安装后会在 `PATH` 注册 4 个命令（`python -m agy_run` 等价于 `agy-run`）：

| 命令 | 模块入口 | 作用 |
| --- | --- | --- |
| `agy-run` | `agy_run.cli:main` | `agy` 的配额感知自动切号包装器（归档模式 + 透明直通模式） |
| `agy-mcp` | `agy_run.agy_mcp:main` | 将 Antigravity CLI 暴露为 `ask_agy` 的 stdio MCP Server |
| `claude-cli-mcp` | `agy_run.claude_mcp:main` | 将 Claude Code CLI 暴露为 `ask_claude` 的 stdio MCP Server |
| `kiro-cli-mcp` | `agy_run.kiro_mcp:main` | 将 Kiro CLI 暴露为 `ask_kiro` 的 stdio MCP Server |

> [!TIP]
> **Windows 原生 `.exe` 与 BatBadBut 防护：** `uv` / `pip` 会在 Windows 上为上述 4 个入口生成**原生 `.exe`
> 启动器**，MCP 宿主直接拉起它们，链路中没有 `cmd.exe` 和 `.cmd` / `.bat` 包装脚本。同时，
> `discovery.py` 在探测 `claude.cmd` 等 npm 包装脚本时，会优先使用原生二进制，若仅命中 `.cmd` 则自动改写为
> `[node, <package>/cli.js]` 直调，从根源规避 *BatBadBut* 类批处理参数转义风险。

## 快速上手

```bash
# 1. 验证安装
agy-run --version
agy-run --help

# 2. 直接替代 agy 使用——遇到配额错误自动切号并续跑
agy-run --model gemini-4-neon-high --output-format json -p "总结这个仓库的架构"

# 3. 在宿主中注册 MCP Server（见下方防套娃宿主配置），然后直接对话：
#    "用 ask_claude 审查 src/ 里的并发竞态问题。"
```

## `agy-run`：自动切号运行器

`agy-run` **只从参数列表最前面**解析自身包装选项；遇到 `--` 或第一个非包装选项后，后续全部参数原样透传给 `agy`。

### 模式一：归档模式（批量 / 并发 worker）

```bash
agy-run --out runs/task1.json --err runs/task1.err \
        --max-swaps 3 --retry-delay 5 --timeout 1800 \
        --prompt-file prompts/task1.md \
        -- --model gemini-4-neon-high --output-format json --mode plan
```

- 最终 stdout 原子写入 `--out`；包装器日志与子进程 stderr 写入 `--err`。
- 每次尝试都会留存 `<out>.attemptN.json` 与 `<err>.attemptN.err` 快照，方便事后复盘。
- 结束时打印一行摘要：`agy-run done: attempts=2 swaps=1 rc=0 status=SUCCESS`。

### 模式二：透明直通模式（直接替代 `agy`）

```bash
agy-run --model gemini-4-neon-high --output-format json -p "你的任务"
```

stdout / stderr 与退出码行为与 `agy` 一致，额外获得透明自动切号与续跑能力。

### 运行器选项

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--out <file>` | – | 归档模式：最终 stdout 原子写入此文件（同时保留 `.attemptN.json` 快照）。 |
| `--err <file>` | – | 归档模式：包装器日志与子进程 stderr 写入此文件（启动时清空，保留 `.attemptN.err`）。 |
| `--max-swaps <n>` | `3` | 本次运行最多自动切号次数（`0` 表示禁用切号）。 |
| `--retry-delay <s>` | `5` | 切号成功后到重试前的等待秒数。 |
| `--timeout <s>` | `0`（不限） | 覆盖所有尝试与切号的总超时预算（秒）。 |
| `--prompt-file <file>` | – | 从 UTF-8 文件读取超长提示词并注入 `-p`，绕开命令行长度限制。 |
| `--family <name>` | 自动推断 | 强制指定 `agy-swap` 模型族：`claude`、`gemini`、`gpt` 或 `argon`。 |
| `--continue-prompt <text>` | 内置 | 续跑已有进展的会话时使用的自定义续跑提示词。 |
| `--help` / `--version` | – | 输出帮助或版本号并退出 `0`。 |

### 续跑规则与退出码

| 命中配额错误时的状态 | 下一次尝试行为 |
| --- | --- |
| 已返回 `conversation_id` **且** `num_turns > 0` | `--conversation <id>` + 续跑提示词（不再重复复放管道 stdin） |
| 已返回 `conversation_id` 但尚无实质进展 | `--conversation <id>` + **原始**提示词 |
| 没有 `conversation_id` | 原样重放全部参数与管道 stdin |

退出码：`0` 成功 · `1` JSON 报告失败（当 `agy` 退出码为 0） · `2` 包装参数错误 · `124` 总超时 · `127` 未找到 `agy` · `130` Ctrl+C 中断 · 其余透传 `agy` 原生退出码。

## MCP Server

三个 Server 均实现标准 MCP stdio 协议（JSON-RPC 2.0：`initialize`、`ping`、`tools/list`、`tools/call`），
对命令行选项值做严格防注入校验，在响应头中附带 `session_id` 支持多轮续接，并对超长输出做头尾截断（默认 32,000 字符）以保护宿主上下文窗口。

| Server（`command`） | 工具名 | 底层 CLI | 安全默认值 |
| --- | --- | --- | --- |
| `agy-mcp` | `ask_agy` *（始终兼容旧名 `ask_gemini`）* | `agy` | `--mode plan`（只读）、共享 `swap_guard`（单次调用最多自动切号 2 次）、严格 `timeout_s` 总预算 |
| `claude-cli-mcp` | `ask_claude` | `claude` | `--permission-mode plan`、`disable_mcp=true`（`--strict-mcp-config --mcp-config '{"mcpServers":{}}'`） |
| `kiro-cli-mcp` | `ask_kiro` | `kiro-cli` | 只读工具白名单 `fs_read,grep,glob,code,introspect`，支持 `mode="spec"` |

工具参数一览：

| 参数 | 适用工具 | 类型 / 默认值 | 说明 |
| --- | --- | --- | --- |
| `prompt` | 全部 | string，**必填** | 任务描述。建议传工作区路径、文件路径与目标，避免贴整份源码。 |
| `cd` | 全部 | string（当前目录） | 被委派 CLI 的绝对工作目录。 |
| `session_id` | 全部 | string | 传入上次返回的 `session_id` / `conversation_id` 续接多轮上下文。 |
| `read_only` | 全部 | boolean（`true`） | 默认只读；仅在明确授权修改文件时设为 `false`。 |
| `model` | 全部 | string | 底层 CLI 支持的模型别名或完整 ID。 |
| `effort` | 全部 | enum | `low` · `medium` · `high` · `xhigh` · `max` |
| `timeout_s` | 全部 | integer（`300`） | 总超时预算秒数（范围 `5`–`1800`）。 |
| `family` | `ask_agy` | enum | 可选 `agy-swap` 切号模型族覆写：`claude` · `gemini` · `gpt` · `argon`。 |
| `disable_mcp` | `ask_claude` | boolean（`true`） | 屏蔽子 Claude 的外部 MCP 配置，防止递归互调与缓存膨胀。 |
| `mode` | `ask_kiro` | enum | `default` 或 `spec`（Kiro Spec 规划模式）。 |

## 防套娃宿主配置

核心铁律：**每个宿主只挂载*其他* CLI，绝不挂载自己。** 开箱即用的完整配置见 [`examples/`](examples/)。

**Antigravity** —— 挂载 `claude-cli`、`kiro-cli` 与可选 `codex`（[`examples/mcp_config.antigravity.json`](examples/mcp_config.antigravity.json)）：

```json
{
  "mcpServers": {
    "claude-cli": { "command": "claude-cli-mcp", "args": [] },
    "kiro-cli":   { "command": "kiro-cli-mcp",   "args": [] },
    "codex":      { "command": "codex",          "args": ["mcp-server"] }
  }
}
```

**Claude Code** —— 挂载 `agy`、`kiro-cli` 与可选 `codex`（[`examples/mcp_config.claude_code.json`](examples/mcp_config.claude_code.json)）：

```json
{
  "mcpServers": {
    "agy":      { "command": "agy-mcp",      "args": [] },
    "kiro-cli": { "command": "kiro-cli-mcp", "args": [] },
    "codex":    { "command": "codex",        "args": ["mcp-server"] }
  }
}
```

也可直接通过 Claude Code CLI 注册：

```bash
claude mcp add --scope user agy      -- agy-mcp
claude mcp add --scope user kiro-cli -- kiro-cli-mcp
```

**Codex** —— 写入 `~/.codex/config.toml`：

```toml
[mcp_servers.agy]
command = "agy-mcp"

[mcp_servers.claude-cli]
command = "claude-cli-mcp"
```

> [!NOTE]
> 部分桌面 GUI 宿主启动时 `PATH` 较精简。如果直接写命令名提示找不到，请改为 `uv tool dir --bin` 或
> `python -m site --user-base` 输出的绝对路径，例如 `"<UV_TOOL_BIN>/agy-mcp"`。

配套的快捷命令、Skill 与路由规范模板也已收录在 `examples/`：

- [`examples/claude-commands/`](examples/claude-commands/)：`/agy`、`/kiro`、`/codex`、`/xreview`、`/bg-ask`
- [`examples/antigravity-skills/`](examples/antigravity-skills/)：`claude`、`kiro`、`codex`、`xreview`、`bg-ask`
- [`examples/routing-rules.md`](examples/routing-rules.md)：可直接放入宿主指令的多模型路由与单写者规则

## 单写者（Single Writer）协作原则

多 Agent 协作最常见的冲突来自两个 Agent 同时修改同一份文件。AGY-run 默认落实四条护栏：

1. **单一写者**：主宿主 Agent 独自掌握磁盘写入权，审核后统一落地改动。
2. **委派方默认只读**：`ask_agy`（`--mode plan`）、`ask_claude`（`--permission-mode plan`）与 `ask_kiro`（`--trust-tools fs_read,grep,glob,code,introspect`）默认只读，仅以文本返回审查结论、方案或 Patch。
3. **写权限显式授予**：仅在用户明确把独立修改任务端到端委派出去时传 `read_only: false`，严禁多个 Agent 并发修改同一批文件。
4. **阻断嵌套循环**：宿主不注册自身桥接，且 Claude 子会话默认以空 MCP 配置启动。

## 环境变量速查

| 环境变量 | 作用 | 默认值 |
| --- | --- | --- |
| `AGY_EXE` | 显式指定 Antigravity CLI（`agy`）路径或命令名 | 自动探测，回退 `PATH` |
| `AGY_SWAP_EXE` | 显式指定 `agy-swap` 路径或命令名 | 自动探测，回退 `PATH` |
| `CLAUDE_EXE` | 显式指定 Claude Code CLI（`claude`）路径或命令名 | 自动探测，回退 `PATH` |
| `KIRO_EXE` | 显式指定 Kiro CLI（`kiro-cli`）路径或命令名 | 自动探测，回退 `PATH` |
| `NODE_EXE` | 显式指定 Node.js 可执行文件（Windows 改写 npm `.cmd` 时使用） | `PATH` 中的 `node` |
| `AGY_SWAP_GUARD_DIR` | 共享 `swap.lock` 与 `last_swap.json` 的目录 | `~/.gemini/agy-swap/.agy_swap_guard` |
| `AGY_DEFAULT_SWAP_FAMILY` | 无法从 `--model` 推断时的默认切号模型族 | `gemini` |
| `AGY_MCP_LEGACY_ALIAS` | 设为 `1` / `true` 时在 `agy-mcp` 的 `tools/list` 同时暴露旧名 `ask_gemini` | 未设置（直接调用 `ask_gemini` 始终兼容） |

> [!IMPORTANT]
> 显式设置的 `*_EXE` 若无法解析会直接报错，不会静默回退到其他可执行文件。请确保所有需要协同切号的
> MCP Server 与 `agy-run` worker 看到**同一个** `AGY_SWAP_GUARD_DIR`（日常保持默认不设置即可）。

## 与 agy-swap 联动

AGY-run 不存储、不读取、不转发任何账号凭据，切号动作完全委托给
[aklkbqx/agy-swap](https://github.com/aklkbqx/agy-swap)：

1. 按其 README 安装 `agy-swap` 并导入你的账号池。
2. 执行 `agy-swap limits` 检查各账号剩余额度。
3. 通过 `agy-run` 或 `ask_agy` 跑任务。一旦命中配额限制，AGY-run 会在全局互斥锁保护下执行：

   ```bash
   agy-swap next --family <claude|gemini|gpt|argon>
   ```

4. 如果切号失败（所有账号均耗尽或本机未安装 `agy-swap`），AGY-run 会立即止损并清晰报告原因，不会空转死循环。

即使未安装 `agy-swap`，MCP 桥接、归档快照、`--prompt-file` 与总超时控制仍可独立正常使用，只是遇到配额错误时原样返回。

## 方案对比

| 能力维度 | **AGY-run** | 仅单个 `agy-mcp` 桥 | 仅 `agy-swap` | API 反代 |
| --- | :---: | :---: | :---: | :---: |
| 沿用官方 CLI 登录态（零 Token 抓取） | ✅ | ✅ | ✅ | ❌ |
| 多 CLI 通过 MCP 互调（Antigravity ⇄ Claude Code ⇄ Kiro ⇄ Codex） | ✅ | 部分 | ❌ | ❌ |
| 429 / 配额耗尽按模型族自动切号 | ✅ | ❌ | 手动 / 单次调用 | 视实现 |
| 切号后自动 `--conversation` 续跑同一会话 | ✅ | ❌ | ❌ | ❌ |
| N 个并发 worker 合并为 1 次切号（`family_seqs`） | ✅ | ❌ | ❌ | ❌ |
| MCP Server **与** CLI worker 共用同一把跨进程锁 | ✅ | ❌ | ❌ | ❌ |
| 防套娃与单写者安全默认 | ✅ | ❌ | 不适用 | 不适用 |
| 第三方运行时依赖 | **0** | 视实现 | 不适用 | 大量 |

## 开发与测试

```bash
git clone https://github.com/eesyfep/AGY-run.git
cd AGY-run

python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .

python -m unittest discover -s tests -v
```

自动化测试无需外网、无需真实账号，覆盖多进程真实并发互斥锁竞态、单调 `family_seqs` 去重、跨族隔离、
墙钟回拨防护、精准 429 识别与误报排除、参数防注入校验、归档/直通双模式、stdin 复放，以及 3 个 MCP Server
的 stdio `initialize` + `tools/list` 协议握手。GitHub Actions CI 在 Ubuntu、Windows、macOS 上以 Python 3.10 与 3.12 矩阵运行。

欢迎贡献代码与建议，详见 [CONTRIBUTING.md](CONTRIBUTING.md)；安全漏洞请按 [SECURITY.md](SECURITY.md) 私下报告。

## 常见问题

<details>
<summary><b>这是 API 反代吗？会接触我的 Token 吗？</b></summary>

不是。AGY-run 从不读取、存储或代理任何凭据，只以本地子进程调用官方 CLI，沿用它们自身的认证状态；账号轮换交由 `agy-swap` 完成。
</details>

<details>
<summary><b>为什么不直接重试 429，或者加一个固定冷却时间？</b></summary>

在已耗尽的账号上重试只会立刻再失败；若 N 个并发任务各自切号，会瞬间连跳 N 个号。而固定冷却（如 60 秒）在连续遇到两个空号时会白白卡死。
单调 `family_seqs` 同时解决了两个问题：同一批失败合并为一次切号，连续空号则因快照已更新而立刻再切。
</details>

<details>
<summary><b>我代码正常输出里出现 <code>429</code> 会误触发切号吗？</b></summary>

不会。AGY-run 只检查错误通道（stderr、JSON 的 `error` 字段或已判定失败的响应正文），且 429 规则要求带有
`HTTP 429`、`status 429`、`429 Too Many Requests` 等上下文，端口号、时间戳或行号里的 `429` 不会误判。
</details>

<details>
<summary><b>支持 macOS 和 Linux 吗？</b></summary>

完整支持。Windows 使用 `msvcrt.LK_NBLCK` + `taskkill /T /F`，macOS 与 Linux 使用 `fcntl.flock` + 进程组 `SIGKILL`；
可执行文件按各平台常见目录与 `PATH` 自动探测，并均可通过环境变量覆写。
</details>

## 致谢

- [aklkbqx/agy-swap](https://github.com/aklkbqx/agy-swap)：AGY-run 所协调的账号轮换引擎。
- [Model Context Protocol](https://modelcontextprotocol.io/)：多 CLI 桥接所遵循的开放协议。
- Google Antigravity、Anthropic Claude Code、AWS Kiro 与 OpenAI Codex 背后的团队。

AGY-run 是独立社区开源项目，与 Google、Anthropic、Amazon、OpenAI 均无隶属或背书关系。请遵守各服务商的使用条款。

## 许可证

[MIT](LICENSE) © 2026 AGY-run Contributors
