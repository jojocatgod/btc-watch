import hashlib, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import chainscan as cs

def vi(n): return bytes([n]) if n < 0xfd else b"\xfd" + n.to_bytes(2, "little")
def push(d): return bytes([len(d)]) + d
SIG = b"\x30" + b"\x44" + b"\x11" * 69 + b"\x01"   # 72-byte DER-ish sig
PUB = b"\x02" + b"\x22" * 32

def tx(ins, segwit=False):
    body = vi(len(ins))
    for prev, ss, _ in ins:
        body += bytes.fromhex(prev)[::-1] + (0).to_bytes(4, "little") + vi(len(ss)) + ss + b"\xff" * 4
    body += vi(1) + (5000).to_bytes(8, "little") + vi(1) + b"\x51"
    wit = b""
    if segwit:
        for _, _, w in ins:
            wit += vi(len(w)) + b"".join(vi(len(x)) + x for x in w)
    ver, lock = (1).to_bytes(4, "little"), b"\x00" * 4
    raw = ver + (b"\x00\x01" if segwit else b"") + body + wit + lock
    txid = hashlib.sha256(hashlib.sha256(ver + body + lock).digest()).digest()[::-1].hex()
    return raw, txid

A, B, C, D = "aa" * 32, "bb" * 32, "cc" * 32, "dd" * 32
cb, _ = tx([("00" * 32, push(b"\x03abc"), [])])
p2pk, p2pk_id = tx([(A, push(SIG), [])])
p2pkh, _ = tx([(B, push(SIG) + push(PUB), [])])
sw, _ = tx([(C, b"", [SIG, PUB])], segwit=True)
mixed, mixed_id = tx([(D, b"", [SIG, PUB]), (A, push(SIG), [])], segwit=True)
block = b"\x00" * 80 + vi(5) + cb + p2pk + p2pkh + sw + mixed
hits = list(cs.parse_block(block))
assert [h[0] for h in hits] == [p2pk_id, mixed_id], hits
assert hits[0][1] == [(A, 0)] and hits[1][1] == [(A, 0)]
assert cs.classify(9214, True, 50, pat=True) == ("🟡", "Patoshi 特征挖矿奖励（疑似中本聪）")
assert cs.classify(9214, True, 1500, pat=True)[0] == "🔴"
_NOW = 1_800_000_000
_ev = lambda ts, pat=True: {"ts": ts, "pat": pat, "btc": 50.0, "ph": 9000, "txid": "ab" * 32, "color": "🟡"}
_st = {"events": [_ev(_NOW - 3600 * i) for i in range(9)] + [_ev(_NOW, pat=False)]}
assert cs.pat_burst(_st, _NOW) is None                      # 450 BTC < 500
_st["events"].append(_ev(_NOW))
_b = cs.pat_burst(_st, _NOW)
assert _b and _b[0] == "🔴" and "500 BTC" in _b[1] and sum(e["color"] == "🔴" for e in _st["events"]) == 1
assert cs.pat_burst(_st, _NOW + 3600) is None               # once per 24 h
assert cs.classify(32009, True, 50, pat=False) == ("🟡", "早期 P2PK（早期矿工挖矿奖励）")
assert cs.classify(61207, True, 50) == ("🟡", "早期 P2PK（早期矿工挖矿奖励）")
assert cs.classify(30000, False, 1)[0] == "🟡"
assert cs.classify(30000, False, 1500)[0] == "🔴"
assert cs.classify(800000, False, 0.5) is None
assert cs.year_of(61207) == "2010"
print("ok")


def _pend(ts, issue="22"):
    return {"verdict": "待定", "issue": issue, "ts": ts, "note": "n"}


def test_downgrade_old_keeps_burst_and_large():
    base = {"ph": 14385, "cb": True, "pat": True, "color": "🔴", "label": "x"}
    evs = [dict(base, btc=50.0), dict(base, btc=50.0, burst=True), dict(base, btc=2000.0)]
    cs.downgrade_old(evs)
    assert [e["color"] for e in evs] == ["🟡", "🔴", "🔴"]


def test_close_stale(monkeypatch):
    now, day, tx = 1_800_000_000, 86400, "a" * 64
    outs = {"v": '[{"spent": false}]'}
    monkeypatch.setattr(cs, "_get", lambda *a, **k: outs["v"])
    # unspent for 7 days: both keys of the alert are closed, other alerts untouched
    ver = {tx: _pend(now - 8 * day), "#22": _pend(now - 8 * day), "#9": _pend(now - 8 * day, "9")}
    assert cs.close_stale(ver, now)
    assert ver[tx]["verdict"] == ver["#22"]["verdict"] == "结案" and ver["#9"]["verdict"] == "待定"
    assert not cs.close_stale(ver, now)
    # too recent
    assert not cs.close_stale({tx: _pend(now - 6 * day)}, now)
    # coins moved again: stays open
    outs["v"] = '[{"spent": true}]'
    ver = {tx: _pend(now - 8 * day)}
    assert cs.close_stale(ver, now) and ver[tx]["verdict"] == "待定" and ver[tx]["moved"]
    # lookup failure is not treated as "no movement"
    def boom(*a, **k):
        raise OSError("down")
    monkeypatch.setattr(cs, "_get", boom)
    ver = {tx: _pend(now - 8 * day)}
    assert not cs.close_stale(ver, now) and ver[tx]["verdict"] == "待定"


def test_scan_stops_between_blocks_and_continues(tmp_path, monkeypatch):
    import json
    (tmp_path / "chain.json").write_text(json.dumps({"height": 100, "events": [], "gaps": []}))
    clock = {"t": 0.0}
    monkeypatch.setattr(cs.time, "monotonic", lambda: clock["t"])

    def get(path, **k):
        if "raw" in path:
            clock["t"] += 15  # every block takes 15 s
            return b""
        return "104"
    monkeypatch.setattr(cs, "_get", get)
    monkeypatch.setattr(cs, "parse_block", lambda raw: [])
    assert cs.run(str(tmp_path), 1_800_000_000)["height"] == 102
    assert cs.run(str(tmp_path), 1_800_000_300)["height"] == 104


def test_failing_provider_moves_to_the_end(monkeypatch):
    monkeypatch.setattr(cs, "APIS", ["https://bad", "https://good"])

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b"ok"

    def urlopen(req, timeout):
        if "bad" in req.full_url:
            raise OSError("down")
        return R()
    monkeypatch.setattr(cs.urllib.request, "urlopen", urlopen)
    assert cs._get("/x") == "ok" and cs.APIS[0] == "https://good"


def test_hanging_provider_is_cut_off_and_replaced(monkeypatch):
    """The usg balances and the block scan share _get: only the first request waits for a dead provider."""
    import io, json, time
    import collector as c
    monkeypatch.setattr(cs, "APIS", ["https://hang", "https://good"])
    monkeypatch.setitem(c.CFG, "usg", [{"addr": f"a{i}", "label": "x"} for i in range(5)])
    asked = []

    def urlopen(req, timeout):
        asked.append(req.full_url.split("/")[2])
        if "hang" in req.full_url:
            time.sleep(30)  # ignores the socket timeout, as seen in production
        return io.BytesIO(json.dumps({"chain_stats": {"funded_txo_sum": 3e8, "spent_txo_sum": 1e8}}).encode())
    monkeypatch.setattr(cs.urllib.request, "urlopen", urlopen)
    real = cs.timing.limited
    monkeypatch.setattr(cs.timing, "limited", lambda fn, limit: real(fn, limit / 20))
    t = time.monotonic()
    out = c.fetch_usg()
    assert time.monotonic() - t < 2 and [o["btc"] for o in out] == [2.0] * 5
    assert asked == ["hang"] + ["good"] * 5
