"""Whale track record and paper copy-trading (no real money).

Step 1 - stats: for each watched Hyperliquid whale, read the last 30 days of public BTC fills
(userFillsByTime) and compute realized PnL, closed trades, win rate, profit factor, holding time,
and a type: 方向性 / 疑似对冲 / 样本不足.  A few whales are refreshed per collector run so the
hourly request budget stays small.

Step 2 - paper account: every collector run compares each whale's BTC position with the last run.
When an eligible whale opens / flips / adds while we are flat, the paper account enters at OUR
observed price (Coinbase, up to one run later) with slippage and fees; it exits when the whale
closes or flips, or on a stop loss.  Results are compared with simply holding BTC.

Everything here is best-effort: errors are caught by the caller and never stop the collector.
"""

import time

INFO = "https://api.hyperliquid.xyz/info"
DAY = 86400
EPS = 1e-9

DEFAULTS = {
    "capital": 10000.0,        # paper starting balance, USD
    "per_whale": 0.10,         # share of the starting balance per followed whale, 1x
    "slippage": 0.0005,        # 0.05 % against us on every fill
    "fee": 0.00045,            # 0.045 % taker fee on every fill
    "stop": 0.05,              # close one position if it loses 5 %
    "stats_days": 30,
    "stats_per_run": 2,        # whales whose fills are re-read per collector run
    "stats_max_age_min": 60,
    "min_trades": 10,          # fewer closed trades in the window -> 样本不足
    "min_pf": 1.2,             # profit factor needed to follow
    "session_gap_min": 30,     # BTC fills less than 30 min apart belong to one decision (TWAP, scale-out)
    "hft_fills_day": 300,      # more BTC fills per day than this -> high-frequency / market making
    "hft_closes_day": 12,      # more closing sessions per day than this -> high-frequency
    "hedge_spot_ratio": 0.5,   # spot BTC held >= 50 % of a short -> probably a hedge
}


def _f(x, d=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


# ---------------------------------------------------------------- step 1: stats
def fetch_fills(http_json, addr, since_ms, max_pages=3):
    """All fills (every coin) since since_ms, oldest first. Returns (fills, truncated)."""
    out, seen, start = [], set(), since_ms
    for _ in range(max_pages):
        page = http_json(INFO, data={"type": "userFillsByTime", "user": addr.lower(),
                                     "startTime": int(start), "aggregateByTime": True}, timeout=30) or []
        new = 0
        for f in page:
            k = (f.get("tid"), f.get("time"), f.get("oid"), f.get("px"), f.get("sz"))
            if k in seen:
                continue
            seen.add(k)
            out.append(f)
            new += 1
        if len(page) < 2000 or not new:
            return sorted(out, key=lambda f: f.get("time", 0)), False
        start = max(f.get("time", 0) for f in page)
    # too many fills (usually many coins): use the most recent 2000 instead; the window gets shorter
    page = http_json(INFO, data={"type": "userFills", "user": addr.lower(), "aggregateByTime": True}, timeout=30) or []
    return sorted(page, key=lambda f: f.get("time", 0)), True


def trades_from_fills(fills, gap_min=30):
    """Group BTC fills into round trips (position leaves 0 -> back to 0 or flips; used for holding
    time) and into closing sessions: fills less than gap_min apart are one decision (a TWAP or a
    scale-out is one result, not hundreds). A session counts as a close when the position got
    smaller over it; its result is the session's realized PnL (used for win rate / profit factor).
    Returns (round_trips, closes, realized_pnl, n_btc_fills)."""
    trades, closes, cur, realized, n = [], [], None, 0.0, 0
    sess = None  # {"t": last fill time, "start": |pos| at session start, "end": |pos|, "pnl": x}
    for f in fills:
        if f.get("coin") != "BTC":
            continue
        n += 1
        start = _f(f.get("startPosition"))
        sz = _f(f.get("sz")) * (1 if f.get("side") == "B" else -1)
        end = start + sz
        pnl = _f(f.get("closedPnl")) - _f(f.get("fee"))
        realized += pnl
        t = f.get("time", 0) / 1000
        if sess and t - sess["t"] <= gap_min * 60:
            sess["t"], sess["end"], sess["pnl"] = t, abs(end), sess["pnl"] + pnl
            if start * end < -EPS:
                sess["flip"] = True
        else:
            if sess and (sess["end"] < sess["start"] - EPS or sess.get("flip")):
                closes.append(sess["pnl"])
            sess = {"t": t, "start": abs(start), "end": abs(end), "pnl": pnl, "flip": start * end < -EPS}
        if cur is None:
            # first fill in the window may continue a position opened earlier: open time unknown
            cur = {"open": t if abs(start) < EPS else None, "side": 1 if (end if abs(start) < EPS else start) > 0 else -1, "pnl": 0.0}
        cur["pnl"] += pnl
        if abs(end) < EPS or start * end < -EPS:
            trades.append({"open": cur["open"], "close": t, "side": cur["side"], "pnl": cur["pnl"]})
            cur = {"open": t, "side": 1 if end > 0 else -1, "pnl": 0.0} if abs(end) >= EPS else None
    if sess and (sess["end"] < sess["start"] - EPS or sess.get("flip")):
        closes.append(sess["pnl"])
    return trades, closes, realized, n


def spot_btc(http_json, addr):
    j = http_json(INFO, data={"type": "spotClearinghouseState", "user": addr.lower()}) or {}
    return sum(_f(b.get("total")) for b in j.get("balances", []) if b.get("coin") in ("UBTC", "BTC"))


def compute_stats(trades, closes, realized, n_fills, days, pos_szi, spot, cfg):
    closed = closes
    wins = [p for p in closed if p > 0]
    losses = [-p for p in closed if p < 0]
    holds = [(t["close"] - t["open"]) / 3600 for t in trades if t["open"]]
    pf = (sum(wins) / sum(losses)) if losses else (None if not wins else 99.0)
    s = {
        "pnl30": round(realized), "n": len(closed), "wins": len(wins),
        "win": round(len(wins) / len(closed) * 100) if closed else None,
        "pf": round(pf, 2) if pf is not None else None,
        "hold_h": round(sum(holds) / len(holds), 1) if holds else None,
        "fills": n_fills, "spot": round(spot, 2), "days": round(days, 3),
    }
    rate = n_fills / max(days, 1 / 24)
    if n_fills == 0:
        s["type"] = "样本不足"
        s["reason"] = "统计期内没有 BTC 成交" if days >= 1 else "账户成交太多（多为其他币种），读得到的记录里没有 BTC 成交"
    elif rate > cfg["hft_fills_day"] or len(closed) / max(days, 1) > cfg["hft_closes_day"] or (len(holds) >= 30 and (s["hold_h"] or 99) < 1):
        span = f"{days:.0f} 天" if days >= 1 else f"{days * 24:.1f} 小时"
        s["type"], s["reason"] = "疑似对冲", f"成交频繁（{span}内 {n_fills} 笔 BTC 成交，约每天 {rate:,.0f} 笔），像做市或套利"
    elif pos_szi < 0 and spot >= cfg["hedge_spot_ratio"] * abs(pos_szi):
        s["type"], s["reason"] = "疑似对冲", f"同账户现货持有 {spot:,.1f} BTC，空单可能是对冲"
    elif len(closed) < cfg["min_trades"]:
        s["type"], s["reason"] = "样本不足", (f"{days:.0f} 天内" if days >= 1 else f"{days * 24:.0f} 小时内") + f"只有 {len(closed)} 次平仓（少于 {cfg['min_trades']}）"
    else:
        s["type"], s["reason"] = "方向性", ""
    if s["type"] != "方向性":
        s["eligible"], s["why_not"] = False, s["reason"]
    elif realized <= 0:
        s["eligible"], s["why_not"] = False, "统计期内已实现亏损"
    elif s["pf"] is not None and s["pf"] < cfg["min_pf"]:
        s["eligible"], s["why_not"] = False, f"盈亏比 {s['pf']} 低于 {cfg['min_pf']}"
    else:
        s["eligible"], s["why_not"] = True, ""
    return s


def refresh_stats(state, whales, http_json, now_ts, cfg):
    """Re-read fills for the stalest few whales. state['wstats'] = {addr: stats}."""
    ws = state.setdefault("wstats", {})
    if state.get("wstats_v") != 2:   # counting method changed: recompute everyone
        for a in ws:
            ws[a]["ts"] = 0
        state["wstats_v"] = 2
    live = {w["addr"].lower(): w for w in whales}
    for a in list(ws):
        if a not in live and a not in (state.get("paper") or {}).get("pos", {}):
            del ws[a]
    due = sorted(live, key=lambda a: (ws.get(a) or {}).get("ts", 0))
    done = 0
    for a in due:
        if done >= cfg["stats_per_run"]:
            break
        if now_ts - (ws.get(a) or {}).get("ts", 0) < cfg["stats_max_age_min"] * 60:
            break
        done += 1
        ws.setdefault(a, {})["ts"] = now_ts  # if the run is cut off here, the next one starts with others
        try:
            since = now_ts - cfg["stats_days"] * DAY
            fills, trunc = fetch_fills(http_json, a, since * 1000)
            if trunc and fills:
                since = max(since, fills[0].get("time", 0) / 1000)
            fills = [f for f in fills if f.get("time", 0) / 1000 >= since]
            trades, closes, realized, n = trades_from_fills(fills, cfg["session_gap_min"])
            szi = ((live[a].get("btc") or {}).get("szi")) or 0.0
            spot = spot_btc(http_json, a) if szi < 0 else 0.0
            s = compute_stats(trades, closes, realized, n, (now_ts - since) / DAY, szi, spot, cfg)
            s["ts"] = now_ts
            ws[a] = s
        except Exception as e:  # noqa: BLE001
            ws.setdefault(a, {})["err"] = f"{type(e).__name__}"
            ws[a]["ts"] = now_ts  # try others first next time
    return ws


# ---------------------------------------------------------------- step 2: paper account
def _fill_px(price, side, opening, cfg):
    """Price we get: worse by the slippage. side +1 long / -1 short."""
    buy = (side > 0) == opening
    return price * (1 + cfg["slippage"]) if buy else price * (1 - cfg["slippage"])


def paper_step(state, whales, price, now_ts, cfg):
    """Advance the paper account by one collector run. Returns the paper dict."""
    P = state.get("paper")
    if not P:
        P = state["paper"] = {"start_ts": now_ts, "start_px": price, "realized": 0.0, "pos": {}, "trades": [],
                              "log": [], "curve": [], "prev": {}, "blocked": {}, "peak": cfg["capital"], "dd": 0.0}
    stats = state.get("wstats") or {}
    notional = cfg["capital"] * cfg["per_whale"]
    if not P.get("v2"):
        hft = {a for a, s in stats.items() if s.get("type") == "疑似对冲"}
        P["log"] = [x for x in P["log"] if x["addr"] not in hft and not (x["act"] == "减仓" and x["res"] == "未跟")]
        P["v2"] = True

    def log(addr, label, act, detail, res, ours):
        P["log"].insert(0, {"ts": now_ts, "addr": addr, "who": label, "act": act, "detail": detail, "res": res, "ours": ours})

    def close(addr, why):
        p = P["pos"].pop(addr)
        px = _fill_px(price, p["side"], False, cfg)
        gross = p["qty"] * (px - p["entry"]) * p["side"]
        fee = p["qty"] * px * cfg["fee"]
        pnl = gross - fee
        P["realized"] += pnl
        ret = pnl / (p["qty"] * p["entry"]) * 100
        P["trades"].append({"addr": addr, "who": p["who"], "side": p["side"], "open": p["ts"], "close": now_ts,
                            "entry": round(p["entry"], 2), "exit": round(px, 2), "pnl": round(pnl, 2), "ret": round(ret, 2), "why": why})
        return px, pnl, ret

    for w in whales:
        a = w["addr"].lower()
        label = w.get("label") or a[:8]
        b = w.get("btc") or {}
        cur = _f(b.get("szi"))
        old = P["prev"].get(a)
        P["prev"][a] = cur
        if old is None or (abs(old) < EPS and abs(cur) < EPS):
            continue
        side_cur = 1 if cur > 0 else -1
        side_old = 1 if old > 0 else -1
        sname = lambda s: "多" if s > 0 else "空"
        if abs(old) < EPS:
            act = "开" + sname(side_cur)
        elif abs(cur) < EPS:
            act = "平仓"
        elif old * cur < 0:
            act = "反手" + sname(side_cur)
        elif abs(cur) >= abs(old) * 1.25:
            act = "加仓"
        elif abs(cur) <= abs(old) * 0.75:
            act = "减仓"
        else:
            continue
        detail = (f"{sname(side_cur)} {abs(cur):,.1f} BTC @ {_f(b.get('entry')):,.0f}" if abs(cur) >= EPS
                  else f"{sname(side_old)} {abs(old):,.1f} BTC 全平")
        held = P["pos"].get(a)
        if not held and (stats.get(a) or {}).get("type") == "疑似对冲":
            P["ignored"] = P.get("ignored", 0) + 1   # market makers: counted, not logged
            continue
        # exits: whale closed or flipped
        if held and act in ("平仓",) or (held and act.startswith("反手")):
            px, pnl, ret = close(a, "跟随平仓")
            res = "盈利" if pnl > 0 else "亏损"
            log(a, label, act, detail, res, f"我们按 {px:,.0f} 平仓，这一笔 {ret:+.2f}%（{pnl:+,.0f} 美元，已扣滑点和手续费）。")
            held = None
            if act == "平仓":
                P["blocked"].pop(a, None)
                continue
        if act in ("平仓", "减仓"):
            if act == "平仓":
                P["blocked"].pop(a, None)
            if not held and act == "平仓":
                log(a, label, act, detail, "未跟", "我们没有这个大户的仓位，只记录。")
            continue
        if act.startswith("反手"):
            P["blocked"].pop(a, None)
        # entries: open / flip, or add while we are flat
        if held:
            log(a, label, act, detail, "持仓中", "已经跟着同方向的仓位，不加码。")
            continue
        s = stats.get(a) or {}
        why_not = None
        if not s or "eligible" not in s:
            why_not = "还没有统计数据"
        elif not s["eligible"]:
            why_not = s.get("why_not") or "不符合跟单条件"
        elif act == "加仓" and P["blocked"].get(a):
            why_not = "上一笔止损后，等它重新开仓再跟"
        elif len(P["pos"]) >= int(1 / cfg["per_whale"]):
            why_not = "同时持仓已满"
        if why_not:
            log(a, label, act, detail, "未跟", why_not + "，只记录。")
            continue
        px = _fill_px(price, side_cur, True, cfg)
        qty = notional / px
        P["realized"] -= qty * px * cfg["fee"]
        P["pos"][a] = {"who": label, "side": side_cur, "qty": qty, "entry": px, "ts": now_ts}
        log(a, label, act, detail, "跟入", f"我们按 {px:,.0f} {'做多' if side_cur > 0 else '做空'} {notional:,.0f} 美元（1x，含 0.05% 滑点，手续费 {qty * px * cfg['fee']:.2f} 美元）。")

    # forget whales no longer watched (a returning whale must not look like a fresh open)
    live = {w["addr"].lower() for w in whales}
    P["prev"] = {a: v for a, v in P["prev"].items() if a in live}

    # stop loss
    for a, p in list(P["pos"].items()):
        ret = (price / p["entry"] - 1) * p["side"]
        if ret <= -cfg["stop"]:
            px, pnl, r = close(a, "止损")
            P["blocked"][a] = True
            log(a, p["who"], "止损", f"亏损达到 {cfg['stop'] * 100:.0f}%", "亏损", f"我们按 {px:,.0f} 止损，这一笔 {r:+.2f}%。")

    unreal = sum(p["qty"] * (price - p["entry"]) * p["side"] for p in P["pos"].values())
    eq = cfg["capital"] + P["realized"] + unreal
    P["equity"] = round(eq, 2)
    P["peak"] = max(P.get("peak", cfg["capital"]), eq)
    P["dd"] = min(P.get("dd", 0.0), (eq / P["peak"] - 1) * 100)
    hold = cfg["capital"] * price / P["start_px"]
    if not P["curve"] or now_ts - P["curve"][-1][0] >= 3600:
        P["curve"].append([now_ts, round(eq, 2), round(hold, 2)])
    else:
        P["curve"][-1] = [P["curve"][-1][0], round(eq, 2), round(hold, 2)]
    P["curve"] = P["curve"][-24 * 120:]
    P["log"] = P["log"][:300]
    P["trades"] = P["trades"][-500:]
    return P


# ---------------------------------------------------------------- output for the page
def page_data(state, whales, price, now_ts, cfg):
    P = state.get("paper") or {}
    stats = state.get("wstats") or {}
    rows = []
    per_addr = {}
    for t in P.get("trades", []):
        per_addr[t["addr"]] = per_addr.get(t["addr"], 0) + t["pnl"]
    for a, p in (P.get("pos") or {}).items():
        per_addr[a] = per_addr.get(a, 0) + p["qty"] * (price - p["entry"]) * p["side"]
    for w in whales or []:
        a = w["addr"].lower()
        s = stats.get(a) or {}
        b = w.get("btc") or {}
        rows.append({
            "addr": w["addr"], "label": w.get("label"), "acct": w.get("acct"),
            "pos": ({"szi": b.get("szi"), "entry": b.get("entry"), "lev": b.get("lev"), "liq": b.get("liq"),
                     "upnl": b.get("upnl")} if b else None),
            **{k: s.get(k) for k in ("pnl30", "n", "wins", "win", "pf", "hold_h", "fills", "spot", "days", "type", "reason",
                                      "eligible", "why_not", "ts", "err")},
            "following": a in (P.get("pos") or {}),
            "paper_pnl": round(per_addr[a], 2) if a in per_addr else None,
        })
    tr = P.get("trades", [])
    eq = P.get("equity", cfg["capital"])
    start_px = P.get("start_px") or price
    return {
        "updated": now_ts, "price": price,
        "rules": {k: cfg[k] for k in ("capital", "per_whale", "slippage", "fee", "stop", "stats_days", "min_trades", "min_pf")},
        "stats": rows,
        "paper": {
            "start_ts": P.get("start_ts"), "start_px": start_px, "equity": eq,
            "ret": round((eq / cfg["capital"] - 1) * 100, 2),
            "hold_ret": round((price / start_px - 1) * 100, 2),
            "dd": round(P.get("dd", 0.0), 2),
            "open": [{"addr": a, **{k: (round(v, 2) if isinstance(v, float) else v) for k, v in p.items()},
                      "upnl": round(p["qty"] * (price - p["entry"]) * p["side"], 2)} for a, p in (P.get("pos") or {}).items()],
            "n_trades": len(tr), "wins": len([t for t in tr if t["pnl"] > 0]), "losses": len([t for t in tr if t["pnl"] <= 0]),
            "log": P.get("log", [])[:80], "curve": P.get("curve", []), "ignored": P.get("ignored", 0),
        },
    }


def run(state, whales, price, now_ts, http_json, cfg_over=None):
    cfg = dict(DEFAULTS, **(cfg_over or {}))
    whales = whales or []
    refresh_stats(state, whales, http_json, now_ts, cfg)
    # positions we hold for whales that dropped out of the watch list still need tracking
    held = [a for a in (state.get("paper") or {}).get("pos", {}) if a not in {w["addr"].lower() for w in whales}]
    extra = []
    for a in held:
        try:
            j = http_json(INFO, data={"type": "clearinghouseState", "user": a})
            szi = 0.0
            for ap in j.get("assetPositions", []):
                p = ap.get("position") or {}
                if p.get("coin") == "BTC":
                    szi = _f(p.get("szi"))
            extra.append({"addr": a, "label": state["paper"]["pos"][a]["who"], "btc": {"szi": szi} if szi else None})
        except Exception:  # noqa: BLE001
            pass
    paper_step(state, whales + extra, price, now_ts, cfg)
    return page_data(state, whales, price, now_ts, cfg)
