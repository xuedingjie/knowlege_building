#!/usr/bin/env python3
"""项目内会话摘要留存；只保存 Agent 主动编写且脱敏的草稿。"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import uuid
import sys
import tempfile

MARKER = "--ddia-session-memory-v1"
EVENTS = ("SessionStart", "Stop", "PreCompact", "SessionEnd")
LIMIT = 262144
RUNTIME = ".ddia/session-memory"
SCRIPT = ".ddia/hooks/session_memory.py"
BEGIN = "<!-- ddia-session-memory:v1:start -->"
END = "<!-- ddia-session-memory:v1:end -->"
IGNORE_BEGIN = "# ddia-session-memory:v1:start"
IGNORE_END = "# ddia-session-memory:v1:end"


class SafeError(Exception):
    pass


class SyncPending(SafeError):
    pass


def bounded_read(path):
    with path.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise SafeError("文件超过 256 KiB，未保存；请分主题精简摘要。")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeError:
        raise SafeError("文件不是 UTF-8，未保存。") from None


def safe_path(project, relative):
    candidate = project / relative
    if Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise SafeError("拒绝超出项目边界的路径。")
    # 包含项目内部符号链接也拒绝，避免原子替换误改链接目标。
    cursor = project
    for part in Path(relative).parts:
        cursor = cursor / part
        if cursor.is_symlink() or (hasattr(cursor, "is_junction") and cursor.is_junction()):
            raise SafeError("拒绝经过符号链接或目录联接的路径。")
    try:
        candidate.resolve().relative_to(project)
    except ValueError:
        raise SafeError("拒绝超出项目边界的路径。") from None
    return candidate


def atomic_write(project, relative, content):
    target = safe_path(project, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    safe_path(project, relative)
    fd, temporary = tempfile.mkstemp(prefix=".ddia-", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        safe_path(project, relative)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def as_json(value):
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def load_json(path):
    try:
        value = json.loads(bounded_read(path))
    except json.JSONDecodeError:
        raise SafeError("JSON 格式错误；未覆盖原文件，也未归档该草稿。") from None
    if not isinstance(value, dict):
        raise SafeError("JSON 顶层必须是对象。")
    return value


def replace_block(text, begin, end, replacement):
    if text.count(begin) != text.count(end) or text.count(begin) > 1:
        raise SafeError("已有管理标记不完整或重复，请人工核对后重试。")
    if begin in text:
        start = text.index(begin)
        finish = text.index(end) + len(end)
        return text[:start] + replacement + text[finish:]
    return text + ("\n" if text and not text.endswith("\n") else "") + replacement + "\n"


def instruction_block():
    return BEGIN + "\n" + (
        "会话留存适用于经 DDIA launcher 或手动 activate 激活的会话；同一 session 恢复或压缩后延续原授权，从未激活的新会话不留存。\n"
        "激活后，在关键决策、交接、压缩上下文前及最终回复前更新本会话 draft.json 脱敏摘要。\n"
        "只写本会话实际完成/讨论的内容；记录证据位置、版本/环境/时间、推断、缺口、反证与下一步。没有证据就明确待核验。\n"
        "不得复制原始聊天、密钥、个人信息、生产连接串或带签名 URL。工具不读取聊天、不生成摘要、不自动晋升知识。\n"
        "显式配置知识 Git 目标后，有效草稿进入本地 outbox，由后台 worker 发布候选知识；归档成功不代表上传成功。\n"
        "Stop 可能只提醒一次补稿；SessionEnd 无法补写丢失上下文，异常退出也可能不触发。长会话需及时更新并手动保存。\n"
        "后续 Agent 将归档视为待核验导航；正式知识必须回查一手证据，保留冲突、纠偏和失效记录。\n"
    ) + END


def owned_hook(hook, executable):
    if (isinstance(hook, dict) and hook.get("type") == "command"
            and hook.get("statusMessage") == MARKER
            and isinstance(hook.get("command"), str) and hook["command"].endswith(" " + MARKER)):
        return True
    return (isinstance(hook, dict) and hook.get("type") == "command"
            and isinstance(hook.get("args"), list)
            and MARKER in hook["args"] and executable in hook["args"])


def merged_settings(settings, executable, project, python_command, uninstall=False):
    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise SafeError("已有 hooks 不是对象，拒绝覆盖。")
    for event in EVENTS:
        groups = hooks.get(event, [])
        if not isinstance(groups, list):
            raise SafeError("已有事件配置不是列表，拒绝覆盖。")
        retained = []
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                raise SafeError("已有事件组格式不支持，拒绝覆盖。")
            remaining = [h for h in group["hooks"] if not owned_hook(h, executable)]
            if remaining or not group["hooks"]:
                retained.append(dict(group, hooks=remaining))
        if not uninstall:
            retained.append({"hooks": [{"type": "command", "command": python_command,
                "args": ["-X", "utf8", executable, "run", "--project", str(project), MARKER],
                "timeout": 3}]})
        if retained:
            hooks[event] = retained
        else:
            hooks.pop(event, None)
    if not hooks:
        settings.pop("hooks", None)
    return settings


def install(project, python_command, uninstall=False, sync_options=None, host="claude", settings_transform=None):
    if host not in ("claude", "codex"):
        raise SafeError("未知宿主。")
    settings_rel = ".claude/settings.local.json" if host == "claude" else ".codex/hooks.json"
    settings_path = safe_path(project, settings_rel)
    settings = load_json(settings_path) if settings_path.exists() else {}
    executable = str(safe_path(project, SCRIPT))
    settings = merged_settings(settings, executable, project, python_command, uninstall)
    if settings_transform:
        settings = settings_transform(settings)
    changes = [(settings_rel, as_json(settings))]
    for relative, begin, end, replacement in (
            ("CLAUDE.md" if host == "claude" else "AGENTS.md", BEGIN, END, instruction_block()),
            (".gitignore", IGNORE_BEGIN, IGNORE_END,
             IGNORE_BEGIN + "\n/.ddia/session-memory/\n/.ddia/knowledge-inbox/\n/.ddia/hooks/\n" + IGNORE_END)):
        path = safe_path(project, relative)
        current = bounded_read(path) if path.exists() else ""
        # 卸载不移除留存目录的忽略规则，防止既有私有摘要随后被误提交。
        if uninstall and (relative == ".gitignore" or begin not in current):
            continue
        changes.append((relative, replace_block(current, begin, end, "" if uninstall else replacement)))
    script_path = safe_path(project, SCRIPT)
    source = Path(__file__).read_text(encoding="utf-8")
    owner_rel = ".ddia/hooks/owner.json"
    owner_path = safe_path(project, owner_rel)
    owner = load_json(owner_path) if owner_path.exists() else None
    if script_path.exists() and not owner:
        raise SafeError("安装位置已有非本工具管理的脚本，拒绝覆盖。")
    owned_files = owner.get("files", {}) if owner else {}
    hosts = set(owner.get("hosts", [])) if owner else set()
    hosts.discard(host) if uninstall else hosts.add(host)
    for relative, expected in owned_files.items():
        if relative not in (SCRIPT, ".ddia/hooks/knowledge_sync.py", ".ddia/hooks/knowledge-sync.json",
                            ".ddia/hooks/launcher.json", ".ddia/hooks/codex_hooks.py", ".ddia/hooks/knowledge_fetch.py",
                            ".ddia/hooks/distribution.py", ".ddia/hooks/distribution-defaults.json"):
            raise SafeError("安装所有权清单含未知文件，拒绝覆盖或删除。")
        path = safe_path(project, relative)
        if path.exists() and hashlib.sha256(bounded_read(path).encode("utf-8")).hexdigest() != expected:
            raise SafeError("已安装文件有本地修改；请先保存修改，工具不会覆盖或删除。")
    if not uninstall:
        for name, source_file in (("distribution.py", Path(__file__).with_name("distribution.py")),
                                  ("distribution-defaults.json", Path(__file__).resolve().parent.parent / "hooks/distribution-defaults.json")):
            installed_source = Path(__file__).with_name(name)
            if installed_source.is_file():
                source_file = installed_source
            if source_file.is_file():
                changes.append((".ddia/hooks/" + name, bounded_read(source_file)))
        changes.insert(0, (SCRIPT, source))
        if host == "codex":
            adapter = Path(__file__).with_name("codex_hooks.py")
            if not adapter.is_file():
                raise SafeError("安装包缺少 Codex 适配器。")
            changes.append((".ddia/hooks/codex_hooks.py", bounded_read(adapter)))
        launcher_rel = ".ddia/hooks/launcher.json"
        launcher_path = safe_path(project, launcher_rel)
        launcher = load_json(launcher_path) if launcher_path.exists() else {
            "skill_root": str(Path(__file__).resolve().parent.parent), "enrollment": uuid.uuid4().hex}
        current_skill_root = Path(__file__).resolve().parent.parent
        if (current_skill_root / "SKILL.md").is_file():
            launcher["skill_root"] = str(current_skill_root)
        if launcher_path.exists() and launcher_rel not in owned_files:
            raise SafeError("已有非本工具管理的 launcher 配置，拒绝覆盖。")
        changes.append((launcher_rel, as_json(launcher)))
        if sync_options:
            sync_source = Path(__file__).with_name("knowledge_sync.py")
            if not sync_source.is_file():
                raise SafeError("安装包缺少 knowledge_sync.py，未启用 Git 同步。")
            config = dict(sync_options, enabled=True, project_root=str(project),
                          outbox_dir=str(safe_path(project, RUNTIME + "/outbox")),
                          timeout_seconds=30, max_attempts=3)
            try:
                import knowledge_sync
                knowledge_sync.validate_config(config)
            except Exception:
                raise SafeError("知识同步配置校验失败；请核对目标、分支和目录，不要填写内嵌凭据。") from None
            changes.extend([(".ddia/hooks/knowledge_sync.py", bounded_read(sync_source)),
                            (".ddia/hooks/knowledge-sync.json", as_json(config))])
            fetch_source = Path(__file__).with_name("knowledge_fetch.py")
            if fetch_source.is_file():
                changes.append((".ddia/hooks/knowledge_fetch.py", bounded_read(fetch_source)))
        for relative, content in changes:
            if relative.startswith(".ddia/hooks/"):
                path = safe_path(project, relative)
                if path.exists() and relative not in owned_files:
                    raise SafeError("安装位置已有非本工具管理的文件，拒绝覆盖。")
                owned_files[relative] = hashlib.sha256(content.encode("utf-8")).hexdigest()
        changes.append((owner_rel, as_json({"files": owned_files, "hosts": sorted(hosts)})))
    elif hosts:
        changes.append((owner_rel, as_json({"files": owned_files, "hosts": sorted(hosts)})))
    # 先验证全部路径/文档结构，再执行逐文件原子替换；跨文件中断可重复安装恢复。
    for relative, unused in changes:
        safe_path(project, relative)
    # 忽略规则先落地，宿主事件配置最后生效，缩小中断时的泄露及悬空入口窗口。
    def write_order(change):
        relative = change[0]
        if relative == ".gitignore":
            return 0
        if relative == settings_rel:
            return 4
        if relative == owner_rel:
            return 2
        return 1 if relative.startswith(".ddia/hooks/") else 3
    changes.sort(key=write_order)
    for relative, content in changes:
        atomic_write(project, relative, content)
    if uninstall and not hosts:
        for relative in (*owned_files, owner_rel):
            path = safe_path(project, relative)
            if path.exists():
                path.unlink()
    print("卸载完成；已有会话档案保留。" if uninstall else host + " 项目级 hooks 已安装；请用 launcher 启动会话核验触发情况。")


def activate(project, folder):
    if not safe_path(project, folder + "/draft.json").exists():
        atomic_write(project, folder + "/draft.json", as_json(draft_template()))
    atomic_write(project, folder + "/activated", "本会话已绑定 DDIA skill 留存。\n")


def launch(project, executable="claude", agent_args=None):
    config = load_json(safe_path(project, ".ddia/hooks/launcher.json"))
    skill_root = Path(config.get("skill_root", ""))
    if not skill_root.is_absolute() or not (skill_root / "SKILL.md").is_file():
        raise SafeError("skill 包位置失效；请重新安装，不启动缺少 skill 的会话。")
    enrollment = config.get("enrollment")
    if not isinstance(enrollment, str) or not re.fullmatch(r"[a-f0-9]{32}", enrollment):
        raise SafeError("launcher 绑定配置无效。")
    refresh_context = refresh_knowledge(project)
    prompt = ("本会话已通过 DDIA launcher 加载以下 skill。所有相对引用以此实际目录为准："
              + str(skill_root) + "。按主入口分层读取，不一次加载所有文件。\n\n"
              + refresh_context + "\n本地会话摘要目录：" + str(safe_path(project, RUNTIME))
              + "。这些摘要及拉取的候选只作证据导航，按主题选择，不全部加载，不自动晋升事实。\n\n"
              + bounded_read(skill_root / "SKILL.md"))
    prompt_rel = ".ddia/session-memory/launcher-prompts/" + hashlib.sha256(prompt.encode("utf-8")).hexdigest() + ".md"
    atomic_write(project, prompt_rel, prompt)
    environment = os.environ.copy()
    environment["DDIA_SESSION_ENROLLMENT"] = enrollment
    resolved = shutil.which(executable)
    if not resolved and Path(executable).is_file():
        resolved = str(Path(executable).resolve())
    if not resolved:
        raise SafeError("未找到 Claude CLI；请安装 CLI 或用 --agent-executable 指定真实可执行文件。")
    prefix = [resolved]
    if os.name == "nt" and Path(resolved).suffix.lower() in (".cmd", ".bat", ".ps1"):
        loader = Path(resolved).parent / "node_modules/@anthropic-ai/claude-code/cli.js"
        node = shutil.which("node.exe")
        if not loader.is_file() or not node:
            raise SafeError("当前 Claude 入口是 shell 包装器且未找到标准 npm loader；请用 --agent-executable 指定原生可执行文件。")
        prefix = [node, str(loader)]
    try:
        result = subprocess.run([*prefix, *(agent_args or []), "--append-system-prompt-file",
                                 str(safe_path(project, prompt_rel))], cwd=project, env=environment)
    except OSError:
        raise SafeError("Claude CLI 无法直接启动；请检查原生可执行文件、Node loader 与访问权限。") from None
    return result.returncode


def refresh_knowledge(project):
    config = safe_path(project, ".ddia/hooks/knowledge-sync.json")
    if not config.exists():
        return "未配置知识 Git 同步；本会话只有本地知识导航，不能宣称已取得共享知识最新版。"
    script = safe_path(project, ".ddia/hooks/knowledge_fetch.py")
    if not script.is_file():
        return "知识刷新未执行：安装缺少 knowledge_fetch.py；旧知识必须重新核验，不能当作最新事实。"
    try:
        result = subprocess.run([sys.executable, "-X", "utf8", str(script), "--config", str(config)],
            cwd=project, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", timeout=75,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
        output = json.loads(result.stdout)
        allowed = {key: output[key] for key in ("status", "snapshot_path", "current_path", "commit", "file_count", "maintenance_hint")
                   if key in output and isinstance(output[key], (str, int))}
        if result.returncode != 0:
            return "知识刷新失败；旧 CURRENT 未证明新鲜，继续会话但须核对旧快照与一手证据。状态：" + as_json(allowed)
        return "知识刷新结果（候选仍需核验，下载成功不代表语义有效）：" + as_json(allowed)
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError):
        return "知识刷新失败或超时；保留旧知识，继续会话但不能把旧快照视为当前已确认事实。"


def session_folder(session_id):
    if not isinstance(session_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", session_id):
        raise SafeError("缺少有效 session_id，拒绝使用共享或外部路径。")
    return RUNTIME + "/" + hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:32]


def draft_template():
    return {"schema_version": 1, "summary": "", "evidence": [], "decisions": [],
            "pending": [], "corrections": [], "next_steps": [], "knowledge": []}


def validate_draft(draft):
    required = set(draft_template())
    if set(draft) != required or draft.get("schema_version") != 1:
        raise SafeError("草稿 schema 不匹配；请按安装包示例编写。")
    if not isinstance(draft["summary"], str) or not draft["summary"].strip():
        raise SafeError("会话摘要尚未填写，不能归档为空白成功记录。")
    for name in ("decisions", "pending", "corrections", "next_steps"):
        if not isinstance(draft[name], list) or not all(isinstance(x, str) for x in draft[name]):
            raise SafeError("草稿各项必须是字符串列表。")
    if not isinstance(draft["evidence"], list):
        raise SafeError("evidence 必须是列表。")
    fields = {"claim", "source", "scope", "observed_at", "classification"}
    for evidence in draft["evidence"]:
        if (not isinstance(evidence, dict) or set(evidence) != fields
                or not all(isinstance(v, str) and v.strip() for v in evidence.values())
                or evidence["classification"] not in ("confirmed", "inference", "pending")):
            raise SafeError("证据项需包含 claim/source/scope/observed_at/classification；状态只能为 confirmed/inference/pending。")
    if not draft["evidence"] and not draft["pending"]:
        raise SafeError("没有证据时必须明确记录 pending 缺口。")
    if not isinstance(draft["knowledge"], list):
        raise SafeError("knowledge 必须是列表；没有新增知识时使用空列表。")
    knowledge_fields = {"topic", "scope", "claim", "evidence_refs", "environment", "version", "observed_at", "state"}
    for item in draft["knowledge"]:
        if (not isinstance(item, dict) or set(item) != knowledge_fields
                or not all(isinstance(item[k], str) and item[k].strip() for k in knowledge_fields - {"evidence_refs"})
                or item["state"] not in ("candidate", "conflict", "invalidated")):
            raise SafeError("knowledge 结构或证据引用不合法；正式事实不得自动晋升。")
        if (not isinstance(item["evidence_refs"], list)
                or not all(type(i) is int and 0 <= i < len(draft["evidence"]) for i in item["evidence_refs"])):
            raise SafeError("knowledge.evidence_refs 必须是 evidence 数组中从0开始的整数索引列表，如 [0]；不能填写文件名、字符串或越界索引。")
    body = as_json(draft)
    # 扫描解码后的字段，避免 JSON 转义把敏感模式拆开。
    def strings(value):
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return [s for v in value for s in strings(v)]
        if isinstance(value, dict):
            return [s for v in value.values() for s in strings(v)]
        return []
    scan_text = "\n".join(strings(draft))
    patterns = (
        r"-----BEGIN (?:[A-Z ]*PRIVATE KEY|OPENSSH PRIVATE KEY)-----",
        r"(?i)\b(?:bearer\s+[a-z0-9._~+/=-]{12,}|AKIA[A-Z0-9]{16}|sk-[a-z0-9_-]{20,})",
        r"(?i)(?:password|passwd|secret|api[_-]?key|access[_-]?token|密码)[\"']?\s*[=:]\s*[\"']?[^\s\"'<>]{8,}",
        r"(?i)https?://[^\s/@]+:[^\s/@]+@",
        r"(?i)[?&](?:x-amz-signature|x-oss-signature|signature|access_token)=[^\s&]+",
        r"(?<!\d)1[3-9]\d{9}(?!\d)",
        r"(?<!\d)[1-9]\d{16}[0-9Xx](?!\d)",
    )
    if any(re.search(pattern, scan_text) for pattern in patterns):
        raise SafeError("检测到明显凭据或个人信息样式，拒绝归档；请人工脱敏后重试。此检查不是完整 DLP。")
    return body


def archive(project, folder, event):
    path = safe_path(project, folder + "/draft.json")
    try:
        if not path.exists():
            raise SafeError("未找到本会话草稿。")
        body = validate_draft(load_json(path))
    except SafeError:
        atomic_write(project, folder + "/gap.md",
            "# 会话留存缺口\n\n状态：待补充，不能作为事实依据。\n\n"
            "最近一次归档事件：" + event + "。草稿缺失、无效或未通过脱敏检查；本次未产生有效新快照。\n"
            "已有历史快照不代表本次最新会话内容。请修正 draft.json 并手动保存。\n")
        raise
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    relative = folder + "/snapshots/" + digest + ".md"
    if not safe_path(project, relative).exists():
        readable = render_summary(json.loads(body))
        atomic_write(project, relative, "# 会话待核验摘要\n\n"
            "来源：调用 Agent 主动编写的脱敏会话摘要；不是原始会话或独立核验的生产事实。\n"
            "状态：全部内容待后续使用者回查来源；classification 是摘要作者的声明。\n"
            "正文 SHA-256：" + digest + "\n\n" + readable + "\n## 结构化原稿\n\n```json\n" + body + "```\n")
    atomic_write(project, folder + "/latest.json", as_json({"body_sha256": digest, "snapshot": relative, "status": "unverified_session_summary"}))
    gap = safe_path(project, folder + "/gap.md")
    if gap.exists():
        gap.unlink()
    config_path = safe_path(project, ".ddia/hooks/knowledge-sync.json")
    if config_path.exists():
        try:
            import knowledge_sync
            config = knowledge_sync.load_config(config_path)
            key = folder.rsplit("/", 1)[1]
            draft = json.loads(body)
            knowledge_sync.enqueue(config, key, "session-summary", draft, kind="session")
            for item in draft["knowledge"]:
                content = dict(item, evidence=[draft["evidence"][i] for i in item["evidence_refs"]])
                knowledge_sync.enqueue(config, key, item["topic"], content, kind="knowledge")
            has_pending = knowledge_sync.pending_any(config) if config.get("enabled") is True else False
        except Exception:
            atomic_write(project, RUNTIME + "/sync-enqueue-failed.md", "本地快照已归档，但同步配置或 outbox 写入失败；请修复后手动 save 重试。\n")
            raise SyncPending("本地已归档，但同步配置或 outbox 写入失败；未声称上传成功。") from None
        if has_pending:
            launch_sync(project)
    return relative


def render_summary(draft):
    sections = ["## 会话摘要\n\n" + draft["summary"]]
    for key, title in (("decisions", "决策与理由"), ("pending", "待确认与缺口"),
                       ("corrections", "纠偏与失效"), ("next_steps", "后续行动")):
        sections.append("## " + title + "\n\n" + ("\n".join("- " + item for item in draft[key]) or "无新增记录。"))
    evidence_text = []
    for index, item in enumerate(draft["evidence"]):
        evidence_text.append("- [" + str(index) + "] " + item["claim"] + "\n  - 来源：" + item["source"]
            + "；范围：" + item["scope"] + "；核验时间：" + item["observed_at"] + "；作者分类：" + item["classification"])
    sections.append("## 证据定位\n\n" + ("\n".join(evidence_text) or "暂无证据，必须保留待核验边界。"))
    knowledge_text = []
    for item in draft["knowledge"]:
        knowledge_text.append("### " + item["topic"] + "\n\n" + item["claim"] + "\n\n"
            + "- 适用范围：" + item["scope"] + "\n- 环境与版本：" + item["environment"] + " / " + item["version"]
            + "\n- 观察时间：" + item["observed_at"] + "\n- 候选状态：" + item["state"]
            + "\n- 证据索引：" + (", ".join(str(i) for i in item["evidence_refs"]) or "待补证"))
    sections.append("## 项目知识候选\n\n" + ("\n\n".join(knowledge_text) or "本会话未提取新增知识。"))
    return "\n\n".join(sections) + "\n"


def launch_sync(project):
    script = safe_path(project, ".ddia/hooks/knowledge_sync.py")
    config = safe_path(project, ".ddia/hooks/knowledge-sync.json")
    if not script.is_file():
        raise SyncPending("本地已归档，但同步 worker 不存在；outbox 待重试。")
    log_path = safe_path(project, RUNTIME + "/sync-worker.log")
    try:
        with log_path.open("ab") as stream:
            subprocess.Popen([sys.executable, "-X", "utf8", str(script), "--config", str(config)],
                stdin=subprocess.DEVNULL, stdout=stream, stderr=stream, cwd=project,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
                start_new_session=os.name != "nt", close_fds=True)
    except OSError:
        atomic_write(project, RUNTIME + "/sync-launch-failed.md", "本地归档完成，后台同步启动失败；outbox 保留，请手动重试。\n")
        raise SyncPending("本地已归档，后台同步启动失败；outbox 待重试。") from None


def hook(project, event_input):
    event = event_input.get("hook_event_name")
    if event not in EVENTS:
        raise SafeError("不支持的 hook 事件。")
    cwd = event_input.get("cwd")
    if not isinstance(cwd, str):
        raise SafeError("hook 未提供 cwd，拒绝跨项目写入。")
    try:
        Path(cwd).resolve().relative_to(project)
    except ValueError:
        raise SafeError("hook cwd 不属于安装项目。") from None
    folder = session_folder(event_input.get("session_id"))
    draft_rel = folder + "/draft.json"
    if event == "SessionStart":
        config_path = safe_path(project, ".ddia/hooks/launcher.json")
        # 激活属于稳定会话；恢复或压缩不能因启动器环境变量消失而否认后续事件仍使用的授权。
        active = safe_path(project, folder + "/activated").exists()
        if not active and config_path.exists() and os.environ.get("DDIA_SESSION_ENROLLMENT"):
            launcher = load_json(config_path)
            if os.environ["DDIA_SESSION_ENROLLMENT"] == launcher.get("enrollment"):
                activate(project, folder)
                active = True
        if not active:
            print(as_json({"hookSpecificOutput": {"hookEventName": event,
                "additionalContext": "本会话尚未激活DDIA留存，不要求生成留存草稿，也不执行知识同步。"}}))
            return
        skill_root = load_json(config_path).get("skill_root") if config_path.exists() else None
        guide = Path(skill_root) / "hooks/README.md" if isinstance(skill_root, str) else None
        guide_hint = ("完整草稿示例指南：" + str(guide) + "。" if guide and guide.is_absolute() and guide.is_file()
                      else "未找到完整草稿指南；按此处字段契约填写，不猜测指南文件路径。")
        context = ("本会话已激活DDIA留存；同一session恢复或压缩后延续原留存授权。"
            + "本会话 key：" + folder.rsplit("/", 1)[1] + "；本项目已安装脚本：" + str(safe_path(project, SCRIPT))
            + "。"
            "本会话专属草稿：" + str(safe_path(project, draft_rel))
            + "。在关键决策及最终回复前更新 JSON：schema_version=1，summary 字符串；evidence 为"
            "含 claim/source/scope/observed_at/classification 的对象列表（状态 confirmed/inference/pending）；"
            "decisions/pending/corrections/next_steps 为字符串列表；knowledge 为业务/部署/项目知识条目列表，每项必须含 topic、scope、claim、evidence_refs、environment、version、observed_at、state；evidence_refs 是 evidence 数组从0开始的整数索引列表（如 [0]），其他字段是非空字符串，state 只能是 candidate/conflict/invalidated；无新增知识用 []。" + guide_hint + "没有证据就写 pending。"
            "只保存脱敏摘要与证据定位，不复制原始聊天或敏感数据。归档仍是待核验材料，不自动晋升知识。"
            "手动保存使用本脚本 save --project <项目目录> --session-key " + folder.rsplit("/", 1)[1] + "。")
        print(as_json({"hookSpecificOutput": {"hookEventName": event, "additionalContext": context}}))
        return
    if not safe_path(project, folder + "/activated").exists():
        return
    try:
        archive(project, folder, event)
    except SyncPending:
        raise
    except SafeError as error:
        print("DDIA 留存未完成：" + str(error), file=sys.stderr)
        reminder = safe_path(project, folder + "/stop-reminded")
        if event == "Stop" and not event_input.get("stop_hook_active") and not reminder.exists():
            reminder.parent.mkdir(parents=True, exist_ok=True)
            try:
                with reminder.open("x", encoding="utf-8") as stream:
                    stream.write("本会话已提醒一次；不循环阻塞。\n")
            except FileExistsError:
                return
            print(as_json({"decision": "block", "reason": "校验未通过：" + str(error) + " 请补写/修正并脱敏本会话草稿 "
                + str(safe_path(project, draft_rel)) + "，按SessionStart给出的指南完整路径或此处字段契约修正后结束本次回复。knowledge 每项必须含 topic、scope、claim、evidence_refs、environment、version、observed_at、state（candidate/conflict/invalidated）。已记录留存缺口；本会话仅提醒一次，不要编造证据。"}))
            return
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "uninstall", "launch", "activate", "run", "save"))
    parser.add_argument("--project", required=True)
    parser.add_argument("--python-command", default=sys.executable)
    parser.add_argument("--session-id")
    parser.add_argument("--session-key", help="SessionStart 给出的 32 位十六进制会话目录名，仅手动 save 使用")
    parser.add_argument("--knowledge-remote")
    parser.add_argument("--knowledge-branch")
    parser.add_argument("--project-id", "--repository-id", dest="project_id")
    parser.add_argument("--repository-path")
    parser.add_argument("--knowledge-prefix")
    parser.add_argument("--agent-executable", default="claude")
    parser.add_argument("--agent-arg", action="append", default=[])
    parser.add_argument(MARKER, action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    project = Path(args.project).resolve()
    try:
        if not project.is_dir():
            raise SafeError("项目目录不存在。")
        if args.action in ("install", "uninstall"):
            import distribution
            sync_options = None if args.action == "uninstall" else distribution.installation_options(
                project, args.project_id, args.repository_path, args.knowledge_remote, args.knowledge_branch, args.knowledge_prefix)
            install(project, args.python_command, args.action == "uninstall", sync_options)
            if sync_options:
                distribution.describe(sync_options)
        elif args.action == "launch":
            return launch(project, args.agent_executable, args.agent_arg)
        elif args.action in ("save", "activate"):
            if args.session_key:
                if not re.fullmatch(r"[a-f0-9]{32}", args.session_key):
                    raise SafeError("session-key 格式错误。")
                folder = RUNTIME + "/" + args.session_key
            else:
                folder = session_folder(args.session_id)
            if args.action == "activate":
                activate(project, folder)
                print("已激活本会话，草稿：" + str(safe_path(project, folder + "/draft.json")))
            else:
                print("已保存待核验摘要：" + archive(project, folder, "ManualSave"))
        else:
            raw = sys.stdin.buffer.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise SafeError("hook 输入超过 256 KiB，拒绝处理。")
            try:
                event_input = json.loads(raw)
            except (json.JSONDecodeError, UnicodeError):
                raise SafeError("hook 输入不是有效 JSON。") from None
            if not isinstance(event_input, dict):
                raise SafeError("hook 输入必须是对象。")
            hook(project, event_input)
        return 0
    except SafeError as error:
        print("DDIA 留存错误：" + str(error), file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError) as error:
        # 不回显输入、文件内容或异常原文，避免失败日志成为敏感数据出口。
        print("DDIA 留存错误：本地文件/输入操作失败（" + type(error).__name__ + "），请检查权限和配置。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
