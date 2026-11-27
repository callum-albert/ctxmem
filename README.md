# ctxmem

轻量级、零外部依赖的项目专属跨会话记忆与索引系统（专为 `agy cli` 原生插件设计，同时兼容 `codex cli` 共用 MCP）。

## 核心特性

- **极速一键部署（~50ms）**：纯 Python 3 标准库 + 内置 SQLite FTS5，自带**中英混合 + 驼峰/路径分词**，零 `pip install`、零 Docker。
- **项目完全独立**：所有数据与插件配置落在各项目目录内（`.project-memory/` + `.agents/plugins/project-memory/`）。
- **三层索引 + 渐进式召回**：
  - **L0 交接单与目录**：`handoff.md` + `INDEX.md`，新开会话由 `SessionStart` Hook 自动注入。
  - **L1 结构化记忆卡片**：`cards/*.md`（决策、踩坑、需求、图片/文档资产引用），发指令前由 `PreInvocation` Hook 按 **Prompt + Git 改动文件** 自动召回 Top 标题与 ID，由 Agent 按需拉取全文。
  - **L2 原始对话冷归档**：每轮结束由 `Stop` Hook 自动增量归档 `transcript.jsonl` 到 `.local/archive/` 并建行级索引，随时可回溯。
- **只存引用、不复制项目文件**：代码、图片、文档均只保存相对路径/URL 与摘要，零空间浪费。
- **天然适配 GitHub 备份与个人知识库**：`handoff.md`、`INDEX.md`、`cards/*.md` 均为干净 Markdown 可直接入库；`.local/` 已默认写入 `.gitignore`，拉取仓库后可秒级重建本地 SQLite 索引。

---

## 快速上手（工作电脑一次性安装）

### 第 1 步：克隆仓库并安装全局命令（每台电脑只做一次）

```bash
git clone https://github.com/callum-albert/ctxmem.git ~/.tools/ctxmem
python3 ~/.tools/ctxmem/init_project_memory.py --install-global-cmd
```

如果 `~/.local/bin` 尚未加入 `PATH`，按提示把下面这行加到 `~/.zshrc`（或 `~/.bashrc`）并 `source ~/.zshrc`：

```bash
export PATH="$HOME/.local/bin:$PATH"
```

### 第 2 步：任意新项目一键部署（以后每个项目只敲一行）

```bash
cd /path/to/your-new-project
ctxmem-init
```

后续想要升级 `ctxmem` 工具本身，只需在 `~/.tools/ctxmem` 目录里执行 `git pull`，并在需要升级的项目里重新跑一次 `ctxmem-init`（不会覆盖你已有的记忆卡片和自定义规则）。

---

## 日常跨会话工作流

1. **开新会话自动续接**：在项目目录启动 `agy`，插件自动加载上次的 `handoff.md` 和当前 `git status` 相关记忆；发指令时自动匹配相关卡片提示给 AI。
2. **随时沉淀决策与资料**：重要架构决策、踩坑、设计图/文档路径，AI 会按规则自动调 `memory_record` 落盘，你也可以顺口说“把这个方案/这张图记到项目记忆里”。
3. **会话变长时随时换新会话**：准备切新会话前说一句 **“更新一下交接单，我开新会话继续”**，然后放心关掉旧会话、开新会话直接接着干。

---

## 手动命令行工具（可选）

```bash
# 查看记忆库状态
python3 .agents/plugins/project-memory/scripts/cli.py status

# 查看当前交接单
python3 .agents/plugins/project-memory/scripts/cli.py handoff

# 搜索卡片（加 --archive 同时检索 L2 原始对话归档）
python3 .agents/plugins/project-memory/scripts/cli.py search "鉴权 JWT" --archive

# 从 Git 拉取 cards/*.md 后重建本地 SQLite 索引
python3 .agents/plugins/project-memory/scripts/cli.py rebuild
```

---

## 结合 Codex CLI 使用

Codex CLI 同样支持 MCP，将 MCP Server 指向项目内生成的同一脚本即可共享同一个 `.project-memory/`（`ctxmem-init` 执行完毕时会打印精确命令）：

```text
python3 <project>/.agents/plugins/project-memory/scripts/mcp_server.py --project-root <project>
```
