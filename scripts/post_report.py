#!/usr/bin/env python3
"""Store the AI report in the repo log and open an Issue (-> email) when needed.

Also writes data/runs/last_analyze.json and last_analyze.log so problems can be
diagnosed from the repo without screenshots.
"""
import json
import os
import re
import sys
import time
import urllib.request
import urllib.error
import glob

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pretty import to_markdown  # noqa: E402
from datetime import datetime, timezone, timedelta

JST = timezone(timedelta(hours=9))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "out")
RUNS = os.path.join(ROOT, "data", "runs")
REPORTS = os.path.join(ROOT, "data", "reports")
FAIL_STATE = os.path.join(RUNS, "fail_state.json")


def read(path, default=""):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return default


def tail(text, n=60):
    return "\n".join(text.strip().splitlines()[-n:])


def open_issue(title, body, label):
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        print(f"[issue-dry-run] {title}")
        return None
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/issues",
        data=json.dumps({"title": title[:250], "body": body[:60000], "labels": [label]}).encode(),
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "User-Agent": "btc-watch"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode()).get("number")
    except urllib.error.HTTPError as e:
        print(f"[warn] issue failed: {e.code} {e.read()[:200]}", file=sys.stderr)
        return None


def redact(report):
    """Remove the personal holdings section before anything is published.

    The repo (and therefore its Issues) is public, so the '▌你的持仓' block is
    dropped from the log and the Issue body.
    """
    out, skip = [], False
    for line in report.splitlines():
        s = line.strip()
        if s.startswith("▌"):
            skip = s.startswith("▌你的持仓")
            if skip:
                continue
        if skip and (s.startswith("来源") or s.startswith("```")):
            skip = False
        if not skip:
            out.append(line)
    return "\n".join(out)


CONTEXT_HEADINGS = ["# btc-watch 背景文件", "## 已证实的事件", "## 市场背景",
                    "## 未证实、监视中", "## 事件日历", "## 更新记录"]


def apply_context():
    """Validate out/context.md written by the daily run and replace data/context.md."""
    new = read(os.path.join(OUT, "context.md")).strip()
    if not new:
        return "not-written"
    if not (500 <= len(new) <= 7000):
        return f"rejected:length={len(new)}"
    pos = [new.find(h) for h in CONTEXT_HEADINGS]
    if any(p < 0 for p in pos) or pos != sorted(pos):
        return "rejected:headings"
    if re.search(r"0\.0188\d|52,?926|999\.88|PLAN_CONTEXT", new):
        return "rejected:personal-data"
    with open(os.path.join(ROOT, "data", "context.md"), "w", encoding="utf-8") as f:
        f.write(new + "\n")
    return "updated"


def first_line(report):
    for line in report.splitlines():
        s = line.strip()
        if s and not s.startswith("```"):
            return s
    return "BTC 巡检报告"


def main():
    now = datetime.now(JST)
    os.makedirs(RUNS, exist_ok=True)
    os.makedirs(REPORTS, exist_ok=True)

    kind = read(os.path.join(OUT, "kind.txt")).strip().lower()
    report = read(os.path.join(OUT, "report.md")).strip()
    runs = [json.loads(l) for l in read(os.path.join(OUT, "runs.jsonl")).splitlines() if l.strip()]
    logs = ""
    for name in sorted(os.listdir(OUT)) if os.path.isdir(OUT) else []:
        if name.startswith("stderr_"):  # stdout holds the report text, keep it out of public logs
            logs += f"\n===== {name} =====\n" + tail(read(os.path.join(OUT, name)))
    # for failed runs, stdout carries the error message (not a report): keep its first lines
    for r in runs:
        if r.get("rc", 0) != 0:
            so = read(os.path.join(OUT, f"stdout_{r['mode']}.txt"))
            logs += f"\n===== stdout_{r['mode']} (rc={r['rc']}, first lines) =====\n" + "\n".join(so.strip().splitlines()[:15])
    fc = read(os.path.join(OUT, "fresh_collect.txt"))
    if fc:
        logs += "\n===== fresh_collect (last lines) =====\n" + tail(fc, 5)

    ok = bool(report) and kind in ("quiet", "action", "daily")
    ctx = apply_context() if kind == "daily" else "n/a"
    status = {
        "time": now.isoformat(), "ok": ok, "kind": kind or None,
        "runs": runs, "report_chars": len(report), "context": ctx,
    }
    with open(os.path.join(RUNS, "last_analyze.json"), "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=1)
    with open(os.path.join(RUNS, "last_analyze.log"), "w", encoding="utf-8") as f:
        f.write(logs.strip() + "\n")

    if not ok:
        fs = json.loads(read(FAIL_STATE, "{}") or "{}")
        last = fs.get("last_alert", 0)
        if time.time() - last > 6 * 3600:
            open_issue(f"⚠️ AI 巡检执行失败｜{now:%m/%d %H:%M}",
                       "AI 巡检没有产生报告。最近的执行日志：\n\n```\n" + tail(logs, 40) + "\n```\n"
                       "（完整日志在 data/runs/last_analyze.log）", "error")
            fs["last_alert"] = time.time()
            with open(FAIL_STATE, "w", encoding="utf-8") as f:
                json.dump(fs, f)
        print("analysis failed", file=sys.stderr)
        return 0  # still commit the logs

    # append to the daily log (also serves as the AI's memory for the next run)
    report = redact(report)
    good = [r for r in runs if r.get("rc") == 0]
    model = (good[-1] if good else (runs[-1] if runs else {})).get("model", "?")
    log_path = os.path.join(REPORTS, f"{now:%Y-%m-%d}.md")
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(f"\n## {now:%H:%M} · {kind} · {model}\n\n{report}\n")

    if kind in ("action", "daily"):
        title = re.sub(r"\s+", " ", first_line(report))
        body = to_markdown(report) + "\n---\n<sub>btc-watch AI 巡检 · 模型：" + model + "</sub>\n"
        open_issue(title, body, "report")
    print(report)
    return 0


def resend_latest():
    """Re-post the newest logged report as an Issue (format preview / test)."""
    logs = sorted(glob.glob(os.path.join(REPORTS, "*.md")))
    if not logs:
        print("no reports"); return 0
    text = read(logs[-1])
    entries = re.split(r"\n(?=## \d\d:\d\d )", text)
    last = entries[-1].strip()
    header, _, report = last.partition("\n")
    title = "【预览】" + re.sub(r"\s+", " ", first_line(report))
    body = to_markdown(report) + "\n---\n<sub>格式预览（重新发送最近一份报告：" + header.lstrip("# ") + "）</sub>\n"
    open_issue(title, body, "test")
    return 0


if __name__ == "__main__":
    if "--resend-latest" in sys.argv:
        sys.exit(resend_latest())
    sys.exit(main())
