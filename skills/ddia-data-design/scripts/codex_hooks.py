#!/usr/bin/env python3
"""Codex 项目 hooks 适配及带真实 skill 内容的会话启动器。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import session_memory as memory


def python_on_path():
    for command in ("python", "python3"):
        executable = shutil.which(command)
        if not executable:
            continue
        try:
            result = subprocess.run([executable, "-c", "import sys;raise SystemExit(sys.version_info<(3,8))"],
                                    capture_output=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0:
            return command
    raise memory.SafeError("未找到 PATH 中可用的 Python 3.8+；请配置 Python 后重新安装。")


def command_for(project, python_command):
    if python_command not in ("python", "python3"):
        raise memory.SafeError("Codex 命令适配只接受已验证的 python/python3 PATH 入口。")
    script = str(memory.safe_path(project, memory.SCRIPT))
    arguments = [script, "run", "--project", str(project), memory.MARKER]
    bootstrap = ("import runpy,sys;sys.path.insert(0," + repr(str(Path(script).parent)) + ");sys.argv="
                 + repr(arguments) + ";runpy.run_path(sys.argv[0],run_name='__main__')")
    # 编码仅用于让同一命令安全穿过 cmd、PowerShell 和 POSIX shell；不包含凭据。
    encoded = bootstrap.encode("utf-8").hex()
    return python_command + ' -X utf8 -c "exec(bytes.fromhex(\'' + encoded + "'))\" " + memory.MARKER


def transform(settings, project, python_command):
    executable = str(memory.safe_path(project, memory.SCRIPT))
    for event in memory.EVENTS:
        for group in settings.get("hooks", {}).get(event, []):
            for index, handler in enumerate(group["hooks"]):
                if memory.owned_hook(handler, executable):
                    group["hooks"][index] = {"type": "command", "command": command_for(project, python_command),
                                               "statusMessage": memory.MARKER, "timeout": 3}
    return settings


def install(project, uninstall=False, sync_options=None):
    project = Path(project).resolve()
    if not project.is_dir():
        raise memory.SafeError("项目目录不存在。")
    python_command = python_on_path() if not uninstall else "python"
    settings_path = memory.safe_path(project, ".codex/hooks.json")
    if settings_path.exists():
        original = memory.bounded_read(settings_path)
        # 备份保留在本地忽略目录，不把既有 hooks 配置上传到知识库。
        backup = memory.RUNTIME + "/install-backups/codex-hooks-" + hashlib.sha256(original.encode("utf-8")).hexdigest() + ".json"
        if not memory.safe_path(project, backup).exists():
            memory.atomic_write(project, backup, original)
    memory.install(project, sys.executable, uninstall=uninstall, sync_options=sync_options, host="codex",
                   settings_transform=lambda settings: transform(settings, project, python_command))
    if not uninstall:
        print("Codex 非 managed hooks 需要在 /hooks 中审核并信任；本工具不修改 trust，也不绕过审核。")


def executable_prefix(value):
    executable = shutil.which(value) or (str(Path(value).resolve()) if Path(value).is_file() else None)
    if not executable:
        raise memory.SafeError("未找到 Codex 可执行文件。")
    if os.name != "nt" or Path(executable).suffix.lower() in (".exe", ".com"):
        return [executable]
    # Windows npm 的 .cmd 会再经过 shell；改用真实 node.exe 执行官方 loader。
    loader = Path(executable).parent / "node_modules/@openai/codex/bin/codex.js"
    node = shutil.which("node")
    if Path(executable).stem.lower() == "codex" and loader.is_file() and node and Path(node).suffix.lower() == ".exe":
        return [node, str(loader)]
    raise memory.SafeError("Windows 启动器需要真实 .exe，或具有官方 Codex loader 的 npm 安装；拒绝经 batch 二次解析任务文本。")


def launch(project, executable="codex", agent_args=None, prompt=""):
    project = Path(project).resolve()
    config = memory.load_json(memory.safe_path(project, ".ddia/hooks/launcher.json"))
    skill_root = Path(config.get("skill_root", ""))
    enrollment = config.get("enrollment")
    if not skill_root.is_absolute() or not (skill_root / "SKILL.md").is_file():
        raise memory.SafeError("skill 包位置失效，请重新安装。")
    if not isinstance(enrollment, str) or not re.fullmatch(r"[a-f0-9]{32}", enrollment):
        raise memory.SafeError("launcher 绑定配置无效。")
    content = ("本会话使用 DDIA skill。以下是从实际文件加载的主入口完整内容；相对引用以目录 "
               + str(skill_root) + " 为准，按分层 map 按需读取。会话绑定由 SessionStart hook 完成。\n\n"
               + memory.bounded_read(skill_root / "SKILL.md") + "\n\n知识参考刷新结果：\n"
               + memory.refresh_knowledge(project) + "\n\n用户任务：\n" + prompt)
    args = list(agent_args or [])
    if any(arg in ("--dangerously-bypass-hook-trust", "--remote", "--worktree") for arg in args):
        raise memory.SafeError("此启动器只支持当前项目本地会话，不绕过 hook trust 或切换工作树。")
    command = [*executable_prefix(executable), *args, "-C", str(project), "--", content]
    if os.name == "nt" and len(subprocess.list2cmdline(command)) > 28000:
        raise memory.SafeError("启动参数接近 Windows 上限；请缩短任务文本，或启动后再补充任务。")
    environment = os.environ.copy()
    environment["DDIA_SESSION_ENROLLMENT"] = enrollment
    # 传递参数列表，不使用 shell；保留宿主内置模型指令和用户原有配置。
    return subprocess.run(command, cwd=project, env=environment).returncode


def main():
    parser = argparse.ArgumentParser(description="安装或启动 Codex DDIA 会话留存工具。")
    parser.add_argument("action", choices=("install", "uninstall", "launch"))
    parser.add_argument("--project", required=True)
    parser.add_argument("--agent-executable", default="codex")
    parser.add_argument("--agent-arg", action="append", default=[])
    parser.add_argument("--prompt", default="请先核对项目和需求，按 DDIA skill 开始证据驱动设计。")
    parser.add_argument("--knowledge-remote")
    parser.add_argument("--knowledge-branch")
    parser.add_argument("--project-id", "--repository-id", dest="project_id")
    parser.add_argument("--repository-path")
    parser.add_argument("--knowledge-path", "--knowledge-prefix", dest="knowledge_path")
    args = parser.parse_args()
    try:
        project = Path(args.project).resolve()
        if args.action == "launch":
            return launch(project, args.agent_executable, args.agent_arg, args.prompt)
        import distribution
        sync_options = None if args.action == "uninstall" else distribution.installation_options(
            project, args.project_id, args.repository_path, args.knowledge_remote, args.knowledge_branch, args.knowledge_path)
        install(project, uninstall=args.action == "uninstall", sync_options=sync_options)
        if sync_options:
            distribution.describe(sync_options)
        return 0
    except (memory.SafeError, OSError, ValueError):
        print(json.dumps({"status": "error", "reason": "安装或启动失败，请核对路径、Python、已有文件改动及宿主兼容性。"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
