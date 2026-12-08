"""Extra free data sources for the v2 cards (all keyless). Each returns a small dict or raises.

- miner : mempool.space — hashprice (USD per PH per day), 7-day hashrate change, next difficulty adjustment
- macro : FRED public CSV (no key) — US 10-year yield (DGS10) and broad dollar index (DTWEXBGS)
- cme   : CFTC Commitments of Traders (Traders in Financial Futures) — leveraged funds net position
          in CME Bitcoin futures, weekly
- inst  : SEC EDGAR full-text search — 8-K filings in the last 7 days that mention bitcoin
"""

import csv
import io
import json
import time
import urllib.parse
import urllib.request

UA = {"User-Agent": "btc-watch/1.0 jojocatgod@users.noreply.github.com"}


def _get(url, timeout=20, headers=None):
    req = urllib.request.Request(url, headers=headers or UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode()


def miner(price):
    hr = json.loads(_get("https://mempool.space/api/v1/mining/hashrate/1w"))
    rw = json.loads(_get("https://mempool.space/api/v1/mining/reward-stats/144"))
    da = json.loads(_get("https://mempool.space/api/v1/difficulty-adjustment"))
    cur = hr.get("currentHashrate") or hr["hashrates"][-1]["avgHashrate"]
    first = hr["hashrates"][0]["avgHashrate"] if hr.get("hashrates") else None
    reward_btc = int(rw["totalReward"]) / 1e8  # last 144 blocks ≈ one day, subsidy + fees
    return {
        "hashprice": round(reward_btc * price / (cur / 1e15), 2),
        "hashrate_eh": round(cur / 1e18, 1),
        "hashrate_7d": round((cur / first - 1) * 100, 1) if first else None,
        "diff_next": round(da.get("difficultyChange", 0), 2),
        "diff_eta": int(da.get("estimatedRetargetDate", 0) / 1000) or None,
        "diff_blocks": da.get("remainingBlocks"),
    }


def _fred(series):
    rows = list(csv.reader(io.StringIO(_get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}"))))
    vals = [(r[0], float(r[1])) for r in rows[1:] if len(r) > 1 and r[1] not in (".", "")]
    (d1, v1), (_, v0) = vals[-1], vals[-6] if len(vals) > 5 else vals[0]
    return {"v": round(v1, 3), "date": d1, "ch5": round(v1 - v0, 3)}


def macro():
    return {"us10y": _fred("DGS10"), "dxy": _fred("DTWEXBGS")}


def cme():
    q = urllib.parse.urlencode({
        "$where": "market_and_exchange_names like 'BITCOIN - CHICAGO MERCANTILE EXCHANGE%'",
        "$order": "report_date_as_yyyy_mm_dd DESC", "$limit": "6",
        "$select": "report_date_as_yyyy_mm_dd,lev_money_positions_long,lev_money_positions_short",
    })
    rows = json.loads(_get("https://publicreporting.cftc.gov/resource/gpe5-46if.json?" + q))
    nets = [(r["report_date_as_yyyy_mm_dd"][:10], int(float(r["lev_money_positions_long"])) - int(float(r["lev_money_positions_short"])))
            for r in rows]
    if not nets:
        raise ValueError("no CME rows")
    d, n = nets[0]
    n4 = nets[min(4, len(nets) - 1)][1]
    return {"date": d, "net": n, "net_4w": n4}  # contracts (5 BTC each); negative = net short


def inst(now_ts=None):
    now_ts = now_ts or time.time()
    end = time.strftime("%Y-%m-%d", time.gmtime(now_ts))
    start = time.strftime("%Y-%m-%d", time.gmtime(now_ts - 7 * 86400))
    q = urllib.parse.urlencode({"q": '"bitcoin"', "forms": "8-K", "dateRange": "custom", "startdt": start, "enddt": end})
    # SEC asks for "Name email" as the User-Agent and an explicit Accept; anything else gets 403
    sec = {"User-Agent": "btc-watch monitor jojocatgod@users.noreply.github.com", "Accept": "application/json",
           "Accept-Encoding": "identity", "Host": "efts.sec.gov"}
    j = json.loads(_get("https://efts.sec.gov/LATEST/search-index?" + q, headers=sec))
    hits = (j.get("hits") or {}).get("hits") or []
    total = ((j.get("hits") or {}).get("total") or {}).get("value", len(hits))
    seen, latest = set(), []
    for h in sorted(hits, key=lambda h: h.get("_source", {}).get("file_date", ""), reverse=True):
        src = h.get("_source", {})
        name = (src.get("display_names") or ["?"])[0].split("(CIK")[0].strip()
        if name in seen:
            continue
        seen.add(name)
        latest.append({"name": name[:60], "date": src.get("file_date")})
        if len(latest) >= 5:
            break
    return {"n7d": total, "latest": latest}
