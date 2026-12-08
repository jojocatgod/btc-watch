"""Modular confluence strategies.

Every indicator does one job. A strategy is one module per role:
  方向 direction · 位置 location · 进场 entry trigger · 止损 stop · 止盈 exit · 变盘 regime filter
backtest.py tries every combination on 1H / 4H / 1D, keeps the ones that make money after costs on both
the older 70 % of the history (train) and the newer 30 % (test), and the live engine evaluates those
combinations on the latest bars. Pure computation, no network, no AI.

Bars: [t, open, high, low, close, volume], oldest first.
"""

from signals import ema, atr, macd_hist, stoch_rsi, group

COST = 0.0015          # fees 0.1 % round trip + 0.05 % slippage
HOLD = {"1H": 240, "4H": 120, "1D": 60}
TF_HOURS = {"1H": 1, "4H": 4, "1D": 24}

# ---------------------------------------------------------------- module catalogue (id → name)
DIRS = {"none": "不限方向", "ema200": "价格在 EMA200 上", "vegas": "EMA12 在 Vegas 隧道上", "st": "超级趋势多头", "adx": "ADX ≥ 25 且多方占优"}
LOCS = {"none": "不限位置", "discount": "折价区（近 200 根区间中线下）", "vnode": "成交量密集区上方 1 ATR 内", "tunnel": "回到 Vegas 隧道"}
ENTS = {"macd_div": "MACD 底背离确认", "stoch": "随机 RSI 从 20 下金叉", "st_flip": "超级趋势翻多", "ema12": "收复 EMA12", "sweep": "扫前低后收回"}
STOPS = {"atr": "ATR 分档", "swing": "近 10 根最低点下方", "st": "超级趋势线"}
EXITS = {"r15": "固定 1.5R 全平", "half": "1R 出一半＋剩下移动止损", "trail": "收盘跌破 EMA20 才走"}
FILTS = {"none": "不过滤", "adx20": "震荡过滤（ADX < 20 不做）"}


# ---------------------------------------------------------------- series
def adx_series(bars, n=14):
    L = len(bars)
    adx, pdi, ndi = [0.0] * L, [0.0] * L, [0.0] * L
    if L < 2 * n + 2:
        return adx, pdi, ndi
    tr_s = p_s = n_s = 0.0
    dxs = []
    a = None
    for i in range(1, L):
        h, l, ph, pl, pc = bars[i][2], bars[i][3], bars[i - 1][2], bars[i - 1][3], bars[i - 1][4]
        up, dn = h - ph, pl - l
        p = up if up > dn and up > 0 else 0.0
        m = dn if dn > up and dn > 0 else 0.0
        tr = max(h - l, abs(h - pc), abs(l - pc))
        if i <= n:
            tr_s += tr; p_s += p; n_s += m
        else:
            tr_s = tr_s - tr_s / n + tr; p_s = p_s - p_s / n + p; n_s = n_s - n_s / n + m
        if i >= n and tr_s > 0:
            pdi[i], ndi[i] = 100 * p_s / tr_s, 100 * n_s / tr_s
            dx = 100 * abs(pdi[i] - ndi[i]) / (pdi[i] + ndi[i]) if pdi[i] + ndi[i] else 0.0
            dxs.append(dx)
            if len(dxs) == n:
                a = sum(dxs) / n
            elif len(dxs) > n:
                a = (a * (n - 1) + dx) / n
            if a is not None:
                adx[i] = a
    return adx, pdi, ndi


def supertrend(bars, period=10, mult=2.5):
    a = atr(bars, period)
    L = len(bars)
    line, d = [0.0] * L, [1] * L
    up_prev = dn_prev = None
    for i, b in enumerate(bars):
        hl2 = (b[2] + b[3]) / 2
        up, dn = hl2 - mult * a[i], hl2 + mult * a[i]
        if i:
            pc = bars[i - 1][4]
            up = max(up, up_prev) if pc > up_prev else up
            dn = min(dn, dn_prev) if pc < dn_prev else dn
            d[i] = 1 if (d[i - 1] == -1 and b[4] > dn_prev) else -1 if (d[i - 1] == 1 and b[4] < up_prev) else d[i - 1]
        line[i] = up if d[i] == 1 else dn
        up_prev, dn_prev = up, dn
    return line, d


def rolling(xs, w, fn):
    from collections import deque
    q, out = deque(), []
    better = (lambda a, b: a >= b) if fn == "max" else (lambda a, b: a <= b)
    for i, x in enumerate(xs):
        while q and better(x, xs[q[-1]]):
            q.pop()
        q.append(i)
        if q[0] <= i - w:
            q.popleft()
        out.append(xs[q[0]])
    return out


def macd_div_flags(bars, ratio=0.6):
    """True on the bar that confirms a bullish divergence: inside (or ≤3 bars after) a below-zero histogram
    segment whose lowest price undercuts the previous segment's while its deepest bar is ≤ 60 % as deep,
    and the histogram has started to shrink. Fires once per segment."""
    h = macd_hist([b[4] for b in bars])
    L = len(bars)
    out = [False] * L
    prev = None  # (min_hist, min_low) of the last finished segment
    cur = None   # [min_hist, min_low, min_idx, fired]
    since_end = 99
    for i in range(L):
        if h[i] < 0:
            if cur is None:
                cur = [h[i], bars[i][3], i, False]
            else:
                if h[i] < cur[0]:
                    cur[0], cur[2] = h[i], i
                cur[1] = min(cur[1], bars[i][3])
            since_end = 0
        else:
            if cur is not None:
                prev = (cur[0], cur[1])
                cur = None
                since_end = 1
            else:
                since_end += 1
        seg = cur
        if seg and not seg[3] and prev and i > seg[2] and h[i] > seg[0]:
            if seg[1] < prev[1] and abs(seg[0]) <= ratio * abs(prev[0]):
                out[i] = True
                seg[3] = True
    return out


def volume_node_flags(bars, a, window=720, every=24, bins=60):
    """True when the close sits within 1 ATR above one of the 3 highest-volume price levels of the last `window` bars."""
    L = len(bars)
    out = [False] * L
    nodes = []
    for i in range(L):
        if i % every == 0 and i >= 50:
            w = bars[max(0, i - window):i]
            lo, hi = min(b[3] for b in w), max(b[2] for b in w)
            if hi > lo:
                step = (hi - lo) / bins
                vol = [0.0] * bins
                for b in w:
                    k = min(bins - 1, int(((b[2] + b[3] + b[4]) / 3 - lo) / step))
                    vol[k] += b[5]
                nodes = [lo + (k + 0.5) * step for k in sorted(range(bins), key=lambda k: -vol[k])[:3]]
        c = bars[i][4]
        out[i] = any(0 <= c - n <= a[i] for n in nodes)
    return out


def features(bars):
    """All module states for every bar (no look-ahead: bar i only uses bars ≤ i)."""
    L = len(bars)
    c = [b[4] for b in bars]
    lo = [b[3] for b in bars]
    hi = [b[2] for b in bars]
    a = atr(bars)
    e12, e20, e50, e144, e169, e200, e676 = (ema(c, n) for n in (12, 20, 50, 144, 169, 200, 676))
    ax, pdi, ndi = adx_series(bars)
    stl, std = supertrend(bars)
    k, d = stoch_rsi(c)
    div = macd_div_flags(bars)
    hh, ll = rolling(hi, 200, "max"), rolling(lo, 200, "min")
    low20 = rolling(lo, 20, "min")
    low10 = rolling(lo, 10, "min")
    vn = volume_node_flags(bars, a)
    F = {"c": c, "a": a, "e20": e20, "e676": e676, "stl": stl, "std": std, "low10": low10,
         "tun_top": [max(x, y) for x, y in zip(e144, e169)], "tun_bot": [min(x, y) for x, y in zip(e144, e169)]}
    F["dir"] = {
        "none": [True] * L,
        "ema200": [i >= 200 and c[i] > e200[i] for i in range(L)],
        "vegas": [i >= 170 and e12[i] > F["tun_top"][i] for i in range(L)],
        "st": [std[i] == 1 for i in range(L)],
        "adx": [ax[i] >= 25 and pdi[i] > ndi[i] for i in range(L)],
    }
    F["loc"] = {
        "none": [True] * L,
        "discount": [c[i] < (hh[i] + ll[i]) / 2 for i in range(L)],
        "vnode": vn,
        "tunnel": [i >= 170 and lo[i] <= F["tun_top"][i] * 1.003 and c[i] > F["tun_bot"][i] for i in range(L)],
    }
    F["ent"] = {
        "macd_div": div,
        "stoch": [i > 6 and k[i] > d[i] and k[i - 1] <= d[i - 1] and min(k[i - 6:i]) < 20 for i in range(L)],
        "st_flip": [i > 0 and std[i] == 1 and std[i - 1] == -1 for i in range(L)],
        "ema12": [i > 0 and c[i] > e12[i] and c[i - 1] <= e12[i - 1] for i in range(L)],
        "sweep": [i > 21 and lo[i] < low20[i - 1] and c[i] > low20[i - 1] for i in range(L)],
    }
    F["filt"] = {"none": [True] * L, "adx20": [ax[i] >= 20 for i in range(L)]}
    # regime label per bar, same rule as the live engine
    F["regime"] = ["down" if ax[i] >= 25 and e20[i] < e50[i] and c[i] < e50[i] else
                   "up" if ax[i] >= 25 and e20[i] > e50[i] and c[i] > e50[i] else "range" for i in range(L)]
    return F


def stop_for(F, bars, i, s):
    c, a = F["c"][i], F["a"][i]
    if s == "atr":
        r = bars[i][2] - bars[i][3]
        return c - (1 if r < a else 2 if r < 2 * a else 2.5) * a
    if s == "swing":
        return F["low10"][i] - 0.2 * a
    st = F["stl"][i]
    return st if F["std"][i] == 1 and st < c - 0.2 * a else c - 2 * a


def simulate(F, bars, i, s, x, hold):
    """R multiple (after costs) of a long entered at the close of bar i; also the exit index."""
    entry = F["c"][i]
    stop = stop_for(F, bars, i, s)
    risk = entry - stop
    if risk <= entry * 0.002:
        return None
    end = min(len(bars), i + 1 + hold)
    half, trail_stop = False, stop
    for j in range(i + 1, end):
        b = bars[j]
        if b[3] <= trail_stop:
            r = (trail_stop - entry) / risk
            rr = 0.5 + 0.5 * r if half else r
            return rr - entry * COST / risk, j, rr * risk / entry - COST
        if x == "r15" and b[2] >= entry + 1.5 * risk:
            return 1.5 - entry * COST / risk, j, 1.5 * risk / entry - COST
        if x == "half" and not half and b[2] >= entry + risk:
            half, trail_stop = True, max(trail_stop, entry)  # bank half at 1R, rest to break-even then trail
        if x in ("half", "trail") and (half or x == "trail"):
            # trail: the supertrend line while it is long, and a close below EMA20 exits
            if F["std"][j] == 1:
                trail_stop = max(trail_stop, F["stl"][j])
            if b[4] < F["e20"][j] and j > i + 1:
                r = (b[4] - entry) / risk
                rr = 0.5 + 0.5 * r if half else r
                return rr - entry * COST / risk, j, rr * risk / entry - COST
    r = (bars[end - 1][4] - entry) / risk
    rr = 0.5 + 0.5 * r if half else r
    return rr - entry * COST / risk, end - 1, rr * risk / entry - COST


def search(bars, tf, split=0.7, min_n=30, with_all=False):
    """Try every module combination; return the ones profitable after costs in both train and test."""
    F = features(bars)
    L = len(bars)
    cut = int(L * split)
    hold = HOLD[tf]
    warm = 700 if tf == "1H" else 210
    out = []
    base = {}
    for sk in STOPS:
        for xk in EXITS:
            tr, busy = [], -1
            for i in range(warm, L - 1):
                if i <= busy:
                    continue
                res = simulate(F, bars, i, sk, xk, hold)
                if res is None:
                    continue
                tr.append((i, res[2]))
                busy = res[1]
            seg = lambda lo, hi: [r for i, r in tr if lo <= i < hi]
            avg = lambda x: sum(x) / len(x) if x else 0.0
            base[(sk, xk)] = {"all": avg([r for _, r in tr]), "train": avg(seg(0, cut)), "test": avg(seg(cut, L)),
                              "thirds": [avg(seg(L * k / 3, L * (k + 1) / 3)) for k in range(3)]}
    for dk, dv in F["dir"].items():
        for lk, lv in F["loc"].items():
            for ek, ev in F["ent"].items():
                for fk, fv in F["filt"].items():
                    sig = [i for i in range(warm, L - 1) if ev[i] and dv[i] and lv[i] and fv[i]]
                    if len(sig) < min_n:
                        continue
                    for sk in STOPS:
                        for xk in EXITS:
                            trades, busy = [], -1
                            for i in sig:
                                if i <= busy:
                                    continue
                                res = simulate(F, bars, i, sk, xk, hold)
                                if res is None:
                                    continue
                                trades.append((i, res[0], F["regime"][i], res[2]))
                                busy = res[1]
                            if len(trades) < min_n:
                                continue
                            tr = [r for i, r, _, _ in trades if i < cut]
                            te = [r for i, r, _, _ in trades if i >= cut]
                            if len(tr) < min_n * 0.6 or len(te) < 6:
                                continue
                            avg_tr, avg_te = sum(tr) / len(tr), sum(te) / len(te)
                            rs = [r for _, r, _, _ in trades]
                            ps = [q for _, _, _, q in trades]  # % returns: comparable with the random-entry baseline
                            pseg = lambda lo, hi: [q for i, _, _, q in trades if lo <= i < hi]
                            pav = lambda x: sum(x) / len(x) if x else None
                            thirds = [pseg(L * k / 3, L * (k + 1) / 3) for k in range(3)]
                            third_avg = [round(sum(x) / len(x), 3) if x else None for x in [[r for i, r, _, _ in trades if L * k / 3 <= i < L * (k + 1) / 3] for k in range(3)]]
                            gain = sum(r for r in rs if r > 0); loss = -sum(r for r in rs if r < 0)
                            pf = gain / loss if loss else 9.9
                            # guard against luck: with ~1,800 combinations some pass train+test by chance,
                            # so also require the whole sample to be clearly positive (t ≥ 3, roughly what ~1,800 tries need)
                            mu = sum(ps) / len(ps)
                            sd = (sum((r - mu) ** 2 for r in ps) / max(1, len(ps) - 1)) ** 0.5
                            bl = base[(sk, xk)]
                            # edge over entering at random with the same stop and exit (BTC drifts up, so a long-only
                            # rule can look good just by being long; only the part above that baseline counts)
                            t = (mu - bl["all"]) / (sd / len(rs) ** 0.5) if sd else 0
                            by = {}
                            for _, r, g, _ in trades:
                                by.setdefault(g, []).append(r)
                            out.append({
                                "key": f"{tf}|{dk}|{lk}|{ek}|{sk}|{xk}|{fk}", "tf": tf,
                                "mods": {"dir": dk, "loc": lk, "ent": ek, "stop": sk, "exit": xk, "filt": fk},
                                "n": len(rs), "win": round(sum(1 for r in rs if r > 0) / len(rs), 3),
                                "avg_r": round(sum(rs) / len(rs), 3), "avg_train": round(avg_tr, 3), "avg_test": round(avg_te, 3),
                                "n_test": len(te), "t": round(t, 2), "pf": round(pf, 2), "thirds": third_avg,
                                # edge in % per trade over random entries with the same stop and exit
                                "edge": {"all": round((mu - bl["all"]) * 100, 3), "train": round((pav(pseg(0, cut)) - bl["train"]) * 100, 3),
                                         "test": round((pav(pseg(cut, L)) - bl["test"]) * 100, 3),
                                         "thirds": [round((pav(x) - b) * 100, 3) if x else None for x, b in zip(thirds, bl["thirds"])]},
                                "ret_pct": round(mu * 100, 3), "base_pct": round(bl["all"] * 100, 3),
                                "by_regime": {g: {"n": len(v), "win": round(sum(1 for r in v if r > 0) / len(v), 3), "avg_r": round(sum(v) / len(v), 3)} for g, v in by.items()},
                            })
    # rank by the worse of train / test (robust), then sample size
    out.sort(key=lambda x: (-min(x["avg_train"], x["avg_test"]), -x["n"]))
    ok = [x for x in out if passes(x)]
    return (ok, out) if with_all else ok


def passes(x):
    """Must beat random entries with the same stop and exit in every period (train, test, each third of the
    history), stay profitable after costs, profit factor ≥ 1.3, and the edge must be about 2 standard errors."""
    e = x["edge"]
    return (x["avg_train"] > 0 and x["avg_test"] > 0 and e["train"] > 0 and e["test"] > 0
            and all(v is not None and v > 0 for v in e["thirds"]) and x["pf"] >= 1.3 and x["t"] >= 3)


# a strategy group = combinations that share the same resonance core (direction + entry trigger);
# members differ in location, stop, exit, filter and timeframe. Names are fixed so groups can be tracked weekly.
GROUP_NAMES = {
    ("none", "macd_div"): "背离抄底组", ("ema200", "macd_div"): "长趋势背离组", ("vegas", "macd_div"): "隧道背离组", ("st", "macd_div"): "趋势背离组", ("adx", "macd_div"): "强趋势背离组",
    ("none", "stoch"): "超卖反弹组", ("ema200", "stoch"): "长趋势回调组", ("vegas", "stoch"): "隧道回调组", ("st", "stoch"): "超级趋势回调组", ("adx", "stoch"): "强趋势回调组",
    ("none", "st_flip"): "超级趋势翻多组", ("ema200", "st_flip"): "长趋势翻多组", ("vegas", "st_flip"): "隧道翻多组", ("st", "st_flip"): "趋势确认翻多组", ("adx", "st_flip"): "强趋势翻多组",
    ("none", "ema12"): "收复短均线组", ("ema200", "ema12"): "长趋势收复组", ("vegas", "ema12"): "隧道顺势回踩组", ("st", "ema12"): "超级趋势收复组", ("adx", "ema12"): "强趋势收复组",
    ("none", "sweep"): "扫低收回组", ("ema200", "sweep"): "长趋势扫低组", ("vegas", "sweep"): "隧道扫低组", ("st", "sweep"): "超级趋势扫低组", ("adx", "sweep"): "强趋势扫低组",
}
TIER_RANK = {"validated": 3, "candidate": 2, "observe": 1, "eliminated": 0}


def tier_of(x):
    if passes(x):
        return "validated"
    if candidate(x):
        return "candidate"
    if x["edge"]["all"] > 0 and x["avg_r"] > 0:
        return "observe"
    return "eliminated"


def pool_of(every, prev=None, per_tf=40):
    """The strategy-pool page: best combinations of one timeframe with tier, group and last week's tier."""
    prev = prev or {}
    out = []
    for x in every[:per_tf]:
        m = x["mods"]
        g = (m["dir"], m["ent"])
        out.append({k: x[k] for k in ("key", "tf", "mods", "n", "win", "avg_r", "avg_train", "avg_test", "n_test", "t", "pf", "by_regime")}
                   | {"edge": x["edge"]["all"], "tier": tier_of(x), "prev_tier": prev.get(x["key"]),
                      "group": "|".join(g), "group_name": GROUP_NAMES.get(g, "其他组")})
    return out


ROLE_KEYS = {"dir": DIRS, "loc": LOCS, "ent": ENTS, "stop": STOPS, "exit": EXITS, "filt": FILTS}


def scorecard(every):
    """Tag every module by how the combinations that use it did: average edge over random entries (% per trade),
    share of its combinations that beat random entries in every period, and their win rate.
    强 = clearly helps, 中 = mixed, 弱 = no help or harmful."""
    out = {}
    for role, cat in ROLE_KEYS.items():
        for k, name in cat.items():
            xs = [x for x in every if x["mods"][role] == k]
            if not xs:
                continue
            edge = sum(x["edge"]["all"] for x in xs) / len(xs)
            cons = sum(1 for x in xs if x["edge"]["train"] > 0 and x["edge"]["test"] > 0 and all(v is not None and v > 0 for v in x["edge"]["thirds"])) / len(xs)
            win = sum(x["win"] for x in xs) / len(xs)
            tag = "强" if edge > 0.15 and cons >= 0.15 else "中" if edge > 0 else "弱"
            out[f"{role}:{k}"] = {"role": role, "name": name, "n_combos": len(xs), "edge": round(edge, 3), "consistent": round(cons, 3), "win": round(win, 3), "tag": tag}
    return out


def candidate(x):
    """Weaker tier: beats random entries in every period and pays after costs, but t only ≥ 1.5."""
    e = x["edge"]
    return (x["avg_train"] > 0 and x["avg_test"] > 0 and e["train"] > 0 and e["test"] > 0
            and all(v is not None and v > 0 for v in e["thirds"]) and x["pf"] >= 1.3 and x["t"] >= 1.5)


def shuffled(bars, seed):
    """Same bars, random order of the hourly moves: keeps volatility and candle shapes, destroys any trend or
    pattern. Whatever passes on these histories passed by luck — that count is the noise level."""
    import random
    rnd = random.Random(seed)
    units = [(b[1] / p[4], b[2] / p[4], b[3] / p[4], b[4] / p[4], b[5]) for p, b in zip(bars, bars[1:])]
    rnd.shuffle(units)
    out, c = [bars[0]], bars[0][4]
    for k, (o, h, l, cc, v) in enumerate(units):
        out.append([bars[k + 1][0], c * o, c * h, c * l, c * cc, v])
        c = c * cc
    return out


def tf_bars(c1h, c1d, tf):
    if tf == "1H":
        return c1h
    if tf == "4H":
        return group(c1h, 4)
    if c1d:  # the collector's daily rows are dicts; backtests pass none and build days from 1H
        return [[r["t"], r["o"], r["h"], r["l"], r["c"], r.get("v", 0)] for r in c1d] if isinstance(c1d[0], dict) else c1d
    return group(c1h, 24)


def name_of(m):
    return "＋".join(x for x in [DIRS[m["dir"]] if m["dir"] != "none" else "", LOCS[m["loc"]] if m["loc"] != "none" else "", ENTS[m["ent"]]] if x)


def evaluate_all(c1h, c1d, pool):
    """Live state of every pool member: how many roles are met right now and the trade points (for the pool page)."""
    feats, bars_by, out = {}, {}, {}
    for cb in pool or []:
        tf, m = cb["tf"], cb["mods"]
        if tf not in feats:
            b = tf_bars(c1h, c1d, tf)
            if len(b) < 250:
                continue
            bars_by[tf], feats[tf] = b, features(b)
        b, F = bars_by[tf], feats[tf]
        i = len(b) - 1
        st = [F["dir"][m["dir"]][i], F["loc"][m["loc"]][i], F["ent"][m["ent"]][i] or F["ent"][m["ent"]][i - 1], F["filt"][m["filt"]][i]]
        used = [m["dir"] != "none", m["loc"] != "none", True, m["filt"] != "none"]
        ok = [v for v, u in zip(st, used) if u]
        entry = F["c"][i]
        stop = stop_for(F, b, i, m["stop"])
        risk = max(1, entry - stop)
        tp = [entry + 1.5 * risk, entry + 3 * risk] if m["exit"] == "r15" else [entry + risk, entry + 2.5 * risk]
        out[cb["key"]] = {"nok": sum(1 for v in ok if v), "nc": len(ok), "ready": all(ok), "roles": [bool(v) for v in st],
                          "entry": round(entry), "stop": round(stop), "tp": [round(t) for t in tp],
                          "c1": {"p": round(entry - 0.5 * F["a"][i]), "t": LOCS[m["loc"]] if m["loc"] != "none" else "等待进场信号"},
                          "c2": {"p": round(entry), "t": ENTS[m["ent"]]},
                          "branch": {"p": round(stop - 0.5 * F["a"][i]), "t": "跌破止损 → 作废"}}
    return out


def live(c1h, c1d, combos, regime, top=5, cards=None):
    """Evaluate the validated combinations on the latest bars: which roles are met now, and the trade points."""
    if not combos:
        return []
    feats, bars_by = {}, {}
    out = []

    def score(cb):
        g = (cb.get("by_regime") or {}).get(regime) or {}
        return g["avg_r"] if g.get("n", 0) >= 8 else min(cb["avg_train"], cb["avg_test"]) - 0.05

    for cb in sorted(combos, key=lambda c: -score(c))[: top * 3]:
        tf, m = cb["tf"], cb["mods"]
        g0 = (cb.get("by_regime") or {}).get(regime) or {}
        if g0.get("n", 0) >= 3 and g0.get("avg_r", 0) < 0:
            continue  # lost money in this regime in the backtest: not shown while the market is in it
        if tf not in feats:
            b = tf_bars(c1h, c1d, tf)
            if len(b) < 250:
                continue
            bars_by[tf], feats[tf] = b, features(b)
        b, F = bars_by[tf], feats[tf]
        i = len(b) - 1
        recent = lambda arr: any(arr[i - k] for k in range(0, 2))  # trigger on this or the previous bar
        tag = lambda role, k: (((cards or {}).get(tf) or {}).get(f"{role}:{k}") or {}).get("tag")
        roles = [
            {"role": "方向", "n": DIRS[m["dir"]], "ok": F["dir"][m["dir"]][i], "tag": tag("dir", m["dir"])},
            {"role": "位置", "n": LOCS[m["loc"]], "ok": F["loc"][m["loc"]][i], "tag": tag("loc", m["loc"])},
            {"role": "进场", "n": ENTS[m["ent"]], "ok": recent(F["ent"][m["ent"]]), "tag": tag("ent", m["ent"])},
            {"role": "变盘", "n": FILTS[m["filt"]], "ok": F["filt"][m["filt"]][i], "tag": tag("filt", m["filt"])},
        ]
        entry = F["c"][i]
        stop = stop_for(F, b, i, m["stop"])
        risk = max(1, entry - stop)
        g = (cb.get("by_regime") or {}).get(regime) or {}
        tp = [entry + 1.5 * risk, entry + 3 * risk] if m["exit"] == "r15" else [entry + risk, entry + 2.5 * risk]
        ok = [r for r in roles if r["n"] not in ("不限方向", "不限位置", "不过滤")]
        out.append({
            "id": "cb:" + cb["key"], "kind": "combo", "tf": tf, "name": f"{tf}｜{ENTS[m['ent']]}", "full": name_of(m),
            "idea": f"方向、位置、进场、变盘各由一个指标负责；止损用「{STOPS[m['stop']]}」，止盈用「{EXITS[m['exit']]}」。",
            "roles": roles + [{"role": "止损", "n": STOPS[m["stop"]], "ok": None, "tag": tag("stop", m["stop"])},
                              {"role": "止盈", "n": EXITS[m["exit"]], "ok": None, "tag": tag("exit", m["exit"])}],
            "conds": [{"n": f"{r['role']}：{r['n']}", "ok": bool(r["ok"])} for r in ok],
            "ready": all(r["ok"] for r in ok), "nok": sum(1 for r in ok if r["ok"]),
            "fit": [regime], "fits": True,
            "entry": round(entry), "stop": round(stop), "tp": [round(t) for t in tp],
            "c1": {"p": round(entry - 0.5 * F["a"][i]), "t": LOCS[m["loc"]] if m["loc"] != "none" else "等待进场信号"},
            "c2": {"p": round(entry), "t": ENTS[m["ent"]]},
            "branch": {"p": round(stop - 0.5 * F["a"][i]), "t": "跌破止损 → 作废"},
            "rr": round((tp[0] - entry) / risk, 1),
            "prob": g.get("win") if g.get("n", 0) >= 8 else cb["win"], "n": g.get("n") if g.get("n", 0) >= 8 else cb["n"],
            "avg_r": g.get("avg_r") if g.get("n", 0) >= 8 else cb["avg_test"],
            "test": {"train": cb["avg_train"], "test": cb["avg_test"], "n_test": cb["n_test"], "n_all": cb["n"], "t": cb.get("t"),
                     "edge": (cb.get("edge") or {}).get("all"), "tier": cb.get("tier", "validated")},
        })
        if len(out) >= top:
            break
    out.sort(key=lambda x: (not x["ready"], -x["nok"], -(x["avg_r"] or 0)))
    return out
