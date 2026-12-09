#!/usr/bin/env python3
"""Decide whether the hourly AI run can be skipped because nothing changed.

usage: skip_check.py check <web.json>   -> exit 0 = skip (reason on stdout), 1 = run
       skip_check.py mark  <web.json>   -> remember this snapshot as "seen by the AI"
       skip_check.py note  <reason>     -> write the skip notice into data/feed.json

Run anyway when: no AI run in the last 3 hours, a new 🔴 or meaningful 🟡 event since the last AI run
(whale position changes and small early-P2PK spends alone do not count), price moved >= 1.5 %,
a new USDT / old-coin news item or public statement, >= 3 new general crypto news items,
the engine's regime / top strategy changed, or a verdict became 待定 since the last AI run."""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAST = os.path.join(ROOT, "data", "runs", "last_ai.json")
VERIFIED = os.path.join(ROOT, "data", "verified.json")
MAX_GAP = 3 * 3600 - 300
PRICE_MOVE = 0.015
CRYPTO_NEWS_MIN = 3   # general crypto headlines arrive almost every hour; wait for a few before waking the AI
JST = timezone(timedelta(hours=9))


def load(p, d=None):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return d


def _keys(lst):
    return {n.get("link") or n.get("title") or "" for n in lst or []} - {""}


def links(w):
    out = set()
    for lst in list((w.get("news") or {}).values()) + [w.get("voices") or []]:
        out |= _keys(lst)
    return out


def fresh_news(w, seen):
    """(important, general): new USDT / old-coin news and statements vs. new general crypto headlines."""
    news = w.get("news") or {}
    hi = (_keys(news.get("usdt")) | _keys(news.get("old")) | _keys(w.get("voices"))) - seen
    lo = _keys(news.get("crypto")) - seen - hi
    return hi, lo


def meaningful(e):
    """Events that justify an AI run on their own."""
    if e.get("c") == "🔴":
        return True
    if e.get("c") != "🟡":
        return False
    if e.get("code") == "H":  # watched whale opened / closed / resized: the next scheduled run covers it
        return False
    if e.get("code") == "W" and "Patoshi" not in (e.get("text") or ""):  # small early-P2PK spend
        return False
    return True


def pending(ver):
    return sorted(k for k, v in (ver or {}).items() if (v or {}).get("verdict") == "待定")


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
    new_ev = [e for e in w.get("events24h", []) if e.get("ts", 0) > last["ts"] and meaningful(e)]
    if new_ev:
        return False, f"{len(new_ev)} 个新事件"
    p0, p = last.get("price") or 0, w.get("price") or 0
    if p0 and p and abs(p / p0 - 1) >= PRICE_MOVE:
        return False, f"价格变动 {(p / p0 - 1) * 100:+.1f}%"
    hi, lo = fresh_news(w, set(last.get("links", [])))
    if hi:
        return False, f"{len(hi)} 条 USDT／远古币新闻或言论"
    if len(lo) >= CRYPTO_NEWS_MIN:
        return False, f"{len(lo)} 条新新闻"
    sig = engine_sig(w)
    if sig and last.get("engine") and sig != last["engine"]:
        return False, f"交易信号变化（{last['engine']} → {sig}）"
    new_pending = set(pending(load(VERIFIED, {}))) - set(last.get("pending", []))
    if new_pending:
        return False, f"{len(new_pending)} 个新的待定核实"
    nxt = datetime.fromtimestamp(last["ts"] + MAX_GAP + 300, JST).strftime("%H:%M")
    move = f"{(p / p0 - 1) * 100:+.1f}%" if p0 and p else "未知"
    return True, f"无重要新事件、价格变动 {move}、新新闻 {len(lo)} 条（不足 {CRYPTO_NEWS_MIN} 条），未调用 AI（最晚 {nxt} 再跑）"


def main():
    cmd, arg = sys.argv[1], sys.argv[2]
    if cmd == "check":
        skip, why = check(load(arg, {}) or {})
        print(why)
        sys.exit(0 if skip else 1)
    if cmd == "mark":
        w = load(arg, {}) or {}
        os.makedirs(os.path.dirname(LAST), exist_ok=True)
        json.dump({"ts": int(time.time()), "price": w.get("price"), "links": sorted(links(w)), "engine": engine_sig(w),
                   "pending": pending(load(VERIFIED, {}))},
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
