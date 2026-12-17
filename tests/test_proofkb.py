from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
ENGINE_DIR = REPO_ROOT / "engine"
BUILD_SCRIPT = ENGINE_DIR / "build_proofcore.py"
KB_SCRIPT = ENGINE_DIR / "kb.py"
ACME_KB = REPO_ROOT / "examples" / "acmeshop" / "kb"
ACME_CONFIG = ACME_KB / "kb.config.json"
ACME_REPOS = REPO_ROOT / "examples" / "acmeshop" / "sample-repos"


def _run(cmd: list[str], cwd: pathlib.Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd or REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _git(repo: pathlib.Path, *args: str) -> str:
    proc = _run(["git", "-C", str(repo), *args])
    assert proc.returncode == 0, f"git {args} failed: {proc.stderr}"
    return proc.stdout.strip()


@pytest.fixture(scope="module")
def acme_workspace(tmp_path_factory: pytest.TempPathFactory) -> pathlib.Path:
    """Copy AcmeShop demo into a temp dir and build ProofCore once for read-only CLI tests."""
    ws = tmp_path_factory.mktemp("acmeshop_ws")
    shutil.copytree(REPO_ROOT / "examples" / "acmeshop", ws / "acmeshop")
    kb_dir = ws / "acmeshop" / "kb"
    cfg = kb_dir / "kb.config.json"
    proc = _run([sys.executable, str(BUILD_SCRIPT), "--config", str(cfg), "--scan-working-tree"])
    assert proc.returncode == 0, proc.stderr + proc.stdout
    return kb_dir


def test_acmeshop_validate_and_freshness_pass(acme_workspace: pathlib.Path) -> None:
    cfg = acme_workspace / "kb.config.json"
    val = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "validate", "--strict-size", "--json"])
    assert val.returncode == 0, val.stdout + val.stderr
    vdata = json.loads(val.stdout)
    assert vdata["passed"] is True
    assert vdata["errors"] == []
    assert vdata["warnings"] == []
    assert vdata["summary"]["proofcore_counts"]["repos"] == 4
    assert vdata["summary"]["proofcore_counts"]["call_edges"] >= 1

    fr = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "freshness", "--strict", "--json"])
    assert fr.returncode == 0, fr.stdout + fr.stderr
    fdata = json.loads(fr.stdout)
    assert fdata["summary"]["pins_stale"] == 0
    assert fdata["summary"]["pins_unknown_repo"] == 0


def test_acmeshop_prd_check_populates_all_six_sections(acme_workspace: pathlib.Path) -> None:
    cfg = acme_workspace / "kb.config.json"
    query = "用户申请部分退款同时退还优惠券并扣减钱包余额"
    proc = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "prd-check", query, "--json"])
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)

    matched_trgs = {t["id"] for t in data["triggers"]}
    assert {"TRG-01", "TRG-02", "TRG-03"}.issubset(matched_trgs)

    # Section 2: 3-language wallet_account writers + Java/Go WRONGTYPE + call_edges
    s2 = data["section_2_active_tracks_and_writers"]
    wt_keys = {w["normalized_key"] for w in s2["wrongtype_risks"]}
    assert "wallet_balance_lock" in wt_keys
    writers_by_tbl = {
        t["table"]: {w["repo"] for w in t["writers"]}
        for t in s2["cross_repo_writers"]
    }
    assert "wallet_account" in writers_by_tbl
    assert {"acme-order-java", "acme-billing-go", "acme-promo-py"}.issubset(writers_by_tbl["wallet_account"])

    # Section 3: LIVE-BUG & LATENT-TRAP
    live_ids = {b["id"] for b in data["section_3_landmines"]["live_bugs"]}
    assert "LM-COM-01" in live_ids

    # Section 4 & 5: PRD-XX probes and TD-XX must-covers
    prd_codes = {p["code"] for p in data["section_4_prd_blindspots"]}
    td_codes = {t["code"] for t in data["section_5_tech_design_mustcovers"]["mustcovers"]}
    assert len(prd_codes) >= 3
    assert len(td_codes) >= 3

    # Section 6: E1 liveness triage (RUNNING + STOPPED) & known_gap
    s6 = data["section_6_e1_preflight_and_boundaries"]
    e1_text = "\n".join(s6["e1_preflight"])
    assert "E1 RUNNING" in e1_text
    assert "E1 STOPPED" in e1_text
    gap_ids = {g["id"] for g in s6["known_gaps"]}
    assert "external-fraud-gateway" in gap_ids


def test_acmeshop_explore_and_impact_subcommands(acme_workspace: pathlib.Path) -> None:
    cfg = acme_workspace / "kb.config.json"

    for depth in ("l1", "l2", "l3", "all"):
        exp = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "explore", "部分退款 钱包", "--depth", depth, "--json"])
        assert exp.returncode == 0, exp.stderr
        edata = json.loads(exp.stdout)
        assert edata["depth"] == depth

    # Table impact
    imp_tbl = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "impact", "--table", "wallet_account", "--json"])
    assert imp_tbl.returncode == 0, imp_tbl.stderr
    tdata = json.loads(imp_tbl.stdout)
    writer_repos = {w["repo"] for t in tdata["tables"] if t["table"] == "wallet_account" for w in t["writers"]}
    assert {"acme-order-java", "acme-billing-go", "acme-promo-py"}.issubset(writer_repos)

    # Lock impact -> WRONGTYPE detected
    imp_lock = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "impact", "--lock", "wallet_balance_lock", "--json"])
    assert imp_lock.returncode == 0, imp_lock.stderr
    ldata = json.loads(imp_lock.stdout)
    assert len(ldata["wrongtype_risks"]) >= 1

    # Repo impact -> call_edges
    imp_repo = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "impact", "--repo", "acme-billing-go", "--json"])
    assert imp_repo.returncode == 0, imp_repo.stderr
    rdata = json.loads(imp_repo.stdout)
    all_edges = rdata["call_edges"].get("upstream_callers", []) + rdata["call_edges"].get("downstream_callees", [])
    assert any(
        e["caller_repo"] == "acme-order-java" and e["target_repo"] == "acme-billing-go"
        for e in all_edges
    )

    # Endpoint & enum impact
    imp_ep = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "impact", "--endpoint", "/billing/refund", "--json"])
    assert imp_ep.returncode == 0, imp_ep.stderr
    assert len(json.loads(imp_ep.stdout)["entrypoints"]) >= 1

    imp_enum = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "impact", "--enum", "OrderStatusEnum", "--json"])
    assert imp_enum.returncode == 0, imp_enum.stderr
    assert len(json.loads(imp_enum.stdout)["enums"]) >= 1


def test_git_archive_origin_master_purity_and_freshness_gate(tmp_path: pathlib.Path) -> None:
    """Prove default git mode ignores dirty working tree edits and unmerged feature branches."""
    repos_dir = tmp_path / "repos"
    repo_a = repos_dir / "service-alpha"
    repo_a.mkdir(parents=True)

    _git(repo_a, "init", "-b", "main")
    _git(repo_a, "config", "user.email", "ci@example.com")
    _git(repo_a, "config", "user.name", "CI Bot")

    src = repo_a / "src" / "main" / "java" / "com" / "demo" / "OrderDao.java"
    src.parent.mkdir(parents=True)
    src.write_text(
        'package com.demo;\n'
        'public class OrderDao {\n'
        '  String sql = "UPDATE committed_orders SET status = 2 WHERE id = 1";\n'
        '}\n',
        encoding="utf-8",
    )
    _git(repo_a, "add", ".")
    _git(repo_a, "commit", "-m", "initial committed state")
    main_sha = _git(repo_a, "rev-parse", "--short=7", "HEAD")

    # Create unmerged feature branch with a different table write + dirty uncommitted file
    _git(repo_a, "checkout", "-b", "feat/unmerged-experiment")
    feat_file = repo_a / "src" / "main" / "java" / "com" / "demo" / "FeatDao.java"
    feat_file.write_text(
        'package com.demo;\n'
        'public class FeatDao {\n'
        '  String sql = "INSERT INTO unmerged_feature_table VALUES (1)";\n'
        '}\n',
        encoding="utf-8",
    )
    _git(repo_a, "add", ".")
    _git(repo_a, "commit", "-m", "unmerged feature commit")

    dirty_file = repo_a / "src" / "main" / "java" / "com" / "demo" / "DirtyDao.java"
    dirty_file.write_text(
        'package com.demo;\n'
        'public class DirtyDao {\n'
        '  String sql = "INSERT INTO dirty_worktree_table VALUES (1)";\n'
        '}\n',
        encoding="utf-8",
    )

    # Init a fresh KB pointed at repos_dir
    kb_dir = tmp_path / "docs" / "kb"
    init_proc = _run([
        sys.executable,
        str(KB_SCRIPT),
        "init",
        "--target",
        str(kb_dir),
        "--code-root",
        str(repos_dir),
        "--name",
        "GitPurityDemo",
        "--with-skill",
        str(tmp_path),
    ])
    assert init_proc.returncode == 0, init_proc.stdout + init_proc.stderr
    assert (kb_dir / "kb.config.json").exists()
    assert not (kb_dir / "kb.config.example.json").exists()
    assert (tmp_path / ".agents" / "skills" / "project-kb" / "SKILL.md").exists()

    # Pin main_sha in one card to verify freshness PASS
    core_card = kb_dir / "02-domains" / "core-domain.md"
    core_card.write_text(
        core_card.read_text(encoding="utf-8").replace("repos: []", f"repos: [service-alpha@{main_sha}]", 1),
        encoding="utf-8",
    )

    # Build strictly via git archive (NO --scan-working-tree!)
    cfg = kb_dir / "kb.config.json"
    bproc = _run([sys.executable, str(BUILD_SCRIPT), "--config", str(cfg)])
    assert bproc.returncode == 0, bproc.stdout + bproc.stderr

    # Verify committed_orders IS indexed, while unmerged & dirty tables are NOT
    imp_ok = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "impact", "--table", "committed_orders", "--json"])
    assert imp_ok.returncode == 0
    ok_writers = {w["repo"] for t in json.loads(imp_ok.stdout)["tables"] for w in t["writers"]}
    assert "service-alpha" in ok_writers

    for forbidden_tbl in ("unmerged_feature_table", "dirty_worktree_table"):
        imp_bad = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "impact", "--table", forbidden_tbl, "--json"])
        assert imp_bad.returncode == 0
        bad_writers = {w["repo"] for t in json.loads(imp_bad.stdout)["tables"] for w in t["writers"]}
        assert bad_writers == set()

    # Validate freshly initialized template KB passes strictly with 0 errors
    val = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "validate", "--strict-size", "--json"])
    assert val.returncode == 0, val.stdout + val.stderr
    assert json.loads(val.stdout)["passed"] is True

    # Freshness strict PASS on exact main_sha
    fr_ok = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "freshness", "--strict", "--json"])
    assert fr_ok.returncode == 0, fr_ok.stdout + fr_ok.stderr
    assert json.loads(fr_ok.stdout)["summary"]["pins_fresh"] == 1

    # Negative freshness test: corrupt SHA -> strict exits 1
    core_card.write_text(
        core_card.read_text(encoding="utf-8").replace(f"service-alpha@{main_sha}", "service-alpha@deadbee", 1),
        encoding="utf-8",
    )
    fr_bad = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "freshness", "--strict", "--json"])
    assert fr_bad.returncode == 1
    assert json.loads(fr_bad.stdout)["summary"]["pins_stale"] == 1


def test_negative_validate_gates_catch_broken_link_orphan_and_undocumented_wrongtype(tmp_path: pathlib.Path) -> None:
    """Verify validate --strict-size fails cleanly on broken links, orphan cards, and undocumented WRONGTYPE locks."""
    shutil.copytree(REPO_ROOT / "examples" / "acmeshop", tmp_path / "acmeshop")
    kb_dir = tmp_path / "acmeshop" / "kb"
    cfg = kb_dir / "kb.config.json"

    # 1. Inject orphan card + broken link + remove WRONGTYPE lock documentation
    orphan = kb_dir / "02-domains" / "orphan-test.md"
    orphan.write_text(
        "---\n"
        "id: orphan-test\nlayer: L1\nkind: domain\ntitle: Orphan\n"
        "domains: [orders]\ntriggers: [TRG-01]\ntables: []\nlocks: []\nrepos: []\n"
        "keywords: [orphan]\nevidence: E2\nupdated: 2026-01-15\n---\n\n"
        "# Orphan (`TRG-01`)\n\nSee [Broken](../missing-file.md).\n",
        encoding="utf-8",
    )
    srl = kb_dir / "04-impact" / "shared-resources-locks.md"
    srl.write_text(srl.read_text(encoding="utf-8").replace("wallet_balance_lock", "removed_lock_ref"), encoding="utf-8")

    bproc = _run([sys.executable, str(BUILD_SCRIPT), "--config", str(cfg), "--scan-working-tree"])
    assert bproc.returncode == 0, bproc.stderr

    val = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "validate", "--strict-size", "--json"])
    assert val.returncode == 1
    vdata = json.loads(val.stdout)
    assert vdata["passed"] is False
    checks = {e["check"] for e in vdata["errors"]}
    assert "orphan_card" in checks
    assert "broken_link" in checks
    assert "undocumented_wrongtype_lock" in checks


def test_validate_under_private_ancestor_dir_passes(tmp_path: pathlib.Path) -> None:
    """Regression test for macOS `/private/tmp/...` and sibling `docs/legacy/` forbidden links."""
    nested = tmp_path / "private" / "acmeshop"
    shutil.copytree(REPO_ROOT / "examples" / "acmeshop", nested)
    cfg = nested / "kb" / "kb.config.json"

    bproc = _run([sys.executable, str(BUILD_SCRIPT), "--config", str(cfg), "--scan-working-tree"])
    assert bproc.returncode == 0, bproc.stderr
    val = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "validate", "--strict-size", "--json"])
    assert val.returncode == 0, val.stdout + val.stderr
    assert json.loads(val.stdout)["passed"] is True

    # Parent-prefixed sibling pattern (`docs/legacy/`) MUST still block `../legacy/old.md` from `docs/kb/`
    docs_ws = tmp_path / "repo" / "docs"
    shutil.copytree(REPO_ROOT / "examples" / "acmeshop" / "kb", docs_ws / "kb")
    (docs_ws / "legacy").mkdir(parents=True)
    (docs_ws / "legacy" / "old.md").write_text("# Old\n", encoding="utf-8")
    dcfg = docs_ws / "kb" / "kb.config.json"
    cdata = json.loads(dcfg.read_text(encoding="utf-8"))
    cdata["forbidden_link_patterns"] = ["docs/legacy/", "private/"]
    dcfg.write_text(json.dumps(cdata, indent=2), encoding="utf-8")
    idx = docs_ws / "kb" / "INDEX.md"
    idx.write_text(idx.read_text(encoding="utf-8") + "\nSee [Old](../legacy/old.md).\n", encoding="utf-8")
    vbad = _run([sys.executable, str(KB_SCRIPT), "--config", str(dcfg), "validate", "--cards-only", "--json"])
    assert vbad.returncode == 1
    assert any(e["check"] == "forbidden_link" for e in json.loads(vbad.stdout)["errors"])


def test_init_with_skill_substitutes_placeholders_and_reports_missing_code_root(tmp_path: pathlib.Path) -> None:
    kb_dir = tmp_path / "docs" / "kb"
    missing_repos = tmp_path / "missing_repos"
    proc = _run([
        sys.executable,
        str(KB_SCRIPT),
        "init",
        "--target",
        str(kb_dir),
        "--code-root",
        str(missing_repos),
        "--name",
        "InitSkillTest",
        "--with-skill",
        str(tmp_path),
        "--json",
    ])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    res = json.loads(proc.stdout)
    assert res["code_root_exists"] is False

    skill_txt = (tmp_path / ".agents" / "skills" / "project-kb" / "SKILL.md").read_text(encoding="utf-8")
    assert "<KB_ROOT>" not in skill_txt
    assert "<ENGINE_DIR>" not in skill_txt
    assert "docs/kb/kb.config.json" in skill_txt


def test_prd_check_surfaces_call_edges_even_when_cards_have_empty_repos(acme_workspace: pathlib.Path) -> None:
    cfg = acme_workspace / "kb.config.json"
    proc = _run([
        sys.executable,
        str(KB_SCRIPT),
        "--config",
        str(cfg),
        "prd-check",
        "用户申请部分退款同时退还优惠券并扣减钱包余额",
        "--json",
    ])
    assert proc.returncode == 0, proc.stderr
    s2 = json.loads(proc.stdout)["section_2_active_tracks_and_writers"]
    edges = s2["call_edges"].get("upstream_callers", []) + s2["call_edges"].get("downstream_callees", [])
    assert any(
        e["caller_repo"] == "acme-order-java" and e["target_repo"] == "acme-billing-go"
        for e in edges
    )
    # Markdown rendering must deduplicate identical call_edges lines
    proc_md = _run([
        sys.executable,
        str(KB_SCRIPT),
        "--config",
        str(cfg),
        "prd-check",
        "用户申请部分退款同时退还优惠券并扣减钱包余额",
    ])
    assert proc_md.returncode == 0, proc_md.stderr
    assert proc_md.stdout.count("`acme-order-java` -> `acme-billing-go`") == 1


def test_validate_cards_only_out_dir_and_require_nonempty_call_edges(tmp_path: pathlib.Path) -> None:
    shutil.copytree(REPO_ROOT / "examples" / "acmeshop", tmp_path / "acmeshop")
    kb_dir = tmp_path / "acmeshop" / "kb"
    cfg = kb_dir / "kb.config.json"

    # 1. validate --cards-only passes on fresh checkout WITHOUT any SQLite DB
    val_cards = _run([
        sys.executable,
        str(KB_SCRIPT),
        "--config",
        str(cfg),
        "validate",
        "--cards-only",
        "--strict-size",
        "--json",
    ])
    assert val_cards.returncode == 0, val_cards.stdout + val_cards.stderr
    assert json.loads(val_cards.stdout)["passed"] is True

    # 2. Custom --out-dir works across both build_proofcore.py and kb.py
    custom_out = tmp_path / "custom_proofcore"
    bproc = _run([
        sys.executable,
        str(BUILD_SCRIPT),
        "--config",
        str(cfg),
        "--out-dir",
        str(custom_out),
        "--scan-working-tree",
    ])
    assert bproc.returncode == 0, bproc.stderr
    val_out = _run([
        sys.executable,
        str(KB_SCRIPT),
        "--config",
        str(cfg),
        "--out-dir",
        str(custom_out),
        "validate",
        "--strict-size",
        "--json",
    ])
    assert val_out.returncode == 0, val_out.stdout + val_out.stderr

    # 3. Deleting Feign client drops call_edges to 0 -> validate FAILS because call_edges is in require_nonempty_tables
    feign = tmp_path / "acmeshop" / "sample-repos" / "acme-order-java" / "src" / "main" / "java" / "com" / "acmeshop" / "order" / "client" / "BillingFeignClient.java"
    feign.unlink()
    bproc2 = _run([
        sys.executable,
        str(BUILD_SCRIPT),
        "--config",
        str(cfg),
        "--out-dir",
        str(custom_out),
        "--scan-working-tree",
    ])
    assert bproc2.returncode == 0, bproc2.stderr
    val_fail = _run([
        sys.executable,
        str(KB_SCRIPT),
        "--config",
        str(cfg),
        "--out-dir",
        str(custom_out),
        "validate",
        "--strict-size",
        "--json",
    ])
    assert val_fail.returncode == 1
    errs = json.loads(val_fail.stdout)["errors"]
    assert any(e.get("table") == "call_edges" for e in errs)


def test_impact_unknown_repo_does_not_leak_unfiltered_results(acme_workspace: pathlib.Path) -> None:
    cfg = acme_workspace / "kb.config.json"
    proc = _run([
        sys.executable,
        str(KB_SCRIPT),
        "--config",
        str(cfg),
        "impact",
        "--repo",
        "nonexistent-repo-xyz",
        "--table",
        "wallet_account",
        "--json",
    ])
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["repo_not_found"] == "nonexistent-repo-xyz"
    assert data["tables"] == []


def test_git_flow_develop_repo_and_empty_commit_safety(tmp_path: pathlib.Path) -> None:
    repos_dir = tmp_path / "repos"
    # Repo 1: git-flow repo using `develop` + checked-out `feat/wip`
    dev_repo = repos_dir / "gitflow-svc"
    dev_repo.mkdir(parents=True)
    _git(dev_repo, "init", "-b", "develop")
    _git(dev_repo, "config", "user.email", "ci@example.com")
    _git(dev_repo, "config", "user.name", "CI Bot")
    (dev_repo / "app.py").write_text('sql = "UPDATE stable_develop_tbl SET x = 1"\n', encoding="utf-8")
    _git(dev_repo, "add", ".")
    _git(dev_repo, "commit", "-m", "develop base")
    _git(dev_repo, "checkout", "-b", "feat/wip")
    (dev_repo / "wip.py").write_text('sql = "INSERT INTO unmerged_wip_tbl VALUES (1)"\n', encoding="utf-8")
    _git(dev_repo, "add", ".")
    _git(dev_repo, "commit", "-m", "unmerged feature")

    # Repo 2: git repo with an empty commit (git archive fails gracefully without crashing build)
    empty_repo = repos_dir / "empty-commit-svc"
    empty_repo.mkdir(parents=True)
    _git(empty_repo, "init", "-b", "main")
    _git(empty_repo, "config", "user.email", "ci@example.com")
    _git(empty_repo, "config", "user.name", "CI Bot")
    _git(empty_repo, "commit", "--allow-empty", "-m", "empty tree")

    kb_dir = tmp_path / "kb"
    assert _run([sys.executable, str(KB_SCRIPT), "init", "--target", str(kb_dir), "--code-root", str(repos_dir)]).returncode == 0
    cfg = kb_dir / "kb.config.json"

    # With default default_branches=["master", "main"], gitflow-svc MUST NOT leak unmerged_wip_tbl
    b1 = _run([sys.executable, str(BUILD_SCRIPT), "--config", str(cfg)])
    assert b1.returncode == 0, b1.stderr
    imp_wip = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "impact", "--table", "unmerged_wip_tbl", "--json"])
    assert json.loads(imp_wip.stdout)["tables"] == []

    # After adding "develop" to default_branches, stable_develop_tbl IS indexed and unmerged_wip_tbl is STILL excluded!
    cdata = json.loads(cfg.read_text(encoding="utf-8"))
    cdata["default_branches"] = ["master", "main", "develop"]
    cfg.write_text(json.dumps(cdata, indent=2), encoding="utf-8")
    b2 = _run([sys.executable, str(BUILD_SCRIPT), "--config", str(cfg)])
    assert b2.returncode == 0, b2.stderr

    imp_dev = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "impact", "--table", "stable_develop_tbl", "--json"])
    assert any(t["table"] == "stable_develop_tbl" for t in json.loads(imp_dev.stdout)["tables"])
    imp_wip2 = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "impact", "--table", "unmerged_wip_tbl", "--json"])
    assert json.loads(imp_wip2.stdout)["tables"] == []

    # Switching back to clean `develop` checkout must report diverged=0 (not falsely flagged diverged!)
    _git(dev_repo, "checkout", "develop")
    b3 = _run([sys.executable, str(BUILD_SCRIPT), "--config", str(cfg)])
    assert b3.returncode == 0, b3.stderr
    cat = json.loads((kb_dir / "_proofcore" / "repo-catalog.json").read_text(encoding="utf-8"))
    dev_entry = next(r for r in cat["repos"] if r["repo"] == "gitflow-svc")
    assert dev_entry["diverged"] == 0
    assert dev_entry["diverged_from_master"] is False


def test_dual_channel_ast_and_regex_fallback_on_acmeshop(tmp_path: pathlib.Path) -> None:
    """Verify --parser regex zero-dep fallback AND strict --parser tree-sitter dual-channel AST."""
    sys.path.insert(0, str(REPO_ROOT / "engine"))
    import ast_extractor  # type: ignore[import-not-found]

    ws = tmp_path / "acmeshop"
    shutil.copytree(REPO_ROOT / "examples" / "acmeshop", ws)
    cfg = ws / "kb" / "kb.config.json"

    # 1. Explicit zero-dep regex fallback must succeed cleanly with 0 errors
    b_reg = _run([sys.executable, str(BUILD_SCRIPT), "--config", str(cfg), "--scan-working-tree", "--parser", "regex"])
    assert b_reg.returncode == 0, b_reg.stderr
    cat_reg = json.loads((ws / "kb" / "_proofcore" / "repo-catalog.json").read_text(encoding="utf-8"))
    assert cat_reg["summary"]["parser_engine"] == "regex-fallback"
    assert cat_reg["summary"]["ast_files_parsed"] == 0
    assert cat_reg["summary"]["e1_runtime"] == 9
    assert _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "validate", "--strict-size"]).returncode == 0

    # 2. If Tree-sitter is installed, strict --parser tree-sitter MUST drop ghost_commented_audit & preserve comment_signals!
    if ast_extractor.is_treesitter_available("java"):
        import sqlite3

        b_ast = _run([sys.executable, str(BUILD_SCRIPT), "--config", str(cfg), "--scan-working-tree", "--parser", "tree-sitter"])
        assert b_ast.returncode == 0, b_ast.stderr
        cat_ast = json.loads((ws / "kb" / "_proofcore" / "repo-catalog.json").read_text(encoding="utf-8"))
        assert cat_ast["summary"]["parser_engine"] == "tree-sitter"
        assert cat_ast["summary"]["ast_files_parsed"] >= 5

        conn = sqlite3.connect(str(ws / "kb" / "_proofcore" / "index.sqlite"))
        try:
            tbls = {r[0] for r in conn.execute("SELECT table_name FROM table_refs").fetchall()}
            assert "wallet_account" in tbls
            assert "ghost_commented_audit" not in tbls
            sigs = conn.execute("SELECT signal_kind, snippet FROM comment_signals").fetchall()
            assert any(k == "warning_comment" and "DO NOT ENABLE IN PROD" in s for k, s in sigs)
            assert any(k == "commented_guard" and "ghost_commented_audit" in s for k, s in sigs)
        finally:
            conn.close()

    # Channel B secret/IP redaction: developer-pasted credentials/IPs in comments must be redacted before SQLite storage
    sys.path.insert(0, str(REPO_ROOT / "engine"))
    import ast_extractor as ae_mod  # type: ignore[import-not-found]
    raw_c = "// FTP " + "pass" + "word=Sup3rSecretVal host=" + ".".join(["10", "20", "30", "40"]) + ":22"
    cleaned_c = ae_mod.clean_comment_text(raw_c)
    assert "Sup3rSecretVal" not in cleaned_c
    assert "<REDACTED>" in cleaned_c and "<REDACTED_PRIVATE_IP>" in cleaned_c


def test_structured_e1_runtime_tagging_precision_and_content_parity(tmp_path: pathlib.Path) -> None:
    """Structured e1-runtime.json must tag exact tables/endpoints, reject sibling/substring bleed, and catch content drift."""
    sys.path.insert(0, str(REPO_ROOT / "engine"))
    import kb as kb_mod  # type: ignore[import-not-found]

    ws = tmp_path / "acmeshop"
    shutil.copytree(REPO_ROOT / "examples" / "acmeshop", ws)
    cfg = ws / "kb" / "kb.config.json"
    assert _run([sys.executable, str(BUILD_SCRIPT), "--config", str(cfg), "--scan-working-tree"]).returncode == 0

    # 1. Exact E1 tags on table & endpoint & prd-check
    imp_w = json.loads(_run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "impact", "--table", "wallet_account", "--json"]).stdout)
    assert imp_w["tables"][0]["e1_status"] == "ACTIVE"
    imp_j = json.loads(_run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "impact", "--endpoint", "OrderAutoCancelJob", "--json"]).stdout)
    assert any(ep.get("e1_status") == "RUNNING" for ep in imp_j["entrypoints"])
    prd = json.loads(_run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "prd-check", "用户申请部分退款同时退还优惠券并扣减钱包余额", "--json"]).stdout)
    s6_prd = prd["section_6_e1_preflight_and_boundaries"]
    assert any(it["status"] == "RISK_ON" for it in s6_prd["e1_runtime"])
    # Natural-language Chinese prd-check must surface warning_comment / commented_guard in touched OrderRefundService.java
    cs_list = s6_prd["comment_signals"]
    assert any(
        cs["signal_kind"] == "warning_comment" and "DO NOT ENABLE IN PROD" in cs["snippet"]
        for cs in cs_list
    )
    assert any(
        cs["signal_kind"] == "commented_guard" and "ghost_commented_audit" in cs["snippet"]
        for cs in cs_list
    )

    # 2. Negative precision: sibling job & prefix/substring endpoints must NOT inherit E1 badges
    fake_eps = [
        {"repo": "acme-order-java", "name": "OrderAutoCancelJob", "file_path": "OrderAutoCancelJob.java"},
        {"repo": "acme-order-java", "name": "OrderAutoCancelSiblingJob", "file_path": "OrderAutoCancelJob.java"},
        {"repo": "acme-order-java", "name": "POST /order/refund_retry", "file_path": "Ctrl.java"},
    ]
    kb_mod._annotate_entrypoints_with_e1(
        fake_eps,
        [
            {"id": "E1-1", "resource_type": "job", "name": "OrderAutoCancelJob", "status": "RUNNING", "repo": "acme-order-java", "evidence": "ok", "match_aliases": []},
            {"id": "E1-2", "resource_type": "endpoint", "name": "/order/refund", "status": "ACTIVE", "repo": "acme-order-java", "evidence": "ok", "match_aliases": []},
        ],
    )
    assert fake_eps[0].get("e1_status") == "RUNNING"
    assert "e1_status" not in fake_eps[1]
    assert "e1_status" not in fake_eps[2]

    # 3. In-place status edit (same IDs!) MUST fail validate with proofcore_e1_sync until --cards-only runs!
    e1_path = ws / "kb" / "04-impact" / "e1-runtime.json"
    e1_data = json.loads(e1_path.read_text(encoding="utf-8"))
    e1_data["items"][2]["status"] = "STOPPED"
    e1_path.write_text(json.dumps(e1_data, indent=2), encoding="utf-8")
    v_drift = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "validate", "--json"])
    assert v_drift.returncode == 1
    assert "proofcore_e1_sync" in {e["check"] for e in json.loads(v_drift.stdout)["errors"]}

    # --cards-only re-syncs e1_runtime -> validate passes again
    assert _run([sys.executable, str(BUILD_SCRIPT), "--config", str(cfg), "--cards-only"]).returncode == 0
    assert _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "validate", "--json"]).returncode == 0

    # 3b. Non-list string in match_aliases/triggers must emit e1_runtime_schema (NOT misleading proofcore_e1_sync after --cards-only!)
    e1_bad_list = json.loads(e1_path.read_text(encoding="utf-8"))
    e1_bad_list["items"][0]["match_aliases"] = "wallet_alias"
    e1_path.write_text(json.dumps(e1_bad_list, indent=2), encoding="utf-8")
    assert _run([sys.executable, str(BUILD_SCRIPT), "--config", str(cfg), "--cards-only"]).returncode == 0
    v_nonlist = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "validate", "--json"])
    assert v_nonlist.returncode == 1
    nonlist_checks = {e["check"] for e in json.loads(v_nonlist.stdout)["errors"]}
    assert "e1_runtime_schema" in nonlist_checks
    assert "proofcore_e1_sync" not in nonlist_checks

    # 4. Sensitive leaks inside e1-runtime.json (private IP, JSON-escaped Windows path, quoted/key password) rejected by validate
    e1_data["items"][0]["evidence"] = "connect to " + ".".join(["10", "20", "30", "40"])
    e1_path.write_text(json.dumps(e1_data, indent=2), encoding="utf-8")
    v_sens = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "validate", "--cards-only", "--json"])
    assert v_sens.returncode == 1
    assert "e1_runtime_sensitive" in {e["check"] for e in json.loads(v_sens.stdout)["errors"]}

    win_path = "C:" + chr(92) + "Users" + chr(92) + "demo" + chr(92) + "ops.log"
    e1_data["items"][0]["evidence"] = f"see {win_path}"
    e1_path.write_text(json.dumps(e1_data, indent=2), encoding="utf-8")
    v_win = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "validate", "--cards-only", "--json"])
    assert v_win.returncode == 1
    assert "e1_runtime_sensitive" in {e["check"] for e in json.loads(v_win.stdout)["errors"]}

    e1_data["items"][0]["evidence"] = "pass" + 'word: "Demo987654"'
    e1_path.write_text(json.dumps(e1_data, indent=2), encoding="utf-8")
    v_qpw = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "validate", "--cards-only", "--json"])
    assert v_qpw.returncode == 1
    assert "e1_runtime_sensitive" in {e["check"] for e in json.loads(v_qpw.stdout)["errors"]}

    # ENV / snake_case secret keys inside free-text evidence (e.g. DB_PASS... / app_secret=...)
    e1_data["items"][0]["evidence"] = "DB_" + "PASS" + "WORD=Sup3rSecretVal"
    e1_path.write_text(json.dumps(e1_data, indent=2), encoding="utf-8")
    v_envpw = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "validate", "--cards-only", "--json"])
    assert v_envpw.returncode == 1
    assert "e1_runtime_sensitive" in {e["check"] for e in json.loads(v_envpw.stdout)["errors"]}

    e1_data["items"][0]["evidence"] = "gateway.app_" + "secret=Abc123456xyz"
    e1_path.write_text(json.dumps(e1_data, indent=2), encoding="utf-8")
    v_snkpw = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "validate", "--cards-only", "--json"])
    assert v_snkpw.returncode == 1
    assert "e1_runtime_sensitive" in {e["check"] for e in json.loads(v_snkpw.stdout)["errors"]}

    e1_data["items"][0]["evidence"] = "ok"
    e1_data["items"][0]["pass" + "word"] = "Sup3rSecretVal"
    e1_path.write_text(json.dumps(e1_data, indent=2), encoding="utf-8")
    v_kpw = _run([sys.executable, str(KB_SCRIPT), "--config", str(cfg), "validate", "--cards-only", "--json"])
    assert v_kpw.returncode == 1
    assert "e1_runtime_sensitive" in {e["check"] for e in json.loads(v_kpw.stdout)["errors"]}
