<div align="center">

<img src="assets/banner.svg" alt="AGY-run — 多 CLI 互调与 429 自动切号运行器" width="100%">

<p>
  <b>简体中文</b> · <a href="README.en.md">English</a>
</p>

<p>
  <a href="https://github.com/Atong18/AGY-run/actions/workflows/ci.yml"><img src="https://github.com/Atong18/AGY-run/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-%3E%3D3.10-3776AB?logo=python&logoColor=white" alt="Python >= 3.10">
  <img src="https://img.shields.io/badge/dependencies-zero-2ea44f" alt="零依赖">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-6f42c1" alt="跨平台">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT 许可证"></a>
</p>

<p><b>不走反代、零第三方依赖：让 Claude Code / Antigravity / Codex 互相调用本机官方 CLI，遇 429 自动切号续跑。</b></p>

<p>
  <a href="#安装与自检">安装</a> ·
  <a href="#接入主控-cli">接入 MCP</a> ·
  <a href="#配置-agy-swap-自动切号">配置 agy-swap</a> ·
  <a href="#命令行直接运行">命令行用法</a> ·
  <a href="#参数与环境变量速查">速查表</a>
</p>

</div>

---

## 核心功能

* **无反代多 CLI 互调**：把本机已登录的 `agy`（Gemini）、`claude`、`kiro-cli` 暴露为标准 MCP 工具（`ask_agy` / `ask_claude` / `ask_kiro`），**不抓 Token、不走 API 反代**。
* **遇 429 自动切号续跑**：配合 [`agy-swap`](https://github.com/aklkbqx/agy-swap)，触发真实限流或额度耗尽时自动切到同模型族下一个可用账号，优先用 `--conversation` 续跑；若新号拒绝跨号会话则自动回退到新会话重跑一次。
* **多并发只切 1 次号**：`agy-mcp` 与任意数量的后台 `agy-run` 共用同一把跨进程文件锁和单调序号，并发撞 429 自动合并切号、连续空号也不卡死。
* **默认只读防套娃、零依赖**：纯 Python ≥ 3.10 标准库，Windows 自动生成原生 `.exe`；子模型默认只读（由主控统一落盘改代码），子 `claude` 默认关闭嵌套 MCP。

---

## 安装与自检

环境要求：**Python ≥ 3.10**，以及你想桥接的本机官方 CLI（`agy` / `claude` / `kiro-cli`，已登录）。

```bash
# 推荐：uv 隔离安装（全局生成原生命令）
uv tool install git+https://github.com/Atong18/AGY-run.git

# 或使用 pipx / pip
pipx install git+https://github.com/Atong18/AGY-run.git
# pip install git+https://github.com/Atong18/AGY-run.git
```

安装完成后运行自检，确认本机各 CLI 是否已识别：

```bash
agy-run --doctor
```

安装后即可直接使用 **4 个命令**：
* `agy-run`：`agy` 自动切号包装器（支持直通与归档模式，也可 `python -m agy_run`）
* `agy-mcp`：Antigravity CLI 的 MCP Server（工具 `ask_agy`，兼容旧名 `ask_gemini`）
* `claude-cli-mcp`：Claude Code 的 MCP Server（工具 `ask_claude`）
* `kiro-cli-mcp`：Kiro CLI 的 MCP Server（工具 `ask_kiro`，支持 `mode="spec"`）

---

## 接入主控 CLI

核心原则：**每个宿主只挂其他 CLI，绝不挂自己**（防止递归套娃）。

### 最常用：在 Claude Code 里调度 Gemini（`agy`）和 Kiro

```bash
claude mcp add --scope user agy      -- agy-mcp
claude mcp add --scope user kiro-cli -- kiro-cli-mcp
```

重启 Claude Code 后直接对话即可，例如：

```text
用 ask_agy（model 选 gemini-4-neon-high）只读分析 src/ 目录的并发风险并给出修改方案，最后由我来落盘修改。
```

> 连续追问时传入上次返回的 `session_id` 即可续接同一会话。

<details>
<summary><b>展开查看 Antigravity / Codex / JSON 完整配置与快捷指令模板</b></summary>

**Claude Code**（`~/.claude.json`，见 [`examples/mcp_config.claude_code.json`](examples/mcp_config.claude_code.json)）：

```json
{
  "mcpServers": {
    "agy":      { "command": "agy-mcp",      "args": [] },
    "kiro-cli": { "command": "kiro-cli-mcp", "args": [] },
    "codex":    { "command": "codex",        "args": ["mcp-server"] }
  }
}
```

**Antigravity**（`~/.gemini/config/mcp_config.json`，见 [`examples/mcp_config.antigravity.json`](examples/mcp_config.antigravity.json)）：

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

> 部分桌面 GUI 宿主启动时 `PATH` 较精简；若提示找不到命令，请将 `command` 改为 `uv tool dir --bin` 下的绝对路径。
>
> 配套快捷指令与协作规范见 [`examples/claude-commands/`](examples/claude-commands/)、[`examples/antigravity-skills/`](examples/antigravity-skills/) 与 [`examples/routing-rules.md`](examples/routing-rules.md)。

</details>

---

## 配置 agy-swap 自动切号

**非常方便：AGY-run 侧零配置、无需常驻后台进程。** 你只需要装好 [`aklkbqx/agy-swap`](https://github.com/aklkbqx/agy-swap) 并登录账号池，AGY-run 会自动探测并联动：

**第 1 步：一行安装 `agy-swap`**

```powershell
# Windows (PowerShell)
irm https://agy-swap.aklkbqx.com/install.ps1 | iex
```

```bash
# macOS / Linux (Homebrew)
brew install aklkbqx/agy-swap/agy-swap

# 或通用 Shell 脚本
# curl -fsSL --proto '=https' --tlsv1.2 https://agy-swap.aklkbqx.com/install.sh | bash
```

**第 2 步：录入账号并核查额度**

```bash
agy-swap add       # 打开浏览器登录 Google 账号（有几个账号执行几次）
agy-swap limits    # 查看各账号 Gemini / Claude 剩余额度
```

**第 3 步：确认联动就绪**

```bash
agy-run --doctor   # 看到 agy-swap: [OK] 即表示已就绪，无需额外配置
```

* 遇到真实 429 / 配额耗尽时，`agy-run` 与 `ask_agy` 会自动加全局互斥锁执行 `agy-swap next --family <claude|gemini|gpt|argon>` 并续跑。
* 若 `agy-swap` 安装在非默认目录，只需设置环境变量 `AGY_SWAP_EXE=/你的路径/agy-swap`。
* **可选组件**：不装 `agy-swap` 时，全部 MCP 桥接、归档日志、`--prompt-file` 与总超时控制仍可独立正常使用。

---

## 命令行直接运行

**透明直通模式**（直接替代 `agy`）：

```bash
agy-run --model gemini-4-neon-high --output-format json -p "总结这个仓库的核心结构"
```

**归档模式**（适合多并发后台 Worker，保留 `.attemptN.json` / `.attemptN.err` 快照，支持 `--prompt-file` 注入超长提示词）：

```bash
agy-run --out runs/task1.json --err runs/task1.err \
        --max-swaps 3 --timeout 1800 \
        --prompt-file prompts/task1.md \
        -- --model gemini-4-neon-high --output-format json --mode plan
```

---

## 工作原理

<p align="center">
  <img src="assets/architecture.svg" alt="AGY-run 架构：多宿主 MCP 桥接与共享切号守卫" width="92%">
</p>

* **跨进程互斥 + 因果去重**：共享 `~/.gemini/agy-swap/.agy_swap_guard/` 下的 `swap.lock` 与原子写入的 `last_swap.json`（按模型族单调递增 `family_seqs`）。N 个并发任务同时撞 429 只切 1 次号；若新号仍是空号则立即继续切下一个。
* **精准识别 429**：仅扫描 stderr / JSON `error` / 失败响应，不扫描正常回答正文，代码或时间戳里的 `429` 不会误触发。
* **单写者与隔离**：`ask_agy`（`--mode plan`）、`ask_claude`（`--permission-mode plan` + `disable_mcp=true`）、`ask_kiro`（只读工具白名单）均默认只读，仅在显式传 `read_only: false` 时放开写入。

详细锁语义、状态结构与重试规则见 [docs/architecture.md](docs/architecture.md)。

---

## 参数与环境变量速查

<details>
<summary><b>1. <code>agy-run</code> 命令行选项与退出码</b></summary>

`agy-run` 只解析开头的包装选项；遇到 `--` 或首个未知参数后原样透传给 `agy`。

| 选项 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `--out <file>` | – | 归档模式：最终 stdout 原子写入该文件（同时保留 `.attemptN.json`） |
| `--err <file>` | – | 归档模式：包装器日志与 stderr 写入该文件（保留 `.attemptN.err`） |
| `--max-swaps <n>` | `3` | 单次运行最多自动切号次数（`0` 表示禁用切号） |
| `--retry-delay <s>` | `5` | 切号成功后重试前等待秒数 |
| `--timeout <s>` | `0`（不限） | 覆盖所有尝试与切号的总超时预算（秒） |
| `--prompt-file <file>` | – | 从 UTF-8 文件读取提示词（超长时配合 `--output-format json/stream-json` 自动走 stdin，突破系统命令行长度上限） |
| `--family <name>` | 自动推断 | 强制指定模型族：`claude` / `gemini` / `gpt` / `argon` |
| `--continue-prompt <text>` | 内置 | 已有进展会话续跑时的自定义提示词 |
| `--doctor` / `--version` / `--help` | – | 环境自检 / 版本号 / 帮助 |

**退出码**：`0` 成功 · `1` JSON 报告错误 · `2` 参数错误 · `124` 总超时 · `127` 未找到 `agy` · `130` Ctrl+C 中断（自动清理子进程树）。

</details>

<details>
<summary><b>2. MCP 工具参数（<code>ask_agy</code> / <code>ask_claude</code> / <code>ask_kiro</code>）</b></summary>

| 参数 | 适用工具 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `prompt` | 全部 | 必填 | 任务描述（建议传工作目录与文件路径） |
| `cd` | 全部 | 当前目录 | 委派 CLI 的绝对工作目录 |
| `session_id` | 全部 | – | 传入上次返回的 `session_id` 续接多轮对话 |
| `read_only` | 全部 | `true` | 默认只读；显式授权改文件时传 `false` |
| `model` | 全部 | – | 底层 CLI 支持的模型别名或 ID（如 `agy models`） |
| `effort` | 全部 | – | `low` / `medium` / `high` / `xhigh` / `max` |
| `timeout_s` | 全部 | `300` | 总超时预算秒数（`5`–`1800`） |
| `family` | `ask_agy` | 自动推断 | 可选模型族覆写：`claude` / `gemini` / `gpt` / `argon` |
| `disable_mcp` | `ask_claude` | `true` | 禁用子 Claude 的外挂 MCP，防递归与缓存膨胀 |
| `mode` | `ask_kiro` | – | `default` 或 `spec` |

</details>

<details>
<summary><b>3. 环境变量覆写</b></summary>

| 环境变量 | 作用 | 默认值 |
| :--- | :--- | :--- |
| `AGY_EXE` / `AGY_SWAP_EXE` / `CLAUDE_EXE` / `KIRO_EXE` | 显式指定对应 CLI 路径（设置后若不存在会直接报错） | 自动探测 + `PATH` |
| `NODE_EXE` | Windows 改写 npm `.cmd` 为 `node <cli.js>` 时的 Node 路径 | `PATH` 中的 `node` |
| `AGY_SWAP_GUARD_DIR` | 共享 `swap.lock` 与 `last_swap.json` 目录 | `~/.gemini/agy-swap/.agy_swap_guard` |
| `AGY_DEFAULT_SWAP_FAMILY` | 无法从 `--model` 推断时的默认切号模型族 | `gemini` |
| `AGY_MCP_LEGACY_ALIAS` | 设为 `1` 时在 `tools/list` 同时暴露旧名 `ask_gemini` | 未设置（调用始终兼容） |

</details>

<details>
<summary><b>4. 本地开发与离线测试</b></summary>

```bash
git clone https://github.com/Atong18/AGY-run.git
cd AGY-run
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .
python -m unittest discover -s tests -v
```

全部 44 项单元测试完全离线运行（无需真实账号与外网），GitHub Actions 在 Ubuntu / Windows / macOS × Python 3.10 & 3.12 持续验证。贡献与安全报告请见 [CONTRIBUTING.md](CONTRIBUTING.md) 与 [SECURITY.md](SECURITY.md)。

</details>

---

## 致谢与许可证

* 感谢 [aklkbqx/agy-swap](https://github.com/aklkbqx/agy-swap) 与 [Model Context Protocol](https://modelcontextprotocol.io/)；本项目为独立开源工具，与相关厂商无隶属关系。
* 开源协议：[MIT](LICENSE) © 2026 AGY-run Contributors
