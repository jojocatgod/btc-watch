"""Modular confluence strategies.

Every indicator does one job. A strategy is one module per role:
  方向 direction · 位置 location · 进场 entry trigger · 止损 stop · 止盈 exit · 变盘 regime filter
backtest.py tries every combination on 1H / 4H / 1D, keeps the ones that make money after costs on both
the older 70 % of the history (train) and the newer 30 % (test), and the live engine evaluates those
combinations on the latest bars. Pure computation, no network, no AI.

Two markets (2026-12-09):
  现货 spot     = long only, no funding.
  合约 fut      = long and short on the perpetual; every hour held pays (long) or receives (short) the funding rate.
Short combinations use mirrored modules plus a few short-only ones (death cross, crowded longs by funding,
volume breakdown, bearish engulfing).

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
# short side: mirrors of the long modules + short-only ones (marked 专用 on the page)
DIRS_S = {"none": "不限方向", "ema200": "价格在 EMA200 下", "vegas": "EMA12 在 Vegas 隧道下", "st": "超级趋势空头", "adx": "ADX ≥ 25 且空方占优",
          "death": "EMA50 在 EMA200 下（死叉排列）"}
LOCS_S = {"none": "不限位置", "premium": "溢价区（近 200 根区间中线上）", "vnode": "成交量密集区下方 1 ATR 内", "tunnel": "反弹到 Vegas 隧道",
          "fund_hot": "多头拥挤（24h 资金费率 ≥ 0.02%/8h）"}
ENTS_S = {"macd_div": "MACD 顶背离确认", "stoch": "随机 RSI 从 80 上死叉", "st_flip": "超级趋势翻空", "ema12": "跌破 EMA12", "sweep": "扫前高后收回",
          "breakdown": "放量跌破前 20 根低点", "engulf": "高位空头吞没"}
STOPS_S = {"atr": "ATR 分档", "swing": "近 10 根最高点上方", "st": "超级趋势线"}
EXITS_S = {"r15": "固定 1.5R 全平", "half": "1R 出一半＋剩下移动止损", "trail": "收盘站上 EMA20 才走"}
SHORT_ONLY = {"dir:death", "loc:fund_hot", "ent:breakdown", "ent:engulf"}
CAT = {"long": {"dir": DIRS, "loc": LOCS, "ent": ENTS, "stop": STOPS, "exit": EXITS, "filt": FILTS},
       "short": {"dir": DIRS_S, "loc": LOCS_S, "ent": ENTS_S, "stop": STOPS_S, "exit": EXITS_S, "filt": FILTS}}
MARKETS = (("spot", "long"), ("fut", "long"), ("fut", "short"))  # 现货只做多；合约多空都做
FUND_HOT = 0.0002      # 24h average funding (per 8h) at or above this = crowded longs
FUND_ASSUMED = 0.0001  # per 8h, used when no funding history could be fetched (long pays, short receives)


def cat_key(tf, mkt="spot", side="long"):
    """Key of a (timeframe, market, side) category: spot keeps the plain timeframe so older files still read."""
    return tf if mkt == "spot" else f"{tf}|{mkt}-{side}"


def align_fund(bars, pts):
    """Funding per bar from [(ts, rate per 8h), ...]: the average of the points inside each bar, carried forward
    over gaps; None before the first point."""
    if not bars:
        return []
    pts = sorted(pts or [])
    sec = bars[1][0] - bars[0][0] if len(bars) > 1 else 3600
    out, k, last = [], 0, None
    for i, b in enumerate(bars):
        t2 = bars[i + 1][0] if i + 1 < len(bars) else b[0] + sec
        while k < len(pts) and pts[k][0] < b[0]:
            k += 1
        acc = []
        while k < len(pts) and pts[k][0] < t2:
            acc.append(pts[k][1]); k += 1
        if acc:
            last = sum(acc) / len(acc)
        out.append(last)
    return out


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


def macd_top_flags(bars, ratio=0.6):
    """Mirror of macd_div_flags: bearish divergence (higher high, shallower positive histogram)."""
    m = [[b[0], -b[1], -b[3], -b[2], -b[4], b[5]] for b in bars]  # price flipped: highs become lows
    return macd_div_flags(m, ratio)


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
    """(above, below): the close sits within 1 ATR above (support) / below (resistance) one of the 3 highest-volume
    price levels of the last `window` bars."""
    L = len(bars)
    out = [False] * L
    below = [False] * L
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
        below[i] = any(0 <= n - c <= a[i] for n in nodes)
    return out, below


def features(bars, fund=None):
    """All module states for every bar (no look-ahead: bar i only uses bars ≤ i).
    fund: funding per bar (rate per 8h, None = unknown) from align_fund(); None = no history → assumed rate."""
    L = len(bars)
    c = [b[4] for b in bars]
    o = [b[1] for b in bars]
    lo = [b[3] for b in bars]
    hi = [b[2] for b in bars]
    vol = [b[5] for b in bars]
    a = atr(bars)
    e12, e20, e50, e144, e169, e200, e676 = (ema(c, n) for n in (12, 20, 50, 144, 169, 200, 676))
    ax, pdi, ndi = adx_series(bars)
    stl, std = supertrend(bars)
    k, d = stoch_rsi(c)
    div = macd_div_flags(bars)
    top = macd_top_flags(bars)
    hh, ll = rolling(hi, 200, "max"), rolling(lo, 200, "min")
    low20, high20 = rolling(lo, 20, "min"), rolling(hi, 20, "max")
    low10, high10 = rolling(lo, 10, "min"), rolling(hi, 10, "max")
    vn, vn_below = volume_node_flags(bars, a)
    v20 = [0.0] * L
    acc = 0.0
    for i in range(L):  # 20-bar average volume of the bars before i
        v20[i] = acc / min(i, 20) if i else 0.0
        acc += vol[i] - (vol[i - 20] if i >= 20 else 0)
    hours = (bars[1][0] - bars[0][0]) / 3600 if L > 1 else 1
    # funding: cost a long pays per bar (fraction of notional); a short receives it
    f8 = [(x if x is not None else (FUND_ASSUMED if fund is None else 0.0)) for x in (fund or [None] * L)]
    fcum, run = [0.0] * L, 0.0
    for i in range(L):
        run += f8[i] / 8 * hours
        fcum[i] = run
    w = max(1, round(24 / hours))
    hot = [False] * L
    if fund:
        for i in range(L):
            xs = [x for x in fund[max(0, i - w + 1):i + 1] if x is not None]
            hot[i] = bool(xs) and sum(xs) / len(xs) >= FUND_HOT
    F = {"c": c, "a": a, "e20": e20, "e676": e676, "stl": stl, "std": std, "low10": low10, "high10": high10, "fcum": fcum,
         "fund_src": "history" if fund else "assumed",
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
    # short side (mirrors + short-only modules)
    F["dir_s"] = {
        "none": [True] * L,
        "ema200": [i >= 200 and c[i] < e200[i] for i in range(L)],
        "vegas": [i >= 170 and e12[i] < F["tun_bot"][i] for i in range(L)],
        "st": [std[i] == -1 for i in range(L)],
        "adx": [ax[i] >= 25 and ndi[i] > pdi[i] for i in range(L)],
        "death": [i >= 200 and e50[i] < e200[i] for i in range(L)],
    }
    F["loc_s"] = {
        "none": [True] * L,
        "premium": [c[i] > (hh[i] + ll[i]) / 2 for i in range(L)],
        "vnode": vn_below,
        "tunnel": [i >= 170 and hi[i] >= F["tun_bot"][i] * 0.997 and c[i] < F["tun_top"][i] for i in range(L)],
        "fund_hot": hot,
    }
    F["ent_s"] = {
        "macd_div": top,
        "stoch": [i > 6 and k[i] < d[i] and k[i - 1] >= d[i - 1] and max(k[i - 6:i]) > 80 for i in range(L)],
        "st_flip": [i > 0 and std[i] == -1 and std[i - 1] == 1 for i in range(L)],
        "ema12": [i > 0 and c[i] < e12[i] and c[i - 1] >= e12[i - 1] for i in range(L)],
        "sweep": [i > 21 and hi[i] > high20[i - 1] and c[i] < high20[i - 1] for i in range(L)],
        "breakdown": [i > 21 and c[i] < low20[i - 1] and v20[i] > 0 and vol[i] > 1.5 * v20[i] for i in range(L)],
        "engulf": [i > 11 and c[i] < o[i] and c[i - 1] > o[i - 1] and o[i] >= c[i - 1] and c[i] <= o[i - 1] and hi[i] >= max(hi[i - 10:i]) for i in range(L)],
    }
    F["filt"] = {"none": [True] * L, "adx20": [ax[i] >= 20 for i in range(L)]}
    # regime label per bar, same rule as the live engine
    F["regime"] = ["down" if ax[i] >= 25 and e20[i] < e50[i] and c[i] < e50[i] else
                   "up" if ax[i] >= 25 and e20[i] > e50[i] and c[i] > e50[i] else "range" for i in range(L)]
    return F


def arr(F, side, role):
    """Per-bar flags of one role's modules for a side: {module id: [bool, ...]}."""
    if role == "filt" or side == "long":
        return F[role]
    return F[role + "_s"]


def stop_for(F, bars, i, s, side="long"):
    c, a = F["c"][i], F["a"][i]
    sg = 1 if side == "long" else -1
    if s == "atr":
        r = bars[i][2] - bars[i][3]
        return c - sg * (1 if r < a else 2 if r < 2 * a else 2.5) * a
    if s == "swing":
        return F["low10"][i] - 0.2 * a if sg > 0 else F["high10"][i] + 0.2 * a
    st = F["stl"][i]
    if sg > 0:
        return st if F["std"][i] == 1 and st < c - 0.2 * a else c - 2 * a
    return st if F["std"][i] == -1 and st > c + 0.2 * a else c + 2 * a


def simulate(F, bars, i, s, x, hold, side="long", fut=False):
    """R multiple (after costs) of a trade entered at the close of bar i, its exit index and its % return.
    fut: perpetual contract, funding is paid (long) or received (short) for every bar held."""
    sg = 1 if side == "long" else -1
    entry = F["c"][i]
    stop = stop_for(F, bars, i, s, side)
    risk = sg * (entry - stop)
    if risk <= entry * 0.002:
        return None
    end = min(len(bars), i + 1 + hold)
    half, trail_stop = False, stop

    def done(px, j):
        r = sg * (px - entry) / risk
        rr = 0.5 + 0.5 * r if half else r
        cost = COST + (sg * (F["fcum"][j] - F["fcum"][i]) if fut else 0.0)  # long pays funding, short receives it
        return rr - entry * cost / risk, j, rr * risk / entry - cost

    for j in range(i + 1, end):
        b = bars[j]
        if (b[3] <= trail_stop) if sg > 0 else (b[2] >= trail_stop):
            return done(trail_stop, j)
        tgt = entry + sg * 1.5 * risk
        if x == "r15" and ((b[2] >= tgt) if sg > 0 else (b[3] <= tgt)):
            return done(tgt, j)
        one = entry + sg * risk
        if x == "half" and not half and ((b[2] >= one) if sg > 0 else (b[3] <= one)):
            half = True  # bank half at 1R, rest to break-even then trail
            trail_stop = max(trail_stop, entry) if sg > 0 else min(trail_stop, entry)
        if x in ("half", "trail") and (half or x == "trail"):
            # trail: the supertrend line while it points our way, and a close through EMA20 exits
            if sg > 0 and F["std"][j] == 1:
                trail_stop = max(trail_stop, F["stl"][j])
            if sg < 0 and F["std"][j] == -1:
                trail_stop = min(trail_stop, F["stl"][j])
            if ((b[4] < F["e20"][j]) if sg > 0 else (b[4] > F["e20"][j])) and j > i + 1:
                return done(b[4], j)
    return done(bars[end - 1][4], end - 1)


def search(bars, tf, split=0.7, min_n=30, with_all=False, side="long", mkt="spot", F=None, fund=None):
    """Try every module combination of one side / market; return the ones that beat random entries after costs
    in every period (with_all: also every combination with enough trades)."""
    F = F or features(bars, fund)
    fut = mkt == "fut"
    cat = CAT[side]
    L = len(bars)
    cut = int(L * split)
    hold = HOLD[tf]
    warm = 700 if tf == "1H" else 210
    out = []
    base = {}
    for sk in cat["stop"]:
        for xk in cat["exit"]:
            tr, busy = [], -1
            for i in range(warm, L - 1):
                if i <= busy:
                    continue
                res = simulate(F, bars, i, sk, xk, hold, side, fut)
                if res is None:
                    continue
                tr.append((i, res[2]))
                busy = res[1]
            seg = lambda lo, hi: [r for i, r in tr if lo <= i < hi]
            avg = lambda x: sum(x) / len(x) if x else 0.0
            base[(sk, xk)] = {"all": avg([r for _, r in tr]), "train": avg(seg(0, cut)), "test": avg(seg(cut, L)),
                              "thirds": [avg(seg(L * k / 3, L * (k + 1) / 3)) for k in range(3)]}
    prefix = tf if mkt == "spot" else f"{tf}|{mkt}-{side}"
    for dk, dv in arr(F, side, "dir").items():
        for lk, lv in arr(F, side, "loc").items():
            for ek, ev in arr(F, side, "ent").items():
                for fk, fv in F["filt"].items():
                    sig = [i for i in range(warm, L - 1) if ev[i] and dv[i] and lv[i] and fv[i]]
                    if len(sig) < min_n:
                        continue
                    for sk in cat["stop"]:
                        for xk in cat["exit"]:
                            trades, busy = [], -1
                            for i in sig:
                                if i <= busy:
                                    continue
                                res = simulate(F, bars, i, sk, xk, hold, side, fut)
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
                            mu = sum(ps) / len(ps)
                            sd = (sum((r - mu) ** 2 for r in ps) / max(1, len(ps) - 1)) ** 0.5
                            bl = base[(sk, xk)]
                            # edge over entering at random (same side, stop, exit and costs): BTC drifts up, so a
                            # long-only rule can look good just by being long — and a short one bad just by being short
                            t = (mu - bl["all"]) / (sd / len(rs) ** 0.5) if sd else 0
                            by = {}
                            for _, r, g, _ in trades:
                                by.setdefault(g, []).append(r)
                            out.append({
                                "key": f"{prefix}|{dk}|{lk}|{ek}|{sk}|{xk}|{fk}", "tf": tf, "mkt": mkt, "side": side,
                                "mods": {"dir": dk, "loc": lk, "ent": ek, "stop": sk, "exit": xk, "filt": fk},
                                "n": len(rs), "win": round(sum(1 for r in rs if r > 0) / len(rs), 3),
                                "avg_r": round(sum(rs) / len(rs), 3), "avg_train": round(avg_tr, 3), "avg_test": round(avg_te, 3),
                                "n_test": len(te), "t": round(t, 2), "pf": round(pf, 2), "thirds": third_avg,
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
_GD = {"none": "", "ema200": "长趋势", "vegas": "隧道", "st": "超级趋势", "adx": "强趋势", "death": "死叉"}
_GE = {"macd_div": "顶背离做空", "stoch": "超买回落", "st_flip": "翻空", "ema12": "跌破短均线", "sweep": "扫高回落", "breakdown": "放量破位", "engulf": "吞没做空"}
GROUP_NAMES_S = {(d, e): f"{dn}{en}组" for d, dn in _GD.items() for e, en in _GE.items()}


def group_of(x):
    """(group key, group name): combinations sharing market, side, direction and entry trigger."""
    m, side, mkt = x["mods"], x.get("side", "long"), x.get("mkt", "spot")
    g = (m["dir"], m["ent"])
    name = (GROUP_NAMES if side == "long" else GROUP_NAMES_S).get(g, "其他组")
    key = "|".join(g) if mkt == "spot" else f"{mkt}-{side}|" + "|".join(g)
    return key, name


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
        side = x.get("side", "long")
        gk, gn = group_of(x)
        out.append({k: x[k] for k in ("key", "tf", "mods", "n", "win", "avg_r", "avg_train", "avg_test", "n_test", "t", "pf", "by_regime")}
                   | {"mkt": x.get("mkt", "spot"), "side": side,
                      "names": {r: CAT[side][r][k] for r, k in x["mods"].items()},
                      "edge": x["edge"]["all"], "tier": tier_of(x), "prev_tier": prev.get(x["key"]),
                      "group": gk, "group_name": gn})
    return out


ROLE_KEYS = {"dir": DIRS, "loc": LOCS, "ent": ENTS, "stop": STOPS, "exit": EXITS, "filt": FILTS}


def scorecard(every, side="long"):
    """Tag every module by how the combinations that use it did: average edge over random entries (% per trade),
    share of its combinations that beat random entries in every period, and their win rate.
    强 = clearly helps, 中 = mixed, 弱 = no help or harmful."""
    out = {}
    for role, cat in CAT[side].items():
        for k, name in cat.items():
            xs = [x for x in every if x["mods"][role] == k]
            if not xs:
                continue
            edge = sum(x["edge"]["all"] for x in xs) / len(xs)
            cons = sum(1 for x in xs if x["edge"]["train"] > 0 and x["edge"]["test"] > 0 and all(v is not None and v > 0 for v in x["edge"]["thirds"])) / len(xs)
            win = sum(x["win"] for x in xs) / len(xs)
            tag = "强" if edge > 0.15 and cons >= 0.15 else "中" if edge > 0 else "弱"
            out[f"{role}:{k}"] = {"role": role, "name": name, "special": f"{role}:{k}" in SHORT_ONLY if side == "short" else False, "n_combos": len(xs), "edge": round(edge, 3), "consistent": round(cons, 3), "win": round(win, 3), "tag": tag}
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


def name_of(m, side="long"):
    c = CAT[side]
    return "＋".join(x for x in [c["dir"][m["dir"]] if m["dir"] != "none" else "", c["loc"][m["loc"]] if m["loc"] != "none" else "", c["ent"][m["ent"]]] if x)


def points(F, b, i, m, side="long"):
    """Entry / stop / take-profits and the chart path of one combination on bar i."""
    sg = 1 if side == "long" else -1
    c = CAT[side]
    entry = F["c"][i]
    stop = stop_for(F, b, i, m["stop"], side)
    risk = max(1, sg * (entry - stop))
    k1, k2 = (1.5, 3) if m["exit"] == "r15" else (1, 2.5)
    a = F["a"][i]
    return {"entry": round(entry), "stop": round(stop), "tp": [round(entry + sg * k1 * risk), round(entry + sg * k2 * risk)],
            "c1": {"p": round(entry - sg * 0.5 * a), "t": c["loc"][m["loc"]] if m["loc"] != "none" else "等待进场信号"},
            "c2": {"p": round(entry), "t": c["ent"][m["ent"]]},
            "branch": {"p": round(stop - sg * 0.5 * a), "t": ("跌破" if sg > 0 else "涨破") + "止损 → 作废"},
            "rr": round(k1, 1)}


class _Feats:
    """features() per (timeframe), computed once per call."""
    def __init__(self, c1h, c1d, fund_pts):
        self.c1h, self.c1d, self.fund_pts, self.cache = c1h, c1d, fund_pts, {}

    def get(self, tf):
        if tf not in self.cache:
            b = tf_bars(self.c1h, self.c1d, tf)
            self.cache[tf] = (b, features(b, align_fund(b, self.fund_pts) if self.fund_pts else None)) if len(b) >= 250 else (None, None)
        return self.cache[tf]


def evaluate_all(c1h, c1d, pool, fund_pts=None):
    """Live state of every pool member: how many roles are met right now and the trade points (for the pool page).
    fund_pts: recent funding [(ts, rate per 8h)] for the 多头拥挤 module."""
    fe, out = _Feats(c1h, c1d, fund_pts), {}
    for cb in pool or []:
        tf, m, side = cb["tf"], cb["mods"], cb.get("side", "long")
        b, F = fe.get(tf)
        if not b:
            continue
        i = len(b) - 1
        ent = arr(F, side, "ent")[m["ent"]]
        st = [arr(F, side, "dir")[m["dir"]][i], arr(F, side, "loc")[m["loc"]][i], ent[i] or ent[i - 1], F["filt"][m["filt"]][i]]
        used = [m["dir"] != "none", m["loc"] != "none", True, m["filt"] != "none"]
        ok = [v for v, u in zip(st, used) if u]
        p = points(F, b, i, m, side)
        p.pop("rr")
        out[cb["key"]] = {"nok": sum(1 for v in ok if v), "nc": len(ok), "ready": all(ok), "roles": [bool(v) for v in st], "side": side} | p
    return out


def live(c1h, c1d, combos, regime, top=8, cards=None, fund_pts=None):
    """Evaluate the backtested combinations (spot and contract, long and short) on the latest bars: which roles are
    met now, and the trade points."""
    if not combos:
        return []
    fe = _Feats(c1h, c1d, fund_pts)
    out, seen = [], set()

    def score(cb):
        g = (cb.get("by_regime") or {}).get(regime) or {}
        return g["avg_r"] if g.get("n", 0) >= 8 else min(cb["avg_train"], cb["avg_test"]) - 0.05

    for cb in sorted(combos, key=lambda c: -score(c))[: top * 3]:
        tf, m = cb["tf"], cb["mods"]
        side, mkt = cb.get("side", "long"), cb.get("mkt", "spot")
        cat = CAT[side]
        g0 = (cb.get("by_regime") or {}).get(regime) or {}
        if g0.get("n", 0) >= 3 and g0.get("avg_r", 0) < 0:
            continue  # lost money in this regime in the backtest: not shown while the market is in it
        core = (tf, mkt, side, m["dir"], m["ent"])
        if core in seen:
            continue  # one member per resonance core: the others differ only in location / stop / exit
        b, F = fe.get(tf)
        if not b:
            continue
        seen.add(core)
        i = len(b) - 1
        recent = lambda a: any(a[i - k] for k in range(0, 2))  # trigger on this or the previous bar
        ck = cat_key(tf, mkt, side)
        tag = lambda role, k: (((cards or {}).get(ck) or {}).get(f"{role}:{k}") or {}).get("tag")
        roles = [
            {"role": "方向", "n": cat["dir"][m["dir"]], "ok": arr(F, side, "dir")[m["dir"]][i], "tag": tag("dir", m["dir"])},
            {"role": "位置", "n": cat["loc"][m["loc"]], "ok": arr(F, side, "loc")[m["loc"]][i], "tag": tag("loc", m["loc"])},
            {"role": "进场", "n": cat["ent"][m["ent"]], "ok": recent(arr(F, side, "ent")[m["ent"]]), "tag": tag("ent", m["ent"])},
            {"role": "变盘", "n": FILTS[m["filt"]], "ok": F["filt"][m["filt"]][i], "tag": tag("filt", m["filt"])},
        ]
        p = points(F, b, i, m, side)
        g = (cb.get("by_regime") or {}).get(regime) or {}
        ok = [r for r, k in zip(roles, (m["dir"], m["loc"], "x", m["filt"])) if k != "none"]
        word = "做空" if side == "short" else "做多"
        out.append(p | {
            "id": "cb:" + cb["key"], "kind": "combo", "tf": tf, "side": side, "mkts": [mkt],
            "name": f"{tf}｜{group_of(cb)[1]}" + ("（做空）" if side == "short" else ""), "full": name_of(m, side),
            "idea": f"{'合约' if mkt == 'fut' else '现货'}{word}：方向、位置、进场、变盘各由一个指标负责；止损用「{cat['stop'][m['stop']]}」，止盈用「{cat['exit'][m['exit']]}」"
                    + ("；回测已计入资金费率。" if mkt == "fut" else "。"),
            "roles": roles + [{"role": "止损", "n": cat["stop"][m["stop"]], "ok": None, "tag": tag("stop", m["stop"])},
                              {"role": "止盈", "n": cat["exit"][m["exit"]], "ok": None, "tag": tag("exit", m["exit"])}],
            "conds": [{"n": f"{r['role']}：{r['n']}", "ok": bool(r["ok"])} for r in ok],
            "ready": all(r["ok"] for r in ok), "nok": sum(1 for r in ok if r["ok"]),
            "fit": [regime], "fits": True,
            "prob": g.get("win") if g.get("n", 0) >= 8 else cb["win"], "n": g.get("n") if g.get("n", 0) >= 8 else cb["n"],
            "avg_r": g.get("avg_r") if g.get("n", 0) >= 8 else cb["avg_test"],
            "test": {"train": cb["avg_train"], "test": cb["avg_test"], "n_test": cb["n_test"], "n_all": cb["n"], "t": cb.get("t"),
                     "edge": (cb.get("edge") or {}).get("all"), "tier": cb.get("tier", "validated")},
        })
        if len(out) >= top:
            break
    out.sort(key=lambda x: (not x["ready"], -x["nok"], -(x["avg_r"] or 0)))
    return out
