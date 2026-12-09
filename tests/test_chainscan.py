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
