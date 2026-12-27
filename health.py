#!/usr/bin/env python3
"""System health for the page's 「系统状态」 section (written into web.json as "health").

Reads only what is already in the repo (usage.jsonl, last_analyze.json, verified.json, backtest.json)
plus, every 15 minutes, the latest GitHub Actions run of each workflow (cached in state)."""
import json
import os
import time
import urllib.request
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
JST = timezone(timedelta(hours=9))
WORKFLOWS = ("collect", "analyze", "verify", "backtest", "pages")


def _load(p, d=None):
    try:
        with open(os.path.join(ROOT, p), encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return d


def _usage(now_ts):
    rows = []
    try:
        with open(os.path.join(ROOT, "data", "runs", "usage.jsonl"), encoding="utf-8") as f:
            for line in f.readlines()[-400:]:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    except FileNotFoundError:
        pass
    day0 = datetime.fromtimestamp(now_ts, JST).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    today = [r for r in rows if r.get("ts", 0) >= day0]
    hourly = [r for r in today if r.get("mode") == "hourly"]
    skips = [r for r in hourly if r.get("model") == "skip"]
    last = lambda pred: max((r.get("ts", 0) for r in rows if pred(r)), default=None)
    return {
        "today_usd": round(sum(r.get("usd_equiv") or 0 for r in today), 2),
        "today_sonnet": sum(1 for r in today if "sonnet" in (r.get("model") or "")),
        "today_opus": sum(1 for r in today if "opus" in (r.get("model") or "")),
        "today_hourly": len(hourly), "today_skip": len(skips),
        "today_fail": sum(1 for r in today if r.get("rc")),
        "last_ai": last(lambda r: r.get("mode") in ("hourly", "daily", "review") and r.get("model") != "skip"),
        "last_check": last(lambda r: r.get("mode") in ("hourly", "daily")),
        "last_verify": last(lambda r: r.get("mode") == "verify"),
    }


def _runs(state, now_ts):
    """Latest run per workflow from the Actions API, refreshed every 15 minutes."""
    cache = state.get("health_runs") or {}
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if token and repo and now_ts - cache.get("ts", 0) >= 900:
        req = urllib.request.Request(f"https://api.github.com/repos/{repo}/actions/runs?per_page=60",
                                     headers={"Authorization": f"Bearer {token}", "User-Agent": "btc-watch",
                                              "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            runs = json.loads(r.read().decode()).get("workflow_runs", [])
        out = {}
        for run in runs:  # newest first; skip the run in progress (this collect itself)
            name = (run.get("name") or "").strip()
            if name in WORKFLOWS and name not in out and run.get("status") == "completed":
                out[name] = {"c": run.get("conclusion"), "t": run.get("updated_at"), "url": run.get("html_url")}
        cache = {"ts": now_ts, "wf": out}
        state["health_runs"] = cache
    return cache.get("wf") or {}


def build(state, events, errors, now_ts):
    u = _usage(now_ts)
    la = _load(os.path.join("data", "runs", "last_analyze.json"), {}) or {}
    ver = _load(os.path.join("data", "verified.json"), {}) or {}
    bt = _load(os.path.join("data", "backtest.json"), {}) or {}
    reds = [e for e in events if e.get("c") == "🔴" and e.get("issue") and e["ts"] >= now_ts - 2 * 86400]
    backlog = [e["issue"] for e in reds if f"#{e['issue']}" not in ver and (e.get("tx") or "") not in ver]
    pending = sorted({v.get("issue") for v in ver.values() if v.get("verdict") == "待定" and v.get("issue")})
    try:
        wf = _runs(state, now_ts)
    except Exception:  # noqa: BLE001 - keep the last cached value
        wf = (state.get("health_runs") or {}).get("wf") or {}
    return {
        "ts": now_ts,
        "collect": {"gap_min": state.get("gap_min"), "errors": list(errors),
                    "slow24": [r for r in state.get("slow_runs") or [] if r["ts"] >= now_ts - 86400][-10:]},
        "ai": dict(u, last_ok=la.get("ok"), last_kind=la.get("kind"), last_time=la.get("time")),
        "verify": {"backlog": backlog, "pending": pending},
        "backtest": {"updated": bt.get("updated")},
        "workflows": wf,
    }
