#!/usr/bin/env python3
"""Old-coin scanner: watches every new Bitcoin block for spends of P2PK outputs.

Why blocks instead of addresses: Satoshi-era coins sit in ~22k P2PK addresses
(plus ~600k BTC of other early P2PK). Polling them one by one is impractical,
but Bitcoin only produces ~144 blocks a day. A P2PK spend is recognisable from
the raw transaction alone: its scriptSig is a single push of a DER signature
(no public key, no witness). So each run downloads the new raw blocks, parses
them with the standard library, and looks up only the few candidate inputs.

State lives in data/chain.json. Called from collector.py every 5 minutes.
"""

import hashlib
import json
import os
import sys
import time
import urllib.request

import timing

ROOT = os.path.dirname(os.path.abspath(__file__))
UA = {"User-Agent": "btc-watch/1.0 (+github actions)"}
APIS = ["https://mempool.space/api", "https://blockstream.info/api"]

SAT_ERA_MAX_HEIGHT = 54316      # last block of the Patoshi mining period (2010-05)
Y2009_MAX_HEIGHT = 32489        # last block of 2009
EARLY_MAX_HEIGHT = 250000       # ~2013; newer P2PK outputs are ignored unless large
MIN_BTC_NEW = 10.0              # P2PK outputs newer than EARLY_MAX_HEIGHT need this much
RED_BTC = 1000.0
PAT_RED_24H_BTC = 500.0         # Patoshi-like coins spent within 24 h before it becomes 🔴 (one spend = 50 BTC)
MAX_BLOCKS_PER_RUN = 6
MAX_LOOKUPS_PER_RUN = 40
SCAN_SECS = 20                  # do not start another block after this (the collector stops the scan at 45 s)
KEEP_DAYS = 30
PENDING_DAYS = 7                # a 待定 verdict is closed after this many days if the coins have not moved again
VERIFIED = os.path.join(ROOT, "data", "verified.json")
CLEARED = ("排除", "结案")       # verdicts that no longer count as an open alert


# ---------------------------------------------------------------- http
def _get(path, binary=False, timeout=6):
    """GET from the first provider; after `timeout` seconds in total (or an error) ask the other one."""
    last = None
    for base in list(APIS):
        try:
            req = urllib.request.Request(base + path, headers=UA)

            def fetch():
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    return r.read()
            data = timing.limited(fetch, timeout)
            return data if binary else data.decode()
        except Exception as e:  # noqa: BLE001 - try the next provider
            last = e
            if APIS[0] == base:  # slow or down: ask the other provider first from now on
                APIS.append(APIS.pop(0))
                print(f"[info] {base.split('/')[2]}: {type(e).__name__}, switching to {APIS[0].split('/')[2]}", file=sys.stderr)
    raise last


# ---------------------------------------------------------------- raw block parsing
def _varint(b, i):
    n = b[i]
    if n < 0xfd:
        return n, i + 1
    if n == 0xfd:
        return int.from_bytes(b[i + 1:i + 3], "little"), i + 3
    if n == 0xfe:
        return int.from_bytes(b[i + 1:i + 5], "little"), i + 5
    return int.from_bytes(b[i + 1:i + 9], "little"), i + 9


def _pushes(script):
    """Split a script into data pushes. Returns None if it contains non-push opcodes."""
    out, i = [], 0
    while i < len(script):
        op = script[i]
        i += 1
        if 1 <= op <= 75:
            n = op
        elif op == 76:
            n, i = script[i], i + 1
        elif op == 77:
            n, i = int.from_bytes(script[i:i + 2], "little"), i + 2
        elif op == 78:
            n, i = int.from_bytes(script[i:i + 4], "little"), i + 4
        else:
            return None
        if i + n > len(script):
            return None
        out.append(script[i:i + n])
        i += n
    return out


def is_p2pk_spend(script_sig, witness):
    """A P2PK spend: no witness, scriptSig = exactly one push of a DER signature."""
    if witness:
        return False
    p = _pushes(script_sig)
    if not p or len(p) != 1:
        return False
    sig = p[0]
    return 9 <= len(sig) <= 74 and sig[0] == 0x30


def parse_block(raw):
    """Yield (txid, [(prev_txid, vout), ...]) for P2PK-looking inputs in a raw block."""
    i = 80
    ntx, i = _varint(raw, i)
    for t in range(ntx):
        start = i
        i += 4
        segwit = raw[i] == 0 and raw[i + 1] == 1
        if segwit:
            i += 2
        body_start = i
        nin, i = _varint(raw, i)
        ins = []
        for _ in range(nin):
            prev = raw[i:i + 32][::-1].hex()
            vout = int.from_bytes(raw[i + 32:i + 36], "little")
            i += 36
            slen, i = _varint(raw, i)
            ss = raw[i:i + slen]
            i += slen + 4
            ins.append([prev, vout, ss, []])
        nout, i = _varint(raw, i)
        for _ in range(nout):
            i += 8
            plen, i = _varint(raw, i)
            i += plen
        body_end = i
        if segwit:
            for k in range(nin):
                nitems, i = _varint(raw, i)
                for _ in range(nitems):
                    ln, i = _varint(raw, i)
                    ins[k][3].append(raw[i:i + ln])
                    i += ln
        i += 4  # locktime
        if t == 0:
            continue  # coinbase
        hits = [(p, v) for p, v, ss, w in ins if is_p2pk_spend(ss, w)]
        if hits:
            stripped = raw[start:start + 4] + raw[body_start:body_end] + raw[i - 4:i]
            txid = hashlib.sha256(hashlib.sha256(stripped).digest()).digest()[::-1].hex()
            yield txid, hits


# ---------------------------------------------------------------- classification
def patoshi_like(height):
    """Lerner's Patoshi heuristic: the miner's nonces have their lowest byte in 0–9 or 19–58.
    About 1 in 5 blocks from other miners also match, so this is 'suspected', not proof."""
    bhash = _get(f"/block-height/{height}").strip()
    lsb = int(json.loads(_get(f"/block/{bhash}"))["nonce"]) & 0xFF
    return lsb <= 9 or 19 <= lsb <= 58


def classify(height, coinbase, btc, pat=False):
    """Return (color, label) or None if not interesting."""
    if btc >= RED_BTC:
        return "🔴", "大额早期 P2PK"
    if coinbase and height <= SAT_ERA_MAX_HEIGHT and pat:
        # nonce heuristic alone: ~1 in 5 non-Patoshi blocks match too, and 13 of 13 such 🔴 alerts
        # (12/6-12/9) were ruled out -> 🟡; pat_burst() raises 🔴 when many are spent within 24 h
        return "🟡", "Patoshi 特征挖矿奖励（疑似中本聪）"
    if height <= EARLY_MAX_HEIGHT:
        return "🟡", "早期 P2PK" + ("（早期矿工挖矿奖励）" if coinbase else "")
    if btc >= MIN_BTC_NEW:
        return "🟡", "P2PK（较新）"
    return None


def pat_burst(st, now_ts):
    """🔴 alert when Patoshi-like coins spent in the last 24 h reach PAT_RED_24H_BTC (at most once per 24 h).
    The newest such event is marked 🔴 so the page and the verify run treat it as the alert."""
    pats = [e for e in st["events"] if e.get("pat") and e["ts"] >= now_ts - 86400]
    total = sum(e["btc"] for e in pats)
    if total < PAT_RED_24H_BTC or now_ts - st.get("pat_red_ts", 0) < 86400:
        return None
    st["pat_red_ts"] = now_ts
    last = max(pats, key=lambda e: e["ts"])
    last["color"] = "🔴"
    last["burst"] = True  # keeps its colour in downgrade_old()
    return ("🔴", f"Patoshi 特征挖矿奖励 24h 累计被花费 {total:,.0f} BTC（{len(pats)} 笔，最新来源区块 #{last['ph']:,}）",
            "https://mempool.space/tx/" + last["txid"])


def downgrade_old(events):
    """Give 🔴 events recorded under the old rule (one Patoshi-like spend = 🔴) the colour of the current rule."""
    for e in events:
        if e.get("color") == "🔴" and e.get("pat") and not e.get("burst"):
            c = classify(e["ph"], e["cb"], e["btc"], True)
            if c:
                e["color"], e["label"] = c


def close_stale(ver, now_ts):
    """Close 待定 verdicts older than PENDING_DAYS whose received coins are still unspent; True if `ver` changed.

    Coins that moved again are marked "moved" and stay 待定 for the AI re-check."""
    changed = False
    for txid in [k for k, v in ver.items() if len(k) == 64 and v.get("verdict") == "待定"]:
        v = ver[txid]
        if v.get("moved") or now_ts - v.get("ts", now_ts) < PENDING_DAYS * 86400:
            continue
        try:
            outs = json.loads(_get(f"/tx/{txid}/outspends"))
        except Exception as e:  # noqa: BLE001 - unknown is not "no movement": try again next run
            print(f"[warn] outspends {txid[:12]}: {type(e).__name__}", file=sys.stderr)
            continue
        if not outs:
            continue
        if any(o.get("spent") for o in outs):
            new = {"moved": True}
        else:
            new = {"verdict": "结案", "ts": now_ts,
                   "note": f"待定满 {PENDING_DAYS} 天，收款地址的币没有再转出，自动结案（未能确认是谁转的）"}
        for k, o in ver.items():
            if k == txid or (v.get("issue") and o.get("issue") == v["issue"]):
                o.update(new)
        changed = True
    return changed


def year_of(height):
    for h, y in ((32489, 2009), (100410, 2010), (160037, 2011), (214562, 2012), (278000, 2013)):
        if height <= h:
            return str(y)
    return "2014+"


# ---------------------------------------------------------------- run
def _write(path, obj, **kw):
    """Write via a temp file so that a stop halfway cannot leave a broken file."""
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, **kw)
    os.replace(path + ".tmp", path)


def close_stale_file(now_ts):
    ver = load_verified()
    if close_stale(ver, now_ts):
        _write(VERIFIED, ver, indent=1)


def load_verified():
    try:
        with open(VERIFIED, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def load(path):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {"height": None, "events": [], "gaps": []}


def run(data_dir, now_ts=None, readonly=False):
    """Scan new blocks. Returns dict: alerts [(color, text)], digest line, summary.

    readonly: only summarise the saved state (used by the analysis-time snapshot).
    """
    now_ts = now_ts or int(time.time())
    path = os.path.join(data_dir, "chain.json")
    st = load(path)
    alerts = []
    if readonly:
        if st["height"] is None:
            raise RuntimeError("no chain state yet")
        return summarize(st, now_ts, alerts)
    tip = int(_get("/blocks/tip/height").strip())

    # one-time upgrade: events recorded before the Patoshi check get re-evaluated
    for e in st["events"]:
        if "pat" not in e:
            try:
                e["pat"] = bool(e["cb"] and e["ph"] <= SAT_ERA_MAX_HEIGHT and patoshi_like(e["ph"]))
            except Exception:  # noqa: BLE001 - try again next run
                continue
            c = classify(e["ph"], e["cb"], e["btc"], e["pat"]) or ("🟡", "早期 P2PK")
            e["color"], e["label"] = c

    if st["height"] is None:
        st["height"] = tip  # start from now; no backfill
    elif tip - st["height"] > 36:
        st["gaps"].append([st["height"] + 1, tip - MAX_BLOCKS_PER_RUN])
        st["gaps"] = st["gaps"][-20:]
        st["height"] = tip - MAX_BLOCKS_PER_RUN

    lookups = 0
    began = time.monotonic()
    h = st["height"]
    while h < tip and h - st["height"] < MAX_BLOCKS_PER_RUN:
        if time.monotonic() - began > SCAN_SECS:
            break  # keep what is done; the next run continues from here
        nh = h + 1
        bhash = _get(f"/block-height/{nh}").strip()
        raw = _get(f"/block/{bhash}/raw", binary=True, timeout=15)
        for txid, hits in parse_block(raw):
            for prev, vout in hits:
                if lookups >= MAX_LOOKUPS_PER_RUN:
                    break
                lookups += 1
                ptx = json.loads(_get(f"/tx/{prev}"))
                out = ptx["vout"][vout]
                if out.get("scriptpubkey_type") != "p2pk":
                    continue
                ph = (ptx.get("status") or {}).get("block_height") or 0
                coinbase = bool(ptx["vin"] and ptx["vin"][0].get("is_coinbase"))
                btc = out["value"] / 1e8
                pat = coinbase and ph <= SAT_ERA_MAX_HEIGHT and patoshi_like(ph)
                c = classify(ph, coinbase, btc, pat)
                if not c:
                    continue
                color, label = c
                e = {"ts": now_ts, "h": nh, "txid": txid, "prev": f"{prev}:{vout}",
                     "ph": ph, "btc": round(btc, 8), "cb": coinbase, "pat": bool(pat),
                     "color": color, "label": label, "year": year_of(ph)}
                st["events"].append(e)
                alerts.append((color, f"{label} 被花费：{btc:,.2f} BTC（{e['year']} 年，"
                                      f"来源区块 #{ph:,}）于区块 #{nh:,}",
                               "https://mempool.space/tx/" + txid))
        h = nh
    downgrade_old(st["events"])
    burst = pat_burst(st, now_ts)
    if burst:
        alerts.append(burst)
    st["height"] = h
    st["tip"] = tip
    st["updated"] = now_ts
    st["events"] = [e for e in st["events"] if e["ts"] >= now_ts - KEEP_DAYS * 86400]
    os.makedirs(data_dir, exist_ok=True)
    _write(path, st, separators=(",", ":"))
    return summarize(st, now_ts, alerts)


def summarize(st, now_ts, alerts):
    h = st["height"]
    ev24 = [e for e in st["events"] if e["ts"] >= now_ts - 86400]
    ver = load_verified()
    sat30 = [e for e in st["events"] if e.get("pat") and e.get("color") == "🔴" and (ver.get(e["txid"]) or {}).get("verdict") not in CLEARED]
    btc24 = sum(e["btc"] for e in ev24)
    big = max(ev24, key=lambda e: e["btc"]) if ev24 else None
    line = (f"OLD scan#{h} 24h n{len(ev24)} {btc24:,.1f}BTC"
            + (f" max{big['btc']:,.1f}@{big['year']}" if big else "")
            + f" SAT30d n{len(sat30)}"
            + (f" gaps{len(st['gaps'])}" if st["gaps"] else ""))
    return {"alerts": alerts, "line": line, "height": h,
            "n24": len(ev24), "btc24": btc24, "sat30": len(sat30)}


if __name__ == "__main__":
    d = os.environ.get("BTCWATCH_DATA_DIR") or os.path.join(ROOT, "data")
    r = run(d)
    print(r["line"])
    for c, t in r["alerts"]:
        print(c, t)
    sys.exit(0)
