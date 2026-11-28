# ctxmem

轻量级、零外部依赖的项目专属跨会话记忆系统，专为 **Antigravity（AGY 桌面端 & AGY CLI）** 设计，同时兼容 **Codex CLI**，支持 **macOS / Linux / Windows**。

让你在任意项目里切新对话、换电脑协作时，AI 都能自动记住之前的架构决策、踩坑记录和当前进度，同时保持上下文精简、不浪费 Token。

---

## 一分钟安装（每台电脑只做一次）

只需要 Python 3.9+（无需 `pip install`，无需 Docker）。

### macOS / Linux

```bash
git clone https://github.com/callum-albert/ctxmem.git ~/.tools/ctxmem
python3 ~/.tools/ctxmem/init_project_memory.py --install-global-cmd
```

*(可选)* 如果想在终端里随时用 `ctxmem-init` 命令，且 `~/.local/bin` 还没加入 `PATH`，在 `~/.zshrc`（或 `~/.bashrc`）里加上一行并 `source ~/.zshrc`：
```bash
export PATH="$HOME/.local/bin:$PATH"
```

### Windows（PowerShell）

```powershell
git clone https://github.com/callum-albert/ctxmem.git "$HOME\.tools\ctxmem"
python "$HOME\.tools\ctxmem\init_project_memory.py" --install-global-cmd
```

*(可选)* 如果想在任意目录直接运行 `ctxmem-init`，把 `%USERPROFILE%\.local\bin` 加入系统用户环境变量 `PATH` 即可。

---

## 装完怎么用？（几乎什么都不用做）

执行完上面的安装命令后，工具会自动把全局插件装到 `~/.gemini/config/plugins/project-memory/`，同时安装 `ctxmem-init` 命令：

### 1. 用 AGY 桌面端（全自动）
- 直接在 AGY 桌面端打开任意新项目并开始发消息，**全程无需打开终端、无需手动初始化**。
- **智能懒创建（不会污染临时目录）**：
  - 打开的是 **Git 项目**（目录里有 `.git`）或已有 `.project-memory/`：自动初始化并启用跨会话记忆；
  - 随手打开的**临时文件夹**（比如桌面、下载目录）：静默跳过、不乱建文件；只有当你明确让 AI 记录记忆或更新交接单时，才会按需创建。

### 2. 用 AGY CLI（老习惯照旧，且更省事）
- **自动模式**：直接进项目目录敲 `agy`，同样会自动生效。
- **手动单项目模式（完全保留）**：你依然可以像以前一样在新项目里先跑一次：
  ```bash
  cd /path/to/your-project
  ctxmem-init
  ```
  这会在项目内生成独立的 `.agents/plugins/project-memory/`（AGY 会自动优先使用项目内插件，不会和全局插件冲突或重复执行）。

---

## 日常跨会话工作流

1. **开新对话自动续接**：打开项目发第一条消息时，如果之前有未完成任务或记忆卡片，插件会自动加载交接单（`handoff.md`）并按你的提问 + `git status` 自动提示相关记忆标题，由 AI 按需读取全文。
2. **随时沉淀决策与资料**：重要架构决策、踩坑经验、设计图/文档路径，AI 会自动调用 `memory_record` 存成干净的 Markdown 卡片；你也可以顺口说一句 **“把这个方案记到项目记忆里”**。
3. **对话太长随时换新会话**：切新对话前说一句 **“更新一下交接单，我开新会话继续”**，然后放心开新对话接着干。

---

## 后续升级

以后想更新 `ctxmem` 到最新版本，只需拉取代码并重新跑一次安装命令，全局插件就会同步更新到所有项目：

```bash
# macOS / Linux
git -C ~/.tools/ctxmem pull
python3 ~/.tools/ctxmem/init_project_memory.py --install-global-cmd
```

```powershell
# Windows (PowerShell)
git -C "$HOME\.tools\ctxmem" pull
python "$HOME\.tools\ctxmem\init_project_memory.py" --install-global-cmd
```

*(不会覆盖你已有项目里的记忆卡片和交接单。)*

---

## 核心特性一览

- **纯标准库，极速启动**：Python 3 内置 SQLite FTS5，自带**中英混合 + 驼峰/路径分词**，零外部依赖。
- **各项目数据完全独立**：记忆数据始终保存在各自项目目录的 `.project-memory/` 下，互不串扰。
- **三层渐进式召回（省 Token）**：
  - **L0 交接单与目录**：`handoff.md` + `INDEX.md`，新会话自动注入；项目尚无记忆时不注入任何内容（0 额外 Token）。
  - **L1 结构化卡片**：`cards/*.md`，提问前自动按关键词和当前改动文件召回标题与 ID，AI 按需拉取全文。
  - **L2 对话冷归档**：每轮结束自动增量归档到 `.local/archive/` 并建索引，随时可回溯原始细节。
- **天然适配 Git 备份**：`handoff.md`、`INDEX.md`、`cards/*.md` 均为可读 Markdown 可直接提交；`.local/` 默认忽略，新电脑拉取项目后自动重建本地 SQLite 索引。

---

## 手动命令行工具（可选）

如果项目内跑过 `ctxmem-init`，可以用项目内脚本；如果用的是全局插件，直接用全局路径即可：

```bash
# 查看项目记忆状态（在项目根目录执行）
python3 ~/.gemini/config/plugins/project-memory/scripts/cli.py status

# 查看当前交接单
python3 ~/.gemini/config/plugins/project-memory/scripts/cli.py handoff

# 搜索卡片（加 --archive 同时搜原始对话归档）
python3 ~/.gemini/config/plugins/project-memory/scripts/cli.py search "鉴权 JWT" --archive

# 从 Git 拉取 cards/*.md 后手动重建本地 SQLite 索引
python3 ~/.gemini/config/plugins/project-memory/scripts/cli.py rebuild
```

---

## 结合 Codex CLI 使用

Codex CLI 同样支持 MCP：在项目里执行一次 `ctxmem-init`，然后按终端打印出的命令配置 Codex CLI 的 MCP Server，即可与 AGY 共享同一个 `.project-memory/`。
