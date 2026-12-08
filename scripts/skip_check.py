#!/usr/bin/env python3
"""Decide whether the hourly AI run can be skipped because nothing changed.

usage: skip_check.py check <web.json>   -> exit 0 = skip (reason on stdout), 1 = run
       skip_check.py mark  <web.json>   -> remember this snapshot as "seen by the AI"
       skip_check.py note  <reason>     -> write the skip notice into data/feed.json

Run anyway when: no AI run in the last 3 hours, any new 🟡/🔴 event since the last AI run,
price moved >= 1.5 %, new news / statements, or an old-coin verdict is still 待定."""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAST = os.path.join(ROOT, "data", "runs", "last_ai.json")
MAX_GAP = 3 * 3600 - 300
PRICE_MOVE = 0.015
JST = timezone(timedelta(hours=9))


def load(p, d=None):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return d


def links(w):
    out = set()
    for lst in list((w.get("news") or {}).values()) + [w.get("voices") or []]:
        for n in lst or []:
            out.add(n.get("link") or n.get("title") or "")
    out.discard("")
    return out


def engine_sig(w):
    """Regime + top strategy from the script engine: the AI only needs to rewrite its view when these change."""
    e = w.get("engine") or {}
    if not e:
        return ""
    top = (e.get("strategies") or [{}])[0].get("id", "none")
    return f"{e.get('regime')}/{top}"


def check(w):
    last = load(LAST)
    now = time.time()
    if not last:
        return False, "first run"
    if now - last.get("ts", 0) >= MAX_GAP:
        return False, "3 小时没跑过"
    new_ev = [e for e in w.get("events24h", []) if e.get("ts", 0) > last["ts"] and e.get("c") in ("🟡", "🔴")]
    if new_ev:
        return False, f"{len(new_ev)} 个新事件"
    p0, p = last.get("price") or 0, w.get("price") or 0
    if p0 and p and abs(p / p0 - 1) >= PRICE_MOVE:
        return False, f"价格变动 {(p / p0 - 1) * 100:+.1f}%"
    fresh = links(w) - set(last.get("links", []))
    if fresh:
        return False, f"{len(fresh)} 条新新闻"
    sig = engine_sig(w)
    if sig and last.get("engine") and sig != last["engine"]:
        return False, f"交易信号变化（{last['engine']} → {sig}）"
    ver = load(os.path.join(ROOT, "data", "verified.json"), {}) or {}
    if any(v.get("verdict") == "待定" for v in ver.values()):
        return False, "有待定的核实"
    nxt = datetime.fromtimestamp(last["ts"] + MAX_GAP + 300, JST).strftime("%H:%M")
    return True, f"无新事件、价格变动 {(p / p0 - 1) * 100:+.1f}%、无新新闻，未调用 AI（最晚 {nxt} 再跑）"


def main():
    cmd, arg = sys.argv[1], sys.argv[2]
    if cmd == "check":
        skip, why = check(load(arg, {}) or {})
        print(why)
        sys.exit(0 if skip else 1)
    if cmd == "mark":
        w = load(arg, {}) or {}
        os.makedirs(os.path.dirname(LAST), exist_ok=True)
        json.dump({"ts": int(time.time()), "price": w.get("price"), "links": sorted(links(w)), "engine": engine_sig(w)},
                  open(LAST, "w", encoding="utf-8"), ensure_ascii=False)
        return
    if cmd == "note":
        p = os.path.join(ROOT, "data", "feed.json")
        feed = load(p, {}) or {}
        now = datetime.now(JST)
        feed["skipped"] = {"ts": int(now.timestamp()), "time": now.strftime("%H:%M"), "reason": arg}
        json.dump(feed, open(p, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    main()
