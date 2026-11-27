"""业务不变量只读巡检入口。

每条不变量是 catalog/<领域>/<不变量ID>.sql 中的一条 SELECT：查询结果即“违例行”，0 行表示通过。
SQL 文件头用 `-- key: value` 声明元数据，必填 id、name、datasource，可选 severity、owner、description。
第一列应为业务主键（如订单号），结果中不得选出手机号、身份证、姓名等敏感字段。

数据源的类型与变量前缀登记在脚本同目录的 datasources.json，连接信息从工作区 .env 读取。
所有连接都以只读事务 + 语句超时执行；本工具不承担任何写入。
结果状态为 PASS、FAIL 或 BLOCKED（执行出错）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent
WORKSPACE = ROOT.parents[1]
ENV_FILE = WORKSPACE / ".env"
DATASOURCES_FILE = ROOT / "datasources.json"
CATALOG = ROOT / "catalog"
OUTPUT_ROOT = WORKSPACE / "outputs" / "assurance-invariants"

STATEMENT_TIMEOUT_MS = 60_000


def load_datasources(path: Path) -> dict[str, tuple[str, str]]:
    """读取数据源名称到数据库类型和 .env 变量前缀的映射。配置无效时抛出 ValueError。"""
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise ValueError(f"数据源配置不存在：{path}。请参照 datasources.example.json 创建配置。") from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"无法读取数据源配置 {path}，请检查文件权限、UTF-8 编码和 JSON 格式。") from exc
    if not isinstance(config, dict) or not config:
        raise ValueError(f"数据源配置 {path} 必须是非空的 JSON 对象。")

    datasources: dict[str, tuple[str, str]] = {}
    for name, entry in config.items():
        if not name.strip() or not isinstance(entry, dict):
            raise ValueError(f"数据源配置 {path} 要求非空的数据源名称和对象格式的登记项。")
        kind = entry.get("type")
        prefix = entry.get("env_prefix")
        if kind not in ("mysql", "pg") or not isinstance(prefix, str) or not prefix.strip():
            raise ValueError(f"数据源 {name} 的 type 必须为 mysql 或 pg，env_prefix 必须为非空字符串。")
        datasources[name] = (kind, prefix.strip())
    return datasources


def load_env() -> dict[str, str]:
    """从工作区根目录的 .env 读取连接变量，读取失败时报告配置路径。"""
    try:
        content = ENV_FILE.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"无法读取工作区连接配置 {ENV_FILE}，请检查文件权限与 UTF-8 编码。") from exc
    env: dict[str, str] = {}
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def parse_mysql_url(raw: str) -> tuple[str, int, str | None]:
    """兼容 host:port、host:port/db 与 jdbc:mysql://host:port/db?x 三种写法。"""
    raw = raw.removeprefix("jdbc:")
    if "://" not in raw:
        raw = "mysql://" + raw
    parsed = urlparse(raw)
    database = parsed.path.lstrip("/") or None
    return parsed.hostname or "", parsed.port or 3306, database


def connect(name: str, env: dict[str, str], datasources: dict[str, tuple[str, str]]):
    """按登记类型从工作区 .env 值建立连接，返回启用只读和语句超时的连接。"""
    if name not in datasources:
        raise ValueError(f"未登记的数据源：{name}")
    kind, prefix = datasources[name]
    if kind == "mysql":
        import pymysql

        host, port, database = parse_mysql_url(env[f"{prefix}_URL"])
        conn = pymysql.connect(
            host=host,
            port=port,
            user=env[f"{prefix}_USERNAME"],
            password=env[f"{prefix}_PASSWORD"],
            database=database,
            charset="utf8mb4",
            connect_timeout=15,
            read_timeout=STATEMENT_TIMEOUT_MS // 1000 + 15,
            autocommit=False,
        )
        with conn.cursor() as cur:
            cur.execute(f"SET SESSION max_execution_time = {STATEMENT_TIMEOUT_MS}")
            cur.execute("SET SESSION TRANSACTION READ ONLY")
        return conn
    import psycopg

    conn = psycopg.connect(
        host=env[f"{prefix}_HOST"],
        port=int(env.get(f"{prefix}_PORT", "5432")),
        dbname=env[f"{prefix}_DATABASE"],
        user=env[f"{prefix}_USER"],
        password=env[f"{prefix}_PASSWORD"],
        connect_timeout=15,
        options=f"-c default_transaction_read_only=on -c statement_timeout={STATEMENT_TIMEOUT_MS}",
    )
    return conn


META_RE = re.compile(r"^--\s*([a-z_]+)\s*:\s*(.+?)\s*$")
REQUIRED_META = ("id", "name", "datasource")


def load_invariant(path: Path) -> dict:
    """解析目录中单条不变量的 SQL 和头部元数据，供巡检及报告使用。"""
    meta: dict[str, str] = {}
    body_lines: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        match = META_RE.match(line)
        if match and not body_lines:
            meta[match.group(1)] = match.group(2)
        elif line.strip() and not line.strip().startswith("--"):
            body_lines.append(line)
        elif body_lines:
            body_lines.append(line)
    missing = [k for k in REQUIRED_META if k not in meta]
    if missing:
        raise ValueError(f"{path} 缺少元数据：{missing}")
    sql = "\n".join(body_lines).strip().rstrip(";")
    if not re.match(r"(?is)^\s*(select|with)\b", sql):
        raise ValueError(f"{path} 只允许 SELECT / WITH 查询")
    return {**meta, "path": str(path.relative_to(ROOT)), "sql": sql}


def run_invariant(inv: dict, conn, sample: int) -> dict:
    started = dt.datetime.now()
    with conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) FROM (\n{inv['sql']}\n) inv_t")
        count = cur.fetchone()[0]
        rows: list[list] = []
        columns: list[str] = []
        if count:
            cur.execute(f"SELECT * FROM (\n{inv['sql']}\n) inv_t LIMIT {sample}")
            columns = [d[0] for d in cur.description]
            rows = [[str(v) if v is not None else None for v in r] for r in cur.fetchall()]
    conn.rollback()
    return {
        "status": "PASS" if count == 0 else "FAIL",
        "violations": count,
        "columns": columns,
        "samples": rows,
        "elapsed_ms": int((dt.datetime.now() - started).total_seconds() * 1000),
    }


def write_report(results: list[dict]) -> Path:
    out_dir = OUTPUT_ROOT / dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "result.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# 不变量巡检结果", "", "| 不变量 | 名称 | 数据源 | 状态 | 违例数 | 耗时ms |", "|---|---|---|---|---|---|"]
    for r in results:
        lines.append(
            f"| {r['id']} | {r['name']} | {r['datasource']} | {r['status']} | {r.get('violations', '')} | {r.get('elapsed_ms', '')} |"
        )
    for r in results:
        if r["status"] == "FAIL":
            lines += ["", f"## {r['id']} 违例样本（最多 {len(r['samples'])} 条）", "", "| " + " | ".join(r["columns"]) + " |",
                      "|" + "---|" * len(r["columns"])]
            lines += ["| " + " | ".join("" if v is None else v for v in row) + " |" for row in r["samples"]]
        elif r["status"] == "BLOCKED":
            lines += ["", f"## {r['id']} 执行失败", "", f"```\n{r['error']}\n```"]
    (out_dir / "result.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_dir


def main() -> int:
    parser = argparse.ArgumentParser(description="业务不变量只读巡检")
    parser.add_argument("--domain", help="只跑 catalog 下某个领域目录")
    parser.add_argument("--id", action="append", help="只跑指定不变量 ID，可重复")
    parser.add_argument("--sample", type=int, default=10, help="每条违例的样本行数")
    parser.add_argument("--ping", metavar="DATASOURCE", help="只测试数据源连通性")
    args = parser.parse_args()

    try:
        datasources = load_datasources(DATASOURCES_FILE)
        env = load_env()
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if args.ping:
        try:
            conn = connect(args.ping, env, datasources)
        except Exception as exc:
            print(f"错误：数据源 {args.ping} 连接失败（{exc}）。", file=sys.stderr)
            return 2
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            print(f"{args.ping} 连通：{cur.fetchone()[0]}")
        conn.close()
        return 0

    base = CATALOG / args.domain if args.domain else CATALOG
    invariants = [load_invariant(p) for p in sorted(base.rglob("*.sql"))]
    if args.id:
        invariants = [i for i in invariants if i["id"] in set(args.id)]
    if not invariants:
        print("没有匹配的不变量")
        return 1

    results: list[dict] = []
    connections: dict[str, object] = {}
    for inv in invariants:
        record = {k: inv.get(k) for k in ("id", "name", "datasource", "severity", "path")}
        try:
            if inv["datasource"] not in connections:
                connections[inv["datasource"]] = connect(inv["datasource"], env, datasources)
            record.update(run_invariant(inv, connections[inv["datasource"]], args.sample))
        except Exception as exc:  # 单条失败记为 BLOCKED，不影响其余不变量
            conn = connections.get(inv["datasource"])
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    connections.pop(inv["datasource"], None)
            record.update(status="BLOCKED", error=f"{type(exc).__name__}: {exc}")
        results.append(record)
        print(f"[{record['status']}] {record['id']} {record['name']}，违例数 {record.get('violations', '-')}")
    for conn in connections.values():
        conn.close()
    out_dir = write_report(results)
    print(f"报告：{out_dir}")
    return 0 if all(r["status"] == "PASS" for r in results) else 2


if __name__ == "__main__":
    sys.exit(main())
