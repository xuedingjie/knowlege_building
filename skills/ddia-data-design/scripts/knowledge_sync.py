#!/usr/bin/env python3
"""将已审核分享范围的知识候选追加至明确指定的 Git 仓库；不裁决事实。"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
import time
from urllib.parse import urlsplit


class SyncError(Exception):
    pass


def canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def digest(value):
    return hashlib.sha256(value).hexdigest()


def markdown(value, body):
    """面向阅读的派生文档保留原始来源和候选状态，不做自动事实晋升。"""
    content = value["content"]
    lines = ["# " + value["topic"].replace("\n", " "), "", "状态：待融合、待核验；同主题的其他来源必须一并阅读。", "",
             "- 项目：" + value["project_id"], "- 来源：" + value["source_id"],
             "- 类型：" + value["kind"], "- 机器正文 SHA-256：" + digest(body), ""]
    for key, label in (("claim", "候选断言"), ("scope", "适用范围"), ("environment", "环境"),
                       ("version", "版本"), ("observed_at", "观察时间"), ("state", "来源声明状态"), ("summary", "会话摘要")):
        if key in content:
            lines.extend(["## " + label, "", str(content[key]), ""])
    lines.extend(["## 证据与完整上下文", "", "以下内容保留来源作者的表述；需回到原始证据纠偏，Git 合并不代表语义一致。", ""])
    text = canonical(content).decode("utf-8").rstrip()
    fence = "`" * (max([len(x) for x in re.findall(r"`+", text)] or [2]) + 1)
    lines.extend([fence + "json", text, fence, ""])
    return "\n".join(lines).encode("utf-8")


def segment(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 300:
        raise SyncError("来源、主题或项目标识缺失或过长。")
    label = re.sub(r"[^A-Za-z0-9_-]+", "-", value).strip("-")[:32] or "topic"
    return label + "-" + digest(value.encode("utf-8"))[:16]


def confined(root, path):
    root = Path(root).resolve()
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = root / candidate
    # 已有父目录的符号链接不能把写入带出受控目录。
    resolved = candidate.resolve()
    if resolved == root or root not in resolved.parents:
        raise SyncError("目标路径超出明确配置的项目范围。")
    for parent in [candidate, *candidate.parents]:
        if parent == root:
            break
        if parent.is_symlink():
            raise SyncError("拒绝通过符号链接读写知识目录。")
    return resolved


def load_config(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SyncError("无法读取知识同步配置。") from None
    return validate_config(value)


def validate_config(config):
    config = dict(config)
    if not isinstance(config.get("enabled"), bool):
        raise SyncError("必须显式配置 enabled，不能隐式授权远端上传。")
    root = Path(config.get("project_root", ""))
    if not root.is_absolute() or not root.is_dir():
        raise SyncError("project_root 必须是现有项目绝对路径。")
    config["project_root"] = str(root.resolve())
    config["outbox_dir"] = str(confined(root, config.get("outbox_dir", "")))
    remote = config.get("remote")
    if not isinstance(remote, str) or not remote or remote.startswith("-") or any(c in remote for c in "\r\n\0"):
        raise SyncError("必须显式指定知识仓库 remote。")
    url = urlsplit(remote)
    if url.password or (url.scheme in ("http", "https") and (url.username or url.query or url.fragment)):
        raise SyncError("知识远端不能内嵌 HTTP 凭据或查询参数。")
    if "::" in remote or (url.scheme and url.scheme not in ("ssh", "http", "https", "file") and not Path(remote).is_absolute()):
        raise SyncError("不支持此远端传输方式。")
    branch = config.get("branch", "")
    if (not isinstance(branch, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]*", branch)
            or ".." in branch or "//" in branch or branch.endswith(("/", ".", ".lock"))):
        raise SyncError("branch 必须是明确的有效分支名。")
    prefix = config.get("path_prefix", "")
    if (not isinstance(prefix, str) or not prefix or "\\" in prefix
            or PurePosixPath(prefix).is_absolute()
            or any(x in ("", ".", "..", ".git") or not re.fullmatch(r"[A-Za-z0-9_-]+", x) for x in prefix.split("/"))):
        raise SyncError("path_prefix 必须是明确且安全的相对目录。")
    segment(config.get("project_id"))
    project_namespace(config)
    mirrors = config.get("mirrors", [])
    if not isinstance(mirrors, list) or len(mirrors) > 1:
        raise SyncError("当前工具支持一个知识主目标和一个共享镜像目标。")
    for mirror in mirrors:
        if (not isinstance(mirror, dict) or set(mirror) != {"remote", "branch", "path_prefix", "role"}
                or mirror["role"] != "shared"):
            raise SyncError("共享镜像配置结构错误。")
        validate_config({**config, **mirror, "mirrors": []})
    for name, default, minimum, maximum in (("max_attempts", 3, 1, 5), ("timeout_seconds", 60, 1, 300), ("max_files", 128, 1, 1000)):
        number = config.get(name, default)
        if type(number) is not int or not minimum <= number <= maximum:
            raise SyncError("同步次数、时间或文件数量预算无效。")
        config[name] = number
    return config


def project_namespace(config):
    """共享身份采用代码仓库标识与仓库内路径，兼容旧的单项目标识配置。"""
    repository = config.get("repository_id")
    if repository is None:
        return segment(config.get("project_id"))
    relative = config.get("repository_path")
    if not isinstance(repository, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,159}", repository):
        raise SyncError("代码仓库标识无效。")
    if not isinstance(relative, str) or not relative or "\\" in relative or PurePosixPath(relative).is_absolute():
        raise SyncError("仓库内路径无效。")
    if any(p in ("..", ".git") or not re.fullmatch(r"[A-Za-z0-9_.-]+", p) for p in PurePosixPath(relative).parts):
        raise SyncError("仓库内路径越界。")
    normalized = PurePosixPath(relative).as_posix()
    if config["project_id"] != repository + "::" + normalized:
        raise SyncError("项目身份与代码仓库标识/路径不一致。")
    return repository + ("/root" if normalized == "." else "/paths/" + normalized)


def destinations(config):
    """每个远端有独立回执；镜像不是主目标成功后的可忽略通知。"""
    config = validate_config(config)
    result = []
    for override in [{"role": "primary"}, *config.get("mirrors", [])]:
        target = validate_config({**config, **override, "mirrors": []})
        if not any(remote_scope(existing) == remote_scope(target) for existing in result):
            result.append(target)
    return result


def pending_any(config):
    return any(pending_files(target) for target in destinations(config))


def atomic_bytes(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".write-", dir=str(path.parent))
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def confirm_receipt(path, value):
    """等价远端确认可复用，避免并发进程替换正在被读取的 Windows 回执。"""
    def already_confirmed():
        try:
            existing = json.loads(path.read_bytes())
        except FileNotFoundError:
            return False
        if (not isinstance(existing, dict)
                or any(existing.get(key) != value[key] for key in ('status', 'remote_path', 'sha256'))
                or not re.fullmatch(r'[0-9a-f]{40,64}', str(existing.get('remote_commit', '')))):
            raise SyncError("已有回执不匹配，保留原样待核验。")
        return True

    if already_confirmed():
        return
    try:
        atomic_bytes(path, canonical(value))
    except PermissionError:
        # 只在另一进程已经写下等价确认时收敛；真实权限失败继续上报。
        if not already_confirmed():
            raise


def enqueue(config, source_id, topic, content, kind="session"):
    """仅持久化调用方已脱敏内容；enabled 不控制本地留存。"""
    config = validate_config(config)
    segment(source_id)
    segment(topic)
    if kind not in ("session", "knowledge") or not isinstance(content, dict):
        raise SyncError("候选类型或正文无效。")
    value = {"schema_version": 1, "project_id": config["project_id"], "source_id": source_id,
             "topic": topic, "kind": kind, "review_status": "pending_fusion", "content": content}
    body = canonical(value)
    if len(body) > 1024 * 1024:
        raise SyncError("单个候选超过 1 MiB；请按完整语义拆分，禁止截断。")
    path = confined(config["project_root"], Path(config["outbox_dir"]) / (digest(body) + ".json"))
    if path.exists() and path.read_bytes() != body:
        raise SyncError("不可变 outbox 文件发生冲突。")
    if not path.exists():
        atomic_bytes(path, body)
    companion = confined(config["project_root"], path.with_suffix(".md"))
    rendered = markdown(value, body)
    if companion.exists() and companion.read_bytes() != rendered:
        raise SyncError("不可变 Markdown 伴随文档发生冲突。")
    if not companion.exists():
        atomic_bytes(companion, rendered)
    return path


def pending_files(config):
    outbox = Path(config["outbox_dir"])
    if not outbox.exists():
        return []
    result = []
    selected = 0
    scope = remote_scope(config)
    for path in sorted(outbox.glob("*.json")):
        path = confined(config["project_root"], path)
        if path.stat().st_size > 1024 * 1024:
            raise SyncError("outbox 文件超出大小限制。")
        body = path.read_bytes()
        try:
            value = json.loads(body)
        except (ValueError, UnicodeError):
            raise SyncError("outbox 存在无效 JSON，保持原样待修正。") from None
        required = {"schema_version", "project_id", "source_id", "topic", "kind", "review_status", "content"}
        if (not isinstance(value, dict) or set(value) != required or value["schema_version"] != 1 or value["project_id"] != config["project_id"]
                or value["kind"] not in ("session", "knowledge") or value["review_status"] != "pending_fusion"
                or not isinstance(value["content"], dict) or canonical(value) != body or path.stem != digest(body)):
            raise SyncError("outbox 完整性或项目归属校验失败。")
        relative = "/".join((config["path_prefix"], project_namespace(config), "candidates",
                             segment(value["topic"]), segment(value["source_id"]) + "-" + digest(body) + ".json"))
        found = False
        for extension, document in (("json", body), ("md", markdown(value, body))):
            local = confined(config["project_root"], path.with_suffix("." + extension))
            remote = str(PurePosixPath(relative).with_suffix("." + extension))
            if local.exists() and local.read_bytes() != document:
                raise SyncError("不可变候选伴随文档校验失败。")
            if not local.exists():
                atomic_bytes(local, document)
            receipt_path = confined(config["project_root"], outbox / ".receipts" / scope / (local.name + ".json"))
            if receipt_path.exists():
                try:
                    receipt = json.loads(receipt_path.read_bytes())
                except (ValueError, UnicodeError):
                    raise SyncError("同步回执损坏，需核对后重试。") from None
                if receipt.get("status") == "synced" and receipt.get("sha256") == digest(document) and receipt.get("remote_path") == remote:
                    continue
            result.append((local, remote, document))
            found = True
        selected += int(found)
        if selected >= config["max_files"]:
            break
    return result


def remote_scope(config):
    return digest(canonical({k: config[k] for k in ("remote", "branch", "project_id", "path_prefix")}))


def remove_owned(path):
    # Windows Git 对象可能只读；只对已确认任务目录中的文件恢复写权限。
    def writable_retry(function, name, error):
        os.chmod(name, stat.S_IWRITE | stat.S_IREAD)
        function(name)
    shutil.rmtree(path, onerror=writable_retry)


def run_git(arguments, cwd, deadline, check=True):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise SyncError("同步总时间预算已用尽，outbox 保留待重试。")
    environment = os.environ.copy()
    environment.update({"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never",
                        "GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o ConnectTimeout=5",
                        "GIT_CONFIG_NOSYSTEM": "1"})
    # 不输出 Git stderr：其中可能回显配置中的远端地址或凭据。
    try:
        process = subprocess.run(["git", "-c", "core.hooksPath=" + str(Path(cwd).resolve() / ".git/ddia-disabled-hooks"), "-c", "commit.gpgsign=false",
                                  "-c", "core.autocrlf=false", "-c", "core.longpaths=true", *arguments], cwd=cwd, env=environment,
                                 input=b"", stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 timeout=min(20, remaining))
    except subprocess.TimeoutExpired:
        raise SyncError("Git 操作超时，远端结果可能未知；outbox 保留待确认。") from None
    except OSError:
        raise SyncError("无法启动 Git。") from None
    if check and process.returncode:
        raise SyncError("Git 操作失败；请检查网络、认证与分支权限，outbox 保留。")
    return process


def fetch_branch(repo, config, deadline):
    ref = "refs/heads/" + config["branch"]
    refs = run_git(["ls-remote", "--refs", "origin", ref], repo, deadline).stdout.strip()
    if not refs:
        return None
    run_git(["fetch", "--no-tags", "origin", ref], repo, deadline)
    return run_git(["rev-parse", "FETCH_HEAD"], repo, deadline).stdout.decode().strip()


def expected_present(repo, commit, files, deadline):
    if commit is None:
        return False
    for _, relative, body in files:
        output = run_git(["cat-file", "blob", commit + ":" + relative], repo, deadline, check=False)
        if output.returncode or output.stdout != body:
            return False
    return True


def sync_outbox(config):
    config = validate_config(config)
    files = pending_files(config)
    result = {"status": "pending", "confirmed": 0, "selected": len(files), "attempts": 0}
    if not config["enabled"]:
        return {**result, "status": "disabled"}
    if not files:
        return {**result, "status": "empty"}
    deadline = time.monotonic() + config["timeout_seconds"]
    # 每次调用独占临时仓库，并发调用不会争用用户工作树或共同 clone。
    parent = Path(tempfile.gettempdir()).resolve()
    owned = Path(tempfile.mkdtemp(prefix="ddia-sync-", dir=parent)).resolve()
    repo = owned / "repository"
    try:
        for attempt in range(config["max_attempts"]):
            result["attempts"] = attempt + 1
            # 重建本次独占 checkout，仅重放本批不可变文件，不进行文本冲突裁决。
            if repo.exists():
                if repo.resolve().parent != owned:
                    raise SyncError("临时仓库清理范围不匹配。")
                remove_owned(repo)
            run_git(["init", "--template=", str(repo)], owned, deadline)
            run_git(["remote", "add", "origin", config["remote"]], repo, deadline)
            commit = fetch_branch(repo, config, deadline)
            if expected_present(repo, commit, files, deadline):
                break
            if commit:
                run_git(["checkout", "--detach", commit], repo, deadline)
            for _, relative, body in files:
                target = confined(repo, relative)
                if target.exists():
                    if target.read_bytes() != body:
                        raise SyncError("远端不可变候选发生内容冲突，拒绝覆盖。")
                else:
                    atomic_bytes(target, body)
            # 精确暂存本批路径；其他目录和事实主文档不会进入提交。
            run_git(["add", "--", *[relative for _, relative, _ in files]], repo, deadline)
            run_git(["-c", "user.name=DDIA Knowledge Sync", "-c", "user.email=ddia-sync@localhost",
                     "commit", "-m", "docs(knowledge): append unverified evidence candidates"], repo, deadline)
            try:
                run_git(["push", "origin", "HEAD:refs/heads/" + config["branch"]], repo, deadline, check=False)
            except SyncError:
                # push 响应丢失时先查实际远端内容，不按退出码推进同步标记。
                pass
            commit = fetch_branch(repo, config, deadline)
            if expected_present(repo, commit, files, deadline):
                break
        else:
            return {**result, "reason": "并发变更或推送拒绝；有界重试结束，保留 outbox。"}
        scope = remote_scope(config)
        for path, relative, body in files:
            receipt = confined(config["project_root"], Path(config["outbox_dir"]) / ".receipts" / scope / (path.name + ".json"))
            confirm_receipt(receipt, {"status": "synced", "remote_commit": commit,
                                     "remote_path": relative, "sha256": digest(body)})
        return {**result, "status": "synced", "confirmed": len(files), "remote_commit": commit}
    except SyncError as error:
        return {**result, "reason": str(error)}
    finally:
        if owned.parent != parent or not owned.name.startswith("ddia-sync-"):
            raise SyncError("拒绝清理无法确认归属的临时目录。")
        remove_owned(owned)


def sync_destinations(config):
    results = []
    for target in destinations(config):
        deadline = time.monotonic() + target["timeout_seconds"]
        confirmed = 0
        batches = 0
        result = {"status": "pending"}
        while deadline - time.monotonic() >= 1:
            current = {**target, "timeout_seconds": max(1, int(deadline - time.monotonic()))}
            result = sync_outbox(current)
            confirmed += result["confirmed"]
            batches += 1
            if result["status"] != "synced" or not pending_files(target):
                break
        remaining = bool(pending_files(target))
        if remaining and result["status"] == "synced":
            result = {**result, "status": "pending", "reason": "目标预算用尽，剩余候选留在本地。"}
        results.append({**result, "role": target.get("role", "primary"), "confirmed": confirmed,
                        "batches": batches, "remaining_pending": remaining})
    failed = [r for r in results if r["status"] not in ("synced", "empty", "disabled")]
    status = ("partial" if len(failed) < len(results) else "pending") if failed else (
        "disabled" if not config["enabled"] else "synced" if any(r["confirmed"] for r in results) else "empty")
    return dict(status=status, targets=results, confirmed=sum(r["confirmed"] for r in results),
                batches=sum(r["batches"] for r in results), remaining_pending=any(r["remaining_pending"] for r in results))


def main():
    parser = argparse.ArgumentParser(description="同步显式授权知识仓库中的待融合候选；不修改业务工作树。")
    parser.add_argument("--config", required=True)
    args = parser.parse_args()
    try:
        config = load_config(args.config)
        result = sync_destinations(config)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["status"] in ("synced", "empty", "disabled") else 1
    except (SyncError, OSError, ValueError):
        print(json.dumps({"status": "pending", "reason": "配置、路径或本地读写校验失败，未确认同步。"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
