import os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import collector as c

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "commit_push.sh")
NOW = 1_800_000_000


# ------------------------------------------------------------ backlog sweep
def ev(n, ts=NOW - 3600, c_="🔴", tx=None):
    return {"c": c_, "issue": n, "ts": ts, "text": f"alert {n}", "tx": tx}


def test_backlog_picks_unverified_red():
    assert c.verify_backlog([ev(20)], {}, {}, {}, NOW)["issue"] == 20


def test_backlog_skips_verified_recent_old_and_yellow():
    evs = [ev(1), ev(2, tx="ab" * 32), ev(3), ev(4, ts=NOW - 3 * 86400), ev(5, c_="🟡")]
    ver = {"#1": {}, "ab" * 32: {}}
    assert c.verify_backlog(evs, ver, {"3": NOW - 600}, {}, NOW) is None


def test_backlog_stops_after_max_tries():
    sent = {"20": NOW - 3600}
    assert c.verify_backlog([ev(20)], {}, sent, {"20": 2}, NOW)["issue"] == 20
    assert c.verify_backlog([ev(20)], {}, sent, {"20": c.VERIFY_MAX_TRIES}, NOW) is None
    # dispatched before tries were tracked: counts as one
    assert c.verify_backlog([ev(20)], {}, sent, {}, NOW)["issue"] == 20


# ------------------------------------------------------------ commit_push.sh
def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout


def setup(tmp_path):
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    a, b = tmp_path / "a", tmp_path / "b"
    git(tmp_path, "clone", "-q", str(remote), str(a))
    git(a, "config", "user.name", "t"); git(a, "config", "user.email", "t@t")
    (a / "data" / "runs").mkdir(parents=True)
    (a / "data" / "verified.json").write_text("{}\n")
    (a / "data" / "runs" / "plan_source.txt").write_text("old\n")
    (a / "data" / "web.json").write_text("1\n")
    (a / ".gitattributes").write_text(open(os.path.join(ROOT, ".gitattributes")).read())
    git(a, "add", "."); git(a, "commit", "-qm", "init"); git(a, "push", "-q", "origin", "HEAD:main")
    git(tmp_path, "clone", "-q", str(remote), str(b))
    git(b, "config", "user.name", "t"); git(b, "config", "user.email", "t@t")
    return remote, a, b


def run(cwd, *paths, **env):
    e = {**os.environ, "PUSH_SLEEP": "0", "PUSH_TRIES": "2", **env}
    return subprocess.run(["bash", SCRIPT, "verify #20", *paths], cwd=cwd, env=e, capture_output=True, text=True)


def test_push_survives_dirty_tree_and_concurrent_push(tmp_path):
    remote, a, b = setup(tmp_path)
    # another bot (collector) pushes first
    (a / "data" / "web.json").write_text("2\n"); git(a, "commit", "-qam", "data"); git(a, "push", "-q", "origin", "HEAD:main")
    # verify run: writes its verdict, and plan_feed.sh dirtied a tracked file it does not commit
    (b / "data" / "verified.json").write_text('{"#20": {}}\n')
    (b / "data" / "runs" / "plan_source.txt").write_text("new\n")
    r = run(b, "data/verified.json", "data/reports")  # data/reports missing: skipped, not fatal
    assert r.returncode == 0, r.stderr
    log = git(remote, "log", "--format=%s", "main")
    assert log.split("\n")[:2] == ["verify #20", "data"]
    assert '"#20"' in git(remote, "show", "main:data/verified.json")
    assert (b / "data" / "runs" / "plan_source.txt").read_text() == "new\n"  # stash restored


def test_push_failure_exits_nonzero(tmp_path):
    remote, a, b = setup(tmp_path)
    (a / "data" / "web.json").write_text("other\n"); git(a, "commit", "-qam", "other"); git(a, "push", "-q", "origin", "HEAD:main")
    (b / "data" / "web.json").write_text("mine\n")
    r = run(b, "data/web.json")  # same line changed on both sides, no merge rule -> rebase conflict every try
    assert r.returncode == 1
    assert "push failed" in r.stdout
    assert git(remote, "log", "-1", "--format=%s", "main").strip() == "other"


def test_no_changes_is_ok(tmp_path):
    _, _, b = setup(tmp_path)
    r = run(b, "data/verified.json")
    assert r.returncode == 0 and "no changes" in r.stdout


# ------------------------------------------------------------ workflows call it intact
def test_workflow_commit_steps_parse_whole_command():
    # a plain YAML scalar ends at " #": `run: bash x "verify #1"` became `bash x "verify` (run 12/9 03:10Z)
    import glob, shlex, yaml
    seen = 0
    for p in glob.glob(os.path.join(ROOT, ".github", "workflows", "*.yml")):
        for job in yaml.safe_load(open(p, encoding="utf-8"))["jobs"].values():
            for step in job["steps"]:
                run = step.get("run", "")
                if "commit_push.sh" in run:
                    seen += 1
                    args = shlex.split(run.strip())
                    assert len(args) >= 4 and args[2].split()[0] in ("verify", "report", "backtest", "data"), (p, run)
    assert seen == 4


def test_concurrent_logs_and_verdicts_merge(tmp_path):
    """analyze and verify both append usage.jsonl / reports and both edit verified.json: no conflict."""
    import json
    remote, a, b = setup(tmp_path)
    for d in (a, b):
        git(d, "pull", "-q", "origin", "main")
    base_usage = '{"mode":"hourly"}\n'
    (a / "data" / "runs" / "usage.jsonl").write_text(base_usage)
    (a / "data" / "reports").mkdir()
    (a / "data" / "reports" / "2026-12-09.md").write_text("## 10:33 hourly\n")
    (a / "data" / "verified.json").write_text(json.dumps({"#1": {"verdict": "待定", "ts": 1}}, indent=1))
    git(a, "add", "."); git(a, "commit", "-qm", "base"); git(a, "push", "-q", "origin", "HEAD:main")
    git(b, "pull", "-q", "origin", "main")
    # analyze (a): appends its run, re-checks #1 -> 排除, adds plan_source
    (a / "data" / "runs" / "usage.jsonl").write_text(base_usage + '{"mode":"hourly2"}\n')
    (a / "data" / "reports" / "2026-12-09.md").write_text("## 10:33 hourly\n## 11:33 hourly\n")
    (a / "data" / "verified.json").write_text(json.dumps({"#1": {"verdict": "排除", "ts": 5}}, indent=1))
    (a / "data" / "runs" / "plan_source.txt").write_text("analyze\n")
    r = run(a, "data")
    assert r.returncode == 0, r.stderr
    # verify (b), started from the older commit: appends its run, adds #2, rewrites plan_source
    (b / "data" / "runs" / "usage.jsonl").write_text(base_usage + '{"mode":"verify"}\n')
    (b / "data" / "reports" / "2026-12-09.md").write_text("## 10:33 hourly\n## 11:40 verify #2\n")
    (b / "data" / "verified.json").write_text(json.dumps({"#1": {"verdict": "待定", "ts": 1}, "#2": {"verdict": "排除", "ts": 6}}, indent=1))
    (b / "data" / "runs" / "plan_source.txt").write_text("verify\n")
    r = run(b, "data")
    assert r.returncode == 0, r.stdout + r.stderr
    show = lambda f: git(remote, "show", "main:" + f)
    usage = show("data/runs/usage.jsonl")
    assert "hourly2" in usage and "verify" in usage
    rep = show("data/reports/2026-12-09.md")
    assert "11:33 hourly" in rep and "11:40 verify #2" in rep
    ver = json.loads(show("data/verified.json"))
    assert ver["#1"]["verdict"] == "排除" and ver["#2"]["verdict"] == "排除"
    assert show("data/runs/plan_source.txt") == "verify\n"
