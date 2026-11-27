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


def deploy_to_project(target_dir: Path, force: bool = False) -> None:
    target = target_dir.resolve()
    target.mkdir(parents=True, exist_ok=True)

    plugin_dir = target / PLUGIN_REL_PATH
    scripts_dir = plugin_dir / "scripts"
    rules_dir = plugin_dir / "rules"

    scripts_dir.mkdir(parents=True, exist_ok=True)
    rules_dir.mkdir(parents=True, exist_ok=True)

    # 1. Copy static template files
    files_to_copy = [
        ("plugin.json", plugin_dir / "plugin.json"),
        ("hooks.json", plugin_dir / "hooks.json"),
        ("rules/AGENTS.md", rules_dir / "AGENTS.md"),
        ("scripts/memory_core.py", scripts_dir / "memory_core.py"),
        ("scripts/mcp_server.py", scripts_dir / "mcp_server.py"),
        ("scripts/hooks.py", scripts_dir / "hooks.py"),
        ("scripts/cli.py", scripts_dir / "cli.py"),
    ]
    for rel_src, dst in files_to_copy:
        src = TEMPLATE_DIR / rel_src
        if not src.exists():
            raise FileNotFoundError(f"Missing template file: {src}")
        if dst.exists() and not force and rel_src == "rules/AGENTS.md":
            # Preserve user-customized rules unless --force
            continue
        shutil.copy2(src, dst)
        if dst.suffix == ".py":
            dst.chmod(dst.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    # 2. Generate project-bound mcp_config.json (works reliably from any cwd)
    mcp_server_path = str((scripts_dir / "mcp_server.py").resolve())
    mcp_config = {
        "mcpServers": {
            "project-memory": {
                "command": "python3",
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
    print(f"  command: python3 {mcp_server_path} --project-root {target}")


def install_global_command() -> None:
    bin_dir = Path.home() / ".local" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    wrapper = bin_dir / "ctxmem-init"
    installer_path = str(Path(__file__).resolve())
    wrapper.write_text(
        f"#!/bin/sh\nexec python3 \"{installer_path}\" \"$@\"\n",
        encoding="utf-8",
    )
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(f"[OK] Installed global command: {wrapper}")
    path_env = os.environ.get("PATH", "")
    if str(bin_dir) not in path_env.split(":"):
        print("Note: Add this line to your ~/.zshrc so `ctxmem-init` works everywhere:")
        print('  export PATH="$HOME/.local/bin:$PATH"')
    else:
        print("You can now run `ctxmem-init` inside any new project directory!")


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
        help="Install ~/.local/bin/ctxmem-init shortcut for 1-word deployment in any project",
    )
    args = parser.parse_args()

    if args.install_global_cmd:
        install_global_command()
        return

    deploy_to_project(Path(args.target), force=args.force)


if __name__ == "__main__":
    main()
