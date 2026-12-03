<div align="center">

<img src="assets/banner.svg" alt="AGY-run — 多 CLI 互调与配额感知自动切号运行器" width="100%">

<p>
  <b>简体中文</b> · <a href="README.en.md">English</a>
</p>

<p>
  <a href="https://github.com/eesyfep/AGY-run/actions/workflows/ci.yml"><img src="https://github.com/eesyfep/AGY-run/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-%3E%3D3.10-3776AB?logo=python&logoColor=white" alt="Python >= 3.10">
  <img src="https://img.shields.io/badge/dependencies-zero-2ea44f" alt="零依赖">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-6f42c1" alt="跨平台">
  <img src="https://img.shields.io/badge/MCP-compatible-ff6f00" alt="MCP 兼容">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT 许可证"></a>
</p>

<p><b>不走反代、零第三方依赖：让 Claude Code 直接调度你的 Gemini Ultra / Pro、Kiro、Codex 协同干活，遇 429 自动切号并无缝续跑。</b></p>

<p>
  <a href="#核心功能">核心功能</a> ·
  <a href="#快速上手">3 分钟上手</a> ·
  <a href="#日常用法">怎么用</a> ·
  <a href="#防套娃宿主配置">MCP 配置</a> ·
  <a href="#架构与工作原理">架构原理</a> ·
  <a href="#参数与环境变量速查">速查表</a>
</p>

</div>

---

## 核心功能

很多开发者同时手握 **Claude Pro / Max**、**Google Gemini Ultra / Pro（Antigravity）**、**Kiro**、**Codex**，但各家 CLI 各自为战，或者 Gemini Ultra 额度用不完、任务跑一半撞 `429` 直接中断。**AGY-run** 用纯 Python 标准库把它们串成一套稳健的本地工具链：

| 核心能力 | 解决什么问题 |
| :--- | :--- |
| **1. 无反代多 CLI 互调（MCP）** | 通过标准 stdio MCP 把 `agy`（Gemini 4）、`claude`、`kiro-cli` 暴露为极简工具（`ask_agy` / `ask_claude` / `ask_kiro`），沿用各官方 CLI 本机订阅登录态，**不抓 Token、不经反代**。 |
| **2. 429 / 配额耗尽自动切号续跑** | 搭配 [`agy-swap`](https://github.com/aklkbqx/agy-swap)，遇到真实限流或额度耗尽时自动按模型族切到下一个可用账号，并自动用 `--conversation` **续跑同一个会话**，任务不断流。 |
| **3. 跨进程互斥锁 + 单调因果去重** | `agy-mcp` 与任意数量的后台 `agy-run` worker 共用同一把文件互斥锁与按模型族单调递增的 `family_seqs`。**4 个并发任务同时撞 429 只切 1 次号**，连续遇到空号也不会被死板冷却卡死。 |
| **4. 单写者保护 & 防套娃隔离** | 默认全部只读委派（由主控统一落盘改代码，防多 Agent 互相覆写）；各宿主只挂*其他* CLI，且子 `claude` 默认禁用外挂 MCP，省去数万 Token 缓存浪费。 |
| **5. 零依赖、跨平台原生命令** | 纯 Python ≥ 3.10 标准库，无任何第三方依赖；Windows 下直接生成**原生 `.exe`**（并把 npm `.cmd` 自动改写为 `node <cli.js>`），彻底规避 `.cmd` 批处理参数截断与 *BatBadBut* 风险。 |

---

## 快速上手

### 第 1 步：一行安装

环境要求：**Python ≥ 3.10**，以及你本机已登录的官方 CLI（`agy`、`claude`、`kiro-cli`，可选 `codex`）。如需 429 自动切号，另装 [`agy-swap`](https://github.com/aklkbqx/agy-swap) 即可。

```bash
# 推荐：使用 uv 隔离安装为全局原生命令
uv tool install git+https://github.com/eesyfep/AGY-run.git

# 或使用 pipx / pip
pipx install git+https://github.com/eesyfep/AGY-run.git
# pip install git+https://github.com/eesyfep/AGY-run.git
```

装完即在 `PATH` 中获得 **4 个原生命令**（验证：`agy-run --version`）：

| 命令 | 作用 |
| :--- | :--- |
| `agy-run` | `agy` 自动切号运行器（支持归档留痕模式 + 透明直通模式，也可 `python -m agy_run`） |
| `agy-mcp` | 给 Claude Code / Codex 挂载的 Antigravity CLI MCP Server（工具 `ask_agy`，兼容旧名 `ask_gemini`） |
| `claude-cli-mcp` | 给 Antigravity / Codex 挂载的 Claude Code MCP Server（工具 `ask_claude`） |
| `kiro-cli-mcp` | 给任意宿主挂载的 Kiro CLI MCP Server（工具 `ask_kiro`，支持 `mode="spec"`） |

### 第 2 步：接入你的主控工具（推荐：Claude Code 调度 Gemini Ultra）

一行命令把 `agy`（你的 Gemini Ultra / Pro 额度）和 `kiro-cli` 挂进 Claude Code：

```bash
claude mcp add --scope user agy      -- agy-mcp
claude mcp add --scope user kiro-cli -- kiro-cli-mcp
```

> 若要在 **Antigravity** 或 **Codex** 中反向调度 Claude / Kiro / Codex，直接复制下方[防套娃宿主配置](#防套娃宿主配置)即可。

### 第 3 步：立刻开始使用

#### 场景 A：在 Claude Code 里指挥 Gemini Ultra 干重活（最常用）

重启 Claude Code 后，在对话中直接点名（或把 [`examples/claude-commands/`](examples/claude-commands/) 拷进 `~/.claude/commands/` 使用 `/agy`、`/kiro`、`/xreview`）：

```text
用 ask_agy（model 选 gemini-4-neon-high）只读梳理 src/ 整个模块的数据流并列出潜在并发竞态，给出修复建议，最后由我来落盘修改。
```

* 需要连续追问时，让主控传入上次返回的 `session_id` 即可续接同一会话，无需重读代码库。
* 需要让 Claude 与 Gemini / Codex 同时做交叉审查时，直接并发点名或使用 `/xreview`。

#### 场景 B：命令行 / 后台 Worker 直接跑 `agy-run`（遇 429 自动切号续跑）

**透明直通模式**——把原本的 `agy` 直接换成 `agy-run` 即可：

```bash
agy-run --model gemini-4-neon-high --output-format json -p "总结这个仓库的核心架构"
```

**归档模式**——适合长时间批处理与多并发后台 Worker（自动留存每次尝试快照 `.attemptN.json` / `.attemptN.err`，并支持 `--prompt-file` 突破 Windows 命令行长度限制）：

```bash
agy-run --out runs/task1.json --err runs/task1.err \
        --max-swaps 3 --retry-delay 5 --timeout 1800 \
        --prompt-file prompts/task1.md \
        -- --model gemini-4-neon-high --output-format json --mode plan
```

#### 场景 C：开启多账号池 429 自动切号（配合 `agy-swap`）

AGY-run **不存、不读、不转发任何账号凭据**，切号完全交由 [`aklkbqx/agy-swap`](https://github.com/aklkbqx/agy-swap) 完成：

1. 安装 `agy-swap` 并录入你的 Pro / Ultra 账号池，运行 `agy-swap limits` 确认剩余额度。
2. 正常使用 `agy-run` 或 `ask_agy`；一旦撞 429 / 配额耗尽，AGY-run 自动在全局互斥锁下执行 `agy-swap next --family <claude|gemini|gpt|argon>` 并用 `--conversation` 续跑。
3. 即使未安装 `agy-swap`，全部 MCP 桥接、归档快照、`--prompt-file` 与总超时控制仍可独立正常使用。

---

## 日常用法

### 防套娃宿主配置

核心铁律：**每个宿主只挂载*其他* CLI，绝不挂载自己。** 完整配置与快捷指令模板均已收录在 [`examples/`](examples/)：

| 主控宿主 | 推荐挂载 | 示例文件 |
| :--- | :--- | :--- |
| **Claude Code** | `agy-mcp`、`kiro-cli-mcp`、可选 `codex` | [`examples/mcp_config.claude_code.json`](examples/mcp_config.claude_code.json) |
| **Antigravity** | `claude-cli-mcp`、`kiro-cli-mcp`、可选 `codex` | [`examples/mcp_config.antigravity.json`](examples/mcp_config.antigravity.json) |
| **Codex** | `agy-mcp`、`claude-cli-mcp` | 见下方 TOML |

<details>
<summary><b>展开查看 Antigravity / Claude Code / Codex 完整 JSON & TOML 配置</b></summary>

**Claude Code**（`~/.claude.json`）：

```json
{
  "mcpServers": {
    "agy":      { "command": "agy-mcp",      "args": [] },
    "kiro-cli": { "command": "kiro-cli-mcp", "args": [] },
    "codex":    { "command": "codex",        "args": ["mcp-server"] }
  }
}
```

**Antigravity**（`~/.gemini/config/mcp_config.json`）：

```json
{
  "mcpServers": {
    "claude-cli": { "command": "claude-cli-mcp", "args": [] },
    "kiro-cli":   { "command": "kiro-cli-mcp",   "args": [] },
    "codex":      { "command": "codex",          "args": ["mcp-server"] }
  }
}
```

**Codex**（`~/.codex/config.toml`）：

```toml
[mcp_servers.agy]
command = "agy-mcp"

[mcp_servers.claude-cli]
command = "claude-cli-mcp"
```

> [!NOTE]
> 部分桌面 GUI 宿主启动时 `PATH` 较精简。若提示找不到命令，请改填 `uv tool dir --bin` 输出的绝对路径，例如 `"<UV_TOOL_BIN>/agy-mcp"`。

</details>

配套快捷指令与协作规范模板：
- [`examples/claude-commands/`](examples/claude-commands/)：`/agy`、`/kiro`、`/codex`、`/xreview`、`/bg-ask`
- [`examples/antigravity-skills/`](examples/antigravity-skills/)：`claude`、`kiro`、`codex`、`xreview`、`bg-ask`
- [`examples/routing-rules.md`](examples/routing-rules.md)：可直接放入宿主指令的多模型路由与单写者规范

### 单写者（Single Writer）协作原则

1. **单一写者**：主宿主 Agent 独自掌握磁盘写入权，审阅子模型输出后统一落盘并跑测试。
2. **委派方默认只读**：`ask_agy`（`--mode plan`）、`ask_claude`（`--permission-mode plan`）与 `ask_kiro`（仅放行 `fs_read,grep,glob,code,introspect`）默认只读返回结论或 Diff。
3. **写权限显式授予**：仅在明确把独立改代码任务委派出去时传 `read_only: false`，避免双写冲突。
4. **阻断嵌套套娃**：宿主不注册自身桥接，且子 `claude` 默认使用 `--strict-mcp-config --mcp-config '{"mcpServers":{}}'` 启动。

---

## 架构与工作原理

<p align="center">
  <img src="assets/architecture.svg" alt="AGY-run 架构：多宿主 MCP 桥接与共享切号守卫" width="94%">
</p>

所有 `agy-mcp` 与后台 `agy-run` worker 共享位于 `~/.gemini/agy-swap/.agy_swap_guard/` 的 `swap.lock`（Windows `msvcrt.LK_NBLCK` / Unix `fcntl.flock`）与原子写入的 `last_swap.json`（按模型族记录单调递增的 `family_seqs`）。核心特性：
* **消除并发惊群**：N 个 worker 同时在旧号撞 429，抢到锁的第 1 个切号并递增 `family_seqs`，其余 N-1 个看到序号前进直接复用新号续跑。
* **连续空号不卡死**：若新号也是空号，新一轮快照序号与当前值相等，立即继续切下一个号（仅带 5 秒防抖且免疫系统墙钟回拨）。
* **精准识别不误判**：只扫描错误通道（stderr / JSON `error` / 失败响应正文），搭配边界正则，代码或时间戳里的 `429` 绝不误触发切号。

深入的锁语义、状态文件结构与错误面提取逻辑见 [docs/architecture.md](docs/architecture.md)。

<details>
<summary><b>展开查看 Mermaid 多宿主拓扑图与 4-Worker 并发切号时序图</b></summary>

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
```

</details>

---

## 方案对比

| 能力维度 | **AGY-run** | 仅单个 `agy-mcp` 桥 | 仅 `agy-swap` | API 反代 |
| :--- | :---: | :---: | :---: | :---: |
| 沿用官方 CLI 订阅登录态（零 Token 抓取） | ✅ | ✅ | ✅ | ❌ |
| 多 CLI 通过 MCP 互调（Antigravity ⇄ Claude ⇄ Kiro ⇄ Codex） | ✅ | 部分 | ❌ | ❌ |
| 429 / 配额耗尽按模型族自动切号 + `--conversation` 续跑 | ✅ | ❌ | 仅单次切号 | 视实现 |
| MCP 与多并发 CLI worker 共用跨进程锁（合并切号） | ✅ | ❌ | ❌ | ❌ |
| 防套娃与单写者只读默认 | ✅ | ❌ | 不适用 | 不适用 |
| 第三方运行时依赖 | **0** | 视实现 | 不适用 | 大量 |

---

## 参数与环境变量速查

<details>
<summary><b>1. <code>agy-run</code> 运行器选项、续跑规则与退出码</b></summary>

`agy-run` **只从参数列表最前面**解析包装选项；遇到 `--` 或第一个非包装选项后，后续参数原样透传给 `agy`。

| 选项 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `--out <file>` | – | 归档模式：最终 stdout 原子写入此文件（同时保留 `.attemptN.json` 快照） |
| `--err <file>` | – | 归档模式：包装器日志与 stderr 写入此文件（启动时清空，保留 `.attemptN.err`） |
| `--max-swaps <n>` | `3` | 单次运行最多自动切号次数（`0` 表示禁用切号） |
| `--retry-delay <s>` | `5` | 切号成功后重试前的缓冲等待秒数 |
| `--timeout <s>` | `0`（不限） | 覆盖所有尝试与切号的总超时预算（秒） |
| `--prompt-file <file>` | – | 从 UTF-8 文件注入超长提示词到 `-p`，突破命令行长度限制 |
| `--family <name>` | 自动推断 | 强制指定切号模型族：`claude`、`gemini`、`gpt` 或 `argon` |
| `--continue-prompt <text>` | 内置 | 续跑已有进展会话时的自定义续跑提示词 |
| `--help` / `--version` | – | 输出帮助或版本号并退出 `0` |

**续跑判定**：有 `conversation_id` 且 `num_turns > 0` → `--conversation <id>` + 续跑提示词；尚无进展或无 ID → 保留原始提示词与 stdin 重放。

**退出码**：`0` 成功 · `1` JSON 报告失败（`agy` 退出码为 0 时） · `2` 参数错误 · `124` 总超时 · `127` 未找到 `agy` · `130` Ctrl+C 中断（自动清理整棵子进程树）。

</details>

<details>
<summary><b>2. MCP 工具清单与参数一览（<code>ask_agy</code> / <code>ask_claude</code> / <code>ask_kiro</code>）</b></summary>

| 参数 | 适用工具 | 类型 / 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `prompt` | 全部 | string，**必填** | 任务描述（建议传工作区与文件路径，不贴整份源码） |
| `cd` | 全部 | string（当前目录） | 被委派 CLI 的绝对工作目录 |
| `session_id` | 全部 | string | 传入上次返回的 `session_id` / `conversation_id` 续接多轮上下文 |
| `read_only` | 全部 | boolean（`true`） | 默认只读；仅明确授权改文件时设为 `false` |
| `model` | 全部 | string | 底层 CLI 支持的模型别名或完整 ID |
| `effort` | 全部 | enum | `low` · `medium` · `high` · `xhigh` · `max` |
| `timeout_s` | 全部 | integer（`300`） | 总超时预算秒数（范围 `5`–`1800`） |
| `family` | `ask_agy` | enum | 可选切号模型族覆写：`claude` · `gemini` · `gpt` · `argon` |
| `disable_mcp` | `ask_claude` | boolean（`true`） | 屏蔽子 Claude 的外挂 MCP，防递归与缓存膨胀 |
| `mode` | `ask_kiro` | enum | `default` 或 `spec`（Kiro Spec 规划模式） |

</details>

<details>
<summary><b>3. 环境变量速查（跨平台路径覆写与行为定制）</b></summary>

| 环境变量 | 作用 | 默认值 |
| :--- | :--- | :--- |
| `AGY_EXE` | 显式指定 Antigravity CLI（`agy`）路径或命令名 | 自动探测，回退 `PATH` |
| `AGY_SWAP_EXE` | 显式指定 `agy-swap` 路径或命令名 | 自动探测，回退 `PATH` |
| `CLAUDE_EXE` | 显式指定 Claude Code CLI（`claude`）路径或命令名 | 自动探测，回退 `PATH` |
| `KIRO_EXE` | 显式指定 Kiro CLI（`kiro-cli`）路径或命令名 | 自动探测，回退 `PATH` |
| `NODE_EXE` | 显式指定 Node.js 可执行文件（Windows 改写 npm `.cmd` 时使用） | `PATH` 中的 `node` |
| `AGY_SWAP_GUARD_DIR` | 共享 `swap.lock` 与 `last_swap.json` 的目录 | `~/.gemini/agy-swap/.agy_swap_guard` |
| `AGY_DEFAULT_SWAP_FAMILY` | 无法从 `--model` 推断时的默认切号模型族 | `gemini` |
| `AGY_MCP_LEGACY_ALIAS` | 设为 `1` / `true` 时在 `agy-mcp` 的 `tools/list` 同时暴露旧名 `ask_gemini` | 未设置（直接调用旧名始终兼容） |

> 显式设置的 `*_EXE` 若无法解析会直接报错，不会静默回退；所有需要协同切号的进程应使用同一个 `AGY_SWAP_GUARD_DIR`。

</details>

---

## 开发与测试

```bash
git clone https://github.com/eesyfep/AGY-run.git
cd AGY-run
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .
python -m unittest discover -s tests -v
```

全部 36 项单元测试无需外网、无需真实账号即可运行，GitHub Actions CI 在 Ubuntu / Windows / macOS × Python 3.10 & 3.12 矩阵持续验证。欢迎参与贡献（见 [CONTRIBUTING.md](CONTRIBUTING.md)），安全问题请按 [SECURITY.md](SECURITY.md) 私下报告。

## 常见问题

<details>
<summary><b>这是 API 反代吗？会接触我的 Token 吗？</b></summary>

不是。AGY-run 从不读取、存储或代理任何凭据，只以本地子进程调用官方 CLI，完全沿用各自本机登录态；账号轮换交由 `agy-swap` 完成。
</details>

<details>
<summary><b>代码或日志里出现 <code>429</code> 会误触发切号吗？</b></summary>

不会。AGY-run 只扫描错误通道（stderr / JSON `error` / 已判定失败的正文），且 429 正则要求具备 HTTP/状态码上下文，普通数字与业务输出不会误判。
</details>

<details>
<summary><b>为什么 Windows 下不用 <code>.cmd</code> 批处理封装？</b></summary>

Windows `.cmd` 的 `%*` 遇到多行换行、`<`、`>`、`&`、`%` 等字符会破坏长提示词甚至触发 *BatBadBut* 参数注入。AGY-run 安装后直接生成原生 `.exe` 入口，并对 `claude.cmd` 等自动改写为 `node <cli.js>` 直调，彻底绕开 `cmd.exe`。
</details>

## 致谢与许可证

* 感谢 [aklkbqx/agy-swap](https://github.com/aklkbqx/agy-swap)、[Model Context Protocol](https://modelcontextprotocol.io/) 以及 Antigravity、Claude Code、Kiro、Codex 团队。
* 本项目为独立社区开源工具，与上述厂商无隶属关系；请遵守各服务商使用条款。
* 开源协议：[MIT](LICENSE) © 2026 AGY-run Contributors
