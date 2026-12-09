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


def sma(xs, n):
    out, acc = [], 0.0
    for i, x in enumerate(xs):
        acc += x
        if i >= n:
            acc -= xs[i - n]
        out.append(acc / min(i + 1, n))
    return out


def rsi(closes, n=14):
    if len(closes) < n + 1:
        return [50.0] * len(closes)
    gains = [max(0, closes[i] - closes[i - 1]) for i in range(1, len(closes))]
    losses = [max(0, closes[i - 1] - closes[i]) for i in range(1, len(closes))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    out = [50.0] * (n + 1)
    for g, l in zip(gains[n:], losses[n:]):
        ag, al = (ag * (n - 1) + g) / n, (al * (n - 1) + l) / n
        out.append(100 - 100 / (1 + ag / al) if al else 100.0)
    return out


def stoch_rsi(closes, n=14, k=3, d=3):
    r = rsi(closes, n)
    raw = []
    for i in range(len(r)):
        w = r[max(0, i - n + 1):i + 1]
        lo, hi = min(w), max(w)
        raw.append(100 * (r[i] - lo) / (hi - lo) if hi > lo else 50.0)
    kk = sma(raw, k)
    return kk, sma(kk, d)


def macd_hist(closes):
    m = [a - b for a, b in zip(ema(closes, 12), ema(closes, 26))]
    sig = ema(m, 9)
    return [a - b for a, b in zip(m, sig)]


def bull_divergence(bars, look=120):
    """Two below-zero histogram troughs: price makes a lower low but the second trough is clearly shallower
    (≤ 60 % of the first). Confirmed once the bar after the second trough's deepest bar prints a shorter bar."""
    bars = bars[-look:]
    h = macd_hist([b[4] for b in bars])
    segs, cur = [], None
    for i, v in enumerate(h):
        if v < 0:
            if cur is None:
                cur = [i, i]
            cur[1] = i
        elif cur is not None:
            segs.append(cur)
            cur = None
    if cur is not None:
        segs.append(cur)
    segs = [g for g in segs if g[1] - g[0] >= 2]
    if len(segs) < 2:
        return {"ok": False}
    (a0, a1), (b0, b1) = segs[-2], segs[-1]
    if len(h) - 1 - b1 > 6:  # the last trough ended long ago: stale
        return {"ok": False}
    ia = min(range(a0, a1 + 1), key=lambda i: h[i])
    ib = min(range(b0, b1 + 1), key=lambda i: h[i])
    pa = min(bars[i][3] for i in range(a0, a1 + 1))
    pb = min(bars[i][3] for i in range(b0, b1 + 1))
    ok = pb < pa and abs(h[ib]) <= 0.6 * abs(h[ia])
    confirmed = ok and ib < len(h) - 1 and h[-1] > h[ib]
    return {"ok": ok, "confirmed": confirmed, "low1": round(pa), "low2": round(pb), "ratio": round(abs(h[ib]) / abs(h[ia]), 2) if h[ia] else None}


def volume_nodes(bars, bins=60, top=3):
    """Price levels with the most traded volume (a coarse volume profile from bar typical prices)."""
    if not bars:
        return []
    lo, hi = min(b[3] for b in bars), max(b[2] for b in bars)
    if hi <= lo:
        return []
    step = (hi - lo) / bins
    vol = [0.0] * bins
    for b in bars:
        i = min(bins - 1, int(((b[2] + b[3] + b[4]) / 3 - lo) / step))
        vol[i] += b[5]
    idx = sorted(range(bins), key=lambda i: -vol[i])[:top]
    return [round(lo + (i + 0.5) * step) for i in idx]


def atr_tier_stop(entry, bar, a):
    """Stop distance by the size of the entry bar: < 1 ATR → 1 ATR, 1–2 ATR → 2 ATR, larger → 2.5 ATR (only if very sure)."""
    r = bar[2] - bar[3]
    k = 1 if r < a else 2 if r < 2 * a else 2.5
    return entry - k * a, k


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
        x["side"], x["mkts"] = "long", ["spot", "fut"]
        risk = max(1, x["entry"] - x["stop"])
        x["rr"] = round((x["tp"][0] - x["entry"]) / risk, 1)
    return [x for x in out if x["rr"] >= 1]  # a setup paying less than it risks is not worth showing


def strategies_short(bars, price, reg, s, high30):
    """Mirrors of strategies() for the contract market: sell the top of a range, the opening-range breakdown,
    the sweep above a high, selling the rally into EMA20 in a downtrend, and the squeeze breaking down."""
    a = atr(bars)[-1]
    out = []
    w = bars[-72:]
    hi, lo = max(b[2] for b in w), min(b[3] for b in w)
    mid = (hi + lo) / 2
    if hi - lo > 3 * a:
        entry, stop = hi - 0.12 * (hi - lo), hi + 0.6 * a
        out.append({"id": "range_s", "name": "区间高抛（做空）", "fit": ["range"],
                    "idea": f"近 3 天在 {_r(lo):,}–{_r(hi):,} 之间来回；上沿附近滞涨就开空，中线和下沿分批止盈。",
                    "box": {"lo": _r(lo), "hi": _r(hi), "label": "盘整区间"},
                    "c1": {"p": _r(hi - 0.05 * (hi - lo)), "t": "上沿附近缩量滞涨"}, "c2": {"p": _r(entry - 0.3 * a), "t": "回落确认"},
                    "entry": _r(entry), "stop": _r(stop), "tp": [_r(mid), _r(lo + 0.08 * (hi - lo))],
                    "branch": {"p": _r(hi + 1.5 * a), "t": f"放量突破 {_r(hi):,} → 盘面转单边，作废"}})
    day0 = bars[-1][0] - bars[-1][0] % 86400
    orb = [b for b in bars if day0 <= b[0] < day0 + 4 * 3600]
    if len(orb) >= 4:
        oh, ol = max(b[2] for b in orb), min(b[3] for b in orb)
        rng = max(oh - ol, a)
        out.append({"id": "orb_s", "name": "开盘区间跌破（做空）", "fit": ["down", "range", "squeeze"],
                    "idea": f"今天 UTC 0 点后 4 小时的区间 {_r(ol):,}–{_r(oh):,}；带量跌破下沿，反抽不过再开空。",
                    "box": {"lo": _r(ol), "hi": _r(oh), "label": "开盘区间"},
                    "c1": {"p": _r(ol - 0.2 * a), "t": "1 小时收盘跌破下沿"}, "c2": {"p": _r(ol), "t": "反抽下沿不过"},
                    "entry": _r(ol - 0.1 * a), "stop": _r((oh + ol) / 2), "tp": [_r(ol - rng), _r(ol - 2 * rng)],
                    "branch": {"p": _r(oh + 0.5 * a), "t": "跌破后收回区间 → 作废，不追"}})
    liq = (high30 or {}).get("p") or (max(s.get("swing_hi") or [price]) if s else price)
    if liq and liq > price:
        lows = [x for x in (s.get("swing_lo") or []) if x < liq - 2 * a] if s else []
        out.append({"id": "sweep_s", "name": "SMC 扫高回落（做空）", "fit": ["up", "range"],
                    "idea": f"{_r(liq):,} 上面堆着空头止损；价格先扫上去再快速跌回，说明买盘被吃掉。",
                    "liq": _r(liq),
                    "c1": {"p": _r(liq + 0.4 * a), "t": f"扫到 {_r(liq):,} 以上"}, "c2": {"p": _r(liq - 0.5 * a), "t": "1 小时跌回（CHoCH）"},
                    "entry": _r(liq - 0.6 * a), "stop": _r(liq + 1.2 * a), "tp": [_r(liq - 2 * a), _r(min(lows[-1] if lows else liq - 4 * a, liq - 4 * a))],
                    "branch": {"p": _r(liq + 3 * a), "t": "扫高后站稳 → 作废"}})
    e20 = reg.get("e20")
    if e20 and reg["r"] == "down":
        out.append({"id": "pullback_s", "name": "下跌反弹 EMA20（做空）", "fit": ["down"],
                    "idea": "下跌趋势中反弹到 EMA20 不过、重新收低时开空。",
                    "c1": {"p": _r(e20), "t": "反弹到 EMA20"}, "c2": {"p": _r(e20 - 0.5 * a), "t": "重新收低"},
                    "entry": _r(e20 - 0.5 * a), "stop": _r(e20 + 1.2 * a), "tp": [_r(price - 2 * a), _r(price - 4 * a)],
                    "branch": {"p": _r(e20 + 2 * a), "t": "收在 EMA50 上方 → 趋势减弱，作废"}})
    if reg.get("squeeze"):
        out.append({"id": "squeeze_s", "name": "布林收窄跌破（做空）", "fit": ["squeeze", "range"],
                    "idea": "布林带宽处于近期最低 15%，常见于变盘前；等放量跌破下沿再跟空。",
                    "c1": {"p": _r(lo), "t": "放量跌破近 3 天低点"}, "c2": {"p": _r(lo + 0.3 * a), "t": "反抽确认"},
                    "entry": _r(lo - 0.2 * a), "stop": _r(mid), "tp": [_r(lo - 2 * a), _r(lo - 4 * a)],
                    "branch": {"p": _r(hi), "t": "向上突破 → 改看上攻信号"}})
    for x in out:
        x["side"], x["mkts"] = "short", ["fut"]
        risk = max(1, x["stop"] - x["entry"])
        x["rr"] = round((x["entry"] - x["tp"][0]) / risk, 1)
    return [x for x in out if x["rr"] >= 1 and x["tp"][1] <= x["tp"][0] < x["entry"] < x["stop"]]


def confluence(bars, price, s, low30):
    """Strategies built from several conditions that each do a different job (direction / location / trigger / stop).
    Each returns 'conds' and 'ready' (all conditions met); points are shown even while waiting."""
    out = []
    closes = [b[4] for b in bars]
    a1 = atr(bars)[-1]
    b4 = group(bars, 4)
    a4 = atr(b4)[-1] if len(b4) > 15 else a1 * 2
    last = bars[-1]

    # A) 4H MACD bullish divergence at a support level, ATR-tier stop, take profit at 1.1 R
    div = bull_divergence(b4)
    sup = [x for x in volume_nodes(bars[-720:]) if x <= price] + [x for x in [(low30 or {}).get("p"), (s.get("ob") or {}).get("hi")] if x and x <= price] + [x for x in (s.get("swing_lo") or []) if x <= price]
    near = min(sup, key=lambda x: price - x) if sup else None
    at_sup = bool(near) and price - near <= 1.5 * a4
    stop, k = atr_tier_stop(price, b4[-1], a4)
    risk = max(1, price - stop)
    out.append({"id": "macd_div", "name": "MACD 底背离共振", "fit": ["down", "range"], "trigger": "market",
                "idea": "4 小时价格创新低、MACD 柱子却明显变浅（底背离），并且价格落在支撑附近；止损按进场那根 K 线的 ATR 分档放。",
                "conds": [{"n": "4H MACD 底背离（第二个波谷 ≤ 第一个的 60%）", "ok": bool(div.get("ok"))},
                          {"n": "缩短的柱子收完确认", "ok": bool(div.get("confirmed"))},
                          {"n": f"位于支撑附近（{_r(near):,}）" if near else "位于支撑附近", "ok": at_sup}],
                "c1": {"p": _r(div.get("low2") or price - a4), "t": "第二个波谷（柱子更浅）"}, "c2": {"p": _r(price), "t": "柱子缩短确认，收盘进场"},
                "entry": _r(price), "stop": _r(stop), "tp": [_r(price + 1.1 * risk), _r(price + 2 * risk)],
                "branch": {"p": _r(stop - 0.5 * a4), "t": "跌破止损 → 背离失效"}, "atr_k": k})

    # B) trend pullback: above 4H EMA200, strong 1H trend, stochastic RSI back up from below 20
    e200 = ema([b[4] for b in b4], 200)[-1] if len(b4) >= 200 else None
    e20, e50 = ema(closes, 20)[-1], ema(closes, 50)[-1]
    ax = adx(bars[-200:])
    kk, dd = stoch_rsi(closes[-200:])
    cross = any(kk[-i - 1] > dd[-i - 1] and kk[-i - 2] <= dd[-i - 2] and min(kk[-i - 6:-i - 1]) < 20 for i in range(3))
    stop, k = atr_tier_stop(price, last, a1)
    risk = max(1, price - stop)
    out.append({"id": "trend_pb", "name": "趋势回踩共振", "fit": ["up"], "trigger": "market",
                "idea": "大方向在 4 小时 EMA200 上，1 小时趋势强，回调让随机 RSI 掉到 20 以下再金叉时进场。",
                "conds": [{"n": f"价格在 4H EMA200 上（{_r(e200):,}）" if e200 else "价格在 4H EMA200 上（数据不足）", "ok": bool(e200) and price > e200},
                          {"n": f"1H 趋势强（ADX {ax:.0f} ≥ 30 且 EMA20 > 50）", "ok": ax >= 30 and e20 > e50},
                          {"n": "随机 RSI 从 20 以下金叉（3 根内）", "ok": cross}],
                "c1": {"p": _r(price - 0.5 * a1), "t": "回调，随机 RSI < 20"}, "c2": {"p": _r(price), "t": "金叉，收盘进场"},
                "entry": _r(price), "stop": _r(stop), "tp": [_r(price + 1.5 * risk), _r(price + 3 * risk)],
                "branch": {"p": _r(e200 or stop - a1), "t": "跌回 4H EMA200 下 → 大方向失效"}, "atr_k": k})

    # C) Vegas tunnel retest (EMA144/169, stop at EMA676, EMA12 filter, volume filter)
    if len(closes) >= 700:
        e12, e144, e169, e676 = ema(closes, 12)[-1], ema(closes, 144)[-1], ema(closes, 169)[-1], ema(closes, 676)[-1]
        top, bot = max(e144, e169), min(e144, e169)
        touch = next((b for b in bars[-3:] if b[3] <= top * 1.003 and b[4] > bot), None)
        avgv = sum(b[5] for b in bars[-23:-3]) / 20 if len(bars) > 23 else 0
        calm = bool(touch) and (not avgv or touch[5] < 3 * avgv)
        stop = e676 if 0.005 <= (price - e676) / price <= 0.08 else price - 2 * a1
        risk = max(1, price - stop)
        out.append({"id": "vegas", "name": "Vegas 隧道回踩", "fit": ["up"], "trigger": "market",
                    "idea": "EMA12 在 144/169 隧道上方＝多头；价格回到隧道、成交量不异常时进场；跌破 676 必须走。",
                    "conds": [{"n": "EMA12 在隧道上方（多头）", "ok": e12 > top},
                              {"n": f"回踩隧道 {_r(bot):,}–{_r(top):,}", "ok": bool(touch)},
                              {"n": "回踩那根量 < 平均 3 倍", "ok": calm}],
                    "box": {"lo": _r(bot), "hi": _r(top), "label": "Vegas 隧道"},
                    "c1": {"p": _r(top), "t": "回到隧道"}, "c2": {"p": _r(price), "t": "收在隧道上，进场"},
                    "entry": _r(price), "stop": _r(stop), "tp": [_r(price + risk), _r(price + 2 * risk)],
                    "branch": {"p": _r(e676), "t": "跌破 EMA676 → 必须走"}})

    # D) SMC discount zone + bullish order block retest + structure turning up
    ob, mid = s.get("ob"), s.get("mid")
    if ob and mid:
        in_ob = ob["lo"] <= price <= ob["hi"] + 0.5 * a1
        turned = (s.get("choch") or {}).get("dir") == "up" or bool(s.get("sweep"))
        entry = ob["hi"]
        stop = ob["lo"] - 0.5 * a1
        tp1 = max(mid, entry + 1.2 * (entry - stop))
        out.append({"id": "smc_ob", "name": "SMC 折价区订单块", "fit": ["down", "range", "up"], "trigger": "limit",
                    "idea": "只在平衡区下半段（折价区）找做多；价格回踩多头订单块、结构出现转多（CHoCH 或扫流动性后收回）时进场，目标看平衡区中线。",
                    "conds": [{"n": f"在折价区（中线 {mid:,} 下方）", "ok": price < mid},
                              {"n": f"回踩订单块 {ob['lo']:,}–{ob['hi']:,}", "ok": in_ob},
                              {"n": "结构转多（CHoCH 向上或扫低收回）", "ok": turned}],
                    "box": {"lo": ob["lo"], "hi": ob["hi"], "label": "订单块"},
                    "c1": {"p": _r(ob["hi"]), "t": "回踩订单块"}, "c2": {"p": _r(ob["hi"] + 0.5 * a1), "t": "结构转多确认"},
                    "entry": _r(entry), "stop": _r(stop), "tp": [_r(tp1), _r(max(s.get("hi") or tp1, tp1 + (tp1 - entry)))],
                    "branch": {"p": _r(stop - a1), "t": "跌破订单块 → 作废"}})

    for x in out:
        x["ready"] = all(c["ok"] for c in x["conds"])
        x["nok"] = sum(1 for c in x["conds"] if c["ok"])
        r = max(1, x["entry"] - x["stop"])
        x["rr"] = round((x["tp"][0] - x["entry"]) / r, 1)
        x["side"], x["mkts"] = "long", ["spot", "fut"]
    return [x for x in out if x["stop"] < x["entry"] < x["tp"][0]]


# ---------------------------------------------------------------- main entry
def build(c1h, c1d, price, low30, flows, cfg, crypto_level=None, calendar=None, probs=None, now_ts=None, combo_list=None, modules=None, fund_pts=None):
    if not c1h or len(c1h) < 60:
        return None
    now_ts = now_ts or c1h[-1][0]
    b4 = group(c1h, 4)
    bd = to_bars(c1d or [])
    r1, r4, rd = regime_of(c1h[-300:]), regime_of(b4[-300:]), regime_of(bd) if bd else {"r": "range"}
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
    pool = strategies(c1h[-300:], price, r1, s, low30)
    for x in pool:
        x.setdefault("ready", True)
    high30 = {"p": max(b[2] for b in c1h[-720:])}
    pool += strategies_short(c1h[-300:], price, r1, s, high30)
    pool += confluence(c1h, price, s, low30)
    probs = probs or {}
    for x in pool:
        x["fits"] = any(t in x["fit"] for t in tags)
        p = (probs.get(x["id"]) or {}).get(reg["r"]) or {}
        x["prob"], x["n"], x["avg_r"] = p.get("win"), p.get("n"), p.get("avg_r")
    # backtested with a negative expectancy in this regime -> not an edge, keep it off the list
    hidden = [x["name"] for x in pool if x["avg_r"] is not None and x["avg_r"] < 0]
    pool = [x for x in pool if x["avg_r"] is None or x["avg_r"] >= 0]
    pool.sort(key=lambda x: (not x["fits"], -(x["avg_r"] if x["avg_r"] is not None else -0.01), -x.get("nok", 0), -(x["prob"] or 0), -x["rr"]))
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
    # validated module combinations (backtest.py) evaluated on the latest bars come first
    live_combos = []
    if combo_list:
        import combos  # local import: combos imports this module
        live_combos = combos.live(c1h, c1d, combo_list, reg["r"], cards=modules, fund_pts=fund_pts)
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
        # both markets: the page filters 现货 (long only) / 合约 (long + short) and shows the first few of each
        "strategies": live_combos + [x for x in pool if x["side"] == "long"][:5] + [x for x in pool if x["side"] == "short"][:5], "hidden": hidden, "n_combos": len(combo_list or []),
        "n_combos_mkt": {m: sum(1 for c in combo_list or [] if c.get("mkt", "spot") == m) for m in ("spot", "fut")},
        "module_tags": {tf: sorted(({"k": k, **v} for k, v in (modules or {}).get(tf, {}).items() if v["tag"] == "强"), key=lambda x: -x["edge"])[:6] for tf in ("1H", "4H", "1D")},
        "updated": datetime.fromtimestamp(now_ts, timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
    }
