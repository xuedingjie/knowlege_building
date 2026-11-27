#!/usr/bin/env python3
"""只读拉取本项目知识；完整验证后激活快照，不自动融合或晋升事实。"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path, PurePosixPath
import re
import signal
import subprocess
import tempfile
import threading
import time

from knowledge_sync import (SyncError, atomic_bytes, canonical, confined, digest, load_config,
                            markdown, remote_scope, remove_owned, run_git, segment, validate_config,
                            project_namespace, destinations)


def budgets(config):
    # 以下均为人为工具预算，不代表项目实际规模；超限拒绝整批，不截断知识。
    result = {}
    for name, default, maximum in (("fetch_max_files", 1000, 5000),
                                   ("fetch_max_bytes", 16 * 1024 * 1024, 256 * 1024 * 1024)):
        value = config.get(name, default)
        if type(value) is not int or not 1 <= value <= maximum:
            raise SyncError("知识拉取文件数或字节预算无效。")
        result[name] = value
    return result


def bounded_git(args, repo, deadline, limit, disk_limit):
    """限制命令输出与临时仓库大小；过滤协议不受支持时也不能无限下载。"""
    environment = os.environ.copy()
    for key in list(environment):
        if key.startswith("GIT_CONFIG_") or key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_OBJECT_DIRECTORY",
                                                     "GIT_ALTERNATE_OBJECT_DIRECTORIES"):
            environment.pop(key, None)
    environment.update({"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never",
                        "GIT_CONFIG_NOSYSTEM": "1", "GIT_NO_REPLACE_OBJECTS": "1",
                        "GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o ConnectTimeout=5"})
    process = subprocess.Popen(["git", "-c", "core.hooksPath=" + str(Path(repo).resolve() / ".git/ddia-disabled-hooks"), "-c", "core.longpaths=true",
                                "-c", "protocol.ext.allow=never", *args], cwd=repo, env=environment,
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               start_new_session=os.name != "nt")
    output = bytearray()
    overflow = threading.Event()

    def read_output():
        while True:
            chunk = process.stdout.read(min(65536, limit + 1 - len(output)))
            if not chunk:
                return
            output.extend(chunk)
            if len(output) > limit:
                overflow.set()
                return

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    try:
        while process.poll() is None:
            if overflow.is_set():
                raise SyncError("Git 输出超过工具预算，旧快照保留。")
            if time.monotonic() >= deadline:
                raise SyncError("知识拉取超过总时间预算，旧快照保留。")
            size = 0
            count = 0
            for base, directories, files in os.walk(repo):
                count += len(directories) + len(files)
                if count > 50000:
                    raise SyncError("临时 Git 对象数量超过工具预算。")
                for name in files:
                    try:
                        size += (Path(base) / name).stat().st_size
                    except FileNotFoundError:
                        continue
                    if size > disk_limit:
                        raise SyncError("临时 Git 数据超过工具预算，旧快照保留。")
            time.sleep(0.02)
        reader.join(timeout=max(0.1, deadline - time.monotonic()))
        if reader.is_alive() or overflow.is_set() or process.returncode:
            raise SyncError("Git 读取失败或输出超过预算，旧快照保留。")
        # 极短进程可能在首次轮询前结束，仍须检查落盘后的总量。
        size = 0
        for index, path in enumerate(Path(repo).rglob("*")):
            if index > 50000:
                raise SyncError("临时 Git 对象数量超过工具预算。")
            if path.is_file():
                size += path.stat().st_size
                if size > disk_limit:
                    raise SyncError("临时 Git 数据超过工具预算。")
        return bytes(output)
    finally:
        if process.poll() is None:
            # Git 可启动传输子进程；只终止本次已知 PID 树，避免超时留下下载进程。
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
            else:
                os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=5)
        reader.join(timeout=5)
        process.stdout.close()


@contextmanager
def fetch_lock(path):
    """进程退出自动释放锁，避免并发启动把旧读取结果覆盖到新指针。"""
    with path.open("a+b") as stream:
        stream.seek(0)
        if not stream.read(1):
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SyncError("同一项目已有知识拉取，保留当前快照。") from None
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def safe_relative(value):
    parts = PurePosixPath(value).parts
    if (not parts or PurePosixPath(value).is_absolute() or len(value) > 1000
            or any(c in value for c in '\\:\x00\r\n\t')):
        raise SyncError("远端知识路径无效。")
    for part in parts:
        if (part in (".", "..") or part.casefold() == ".git" or len(part) > 150
                or part.endswith((" ", ".")) or any(ord(c) < 32 for c in part)
                or re.match(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", part, re.I)):
            raise SyncError("远端知识路径不支持安全导出。")
    return parts


def tree_files(read, commit, prefix, limits):
    # 逐级确认前缀是 tree；symlink 祖先不能被当作空目录。
    tree = commit
    for part in prefix.split("/"):
        row = read(["ls-tree", "-z", tree, "--", part], 4096)
        if not row:
            return []
        header, name = row.rstrip(b"\0").split(b"\t", 1)
        mode, kind, oid = header.split()
        if mode != b"040000" or kind != b"tree" or name.decode("utf-8") != part:
            raise SyncError("知识前缀不是普通目录，拒绝符号链接或文件。")
        tree = oid.decode("ascii")
    data = read(["ls-tree", "-r", "-z", "-l", tree, "--", "candidates", "canonical"],
                (limits["fetch_max_files"] + 1) * 2048)
    result = []
    names = set()
    total = 0
    for row in data.split(b"\0"):
        if not row:
            continue
        header, name = row.split(b"\t", 1)
        mode, kind, oid, size = header.split()
        relative = name.decode("utf-8")
        parts = safe_relative(relative)
        if (mode != b"100644" or kind != b"blob" or len(parts) < 2
                or parts[0] not in ("candidates", "canonical")
                or PurePosixPath(relative).suffix not in (".md", ".json")):
            raise SyncError("知识集合含符号链接、可执行文件或非 Markdown/JSON 文件。")
        folded = relative.casefold()
        if folded in names:
            raise SyncError("知识路径在本地文件系统发生冲突。")
        names.add(folded)
        total += int(size)
        result.append({"path": relative, "git_oid": oid.decode("ascii"), "size": int(size)})
        if len(result) > limits["fetch_max_files"] or total > limits["fetch_max_bytes"]:
            raise SyncError("知识完整集合超过工具文件数或字节预算，拒绝部分激活。")
    return result


def validate_documents(documents, project_id):
    for relative, body in documents.items():
        body.decode("utf-8")
        if relative.startswith("candidates/"):
            if relative.endswith(".md"):
                if relative[:-3] + ".json" not in documents:
                    raise SyncError("候选 Markdown 缺少机器正文，集合不完整。")
                continue
            value = json.loads(body)
            required = {"schema_version", "project_id", "source_id", "topic", "kind", "review_status", "content"}
            if (not isinstance(value, dict) or set(value) != required or value["schema_version"] != 1
                    or value["project_id"] != project_id or value["kind"] not in ("session", "knowledge")
                    or value["review_status"] != "pending_fusion" or not isinstance(value["content"], dict)
                    or canonical(value) != body):
                raise SyncError("候选项目归属、结构或正文校验失败。")
            expected = "/".join(("candidates", segment(value["topic"]),
                                 segment(value["source_id"]) + "-" + digest(body) + ".json"))
            if relative != expected or documents.get(relative[:-5] + ".md") != markdown(value, body):
                raise SyncError("候选来源哈希或 Markdown 伴随文件不完整。")
        elif relative.endswith(".json"):
            value = json.loads(body)
            if isinstance(value, dict) and "project_id" in value and value["project_id"] != project_id:
                raise SyncError("正式知识声明了不同项目，拒绝混入。")


def read_json(path, limit):
    if path.stat().st_size > limit:
        raise SyncError("本地快照元数据超过预算。")
    return json.loads(path.read_bytes())


def verify_snapshot(root, directory, manifest):
    expected = {record["path"]: record for record in manifest["files"]}
    found = set()
    for base, directories, files in os.walk(directory, followlinks=False):
        for name in directories + files:
            confined(root, Path(base) / name)
        for name in files:
            path = Path(base) / name
            relative = path.relative_to(directory).as_posix()
            if relative == "MANIFEST.json":
                continue
            record = expected.get(relative)
            if record is None or path.stat().st_size != record["size"]:
                raise SyncError("本地不可变快照集合或大小不匹配。")
            if digest(path.read_bytes()) != record["sha256"]:
                raise SyncError("本地不可变快照哈希不匹配。")
            found.add(relative)
    if found != set(expected):
        raise SyncError("本地不可变快照缺少文件。")


def fetch_knowledge(config):
    config = validate_config(config)
    limits = budgets(config)
    root = Path(config["project_root"])
    source_scope = config.get("fetch_source_scope")
    if source_scope is not None and not re.fullmatch(r"[0-9a-f]{64}", source_scope):
        raise SyncError("知识来源隔离标识无效。")
    inbox = confined(root, ".ddia/knowledge-inbox" + ("/sources/" + source_scope if source_scope else ""))
    current = confined(root, inbox / "CURRENT.json")
    if not config["enabled"]:
        return {"status": "disabled", "current_path": str(current), "file_count": 0,
                "reason": "配置未启用；未读取远端，不代表系统无知识。"}
    inbox.mkdir(parents=True, exist_ok=True)
    with fetch_lock(confined(root, inbox / ".fetch.lock")):
        return fetch_locked(config, limits, root, inbox, current)


def fetch_locked(config, limits, root, inbox, current):
    deadline = time.monotonic() + config["timeout_seconds"]
    scope = {"project_id": config["project_id"], "branch": config["branch"],
             "path_prefix": config["path_prefix"], "scope_hash": remote_scope(config)}
    previous = read_json(current, 65536) if current.exists() else None
    if previous is not None and previous.get("scope") != scope:
        raise SyncError("当前快照属于不同配置范围，需人工选择独立项目根目录。")
    parent = Path(tempfile.gettempdir()).resolve()
    owned = Path(tempfile.mkdtemp(prefix="ddia-fetch-", dir=parent)).resolve()
    repo = owned / "repository"
    staging = None
    try:
        run_git(["init", "--template=", str(repo)], owned, deadline)
        run_git(["remote", "add", "origin", config["remote"]], repo, deadline)
        # 传输预算另设硬上限；不支持过滤的服务器可能因仓库其他数据触限，明确失败即可。
        disk_limit = min(256 * 1024 * 1024, max(64 * 1024 * 1024, limits["fetch_max_bytes"] * 2))
        def read(args, limit):
            return bounded_git(args, repo, deadline, limit, disk_limit)
        read(["fetch", "--no-tags", "--depth=1", "--filter=blob:none", "origin",
              "refs/heads/" + config["branch"]], 65536)
        commit = read(["rev-parse", "FETCH_HEAD^{commit}"], 128).decode("ascii").strip()
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
            raise SyncError("远端提交标识无效。")
        commit_time = read(["show", "-s", "--format=%cI", commit], 128).decode("ascii").strip()
        prefix = config["path_prefix"] + "/" + project_namespace(config)
        records = tree_files(read, commit, prefix, limits)
        documents = {}
        for record in records:
            body = read(["cat-file", "blob", record["git_oid"]], record["size"])
            if len(body) != record["size"]:
                raise SyncError("远端文件大小与完整清单不一致。")
            record["sha256"] = digest(body)
            record["source_path"] = prefix + "/" + record["path"]
            documents[record["path"]] = body
        validate_documents(documents, config["project_id"])
        removed = []
        if previous:
            old_commit = previous.get("commit", "")
            if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", old_commit):
                raise SyncError("旧快照提交标识损坏。")
            old = confined(root, inbox / old_commit)
            manifest_path = confined(root, old / "MANIFEST.json")
            old_manifest = read_json(manifest_path, 16 * 1024 * 1024)
            old_records = {item["path"]: item for item in old_manifest["files"]}
            removed = sorted(set(old_records) - set(documents))
            if removed:
                retirements = json.loads(documents.get("canonical/retirements.json", b"{}"))
                if (not isinstance(retirements, dict) or retirements.get("schema_version") != 1
                        or not isinstance(retirements.get("retired"), list)):
                    raise SyncError("集合减少须附 canonical/retirements.json 的版本化撤销记录，保持旧快照。")
                entries = {}
                for item in retirements["retired"]:
                    if (not isinstance(item, dict) or set(item) != {"path", "sha256", "reason", "replacement"}
                            or not isinstance(item["path"], str) or not isinstance(item["reason"], str)
                            or not item["reason"].strip() or not isinstance(item["sha256"], str)
                            or not re.fullmatch(r"[0-9a-f]{64}", item["sha256"])):
                        raise SyncError("知识撤销记录结构错误。")
                    safe_relative(item["path"])
                    if item["replacement"] is not None and item["replacement"] not in documents:
                        raise SyncError("知识撤销记录的替代文件未进入完整快照。")
                    entries[(item["path"], item["sha256"])] = item
                if any((path, old_records[path]["sha256"]) not in entries for path in removed):
                    raise SyncError("知识减少未被对应来源hash的撤销记录完整解释。")
        status = "fetched" if records else "empty"
        manifest = {"schema_version": 1, "scope": scope, "commit": commit, "commit_time": commit_time,
                    "status": status, "files": records, "file_count": len(records),
                    "bytes": sum(item["size"] for item in records), "budgets": limits,
                    "evidence_status": "pending_agent_review", "source_prefix": prefix}
        snapshot = confined(root, inbox / commit)
        if snapshot.exists():
            saved = read_json(confined(root, snapshot / "MANIFEST.json"), 16 * 1024 * 1024)
            if any(saved.get(key) != manifest[key] for key in ("scope", "commit", "files", "status")):
                raise SyncError("同提交的不可变快照与本次集合不一致。")
            verify_snapshot(root, snapshot, manifest)
        else:
            staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=inbox))
            for relative, body in documents.items():
                atomic_bytes(confined(root, staging / relative), body)
            atomic_bytes(confined(root, staging / "MANIFEST.json"), canonical(manifest))
            verify_snapshot(root, staging, manifest)
            os.rename(staging, snapshot)
            staging = None
        result = {"status": status, "commit": commit, "commit_time": commit_time,
                  "fetched_at": datetime.now(timezone.utc).isoformat(), "scope": scope,
                  "snapshot_path": str(snapshot), "current_path": str(current),
                  "file_count": len(records), "bytes": manifest["bytes"],
                  "evidence_status": "pending_agent_review", "removed_paths": removed}
        if not records:
            result["reason"] = "当前配置前缀未提供可读知识；仅为初始空快照，不代表系统无知识。"
        if len(records) >= limits["fetch_max_files"] * 0.8 or manifest["bytes"] >= limits["fetch_max_bytes"] * 0.8:
            result["maintenance_hint"] = "接近工具回读预算；融合已核验贡献到canonical，并以retirements记录归档退出活跃集合，不要无限提高上限。"
        # 清理也可能失败；所有可能失败的前置步骤结束后，才推进当前指针。
        remove_owned(owned)
        atomic_bytes(current, canonical(result))
        return result
    finally:
        if staging is not None:
            remove_owned(confined(root, staging))
        if owned.parent != parent or not owned.name.startswith("ddia-fetch-"):
            raise SyncError("临时仓库归属无法确认，拒绝清理。")
        if owned.exists():
            remove_owned(owned)


def fetch_destinations(config):
    targets = destinations(config)
    if len(targets) == 1 and "shared_repository" not in config:
        return fetch_knowledge(config)
    root = Path(config["project_root"])
    index = confined(root, ".ddia/knowledge-inbox/SOURCES.json")
    results = []
    for target in targets:
        scope = remote_scope(target)
        try:
            result = fetch_knowledge({**target, "fetch_source_scope": scope})
        except (SyncError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            result = {"status": "failed", "current_path": str(confined(root,
                ".ddia/knowledge-inbox/sources/" + scope + "/CURRENT.json")),
                "reason": "本来源刷新失败，现有快照只可作为历史导航。"}
        results.append({**result, "role": target.get("role", "primary"), "source_scope": scope})
    failures = sum(result["status"] == "failed" for result in results)
    status = ("partial" if failures < len(results) else "failed") if failures else "fetched"
    result = {"status": status, "current_path": str(index), "sources": results,
              "file_count": sum(result.get("file_count", 0) for result in results),
              "evidence_status": "pending_agent_review", "fetched_at": datetime.now(timezone.utc).isoformat()}
    # 每个来源保持自己的最后成功快照；索引显式显示刷新失败，不以一方覆盖另一方。
    atomic_bytes(index, canonical(result))
    return result


def main():
    parser = argparse.ArgumentParser(description="读取指定知识 Git 的项目资料，完整验证后激活本地快照。")
    parser.add_argument("--config", required=True)
    args = parser.parse_args()
    current_path = None
    try:
        config = load_config(args.config)
        current_path = str(confined(config["project_root"], ".ddia/knowledge-inbox/CURRENT.json"))
        result = fetch_destinations(config)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["status"] not in ("partial", "failed") else 1
    except (SyncError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        # 远端或 JSON 异常可能包含凭据及知识正文，不透传任意异常字符串。
        print(json.dumps({"status": "failed", "current_path": current_path,
                          "reason": "知识读取或完整性校验失败；当前指针未更新，旧知识需核验新鲜度。"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
