#!/usr/bin/env python3
"""One-click installer for Project Memory into any project workspace.

Usage:
  # 1. Deploy to current directory (0.1s, zero pip dependencies):
  python3 init_project_memory.py

  # 2. Deploy to a specific project directory:
  python3 init_project_memory.py /path/to/my-project

  # 3. Install a global shortcut command (~/.local/bin/ctxmem-init) once,
  #    so in any new project you can just run: ctxmem-init
  python3 init_project_memory.py --install-global-cmd
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import sys
from pathlib import Path

KIT_DIR = Path(__file__).resolve().parent
TEMPLATE_DIR = KIT_DIR / "template"
PLUGIN_REL_PATH = Path(".agents") / "plugins" / "project-memory"
GLOBAL_PLUGIN_DIR = Path.home() / ".gemini" / "config" / "plugins" / "project-memory"

STATIC_TEMPLATE_FILES = [
    ("plugin.json", "plugin.json"),
    ("rules/AGENTS.md", "rules/AGENTS.md"),
    ("scripts/memory_core.py", "scripts/memory_core.py"),
    ("scripts/mcp_server.py", "scripts/mcp_server.py"),
    ("scripts/hooks.py", "scripts/hooks.py"),
    ("scripts/cli.py", "scripts/cli.py"),
]


def _python_executable() -> str:
    return str(Path(sys.executable).resolve())


def _copy_plugin_files(plugin_dir: Path, force: bool = False) -> Path:
    scripts_dir = plugin_dir / "scripts"
    rules_dir = plugin_dir / "rules"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    rules_dir.mkdir(parents=True, exist_ok=True)

    for rel_src, rel_dst in STATIC_TEMPLATE_FILES:
        src = TEMPLATE_DIR / rel_src
        dst = plugin_dir / rel_dst
        if not src.exists():
            raise FileNotFoundError(f"Missing template file: {src}")
        if dst.exists() and not force and rel_src == "rules/AGENTS.md":
            # Preserve user-customized rules unless --force
            continue
        shutil.copy2(src, dst)
        if dst.suffix == ".py" and os.name != "nt":
            dst.chmod(dst.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return scripts_dir


def _write_hooks_json(plugin_dir: Path, python_exe: str) -> None:
    def _cmd(event: str) -> str:
        return f'"{python_exe}" scripts/hooks.py {event}'

    hooks_config = {
        "project-memory-hooks": {
            "SessionStart": [
                {
                    "type": "command",
                    "command": _cmd("SessionStart"),
                    "timeout": 5,
                }
            ],
            "PreInvocation": [
                {
                    "type": "command",
                    "command": _cmd("PreInvocation"),
                    "timeout": 5,
                }
            ],
            "Stop": [
                {
                    "type": "command",
                    "command": _cmd("Stop"),
                    "timeout": 10,
                }
            ],
        }
    }
    (plugin_dir / "hooks.json").write_text(
        json.dumps(hooks_config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def deploy_to_project(target_dir: Path, force: bool = False) -> None:
    target = target_dir.resolve()
    target.mkdir(parents=True, exist_ok=True)

    plugin_dir = target / PLUGIN_REL_PATH
    scripts_dir = _copy_plugin_files(plugin_dir, force=force)
    python_exe = _python_executable()
    _write_hooks_json(plugin_dir, python_exe)

    # 2. Generate project-bound mcp_config.json (works reliably from any cwd on macOS/Linux/Windows)
    mcp_server_path = str((scripts_dir / "mcp_server.py").resolve())
    mcp_config = {
        "mcpServers": {
            "project-memory": {
                "command": python_exe,
                "args": [mcp_server_path, "--project-root", str(target)],
                "env": {
                    "PROJECT_MEMORY_ROOT": str(target),
                },
            }
        }
    }
    (plugin_dir / "mcp_config.json").write_text(
        json.dumps(mcp_config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # 3. Initialize .project-memory/ data directory and SQLite FTS5 DB
    sys.path.insert(0, str(scripts_dir))
    from memory_core import ProjectMemoryStore  # noqa: E402

    store = ProjectMemoryStore(target)
    store.ensure_initialized()
    # If cloned from GitHub with existing cards/*.md, auto-build index immediately
    rebuilt = store.rebuild_from_markdown()

    print(f"[OK] Project Memory deployed to: {target}")
    print(f"  - Data dir   : {target / '.project-memory'} (Git-friendly cards/handoff/INDEX, .local/ ignored)")
    print(f"  - agy plugin : {plugin_dir} (MCP + Hooks + Rules auto-discovered)")
    if rebuilt:
        print(f"  - Indexed    : {rebuilt} existing markdown card(s) loaded into SQLite FTS5")
    print("")
    print("Quick CLI usage inside this project:")
    print(f"  python3 {PLUGIN_REL_PATH / 'scripts' / 'cli.py'} status")
    print(f"  python3 {PLUGIN_REL_PATH / 'scripts' / 'cli.py'} search \"关键词\"")
    print("")
    print("Codex CLI / other MCP clients can reuse the exact same MCP server:")
    print(f"  command: \"{python_exe}\" \"{mcp_server_path}\" --project-root \"{target}\"")


def install_global_plugin(force: bool = False) -> Path:
    plugin_dir = GLOBAL_PLUGIN_DIR
    scripts_dir = _copy_plugin_files(plugin_dir, force=force)
    python_exe = _python_executable()
    _write_hooks_json(plugin_dir, python_exe)

    mcp_server_path = str((scripts_dir / "mcp_server.py").resolve())
    mcp_config = {
        "mcpServers": {
            "project-memory": {
                "command": python_exe,
                "args": [mcp_server_path, "--global-mode"],
            }
        }
    }
    (plugin_dir / "mcp_config.json").write_text(
        json.dumps(mcp_config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[OK] Installed global AGY plugin: {plugin_dir}")
    print("     (Auto-active in AGY Desktop & AGY CLI for Git projects; lazy-init for non-Git dirs)")
    return plugin_dir


def install_global_command(install_plugin: bool = True, force: bool = False) -> None:
    bin_dir = Path.home() / ".local" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    installer_path = str(Path(__file__).resolve())
    python_exe = _python_executable()

    if os.name == "nt":
        wrapper = bin_dir / "ctxmem-init.cmd"
        wrapper.write_text(
            f'@echo off\r\n"{python_exe}" "{installer_path}" %*\r\n',
            encoding="utf-8",
        )
    else:
        wrapper = bin_dir / "ctxmem-init"
        wrapper.write_text(
            f'#!/bin/sh\nexec "{python_exe}" "{installer_path}" "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    print(f"[OK] Installed global command: {wrapper}")

    if install_plugin:
        install_global_plugin(force=force)

    path_env = os.environ.get("PATH", "")
    path_entries = [p.strip().rstrip("\\/") for p in path_env.split(os.pathsep) if p.strip()]
    if str(bin_dir).rstrip("\\/") not in path_entries:
        if os.name == "nt":
            print("Note: Add this directory to your Windows User PATH so `ctxmem-init` works everywhere:")
            print(f"  {bin_dir}")
        else:
            print("Note: Add this line to your ~/.zshrc so `ctxmem-init` works everywhere:")
            print('  export PATH="$HOME/.local/bin:$PATH"')
    else:
        print("You can now run `ctxmem-init` inside any project directory (optional when global plugin is active).")


def main() -> None:
    parser = argparse.ArgumentParser(description="One-click Project Memory deployer")
    parser.add_argument(
        "target",
        nargs="?",
        default=".",
        help="Target project workspace directory (default: current directory)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite customized rules/AGENTS.md if it already exists",
    )
    parser.add_argument(
        "--install-global-cmd",
        action="store_true",
        help="Install global `ctxmem-init` command and global AGY plugin (~/.gemini/config/plugins/project-memory/)",
    )
    parser.add_argument(
        "--no-global-plugin",
        action="store_true",
        help="With --install-global-cmd, only install the `ctxmem-init` command without the global AGY plugin",
    )
    args = parser.parse_args()

    if args.install_global_cmd:
        install_global_command(install_plugin=not args.no_global_plugin, force=args.force)
        return

    deploy_to_project(Path(args.target), force=args.force)


if __name__ == "__main__":
    main()
