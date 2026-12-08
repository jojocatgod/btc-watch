import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import whaletrack as wt

H = 3600 * 1000


def fill(t, side, sz, start, pnl=0.0, fee=0.0, coin="BTC"):
    return {"coin": coin, "time": t, "side": side, "sz": str(sz), "startPosition": str(start),
            "closedPnl": str(pnl), "fee": str(fee), "px": "50000", "tid": t, "oid": t}


def test_trades_round_trips_and_flip():
    fills = [
        fill(0, "A", 2, 0),                # open short 2
        fill(1 * H, "A", 1, -2),           # add
        fill(5 * H, "B", 3, -3, pnl=900, fee=10),   # close -> win
        fill(6 * H, "B", 1, 0),            # open long 1
        fill(8 * H, "A", 3, 1, pnl=-200, fee=5),    # flip to short 2 -> loss
        fill(9 * H, "B", 1, 0, coin="ETH"),
        fill(10 * H, "B", 2, -2, pnl=50),   # close short -> win
    ]
    trades, closes, realized, n = wt.trades_from_fills(fills)
    assert n == 6 and [round(c) for c in closes] == [890, -205, 50]   # sessions are hours apart
    assert [round(t["pnl"]) for t in trades] == [890, -205, 50]
    assert [t["side"] for t in trades] == [-1, 1, -1]
    assert round(realized) == 735
    assert trades[0]["close"] - trades[0]["open"] == 5 * 3600


def test_partial_first_trade_has_no_open_time():
    trades, _, _, _ = wt.trades_from_fills([fill(0, "B", 2, -2, pnl=10)])
    assert trades[0]["open"] is None and trades[0]["side"] == -1


def test_scale_out_counts_partial_closes():
    fills = [fill(0, "A", 10, 0), fill(H, "B", 2, -10, pnl=100), fill(2 * H, "B", 3, -8, pnl=-40)]
    trades, closes, realized, _ = wt.trades_from_fills(fills)
    assert trades == [] and closes == [100, -40] and realized == 60


def test_twap_is_one_decision():
    M = 60 * 1000
    fills = [fill(0, "B", 10, 0)] + [fill(H + i * 5 * M, "A", 1, 10 - i, pnl=30) for i in range(8)]
    _, closes, _, _ = wt.trades_from_fills(fills)
    assert closes == [240]


def test_stats_types():
    cfg = dict(wt.DEFAULTS)
    tr = [{"open": 0, "close": 7200 * 10, "side": -1, "pnl": p} for p in [100] * 8 + [-50] * 4]
    cl = [t["pnl"] for t in tr]
    s = wt.compute_stats(tr, cl, 600, 40, 30, -10, 0, cfg)
    assert s["type"] == "方向性" and s["eligible"] and s["win"] == 67 and s["pf"] == 4.0
    assert wt.compute_stats(tr, cl, 600, 40, 30, -10, 8, cfg)["type"] == "疑似对冲"
    assert wt.compute_stats(tr[:5], cl[:5], 300, 10, 30, -10, 0, cfg)["type"] == "样本不足"
    assert wt.compute_stats(tr, cl, 600, 2000, 5, -10, 0, cfg)["type"] == "疑似对冲"
    assert wt.compute_stats(tr, cl, 600, 0, 0.2, -10, 0, cfg)["type"] == "样本不足"
    s = wt.compute_stats(tr, cl, -1, 40, 30, -10, 0, cfg)
    assert s["type"] == "方向性" and not s["eligible"]


def w(addr, szi, entry=50000):
    return {"addr": addr, "label": addr, "btc": {"szi": szi, "entry": entry} if szi else None}


def test_paper_follow_and_stop():
    cfg = dict(wt.DEFAULTS)
    st = {"wstats": {"a": {"eligible": True}, "b": {"eligible": False, "why_not": "疑似对冲"}}}
    wt.paper_step(st, [w("a", 0), w("b", 0)], 50000, 0, cfg)            # baseline
    wt.paper_step(st, [w("a", -5), w("b", -5)], 50000, 300, cfg)        # both open short
    P = st["paper"]
    assert list(P["pos"]) == ["a"]
    assert P["log"][0]["res"] == "未跟" and P["log"][1]["res"] == "跟入"
    wt.paper_step(st, [w("a", 0), w("b", -5)], 49000, 600, cfg)         # a closes in profit
    assert not P["pos"] and P["trades"][0]["pnl"] > 0
    eq1 = P["equity"]
    assert 10000 < eq1 < 10000 + 1000 * 0.02
    # re-open, price runs against us -> stop loss, then adds are blocked
    wt.paper_step(st, [w("a", -5), w("b", -5)], 49000, 900, cfg)
    wt.paper_step(st, [w("a", -5), w("b", -5)], 52000, 1200, cfg)
    assert not P["pos"] and P["trades"][-1]["why"] == "止损" and P["blocked"]["a"]
    wt.paper_step(st, [w("a", -8), w("b", -5)], 52000, 1500, cfg)        # add -> not followed
    assert not P["pos"] and "止损" in P["log"][0]["ours"]
    wt.paper_step(st, [w("a", 3), w("b", -5)], 52000, 1800, cfg)         # flip -> follow long
    assert P["pos"]["a"]["side"] == 1


def test_run_with_fake_api():
    def fake(url, data=None, timeout=20):
        if data["type"] == "userFillsByTime":
            T = 10 ** 12 - 5 * H
            return [fill(T, "A", 1, 0), fill(T + H, "B", 1, -1, pnl=100)]
        if data["type"] == "spotClearinghouseState":
            return {"balances": []}
        return {}
    st = {}
    out = wt.run(st, [w("0xA", -1)], 50000, 10 ** 9, fake)  # now = 10**9 s = 10**12 ms
    assert out["stats"][0]["n"] == 1 and out["stats"][0]["type"] == "样本不足"
    assert out["paper"]["equity"] == 10000
