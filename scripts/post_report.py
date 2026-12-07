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


def comment_issue(num, body):
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        print(f"[comment-dry-run] #{num}")
        return
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/issues/{num}/comments",
        data=json.dumps({"body": body[:60000]}).encode(),
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "User-Agent": "btc-watch"})
    try:
        urllib.request.urlopen(req, timeout=20).read()
    except urllib.error.HTTPError as e:
        print(f"[warn] comment failed: {e.code}", file=sys.stderr)


def apply_reverify(items, now):
    """Hourly AI re-check of alerts still marked 待定 in data/verified.json.
    A changed verdict updates every key of that alert and is posted on its Issue."""
    path = os.path.join(ROOT, "data", "verified.json")
    try:
        ver = json.load(open(path, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    done = []
    for it in (items or [])[:10]:
        if not isinstance(it, dict):
            continue
        key, verdict = str(it.get("key", "")), it.get("verdict")
        note = _s(it.get("note"), 120)
        if key not in ver or verdict not in ("排除", "待定", "属实") or re.search(PERSONAL_RE, note):
            continue
        old = ver[key]
        if old.get("verdict") != "待定" or verdict == "待定":
            continue
        issue = old.get("issue")
        for k, v in ver.items():
            if v.get("issue") == issue:
                v.update({"verdict": verdict, "note": note or v.get("note", ""), "ts": int(now.timestamp()),
                          "rechecked": True})
        tag = {"排除": "🟢 已排除", "属实": "🔴 属实"}[verdict]
        if issue:
            comment_issue(issue, f"## 🔁 复查结果：{tag}\n\n{note}\n\n"
                                 f"<sub>btc-watch 每小时 AI 巡检复查 · {now:%Y-%m-%d %H:%M} 东京时间</sub>\n")
        done.append(key)
    if done:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(ver, f, ensure_ascii=False, indent=1)
    return done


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


PERSONAL_RE = r"0\.0188\d|52,?926|999\.88|PLAN_CONTEXT|你的持仓|买入均价"
LEVELS = ("低", "中", "高")


def _s(x, n):
    return re.sub(r"\s+", " ", str(x or "")).strip()[:n]


def _news(items):
    out = []
    for it in (items or [])[:8]:
        if not isinstance(it, dict):
            continue
        url = str(it.get("url") or "")
        if not url.startswith("https://"):
            continue
        out.append({"t": _s(it.get("t"), 16), "lv": it.get("lv") if it.get("lv") in LEVELS else "低",
                    "text": _s(it.get("text"), 160), "src": _s(it.get("src"), 24), "url": url[:400]})
    return out


def _range(r):
    try:
        hi, lo = float(r["hi"]), float(r["lo"])
        return {"hi": hi, "lo": lo} if 1000 < lo < hi < 10_000_000 else None
    except Exception:  # noqa: BLE001
        return None


def build_card(report, kind):
    """Validate out/card.json; fall back to a minimal card built from the report."""
    fl = first_line(report)
    lv = "高" if "🔴" in fl else "中" if "🟡" in fl else "低"
    fallback = {"level": lv, "cells": [{"k": "摘要", "v": _s(fl, 60), "sub": ""}],
                "signals": [], "regime": None, "range": None, "usdt": {"level": None, "news": []}, "old": {"news": []}, "flow": {"news": []}, "voices": {"news": []}, "crypto": {"level": None, "summary": "", "news": []}, "fallback": True}
    raw = read(os.path.join(OUT, "card.json")).strip()
    if raw.startswith("```"):
        raw = raw.strip("`").split("\n", 1)[-1]
    try:
        c = json.loads(raw)
    except Exception:  # noqa: BLE001
        return fallback, "invalid-json" if raw else "missing"
    if re.search(PERSONAL_RE, json.dumps(c, ensure_ascii=False)):
        return fallback, "rejected:personal-data"
    try:
        card = {
            "level": c.get("level") if c.get("level") in LEVELS else lv,
            "cells": [{"k": _s(x.get("k"), 8), "v": _s(x.get("v"), 24), "sub": _s(x.get("sub"), 30)}
                      for x in c.get("cells", [])[:4]],
            "why": _s(c.get("why"), 40),
            "regime": c.get("regime") if c.get("regime") in ("down", "up", "range") else None,
            "range": _range(c.get("range")) if c.get("regime") == "range" else None,
            "signals": [{"n": _s(x.get("n"), 8), "ok": bool(x.get("ok")), "v": _s(x.get("v"), 24)}
                        for x in c.get("signals", [])[:6]],
            "usdt": {"level": (c.get("usdt") or {}).get("level") if (c.get("usdt") or {}).get("level") in LEVELS else None,
                     "news": _news((c.get("usdt") or {}).get("news"))},
            "old": {"news": _news((c.get("old") or {}).get("news"))},
            "flow": {"news": _news((c.get("flow") or {}).get("news"))},
            "voices": {"news": _news((c.get("voices") or {}).get("news"))},
            "crypto": {"level": (c.get("crypto") or {}).get("level") if (c.get("crypto") or {}).get("level") in ("无", "A4", "A3", "A2", "A1") else None,
                       "summary": _s((c.get("crypto") or {}).get("summary"), 80),
                       "news": _news((c.get("crypto") or {}).get("news"))},
        }
    except Exception:  # noqa: BLE001
        return fallback, "invalid-shape"
    if not card["cells"]:
        return fallback, "no-cells"
    return card, "ok"


def update_feed(card, kind, model, now, report):
    path = os.path.join(ROOT, "data", "feed.json")
    feed = json.loads(read(path, "{}") or "{}")
    entry = {"ts": int(now.timestamp()), "date": f"{now:%m/%d}", "time": f"{now:%H:%M}",
             "kind": kind, "model": model, "title": _s(first_line(report), 120),
             "level": card["level"], "why": card.get("why", ""), "cells": card["cells"], "signals": card["signals"]}
    feed["reports"] = ([entry] + feed.get("reports", []))[:120]
    for key in ("usdt", "old", "flow", "crypto", "voices"):
        seen = {(n["url"], n["text"]) for n in feed.get(key + "_news", [])}
        fresh = [dict(n, ts=entry["ts"]) for n in card[key]["news"] if (n["url"], n["text"]) not in seen]
        feed[key + "_news"] = (fresh + feed.get(key + "_news", []))[:80]
    if card["crypto"]["summary"]:
        feed["crypto"] = {"level": card["crypto"]["level"], "summary": card["crypto"]["summary"], "ts": entry["ts"]}
    if card["usdt"]["level"]:
        feed["usdt_level"] = card["usdt"]["level"]
    if card["signals"]:
        feed["signals"] = card["signals"]
        feed["regime"] = card["regime"]
        feed["range"] = card["range"]
    feed["updated"] = now.isoformat()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(feed, f, ensure_ascii=False, separators=(",", ":"))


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

    card, card_status = build_card(report, kind)
    try:
        raw_card = json.loads(read(os.path.join(OUT, "card.json")) or "{}")
        status["reverify"] = apply_reverify(raw_card.get("reverify"), now)
    except Exception as e:  # noqa: BLE001
        status["reverify"] = f"error: {e}"
    update_feed(card, kind, model, now, report)
    status["card"] = card_status
    with open(os.path.join(RUNS, "last_analyze.json"), "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=1)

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
