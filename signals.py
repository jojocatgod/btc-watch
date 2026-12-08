"""Trading-signal engine (pure computation, no network, no AI tokens).

Input: 1H bars [[t, o, h, l, c, v], ...] and 1D bars [{"t","o","h","l","c"}, ...] from Coinbase,
plus the latest flow numbers. Output: one dict for web.json["engine"]:

- regime per timeframe from quant rules (ADX / EMA alignment / Bollinger width)
- SMC structure on 1H: swings, BOS / CHoCH, liquidity sweep, order block, fair value gap
- key levels (resistance above / support below the price)
- two condition sets: ↓ 止跌 (bottoming) and ↑ 反转上攻 (reversal up)
- a strategy pool; strategies that fit the current regime are listed first with their
  trigger points (confirmation ①②, entry, stop, targets) and a failure branch for the chart.

Win rates come from the backtest (backtest.py) when available; until then prob is None.
"""

from datetime import datetime, timezone


# ---------------------------------------------------------------- indicators
def ema(xs, n):
    if not xs:
        return []
    k = 2 / (n + 1)
    out = [xs[0]]
    for x in xs[1:]:
        out.append(out[-1] + k * (x - out[-1]))
    return out


def atr(bars, n=14):
    trs = []
    for i, b in enumerate(bars):
        h, l = b[2], b[3]
        pc = bars[i - 1][4] if i else b[1]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return ema(trs, n)


def adx(bars, n=14):
    """Wilder ADX; returns the last value (0 if not enough data)."""
    if len(bars) < 2 * n + 2:
        return 0.0
    pdm, ndm, trs = [], [], []
    for i in range(1, len(bars)):
        h, l, ph, pl, pc = bars[i][2], bars[i][3], bars[i - 1][2], bars[i - 1][3], bars[i - 1][4]
        up, dn = h - ph, pl - l
        pdm.append(up if up > dn and up > 0 else 0.0)
        ndm.append(dn if dn > up and dn > 0 else 0.0)
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))

    def wilder(xs):
        s = sum(xs[:n])
        out = [s]
        for x in xs[n:]:
            s = s - s / n + x
            out.append(s)
        return out

    tr_s, p_s, n_s = wilder(trs), wilder(pdm), wilder(ndm)
    dxs = []
    for t, p, m in zip(tr_s, p_s, n_s):
        if t <= 0:
            dxs.append(0.0)
            continue
        pdi, ndi = 100 * p / t, 100 * m / t
        dxs.append(100 * abs(pdi - ndi) / (pdi + ndi) if pdi + ndi else 0.0)
    a = sum(dxs[:n]) / n
    for d in dxs[n:]:
        a = (a * (n - 1) + d) / n
    return a


def bb_width(closes, n=20):
    if len(closes) < n:
        return None
    w = closes[-n:]
    m = sum(w) / n
    sd = (sum((x - m) ** 2 for x in w) / n) ** 0.5
    return 4 * sd / m * 100  # (upper - lower) / mid, in %


def bb_width_pctile(closes, n=20, look=120):
    ws = [bb_width(closes[: i + 1], n) for i in range(max(n, len(closes) - look), len(closes))]
    ws = [w for w in ws if w is not None]
    if not ws:
        return None
    cur = ws[-1]
    return 100 * sum(1 for w in ws if w <= cur) / len(ws)


def to_bars(d):
    """1D dict rows → [t, o, h, l, c, v]."""
    return [[r["t"], r["o"], r["h"], r["l"], r["c"], r.get("v", 0)] for r in d]


def group(bars, k):
    """Aggregate 1H bars into k-hour bars aligned to UTC."""
    out = {}
    for b in bars:
        key = b[0] - b[0] % (k * 3600)
        if key not in out:
            out[key] = [key, b[1], b[2], b[3], b[4], b[5]]
        else:
            o = out[key]
            o[2], o[3], o[4], o[5] = max(o[2], b[2]), min(o[3], b[3]), b[4], o[5] + b[5]
    return [out[k2] for k2 in sorted(out)]


# ---------------------------------------------------------------- regime
def regime_of(bars):
    closes = [b[4] for b in bars]
    if len(closes) < 60:
        return {"r": "range", "adx": None, "ema": "数据不足", "bbw": None, "squeeze": False}
    e20, e50 = ema(closes, 20)[-1], ema(closes, 50)[-1]
    e200 = ema(closes, 200)[-1] if len(closes) >= 200 else None
    a = adx(bars)
    bw = bb_width(closes)
    pc = bb_width_pctile(closes)
    c = closes[-1]
    if a >= 25 and e20 < e50 and c < e50:
        r = "down"
    elif a >= 25 and e20 > e50 and c > e50:
        r = "up"
    else:
        r = "range"
    if e200 is not None:
        order = "空头排列" if e20 < e50 < e200 else "多头排列" if e20 > e50 > e200 else "均线缠绕"
    else:
        order = "EMA20 < 50" if e20 < e50 else "EMA20 > 50"
    return {"r": r, "adx": round(a, 1), "ema": order, "bbw": round(bw, 2) if bw else None,
            "squeeze": pc is not None and pc <= 15, "e20": round(e20), "e50": round(e50)}


# ---------------------------------------------------------------- SMC structure (1H)
def swings(bars, k=3):
    """Fractal swing points: (index, price, 'H'|'L')."""
    out = []
    for i in range(k, len(bars) - k):
        h, l = bars[i][2], bars[i][3]
        if all(h >= bars[j][2] for j in range(i - k, i + k + 1)):
            out.append((i, h, "H"))
        if all(l <= bars[j][3] for j in range(i - k, i + k + 1)):
            out.append((i, l, "L"))
    return out


def smc(bars, low30):
    sw = swings(bars)
    highs = [s for s in sw if s[2] == "H"]
    lows = [s for s in sw if s[2] == "L"]
    c = bars[-1][4]
    res = {"bos": None, "choch": None, "sweep": None, "ob": None, "fvg": None, "hi": None, "lo": None, "mid": None}
    if not highs or not lows:
        return res
    # dealing range: highest high / lowest low of the window
    hi = max(b[2] for b in bars)
    lo = min(b[3] for b in bars)
    res["hi"], res["lo"], res["mid"] = round(hi), round(lo), round((hi + lo) / 2)
    # last break of structure: the latest swing a close went through
    trend = None
    for i in range(len(bars)):
        ph = [s for s in highs if s[0] < i - 3]
        pl = [s for s in lows if s[0] < i - 3]
        if ph and bars[i][4] > ph[-1][1] and (trend != "up"):
            kind = "CHoCH" if trend == "down" else "BOS"
            res["choch" if kind == "CHoCH" else "bos"] = {"dir": "up", "p": round(ph[-1][1]), "t": bars[i][0]}
            trend = "up"
        elif pl and bars[i][4] < pl[-1][1] and (trend != "down"):
            kind = "CHoCH" if trend == "up" else "BOS"
            res["choch" if kind == "CHoCH" else "bos"] = {"dir": "down", "p": round(pl[-1][1]), "t": bars[i][0]}
            trend = "down"
    res["trend"] = trend
    # pending CHoCH level: the swing that would flip the current trend
    if trend == "down" and highs:
        res["flip"] = round(highs[-1][1])
    elif trend == "up" and lows:
        res["flip"] = round(lows[-1][1])
    # liquidity sweep in the last 24 bars: wick below the 30-day low / last swing low, close back above
    ref = (low30 or {}).get("p") or (lows[-2][1] if len(lows) > 1 else lows[-1][1])
    for b in bars[-24:]:
        if b[3] < ref and b[4] > ref:
            res["sweep"] = {"p": round(ref), "low": round(b[3]), "t": b[0]}
    # bullish order block: last down candle before the strongest 3-bar up move in the window
    best, ob = 0, None
    for i in range(1, len(bars) - 3):
        move = bars[i + 3][4] - bars[i][1]
        if move > best and bars[i - 1][4] < bars[i - 1][1]:
            best, ob = move, bars[i - 1]
    if ob and ob[3] < c:
        res["ob"] = {"lo": round(ob[3]), "hi": round(ob[2])}
    # latest unfilled fair value gap above the price (bearish imbalance = rebound target)
    for i in range(len(bars) - 3, 1, -1):
        a, b3 = bars[i - 1], bars[i + 1]
        if a[3] > b3[2]:  # gap down
            top, bot = a[3], b3[2]
            if all(x[2] < top for x in bars[i + 2:]) and bot > c:
                res["fvg"] = {"lo": round(bot), "hi": round(top)}
                break
    res["swing_hi"] = [round(s[1]) for s in highs[-6:]]
    res["swing_lo"] = [round(s[1]) for s in lows[-6:]]
    return res


# ---------------------------------------------------------------- conditions
def down_conditions(bars, price, low30, flows, cal_past):
    f = flows or {}
    c24 = bars[-24:]
    l30 = (low30 or {}).get("p")
    pin = any(b[3] < l30 and b[4] > l30 for b in c24) if l30 else False
    no_new_low = bool(l30) and min(b[3] for b in bars[-72:]) > l30
    frd, oi = f.get("frd"), f.get("oi24h")
    flush = frd is not None and oi is not None and frd < 0 and oi <= -5
    cbp = f.get("cbp")
    dv, dv24 = f.get("dvol"), f.get("dvol24h")
    calm = dv is not None and (dv < 60 or (dv24 is not None and dv24 - dv >= 5))
    landed = None
    if cal_past:
        after = [b for b in bars if b[0] >= cal_past["ts"]]
        landed = bool(after) and min(b[3] for b in after) >= min(b[3] for b in bars[-120:])
    return [
        {"n": "插针收回（扫 30 日低后收回）", "ok": pin, "v": "24h 内出现" if pin else "未出现"},
        {"n": "不创新低（72 小时）", "ok": no_new_low, "v": "守住" if no_new_low else "创了新低" if l30 else "—"},
        {"n": "杠杆出清（费率负＋OI ≤ −5%）", "ok": flush, "v": f"费率 {frd * 100:+.4f}% · OI {oi:+.1f}%" if frd is not None and oi is not None else "—"},
        {"n": "现货承接（Coinbase 溢价 > 0）", "ok": cbp is not None and cbp > 0, "v": f"{cbp:+.3f}%" if cbp is not None else "—"},
        {"n": "恐慌降温（DVOL < 60 或 24h 回落 ≥ 5）", "ok": calm, "v": f"DVOL {dv:.1f}" if dv is not None else "—"},
        {"n": "利空落地（节点后不创新低）", "ok": bool(landed), "v": (cal_past["name"] if cal_past else "无近期节点") if landed is not None else "—"},
    ]


def up_conditions(bars, price, flows, cfg_levels, crypto_level):
    f = flows or {}
    cost = cfg_levels.get("cost")
    pre = cfg_levels.get("pre_crash")
    frd, oi1h = f.get("frd"), f.get("oi1h")
    chg1h = (bars[-1][4] / bars[-2][4] - 1) * 100 if len(bars) > 1 else 0
    squeeze = frd is not None and oi1h is not None and frd < 0 and chg1h >= 1.5 and oi1h <= -3
    cbp = f.get("cbp")
    return [
        {"n": f"站回 {cost:,}（全市场持有成本）" if cost else "站回持有成本", "ok": bool(cost) and price >= cost, "v": f"{price:,.0f}"},
        {"n": f"站回 {pre:,}（暴跌前收盘）" if pre else "站回暴跌前收盘", "ok": bool(pre) and price >= pre, "v": "—" if not pre else ("已站回" if price >= pre else f"差 {pre - price:,.0f}")},
        {"n": "轧空（费率负＋1h 涨 ≥1.5%＋OI 降）", "ok": squeeze, "v": f"1h {chg1h:+.1f}%"},
        {"n": "Coinbase 溢价转正", "ok": cbp is not None and cbp > 0.05, "v": f"{cbp:+.3f}%" if cbp is not None else "—"},
        {"n": "ETF 连续流入", "ok": None, "v": "预留"},
        {"n": "消息澄清（密码学 A2）", "ok": crypto_level == "A2", "v": crypto_level or "—"},
    ]


# ---------------------------------------------------------------- strategy pool
def _r(x):
    return int(round(x / 10) * 10)


def strategies(bars, price, reg, s, low30):
    """Every strategy returns points for the chart. 'fit' lists the regimes it is meant for."""
    a = atr(bars)[-1]
    out = []

    # 1) 区间高抛低吸: range = last 72 bars
    w = bars[-72:]
    hi, lo = max(b[2] for b in w), min(b[3] for b in w)
    mid = (hi + lo) / 2
    if hi - lo > 3 * a:
        entry, stop = lo + 0.12 * (hi - lo), lo - 0.6 * a
        out.append({"id": "range", "name": "区间高抛低吸", "fit": ["range"],
                    "idea": f"近 3 天在 {_r(lo):,}–{_r(hi):,} 之间来回；下沿附近企稳就买，中线和上沿分批止盈。",
                    "box": {"lo": _r(lo), "hi": _r(hi), "label": "盘整区间"},
                    "c1": {"p": _r(lo + 0.05 * (hi - lo)), "t": "下沿附近缩量企稳"}, "c2": {"p": _r(entry + 0.3 * a), "t": "收回确认"},
                    "entry": _r(entry), "stop": _r(stop), "tp": [_r(mid), _r(hi - 0.08 * (hi - lo))],
                    "branch": {"p": _r(lo - 1.5 * a), "t": f"放量跌破 {_r(lo):,} → 盘面转单边，作废"}})

    # 2) 开盘区间突破 (UTC 0:00 + first 4 hours)
    day0 = bars[-1][0] - bars[-1][0] % 86400
    orb = [b for b in bars if day0 <= b[0] < day0 + 4 * 3600]
    if len(orb) >= 4:
        oh, ol = max(b[2] for b in orb), min(b[3] for b in orb)
        rng = max(oh - ol, a)
        out.append({"id": "orb", "name": "开盘区间突破", "fit": ["up", "range", "squeeze"],
                    "idea": f"今天 UTC 0 点后 4 小时的区间 {_r(ol):,}–{_r(oh):,}；带量站上上沿，回踩不破再进场。",
                    "box": {"lo": _r(ol), "hi": _r(oh), "label": "开盘区间"},
                    "c1": {"p": _r(oh + 0.2 * a), "t": "1 小时收盘站上上沿"}, "c2": {"p": _r(oh), "t": "回踩上沿不破"},
                    "entry": _r(oh + 0.1 * a), "stop": _r((oh + ol) / 2), "tp": [_r(oh + rng), _r(oh + 2 * rng)],
                    "branch": {"p": _r(ol - 0.5 * a), "t": "突破后跌回区间 → 作废，不追"}})

    # 3) SMC 扫流动性回收
    liq = (low30 or {}).get("p") or (min(s.get("swing_lo") or [price]) if s else price)
    if liq and liq < price:
        tgt1 = (s.get("fvg") or {}).get("lo") or _r(price + 2 * a)
        tgt2 = s.get("flip") or (s.get("swing_hi") or [tgt1 + 2 * a])[-1]
        ob = s.get("ob")
        out.append({"id": "sweep", "name": "SMC 扫流动性回收", "fit": ["down", "range"],
                    "idea": f"{_r(liq):,} 下面堆着止损单；价格先扫掉它再快速收回，说明卖压被吃掉。",
                    "liq": _r(liq), "ob": ob,
                    "c1": {"p": _r(liq - 0.4 * a), "t": f"扫到 {_r(liq):,} 以下"}, "c2": {"p": _r(liq + 0.5 * a), "t": "1 小时收回（CHoCH）"},
                    "entry": _r(liq + 0.6 * a), "stop": _r(liq - 1.2 * a), "tp": [_r(max(tgt1, liq + 2 * a)), _r(max(tgt2, liq + 4 * a))],
                    "branch": {"p": _r((ob or {}).get("hi") or liq - 3 * a), "t": "扫低后没收回 → 等订单块" if ob else "扫低后没收回 → 作废"}})

    # 4) 趋势回踩（顺 1H 趋势做多；下跌趋势里只作反弹参考）
    e20 = reg.get("e20")
    if e20 and reg["r"] == "up":
        out.append({"id": "pullback", "name": "趋势回踩 EMA20", "fit": ["up"],
                    "idea": "上涨趋势中回踩 EMA20 不破、重新收高时进场。",
                    "c1": {"p": _r(e20), "t": "回踩 EMA20"}, "c2": {"p": _r(e20 + 0.5 * a), "t": "重新收高"},
                    "entry": _r(e20 + 0.5 * a), "stop": _r(e20 - 1.2 * a), "tp": [_r(price + 2 * a), _r(price + 4 * a)],
                    "branch": {"p": _r(e20 - 2 * a), "t": "收在 EMA50 下方 → 趋势减弱，作废"}})

    # 5) 布林收窄突破
    if reg.get("squeeze"):
        out.append({"id": "squeeze", "name": "布林收窄突破", "fit": ["squeeze", "range"],
                    "idea": "布林带宽处于近期最低 15%，常见于变盘前；等放量突破上沿再跟。",
                    "c1": {"p": _r(hi), "t": "放量站上近 3 天高点"}, "c2": {"p": _r(hi - 0.3 * a), "t": "回踩确认"},
                    "entry": _r(hi + 0.2 * a), "stop": _r(mid), "tp": [_r(hi + 2 * a), _r(hi + 4 * a)],
                    "branch": {"p": _r(lo), "t": "向下突破 → 改看止跌信号"}})

    for x in out:
        risk = max(1, x["entry"] - x["stop"])
        x["rr"] = round((x["tp"][0] - x["entry"]) / risk, 1)
    return [x for x in out if x["rr"] >= 1]  # a setup paying less than it risks is not worth showing


# ---------------------------------------------------------------- main entry
def build(c1h, c1d, price, low30, flows, cfg, crypto_level=None, calendar=None, probs=None, now_ts=None):
    if not c1h or len(c1h) < 60:
        return None
    now_ts = now_ts or c1h[-1][0]
    b4 = group(c1h, 4)
    bd = to_bars(c1d or [])
    r1, r4, rd = regime_of(c1h), regime_of(b4), regime_of(bd) if bd else {"r": "range"}
    s = smc(c1h[-200:], low30)
    cal_past = None
    for e in sorted(calendar or [], key=lambda e: e["ts"]):
        if now_ts - 5 * 86400 <= e["ts"] <= now_ts:
            cal_past = e
    down = down_conditions(c1h, price, low30, flows, cal_past)
    up = up_conditions(c1h, price, flows, cfg.get("signal_levels", {}), crypto_level)
    # the regime shown on the page: 4H decides (1D gives direction, 1H gives timing)
    reg = dict(r4)
    if r1.get("squeeze"):
        reg["squeeze"] = True
    tags = [reg["r"]] + (["squeeze"] if reg.get("squeeze") else [])
    pool = strategies(c1h, price, r1, s, low30)
    probs = probs or {}
    for x in pool:
        x["fits"] = any(t in x["fit"] for t in tags)
        p = (probs.get(x["id"]) or {}).get(reg["r"]) or {}
        x["prob"], x["n"], x["avg_r"] = p.get("win"), p.get("n"), p.get("avg_r")
    # backtested with a negative expectancy in this regime -> not an edge, keep it off the list
    hidden = [x["name"] for x in pool if x["avg_r"] is not None and x["avg_r"] < 0]
    pool = [x for x in pool if x["avg_r"] is None or x["avg_r"] >= 0]
    pool.sort(key=lambda x: (not x["fits"], -(x["avg_r"] if x["avg_r"] is not None else -0.01), -(x["prob"] or 0), -x["rr"]))
    lv = []
    for p in s.get("swing_hi", []):
        if p > price:
            lv.append({"p": p, "note": "1H 摆动高点"})
    for p in s.get("swing_lo", []):
        if p < price:
            lv.append({"p": p, "note": "1H 摆动低点"})
    if s.get("flip"):
        lv.append({"p": s["flip"], "note": "CHoCH：越过才算反转" if s.get("trend") == "down" else "CHoCH：跌破才算转弱"})
    if s.get("fvg"):
        lv.append({"p": s["fvg"]["lo"], "note": f"FVG {s['fvg']['lo']:,}–{s['fvg']['hi']:,}（反弹目标）"})
    if s.get("ob"):
        lv.append({"p": s["ob"]["hi"], "note": f"多头订单块 {s['ob']['lo']:,}–{s['ob']['hi']:,}"})
    lv.sort(key=lambda x: -x["p"])
    ded = []
    for x in lv:  # merge levels closer than 0.3 %; the structural note wins over a plain swing
        if ded and abs(ded[-1]["p"] - x["p"]) / x["p"] < 0.003:
            if "摆动" in ded[-1]["note"]:
                ded[-1] = x
            continue
        ded.append(x)
    lv = ded
    return {
        "ts": now_ts,
        "regime": reg["r"], "squeeze": bool(reg.get("squeeze")),
        "quant": {"adx": reg.get("adx"), "ema": reg.get("ema"), "bbw": reg.get("bbw")},
        "mtf": [{"k": "1D 定方向", "r": rd.get("r")}, {"k": "4H 看结构", "r": r4.get("r")}, {"k": "1H 找进场", "r": r1.get("r")}],
        "smc": {k: s.get(k) for k in ("trend", "bos", "choch", "flip", "sweep", "ob", "fvg", "mid", "hi", "lo")},
        "levels": lv,
        "down": down, "up": up,
        "strategies": pool[:4], "hidden": hidden,
        "updated": datetime.fromtimestamp(now_ts, timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
    }
