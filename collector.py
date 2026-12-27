#!/usr/bin/env python3
"""btc-watch collector.

Runs every 5 minutes on GitHub Actions. Uses only the Python standard library.
- Fetches public market data (no API keys).
- Keeps a rolling history in data/state.json.
- Writes a compact digest to data/digest.txt for the hourly AI review.
- Opens a GitHub Issue when a hard alert fires (GitHub then emails the repo owner).
"""

import json
import re
import os
import sys
import time
import urllib.request
import urllib.parse
import urllib.error

import chainscan
import health
import signals
import timing
import combos
import extras
import whaletrack
from datetime import datetime, timezone, timedelta

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("BTCWATCH_DATA_DIR") or os.path.join(ROOT, "data")
STATE_PATH = os.path.join(DATA_DIR, "state.json")
DIGEST_PATH = os.path.join(DATA_DIR, "digest.txt")
LATEST_PATH = os.path.join(DATA_DIR, "latest.json")
WEB_PATH = os.path.join(DATA_DIR, "web.json")
CANDLES_PATH = os.path.join(DATA_DIR, "candles_1h.json")
JST = timezone(timedelta(hours=9))
UA = {"User-Agent": "btc-watch/1.0 (+github actions)"}

with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
    CFG = json.load(f)


# ---------------------------------------------------------------- helpers
def http_json(url, data=None, timeout=20):
    headers = dict(UA)
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


BUDGET = timing.Budget()  # restarted in main()
SLOW_RUN = 60             # seconds; slower runs are kept in state["slow_runs"]


def safe(name, fn, errors, limit=timing.LIMIT):
    """limit=None: local computation, not subject to the time budget."""
    try:
        return BUDGET.call(name, fn, limit) if limit else BUDGET.local(name, fn)
    except Exception as e:  # noqa: BLE001 - record and continue
        errors.append(name)
        print(f"[warn] {name}: {type(e).__name__}: {e}", file=sys.stderr)
        return None


def pct(a, b):
    if a is None or b in (None, 0):
        return None
    return (a / b - 1) * 100


def fmt_pct(x, nd=1):
    if x is None:
        return "na"
    return f"{x:+.{nd}f}"


def fmt_num(x, nd=0):
    if x is None:
        return "na"
    return f"{x:,.{nd}f}".replace(",", "") if nd else f"{round(x):d}"


# ---------------------------------------------------------------- fetchers
def fetch_candles_5m():
    # Coinbase Exchange: [time, low, high, open, close, volume], newest first
    rows = http_json("https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=300")
    rows = sorted(rows, key=lambda r: r[0])
    return [{"t": r[0], "l": r[1], "h": r[2], "o": r[3], "c": r[4]} for r in rows]


def fetch_candles_1d():
    rows = http_json("https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=86400")
    rows = sorted(rows, key=lambda r: r[0])
    return [{"t": r[0], "l": r[1], "h": r[2], "o": r[3], "c": r[4]} for r in rows]


def fetch_candles_1h():
    rows = http_json("https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=3600")
    rows = sorted(rows, key=lambda r: r[0])
    return [[r[0], round(r[3]), round(r[2]), round(r[1]), round(r[4]), round(r[5], 1)] for r in rows]


def fetch_candles_1h_range(start, end):
    q = urllib.parse.urlencode({"granularity": 3600, "start": datetime.fromtimestamp(start, timezone.utc).isoformat(),
                                "end": datetime.fromtimestamp(end, timezone.utc).isoformat()})
    rows = http_json("https://api.exchange.coinbase.com/products/BTC-USD/candles?" + q)
    return [[r[0], round(r[3]), round(r[2]), round(r[1]), round(r[4]), round(r[5], 1)] for r in rows]


def candle_store(fresh, keep=1500):
    """1H bars kept in data/candles_1h.json: merge the newest 300 with the stored ones, backfill once to `keep`
    (the confluence strategies need ~1500 bars for EMA676 and the 4H EMA200)."""
    try:
        old = json.load(open(CANDLES_PATH, encoding="utf-8")).get("bars") or []
    except Exception:  # noqa: BLE001
        old = []
    m = {b[0]: b for b in old}
    m.update({b[0]: b for b in fresh})
    bars = [m[k] for k in sorted(m)]
    tries = 0
    while bars and len(bars) < keep and tries < 5:
        first = bars[0][0]
        got = fetch_candles_1h_range(first - 300 * 3600, first - 3600)
        if not got:
            break
        m.update({b[0]: b for b in got})
        bars = [m[k] for k in sorted(m)]
        tries += 1
    return bars[-keep:]


def fetch_deribit_perp():
    j = http_json("https://www.deribit.com/api/v2/public/get_book_summary_by_instrument"
                  "?instrument_name=BTC-PERPETUAL")
    r = j["result"][0]
    return {
        "fr8h": r.get("funding_8h"),          # decimal per 8h
        "oi_usd": r.get("open_interest"),     # USD notional (contracts of $10)
        "mark": r.get("mark_price"),
    }


def fetch_hyperliquid():
    j = http_json("https://api.hyperliquid.xyz/info", data={"type": "metaAndAssetCtxs"})
    meta, ctxs = j[0], j[1]
    for i, a in enumerate(meta["universe"]):
        if a.get("name") == "BTC":
            c = ctxs[i]
            fr_1h = float(c["funding"])        # hourly rate
            return {
                "fr8h": fr_1h * 8,
                "oi_btc": float(c["openInterest"]),
                "mark": float(c["markPx"]),
            }
    raise ValueError("BTC not found")


def fetch_dvol():
    now_ms = int(time.time() * 1000)
    start = now_ms - 26 * 3600 * 1000
    j = http_json("https://www.deribit.com/api/v2/public/get_volatility_index_data"
                  f"?currency=BTC&start_timestamp={start}&end_timestamp={now_ms}&resolution=3600")
    data = j["result"]["data"]  # [ts, open, high, low, close]
    data = sorted(data, key=lambda r: r[0])
    last = data[-1][4]
    ago = None
    target = now_ms - 24 * 3600 * 1000
    for row in data:
        if row[0] <= target:
            ago = row[4]
    return {"dvol": last, "dvol_24h_ago": ago}


def fetch_fng():
    j = http_json("https://api.alternative.me/fng/?limit=1")
    d = j["data"][0]
    return {"fg": int(d["value"]), "fg_label": d.get("value_classification")}


def fetch_cmc_fng():
    # CoinMarketCap fear & greed. With a free Basic key (secret CMC_API_KEY) use the keyed endpoint;
    # otherwise the keyless one, which rate-limits GitHub's shared runners (429) now and then.
    key = os.environ.get("CMC_API_KEY")
    if key:
        req = urllib.request.Request("https://pro-api.coinmarketcap.com/v3/fear-and-greed/latest",
                                     headers={**UA, "X-CMC_PRO_API_KEY": key, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            j = json.loads(r.read().decode())
    else:
        j = http_json("https://pro-api.coinmarketcap.com/public-api/v3/fear-and-greed/latest")
    d = j.get("data") or {}
    return {"cmc_fg": int(round(float(d["value"]))), "cmc_label": d.get("value_classification")}


def discover_whales(state, now_ts):
    """Hourly: scan the largest accounts on Hyperliquid's public leaderboard and keep the ones
    holding the biggest BTC positions. Returns [{addr, label}] (cached between scans)."""
    cfg = CFG.get("whale_discovery") or {}
    if not cfg or now_ts - state.get("whale_scan_ts", 0) < cfg.get("every_min", 60) * 60:
        return state.get("whale_auto", [])
    state["whale_scan_ts"] = now_ts
    rows = http_json(cfg["leaderboard"], timeout=30).get("leaderboardRows", [])
    rows = sorted(rows, key=lambda r: -float(r.get("accountValue") or 0))[:cfg.get("scan_top", 40)]
    found = []
    for i, r in enumerate(rows):
        addr = r.get("ethAddress")
        if not addr:
            continue
        try:
            j = http_json("https://api.hyperliquid.xyz/info", data={"type": "clearinghouseState", "user": addr.lower()})
        except Exception:  # noqa: BLE001
            continue
        for ap in j.get("assetPositions", []):
            p = ap.get("position") or {}
            if p.get("coin") == "BTC" and float(p.get("szi") or 0) != 0:
                name = r.get("displayName") or ""
                found.append({"addr": addr, "value": float(p.get("positionValue") or 0), "rank": i + 1,
                              "label": f"资金榜第 {i + 1} 名" + (f"（{name}）" if name else "")})
    found.sort(key=lambda f: -f["value"])
    state["whale_auto"] = [{"addr": f["addr"], "label": f["label"], "rank": f["rank"]} for f in found[:cfg.get("keep", 5)]]
    return state["whale_auto"]


def fetch_whales(state, now_ts=None):
    """BTC positions of watched Hyperliquid addresses (public clearinghouseState):
    the fixed list in config.json plus the biggest BTC holders found on the leaderboard."""
    out = []
    watch = list(CFG.get("whales", []))
    try:
        auto = discover_whales(state, now_ts or int(time.time()))
    except Exception as e:  # noqa: BLE001
        print(f"[warn] whale discovery: {type(e).__name__}: {e}", file=sys.stderr)
        auto = state.get("whale_auto", [])
    known = {w["addr"].lower() for w in watch}
    watch += [a for a in auto if a["addr"].lower() not in known]
    for w in watch:
        j = http_json("https://api.hyperliquid.xyz/info", data={"type": "clearinghouseState", "user": w["addr"].lower()})
        acct = float((j.get("marginSummary") or {}).get("accountValue") or 0)
        pos = None
        for ap in j.get("assetPositions", []):
            p = ap.get("position") or {}
            if p.get("coin") == "BTC" and float(p.get("szi") or 0) != 0:
                pos = {"szi": float(p["szi"]), "entry": float(p.get("entryPx") or 0),
                       "liq": float(p["liquidationPx"]) if p.get("liquidationPx") else None,
                       "lev": (p.get("leverage") or {}).get("value"), "upnl": float(p.get("unrealizedPnl") or 0),
                       "value": float(p.get("positionValue") or 0)}
        others = len([ap for ap in j.get("assetPositions", []) if (ap.get("position") or {}).get("coin") != "BTC"])
        out.append({"addr": w["addr"], "label": w["label"], "acct": round(acct), "btc": pos, "others": others})
    return out


def fetch_usg():
    """Balances of known US-government seizure addresses (mempool.space, fallback blockstream)."""
    out = []
    for a in CFG.get("usg", []):
        j = None
        for base in ("https://mempool.space/api", "https://blockstream.info/api"):
            try:
                j = http_json(f"{base}/address/{a['addr']}")
                break
            except Exception:  # noqa: BLE001
                continue
        if j is None:
            raise RuntimeError("usg address lookup failed")
        cs, ms = j["chain_stats"], j.get("mempool_stats") or {}
        bal = (cs["funded_txo_sum"] - cs["spent_txo_sum"]) / 1e8
        pend = (ms.get("funded_txo_sum", 0) - ms.get("spent_txo_sum", 0)) / 1e8
        out.append({"addr": a["addr"], "label": a["label"], "btc": round(bal, 4), "pending": round(pend, 4)})
    return out


def fetch_blockbeats():
    """BlockBeats (律动) Chinese newsflash; already Chinese, so no translation."""
    url = (CFG.get("voices") or {}).get("blockbeats")
    if not url:
        return []
    j = http_json(url)
    d = j.get("data")
    rows = d.get("data") if isinstance(d, dict) else d
    out = []
    for r in rows or []:
        title = re.sub(r"<[^>]+>", " ", str(r.get("title") or "")).strip()
        content = re.sub(r"<[^>]+>", " ", str(r.get("content") or ""))[:400]
        link = r.get("link") or r.get("url") or (f"https://www.theblockbeats.info/flash/{r['id']}" if r.get("id") else "")
        ts = r.get("create_time") or r.get("add_time") or 0
        try:
            ts = int(ts)
        except (TypeError, ValueError):
            try:
                ts = int(datetime.strptime(str(ts)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=JST).timestamp())
            except ValueError:
                ts = int(time.time())
        if title and str(link).startswith("http"):
            out.append({"title": title[:200], "desc": content, "link": str(link).replace("http://", "https://"), "ts": ts})
    return out


def fetch_usdt():
    j = http_json("https://stablecoins.llama.fi/stablecoins?includePrices=true")
    for a in j["peggedAssets"]:
        if a.get("symbol") == "USDT":
            now = a["circulating"]["peggedUSD"]
            prev_d = (a.get("circulatingPrevDay") or {}).get("peggedUSD")
            prev_w = (a.get("circulatingPrevWeek") or {}).get("peggedUSD")
            return {
                "px": a.get("price"),
                "mc": now,
                "d1": pct(now, prev_d),
                "d7": pct(now, prev_w),
                "d1_abs": (now - prev_d) if prev_d else None,
            }
    raise ValueError("USDT not found")


def fetch_usdt_hist():
    # CoinGecko: 7 days of USDT/USD, roughly hourly points [ms, price]
    j = http_json("https://api.coingecko.com/api/v3/coins/tether/market_chart?vs_currency=usd&days=7")
    return [[int(t / 1000), round(p, 5)] for t, p in j["prices"]]


def translate_zh(text, budget):
    """English headline -> Chinese via MyMemory's free API (no key). budget: list[int] remaining calls."""
    if budget[0] <= 0 or not text:
        return ""
    budget[0] -= 1
    try:
        q = urllib.parse.quote(text[:450])
        j = http_json(f"https://api.mymemory.translated.net/get?q={q}&langpair=en|zh-CN")
        zh = (j.get("responseData") or {}).get("translatedText") or ""
        if j.get("responseStatus") not in (200, "200") or not zh or "MYMEMORY WARNING" in zh.upper():
            return ""
        return zh.strip()[:300]
    except Exception:  # noqa: BLE001
        return ""


def read_url(url, timeout=12):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def fetch_news(state):
    """Crypto-news RSS headlines, tagged by topic: people (OGs, CEOs, big miners), usdt, crypto
    (secp256k1 / quantum), old (Satoshi-era coins). Headlines are translated to Chinese once.
    Stored in state["news"] (7 days, newest first). Errors per feed are tolerated."""
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime
    cfg = CFG.get("voices") or {}
    topics = cfg.get("topics", {})
    items = {v["link"]: v for v in state.get("news", [])}
    ok = 0
    for url in cfg.get("feeds", []):
        try:
            root = ET.fromstring(BUDGET.call("news:" + url.split("/")[2], lambda: read_url(url), 12))
            ok += 1
        except Exception as e:  # noqa: BLE001
            print(f"[warn] feed {url}: {type(e).__name__}: {e}", file=sys.stderr)
            continue
        src = url.split("/")[2].replace("www.", "")
        for it in root.iter("item"):
            title = re.sub(r"\s+", " ", it.findtext("title") or "").strip()
            link = (it.findtext("link") or "").strip()
            desc = re.sub(r"<[^>]+>", " ", it.findtext("description") or "")
            if not title or not link.startswith("https://") or link in items:
                continue
            text = f" {title} {desc[:400]} "
            who = [p for p in cfg.get("people", []) if any(m in text for m in p["match"])]
            tags = [t for t, kws in topics.items() if any(k in text for k in kws)]
            if who:
                tags.append("voices")
            if not tags:
                continue
            try:
                ts = int(parsedate_to_datetime(it.findtext("pubDate")).timestamp())
            except Exception:  # noqa: BLE001
                ts = int(time.time())
            items[link] = {"ts": ts, "topics": tags, "who": [w["name"] for w in who][:3],
                           "tag": who[0]["tag"] if who else "", "title": title[:200], "zh": "",
                           "src": src, "link": link}
    try:
        bb = fetch_blockbeats()
        ok += 1
        print(f"[info] blockbeats: {len(bb)} items")
    except Exception as e:  # noqa: BLE001
        print(f"[warn] blockbeats: {type(e).__name__}: {e}", file=sys.stderr)
        bb = []
    for r in bb:
        if r["link"] in items:
            continue
        text = f" {r['title']} {r['desc']} "
        who = [p for p in cfg.get("people", []) if any(m in text for m in p["match"])]
        tags = [t for t, kws in topics.items() if any(k in text for k in kws)]
        if who:
            tags.append("voices")
        if not tags:
            continue
        items[r["link"]] = {"ts": r["ts"], "topics": tags, "who": [w["name"] for w in who][:3],
                            "tag": who[0]["tag"] if who else "", "title": r["title"], "zh": r["title"],
                            "src": "律动 BlockBeats", "link": r["link"]}
    if not ok:
        raise RuntimeError("no news feed reachable")
    keep = time.time() - 7 * 86400
    out = sorted((v for v in items.values() if v["ts"] >= keep), key=lambda v: -v["ts"])[:150]
    state["news"] = out  # stored before translating: a slow translator must not hold back the headlines
    state.pop("voices", None)
    budget = [15]  # translations per run (free API quota)
    for v in out:
        if not v.get("zh"):
            v["zh"] = translate_zh(v["title"], budget)
    return out


def fetch_kraken_usdt_pair():
    # BTC priced in USDT on Kraken, used for an approximate Coinbase premium
    j = http_json("https://api.kraken.com/0/public/Ticker?pair=XBTUSDT")
    k = next(iter(j["result"].values()))
    return float(k["c"][0])


# ---------------------------------------------------------------- state
def load_state():
    if os.path.exists(STATE_PATH):
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {"samples": [], "events": [], "cooldowns": {}, "issues": []}


def save_state(st):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, separators=(",", ":"))


def sample_at(samples, seconds_ago, now_ts):
    """Return the newest sample that is at least `seconds_ago` old."""
    target = now_ts - seconds_ago
    best = None
    for s in samples:
        if s["ts"] <= target:
            best = s
    return best


def cooled(st, key, minutes, now_ts):
    last = st["cooldowns"].get(key)
    if last and now_ts - last < minutes * 60:
        return False
    st["cooldowns"][key] = now_ts
    return True


# ---------------------------------------------------------------- github issue
def open_issue(title, body, labels=("alert",)):
    if os.environ.get("BTCWATCH_NO_ALERTS"):
        print(f"[alert-suppressed] {title}")
        return None
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        print(f"[alert-dry-run] {title}")
        return None
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/issues",
        data=json.dumps({"title": title, "body": body, "labels": list(labels)}).encode(),
        headers={**UA, "Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode()).get("number")
    except urllib.error.HTTPError as e:
        print(f"[warn] issue create failed: {e.code} {e.read()[:200]}", file=sys.stderr)
        return None


VERIFY_MAX_TRIES = 3  # dispatches per alert (first one included); stops a lost verdict from burning Opus all day


def verify_backlog(events, ver, sent, tries, now_ts):
    """The 🔴 event (last 48 h) that should get another verify run now, or None.

    Skips events that already have a verdict in verified.json, were dispatched in the last 30 minutes,
    or already used VERIFY_MAX_TRIES dispatches (an Issue with an old first dispatch counts as 1)."""
    for e in events:
        n, tx = e.get("issue"), e.get("tx")
        if e.get("c") != "🔴" or not n or e["ts"] < now_ts - 2 * 86400:
            continue
        if (tx and tx in ver) or f"#{n}" in ver or now_ts - sent.get(str(n), 0) < 30 * 60:
            continue
        if tries.get(str(n), 1 if str(n) in sent else 0) >= VERIFY_MAX_TRIES:
            continue
        return e
    return None


def dispatch_verify(num, text, url):
    """Start the verify workflow (Opus) for a 🔴 alert; it replies on the same Issue."""
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo or os.environ.get("BTCWATCH_NO_ALERTS"):
        print(f"[verify-dry-run] #{num} {text}")
        return
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/actions/workflows/verify.yml/dispatches",
        data=json.dumps({"ref": "main", "inputs": {"issue": str(num), "alert": text[:900],
                                                    "url": url or ""}}).encode(),
        headers={**UA, "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    try:
        urllib.request.urlopen(req, timeout=20).read()
    except urllib.error.HTTPError as e:
        print(f"[warn] verify dispatch failed: {e.code} {e.read()[:200]}", file=sys.stderr)


# ---------------------------------------------------------------- human-readable alert email
PAGE_URL = "https://jojocatgod.github.io/btc-watch/"
EXPLAIN = {
    "X": ("价格跌到了计划里的限价单价位。",
          "看一下这一档限价单是否已经成交；按计划执行，不追加、不撤单。"),
    "M": ("短时间内急跌，通常伴随杠杆爆仓，波动会很大。",
          "不需要立刻操作，限价单会自动处理；不要在急跌中恐慌卖出或追加。"),
    "L": ("跌破了近 30 天的最低点，下跌趋势还在延续。",
          "确认限价单都已挂好；止跌信号要重新观察，等 AI 巡检的判断。"),
    "U": ("USDT 偏离 1 美元或出现大额赎回，稳定币有风险。",
          "按计划考虑把暂时用不到的 B、C 区资金换成 USDC 或法币；先看 AI 巡检对原因的判断。"),
    "W": ("早期（可能是中本聪的）比特币被花费。可能是本人、早期矿工迁移，也可能是私钥泄露或被破解。",
          "不要立刻操作。下一次 AI 巡检会去查 Arkham、Whale Alert 等来源核实；确认前一律视为未证实。"),
}


def _fmt(x, nd=0, suf=""):
    return "—" if x is None else f"{x:,.{nd}f}{suf}"


def alert_issue(color, text, code, url, web, digest, jst):
    kind = "远古币" if code == "W" else "BTC 提醒"
    title = f"{color} {kind}｜{text}｜{jst:%m/%d %H:%M}"
    what, todo = EXPLAIN.get(code, ("服务检测到需要立刻知道的事件。", "下一次 AI 巡检会给出完整判断。"))
    f = web.get("flows", {})
    zA = web.get("zones", {}).get("A", [None, None])[1]
    dA = pct(web.get("price"), zA)
    rows = [
        ("价格", f"**{_fmt(web.get('price'))}**（1 小时 {fmt_pct(web.get('ch1h'))}%，24 小时 {fmt_pct(web.get('ch24h'))}%）"),
        ("距 A 区上沿", f"{fmt_pct(dA)}%（A 区 {_fmt(web['zones']['A'][0])}–{_fmt(zA)}）" if zA else "—"),
        ("30 日低点", _fmt((web.get("low30") or {}).get("p"))),
        ("恐慌指数 DVOL", _fmt(f.get("dvol"), 1)),
        ("恐惧贪婪指数", _fmt(f.get("fg"))),
        ("资金费率（Deribit 8h）", "—" if f.get("frd") is None else f"{f['frd'] * 100:+.4f}%"),
        ("USDT", "—" if f.get("usdt_px") is None else f"${f['usdt_px']:.4f}（24 小时流通量 {fmt_pct(f.get('usdt_d1'), 2)}%）"),
    ]
    body = (
        f"## {color} {text}\n\n"
        f"> **发生了什么**　{what}\n>\n"
        f"> **要做什么**　{todo}\n\n"
        + (f"🔗 [查看这笔交易（mempool.space）]({url})　·　[备用链接（blockstream.info）]({url.replace('mempool.space', 'blockstream.info')})\n\n" if url else "")
        + "### 当前盘面\n\n| 项目 | 数值 |\n|---|---|\n"
        + "".join(f"| {k} | {v} |\n" for k, v in rows)
        + f"\n📈 [打开看盘网页]({PAGE_URL})\n\n"
        "<details><summary>原始数据（给 AI 用）</summary>\n\n```\n" + digest + "```\n</details>\n\n"
        f"<sub>btc-watch 即时提醒 · {jst:%Y-%m-%d %H:%M} 东京时间 · AI 正在核实，结果会在几分钟内回复在这封邮件下面</sub>\n"
    )
    return title, body


# ---------------------------------------------------------------- main
def calendar_upcoming(entries, now_ts):
    """Public macro calendar from config: events from 6 h ago onwards, sorted, with a unix ts."""
    out = []
    for c in entries:
        try:
            t = int(datetime.fromisoformat(c["t"]).timestamp())
        except Exception:  # noqa: BLE001
            continue
        if t >= now_ts - 6 * 3600:
            out.append({**c, "ts": t})
    return sorted(out, key=lambda x: x["ts"])


def calendar_reminders(cal, now_ts):
    """(cooldown key, text) for events ~24 h away (between 1 h and 24 h) and ~1 h away."""
    out = []
    for c in cal:
        left = c["ts"] - now_ts
        when = datetime.fromtimestamp(c["ts"], JST)
        if 3600 < left <= 86400:
            out.append((f"cal_{c['ts']}_86400", f"关键节点：{c['name']} 约 24 小时内（{when:%m/%d %H:%M} JST）"))
        elif 0 < left <= 3600:
            out.append((f"cal_{c['ts']}_3600", f"关键节点：{c['name']} 约 1 小时后（{when:%m/%d %H:%M} JST）"))
    return out


def main():
    global BUDGET
    BUDGET = timing.Budget()
    BUDGET.watch_hosts()
    now = datetime.now(timezone.utc)
    now_ts = int(now.timestamp())
    jst = now.astimezone(JST)
    errors = []
    st = load_state()
    th = CFG["thresholds"]
    cd = CFG["cooldown_minutes"]

    c5 = safe("coinbase5m", fetch_candles_5m, errors) or []
    c1d = safe("coinbase1d", fetch_candles_1d, errors) or []
    der = safe("deribit", fetch_deribit_perp, errors) or {}
    hl = safe("hyperliquid", fetch_hyperliquid, errors) or {}
    dv = safe("dvol", fetch_dvol, errors) or {}
    fg = safe("fng", fetch_fng, errors) or {}
    us = safe("defillama", fetch_usdt, errors) or {}
    kr = safe("kraken", fetch_kraken_usdt_pair, errors)
    c1h = safe("coinbase1h", fetch_candles_1h, errors) or []
    c1h_all = (safe("candles", lambda: candle_store(c1h), errors) or c1h) if c1h else []
    uh = safe("usdthist", fetch_usdt_hist, errors) or []
    news = safe("news", lambda: fetch_news(st), errors, 45) or st.get("news", [])
    # CMC updates slowly; call at most every 30 min and keep the last good value
    cmc = st.get("cmc_last") or {}
    if now_ts - st.get("cmc_ts", 0) >= 1800:
        got = safe("cmcfg", fetch_cmc_fng, errors)
        if got:
            cmc, st["cmc_last"], st["cmc_ts"] = got, got, now_ts
        elif errors and errors[-1] == "cmcfg":
            errors.pop()  # a 429 here is routine; retry next run, don't flag the source as broken
            st["cmc_ts"] = now_ts - 1500  # retry in ~5 min
    # hourly leaderboard scan (150 lookups) on its own limit; when it is cut off the previous list stays
    safe("whale_scan", lambda: discover_whales(st, now_ts), [], 75)
    whales = safe("whales", lambda: fetch_whales(st, now_ts), errors, 45)
    usg = safe("usg", fetch_usg, errors)
    voices = [n for n in news if "voices" in n["topics"]]

    price = c5[-1]["c"] if c5 else (der.get("mark") or hl.get("mark"))
    if price is None:
        print("no price available; aborting", file=sys.stderr)
        save_state(st)
        return 1

    last12 = c5[-12:] if c5 else []
    h1 = max(c["h"] for c in last12) if last12 else None
    l1 = min(c["l"] for c in last12) if last12 else None
    p_1h_ago = c5[-13]["c"] if len(c5) >= 13 else None
    p_5m_ago = c5[-2]["c"] if len(c5) >= 2 else None

    d_closes = c1d
    p_24h_ago = None
    if len(c5) >= 289:
        p_24h_ago = c5[-289]["c"]
    elif len(d_closes) >= 2:
        p_24h_ago = d_closes[-2]["c"]
    p_7d_ago = d_closes[-8]["c"] if len(d_closes) >= 8 else None

    last30 = d_closes[-30:]
    low30 = min(last30, key=lambda d: d["l"]) if last30 else None

    # zone
    zone = "-"
    for name, (lo, hi) in CFG["zones"].items():
        if lo <= price <= hi:
            zone = name
    dA = pct(price, CFG["zones"]["A"][1])

    # coinbase premium (approx): coinbase USD vs kraken USDT * USDT price
    cbp = None
    if kr and us.get("px"):
        cbp = pct(price, kr * us["px"])

    sample = {
        "ts": now_ts, "p": price,
        "frd": der.get("fr8h"), "frh": hl.get("fr8h"),
        "oid": der.get("oi_usd"), "oih": hl.get("oi_btc"),
        "dvol": dv.get("dvol"), "usdt": us.get("px"),
    }
    prev = st["samples"][-1] if st["samples"] else None
    # watchdog: runs should come every 5 min (cron-job.org). A long gap means the external
    # trigger stopped; GitHub's own backup schedule still runs now and then and reports it.
    gap_min = (now_ts - prev["ts"]) / 60 if prev else 0
    st["gap_min"] = round(gap_min)
    st["samples"].append(sample)
    keep = now_ts - CFG["history_days"] * 86400
    st["samples"] = [s for s in st["samples"] if s["ts"] >= keep]

    s1h = sample_at(st["samples"], 3600, now_ts)
    s24 = sample_at(st["samples"], 86400, now_ts)
    oid_1h = pct(sample["oid"], s1h.get("oid")) if s1h else None
    oid_24 = pct(sample["oid"], s24.get("oid")) if s24 else None
    oih_1h = pct(sample["oih"], s1h.get("oih")) if s1h else None

    # ------------------------------------------------------------ events & alerts
    events, alerts = [], []

    def ev(code, text, alert=False, key=None, cool=60, color="🟡"):
        """Record an event. 🔴 events also send an email (Issue); 🟡 only show on the page
        and are judged by the next hourly AI run. The page alerts on exactly the 🔴 set."""
        if alert and not cooled(st, key or code, cool, now_ts):
            return  # same alert fired recently: skip entirely (page and email stay in sync)
        e = {"ts": now_ts, "code": code, "text": text, "c": color if alert else "⚪"}
        events.append(e)
        if alert and color == "🔴":
            alerts.append((color, text, code, None, e))

    # level crosses
    if prev and prev.get("p"):
        for lvl in CFG["alert_levels"]:
            note = CFG["level_notes"].get(str(lvl), "")
            if prev["p"] > lvl >= price:
                ev("X", f"跌破 {lvl:,}（{note}）", True, f"lvl{lvl}d", cd["level"],
                   "🔴" if lvl in (38500, 35000, 30000) else "🟡")
            elif prev["p"] < lvl <= price:
                ev("X", f"站回 {lvl:,}（{note}）", True, f"lvl{lvl}u", cd["level"], "🟡")

    m5 = pct(price, p_5m_ago)
    m1h = pct(price, p_1h_ago)
    if m5 is not None and abs(m5) >= th["move_5m_pct"]:
        ev("M", f"5 分钟 {m5:+.1f}%（{fmt_num(p_5m_ago)}→{fmt_num(price)}）", True, "m5", cd["move"],
           "🔴" if m5 < 0 else "🟡")
    if m1h is not None and abs(m1h) >= th["move_1h_pct"]:
        ev("M", f"1 小时 {m1h:+.1f}%", True, "m1h", cd["move"], "🔴" if m1h < 0 else "🟡")

    if low30 and price < low30["l"] and (not prev or prev["p"] >= low30["l"]):
        ev("L", f"跌破 30 日低点 {fmt_num(low30['l'])}", True, "low30", cd["new_low"], "🔴")

    if prev and prev.get("frd") is not None and sample["frd"] is not None:
        if (prev["frd"] >= 0) != (sample["frd"] >= 0):
            ev("F", f"Deribit 资金费率翻{'负' if sample['frd'] < 0 else '正'}（{sample['frd']*100:+.4f}%）")

    if oid_1h is not None and oid_1h <= -th["oi_drop_1h_pct"]:
        ev("O", f"Deribit 未平仓 1h {oid_1h:+.1f}%（杠杆出清）", True, "oi", cd["oi"], "🟡")

    if dv.get("dvol") is not None and dv.get("dvol_24h_ago") is not None:
        dd = dv["dvol"] - dv["dvol_24h_ago"]
        if dd >= th["dvol_jump_24h"]:
            ev("V", f"DVOL 24h {dd:+.1f}（现 {dv['dvol']:.1f}，恐慌急升）", True, "dvol", cd["dvol"], "🟡")

    if us.get("px") is not None and us["px"] < th["usdt_depeg_price"]:
        ev("U", f"USDT 脱钩 ${us['px']:.4f}", True, "usdtpx", cd["usdt"], "🔴")
    if us.get("d1") is not None and us["d1"] <= -th["usdt_daily_drop_pct"]:
        ev("U", f"USDT 24h 市值 {us['d1']:+.2f}%（大额赎回）", True, "usdtd1", cd["usdt"], "🔴")

    try:
        # US-government seizure addresses: any outflow is 🔴 (historically means sales / transfers to exchanges)
        if usg:
            st["usg_last"] = usg
            prev = st.get("usg_prev") or {}
            for a in usg:
                old = prev.get(a["addr"])
                out_btc = (old - a["btc"]) if old is not None else 0
                if a["pending"] <= -1:
                    out_btc = max(out_btc, -a["pending"])
                if out_btc >= 1:
                    ev("G", f"美国政府地址转出 {out_btc:,.2f} BTC（{a['label']}，剩余 {a['btc']:,.0f} BTC）", True,
                       "usg_" + a["addr"][-6:], 60, "🔴")
                elif old is not None and a["btc"] - old >= 100:
                    ev("G", f"美国政府地址转入 {a['btc'] - old:,.0f} BTC（{a['label']}）", True, "usgin_" + a["addr"][-6:], 360, "🟡")
            st["usg_prev"] = {a["addr"]: a["btc"] for a in usg}

        # watched Hyperliquid whales: open / close / flip / size change ≥ 25% → 🟡 (AI judges in the hourly run)
        if whales:
            st["whales_last"] = whales
            prev = st.get("whales_prev") or {}
            for w in whales:
                cur = (w["btc"] or {}).get("szi", 0.0)
                old = prev.get(w["addr"])
                if old is None or (old == 0 and cur == 0):
                    continue
                if ((st.get("wstats") or {}).get(w["addr"].lower()) or {}).get("type") == "疑似对冲":
                    continue  # market makers / high-frequency: direction says nothing, skip the noise
                side = lambda x: "多" if x > 0 else "空"
                p = w["btc"] or {}
                tail = (f"（现 {abs(cur):,.1f} BTC {side(cur)}单，入场 {p.get('entry', 0):,.0f}，"
                        f"杠杆 {p.get('lev')}x，爆仓价 {p['liq']:,.0f}）" if p.get("liq") else "") if cur else ""
                if old == 0 and cur != 0:
                    ev("H", f"{w['label']} 开 BTC {side(cur)}单 {abs(cur):,.1f} BTC{tail}", True, "wh_" + w["addr"][-6:], 30)
                elif old != 0 and cur == 0:
                    ev("H", f"{w['label']} 平掉 BTC {side(old)}单 {abs(old):,.1f} BTC", True, "wh_" + w["addr"][-6:], 30)
                elif old * cur < 0:
                    ev("H", f"{w['label']} BTC 由{side(old)}翻{side(cur)}{tail}", True, "wh_" + w["addr"][-6:], 30)
                elif abs(cur - old) / abs(old) >= 0.25:
                    ev("H", f"{w['label']} BTC {side(cur)}单{'加' if abs(cur) > abs(old) else '减'}仓 "
                            f"{(abs(cur) - abs(old)) / abs(old) * 100:+.0f}%{tail}", True, "wh_" + w["addr"][-6:], 30)
            st["whales_prev"] = {w["addr"]: (w["btc"] or {}).get("szi", 0.0) for w in whales}
    except Exception as e:  # noqa: BLE001 - optional sources must never stop the run
        errors.append("whales/usg-events")
        print(f"[warn] whales/usg events: {type(e).__name__}: {e}", file=sys.stderr)

    # whale track record + paper copy-trading (experiment, never alerts)
    whale_page = None
    try:
        whale_page = BUDGET.call("whaletrack", lambda: whaletrack.run(
            st, whales if whales is not None else st.get("whales_last"), price, now_ts, http_json, CFG.get("paper")), 40)
    except Exception as e:  # noqa: BLE001
        errors.append("whaletrack")
        print(f"[warn] whaletrack: {type(e).__name__}: {e}", file=sys.stderr)

    # macro calendar (public dates only): 🟡 page reminders ~24 h and ~1 h before each event
    cal = calendar_upcoming(CFG.get("calendar", []), now_ts)
    for key, text in calendar_reminders(cal, now_ts):
        ev("CAL", text, alert=True, key=key, cool=3 * 1440)

    # old-coin (P2PK) block scan
    old = safe("chainscan", lambda: chainscan.run(os.path.join(ROOT, "data"), now_ts,
                                                readonly=bool(os.environ.get("BTCWATCH_NO_ALERTS"))), errors, 45)
    if not os.environ.get("BTCWATCH_NO_ALERTS"):  # separate call: must not cost the scan its alerts
        safe("verdicts", lambda: chainscan.close_stale_file(now_ts), [])
    if old:
        for color, text, url in old["alerts"]:
            e = {"ts": now_ts, "code": "W", "text": text, "c": color, "tx": url.rsplit("/", 1)[-1]}
            events.append(e)
            if color == "🔴":
                alerts.append((color, text, "W", url, e))

    st["events"].extend(events)
    st["events"] = [e for e in st["events"] if e["ts"] >= now_ts - 86400]

    # ------------------------------------------------------------ digest
    def evt_line(window_s):
        es = [e for e in st["events"] if e["ts"] >= now_ts - window_s]
        if not es:
            return None
        return "｜".join(
            f"{datetime.fromtimestamp(e['ts'], JST):%H:%M}{e.get('c', '')} {e['text']}" for e in es[-15:])

    days = d_closes[-3:]
    dline = " ".join(
        f"{datetime.fromtimestamp(d['t'], timezone.utc):%m%d}:o{fmt_num(d['o'])}h{fmt_num(d['h'])}"
        f"l{fmt_num(d['l'])}c{fmt_num(d['c'])}" for d in days)

    # ------------------------------------------------------------ trading-signal engine (pure computation, no AI)
    def _engine():
        try:
            fdj = json.load(open(os.path.join(DATA_DIR, "feed.json"), encoding="utf-8"))
        except Exception:  # noqa: BLE001
            fdj = {}
        try:
            bt = json.load(open(os.path.join(DATA_DIR, "backtest.json"), encoding="utf-8"))
        except Exception:  # noqa: BLE001
            bt = {}
        probs = bt.get("probs")
        fl = {"frd": sample["frd"], "oi1h": oid_1h, "oi24h": oid_24, "cbp": cbp,
              "dvol": dv.get("dvol"), "dvol24h": dv.get("dvol_24h_ago")}
        return signals.build(c1h_all, c1d, price, {"p": low30["l"]} if low30 else None, fl, CFG,
                             crypto_level=(fdj.get("crypto") or {}).get("level"),
                             calendar=calendar_upcoming(CFG.get("calendar", []), now_ts - 5 * 86400 + 6 * 3600),
                             probs=probs, now_ts=now_ts, combo_list=bt.get("combos"), modules=bt.get("modules"),
                             fund_pts=fund_pts)
    # recent Deribit funding (per 8h) from our own 5-minute samples: feeds the 多头拥挤 short module
    fund_pts = [(s_["ts"], s_["frd"]) for s_ in st["samples"] if s_.get("frd") is not None]
    engine = safe("engine", _engine, errors, None)

    def _pool_live():
        bt = json.load(open(os.path.join(DATA_DIR, "backtest.json"), encoding="utf-8"))
        return combos.evaluate_all(c1h_all, c1d, bt.get("pool"), fund_pts=fund_pts)
    pool_live = safe("pool", _pool_live, errors, None) or {}
    if engine:
        up = {x["n"]: x["ok"] for x in engine["up"]}
        n_up = sum(1 for v in up.values() if v)
        pre = (CFG.get("signal_levels") or {}).get("pre_crash")
        clar = any(v for k, v in up.items() if "消息澄清" in k)
        back = any(v for k, v in up.items() if pre and f"{pre:,}" in k)
        # upside red: the scare is cleared AND price is back above the pre-crash close -> email
        if clar and back:
            ev("UP", f"↑ 消息澄清＋站回 {pre:,}（上攻 {n_up}/6）：利空被澄清且价格收复暴跌前水平", True, "up_red", 1440, "🔴")
        # missed-move notice: price ran well above the A zone while the upside set lights up
        a_hi = CFG["zones"]["A"][1]
        if n_up >= 4 and price > a_hi * 1.10:
            ev("MISS", f"错过提醒：价格高于 A 区上沿 {(price / a_hi - 1) * 100:+.1f}%，↑ 上攻已亮 {n_up}/6，是否调整计划由你决定", True, "missed", 1440, "🟡")
    # a backtested combination has all its roles met right now -> yellow notice (page only)
    for cbx in (engine or {}).get("strategies", []):
        if cbx.get("kind") == "combo" and cbx.get("ready"):
            tier = "已验证" if (cbx.get("test") or {}).get("tier") == "validated" else "候选"
            mk = ("合约" + ("做空" if cbx.get("side") == "short" else "做多")) if "fut" in (cbx.get("mkts") or []) else "现货"
            ev("SIG", f"共振就绪（{tier}·{mk}）：{cbx['name']}，进场约 {cbx['entry']:,}、止损 {cbx['stop']:,}", True, "sig_" + cbx["id"], 360, "🟡")
    # USDT early warning (yellow) before the red de-peg line, and large mints (money coming in)
    if us.get("px") is not None and th["usdt_depeg_price"] <= us["px"] < th.get("usdt_warn_price", 0.997):
        ev("U", f"USDT 跌到 ${us['px']:.4f}（低于 0.997 早期警戒线）", True, "usdtwarn", 180, "🟡")
    if us.get("d1_abs") is not None and us["d1_abs"] >= th.get("usdt_mint_usd", 1e9):
        ev("U", f"USDT 24h 增发 {us['d1_abs'] / 1e9:.2f}B 美元（↑ 资金进场）", True, "usdtmint", 720, "🟡")

    lines = [
        f"#BTC v1 {jst:%Y-%m-%dT%H:%M}+09",
        f"P {fmt_num(price)} h{fmt_num(h1)} l{fmt_num(l1)} 1h{fmt_pct(m1h)} "
        f"24h{fmt_pct(pct(price, p_24h_ago))} 7d{fmt_pct(pct(price, p_7d_ago))}",
        "P5m " + ",".join(fmt_num(c["c"]) for c in last12),
        f"D {dline}",
        f"LOW30 {fmt_num(low30['l']) if low30 else 'na'}"
        f"@{datetime.fromtimestamp(low30['t'], timezone.utc):%m-%d}" if low30 else "LOW30 na",
        f"ZONE {zone} dA{fmt_pct(dA)}",
        "FR " + " ".join(x for x in [
            f"dr{sample['frd']*100:+.4f}" if sample["frd"] is not None else None,
            f"hl{sample['frh']*100:+.4f}" if sample["frh"] is not None else None] if x)
        + f" OIdr1h{fmt_pct(oid_1h)} OIdr24h{fmt_pct(oid_24)} OIhl1h{fmt_pct(oih_1h)}",
        f"DVOL {dv['dvol']:.1f} 24h{fmt_pct(dv['dvol'] - dv['dvol_24h_ago'])}"
        if dv.get("dvol") is not None and dv.get("dvol_24h_ago") is not None
        else f"DVOL {dv.get('dvol', 'na')}",
        f"FG {fg.get('fg', 'na')} cmc{cmc.get('cmc_fg', 'na')}",
        (f"USDT px{us['px']:.4f} mc{us['mc']/1e9:.2f}B d1{fmt_pct(us['d1'], 2)} d7{fmt_pct(us['d7'], 2)}"
         if us.get("mc") else "USDT na"),
        f"CBP~ {fmt_pct(cbp, 3)}",
        old["line"] if old else "OLD na",
    ]
    if engine:
        top = (engine["strategies"] or [{}])[0]
        lines.append(f"ENGINE {engine['regime']}{' squeeze' if engine['squeeze'] else ''} "
                     f"down{sum(1 for x in engine['down'] if x['ok'])}/6 up{sum(1 for x in engine['up'] if x['ok'])}/6 "
                     f"top={top.get('id', 'none')} mtf=" + "/".join(m["r"] or "na" for m in engine["mtf"]))
    e1 = evt_line(3600)
    if e1:
        lines.append("EVT1h " + e1)
    if whales:
        lines.append("WHALES " + "｜".join(
            f"{w['label']}: " + (f"BTC {'多' if w['btc']['szi'] > 0 else '空'} {abs(w['btc']['szi']):,.1f} "
                                 f"入{w['btc']['entry']:,.0f} 爆{(w['btc']['liq'] or 0):,.0f} {w['btc']['lev']}x"
                                 if w["btc"] else "无 BTC 持仓") for w in whales))
    if usg:
        lines.append(f"USG {sum(a['btc'] for a in usg):,.0f}BTC in {len(usg)} addr")
    vs = [v for v in (voices or []) if v["ts"] >= now_ts - 6 * 3600][:6]
    if vs:
        lines.append("VOICES " + "｜".join(
            f"{datetime.fromtimestamp(v['ts'], JST):%H:%M} {'/'.join(v['who'])}: {v['title'][:90]}" for v in vs))
    for t, lab in (("usdt", "NEWS_USDT"), ("crypto", "NEWS_CRYPTO"), ("old", "NEWS_OLD")):
        ns = [n for n in news if t in n["topics"] and n["ts"] >= now_ts - 6 * 3600][:4]
        if ns:
            lines.append(lab + " " + "｜".join(f"{datetime.fromtimestamp(n['ts'], JST):%H:%M} {n['title'][:90]}" for n in ns))
    nxt = [c_ for c_ in cal if c_["ts"] > now_ts][:3]
    if nxt:
        lines.append("MACRO " + "｜".join(
            f"{datetime.fromtimestamp(c_['ts'], JST):%m-%d %H:%M} {c_['kind']} {c_['name']} "
            f"(in {(c_['ts'] - now_ts) / 3600:.0f}h)" for c_ in nxt))
    e24 = evt_line(86400)
    if e24 and e24 != e1:
        lines.append("EVT24h " + e24)
    lines.append("ERR " + (",".join(errors) if errors else "none"))
    digest = "\n".join(lines) + "\n"

    os.makedirs(DATA_DIR, exist_ok=True)
    with open(DIGEST_PATH, "w", encoding="utf-8") as f:
        f.write(digest)
    with open(LATEST_PATH, "w", encoding="utf-8") as f:
        json.dump({"updated": jst.isoformat(), "sample": sample, "zone": zone,
                   "errors": errors, "old": old and {k: old[k] for k in ("height", "n24", "btc24", "sat30")},
                   "events_1h": [e for e in st["events"]
                                                   if e["ts"] >= now_ts - 3600]},
                  f, ensure_ascii=False, indent=1)

    # ------------------------------------------------------------ extra free sources (cached; failures keep the last value)
    xtr = st.setdefault("extras", {})
    xerr = []
    for name, every, fn in (("miner", 1800, lambda: extras.miner(price)), ("macro", 6 * 3600, extras.macro),
                            ("cme", 12 * 3600, extras.cme)):
        # extras.inst (SEC EDGAR 8-K search) is not called: SEC answers 403 to GitHub Actions servers
        if now_ts - (xtr.get(name) or {}).get("ts", 0) >= every:
            got = safe(name, fn, xerr)
            if got:
                xtr[name] = {"ts": now_ts, "v": got}
            elif name in xtr:
                xtr[name]["ts"] = now_ts - every + 900  # retry in 15 minutes
    # ------------------------------------------------------------ web page data
    web = {
        "updated": jst.isoformat(), "ts": now_ts,
        "price": price, "ch1h": m1h, "ch24h": pct(price, p_24h_ago), "ch7d": pct(price, p_7d_ago),
        "low30": {"p": low30["l"], "t": low30["t"]} if low30 else None,
        "zone": zone, "zones": CFG["zones"], "levels": CFG["alert_levels"],
        "level_notes": CFG["level_notes"],
        # v2 reserved: filled once a free, reliable source is wired in (front end shows 预留 while None)
        "reserved": {"etf_net": None, "exch_net": None, "skew": None, **{k: (v or {}).get("v") for k, v in xtr.items()}},
        "flows": {
            "frd": sample["frd"], "frh": sample["frh"], "oi1h": oid_1h, "oi24h": oid_24,
            "dvol": dv.get("dvol"), "dvol24h": dv.get("dvol_24h_ago"),
            "fg": fg.get("fg"), "fg_label": fg.get("fg_label"),
            "cmc_fg": cmc.get("cmc_fg"), "cmc_label": cmc.get("cmc_label"),
            "usdt_px": us.get("px"), "usdt_mc": us.get("mc"), "usdt_d1": us.get("d1"),
            "usdt_d7": us.get("d7"), "usdt_d1_abs": us.get("d1_abs"), "cbp": cbp,
        },
        "events24h": [e for e in st["events"] if e["ts"] >= now_ts - 86400][-40:],
        "old": old and {k: old[k] for k in ("height", "n24", "btc24", "sat30")},
        # 7-day USDT line: CoinGecko history, falling back to our own samples
        "voices": voices[:20],
        "whales": whales if whales is not None else st.get("whales_last"),
        "usg": usg if usg is not None else st.get("usg_last"),
        "news": {t: [n for n in news if t in n["topics"]][:15] for t in ("usdt", "crypto", "old")},
        "usdt_hist": uh or [[s_["ts"], s_["usdt"]] for s_ in st["samples"] if s_.get("usdt")][-500:],
        "calendar": [{k: c_[k] for k in ("ts", "kind", "name", "note")} for c_ in cal][:12],
        "engine": engine,
        "pool_live": pool_live,
        "extras_err": xerr,
        "errors": errors,
    }
    # ------------------------------------------------------------ alerts -> issues
    for color, text, code, url, evref in alerts:
        title, body = alert_issue(color, text, code, url, web, digest, jst)
        num = open_issue(title, body)
        if num:
            evref["issue"] = num  # lets the page show the verify result next to this event
            st["issues"].append({"n": num, "ts": now_ts})
            # immediate AI check; at most one per alert type every 20 minutes (the backlog sweep below
            # picks up the ones skipped here, so every 🔴 gets verified)
            if cooled(st, f"verify_{code}", 20, now_ts):
                dispatch_verify(num, text, url)
                st.setdefault("verify_sent", {})[str(num)] = now_ts
                st.setdefault("verify_tries", {})[str(num)] = 1
    st["issues"] = st["issues"][-200:]
    # backlog: 🔴 events from the last 48 h that never got a verdict -> verify one per run
    try:
        ver = json.load(open(os.path.join(ROOT, "data", "verified.json"), encoding="utf-8"))
    except Exception:  # noqa: BLE001
        ver = {}
    sent = st.setdefault("verify_sent", {})
    tries = st.setdefault("verify_tries", {})
    e = verify_backlog(st["events"], ver, sent, tries, now_ts)
    if e:
        n, tx = e["issue"], e.get("tx")
        dispatch_verify(n, e["text"], f"https://mempool.space/tx/{tx}" if tx else "")
        tries[str(n)] = tries.get(str(n), 1 if str(n) in sent else 0) + 1
        sent[str(n)] = now_ts
    st["verify_sent"] = {k: v for k, v in sent.items() if now_ts - v < 7 * 86400}
    st["verify_tries"] = {k: v for k, v in tries.items() if k in st["verify_sent"]}
    exp = CFG.get("trigger_token_expires")
    if exp and not os.environ.get("BTCWATCH_NO_ALERTS"):
        days = (datetime.strptime(exp, "%Y-%m-%d").replace(tzinfo=JST) - jst).days
        if days <= 30 and cooled(st, "token_expiry", 7 * 1440, now_ts):
            open_issue(f"⚠️ cron-job.org 用的 GitHub 令牌还有 {max(days, 0)} 天到期（{exp}）",
                       "## ⚠️ 令牌快到期了\n\n> **发生了什么**　cron-job.org 触发 collect / analyze 用的 GitHub 细粒度令牌"
                       f"将在 **{exp}** 到期。到期后定时触发会全部失败，监控会停。\n>\n"
                       "> **要做什么**　GitHub → Settings → Developer settings → Fine-grained tokens，"
                       "重新生成同样权限的令牌（只限 btc-watch、Actions 读写），再把 cron-job.org 两个任务里 "
                       "Authorization 的 `Bearer …` 换成新令牌，最后改 `config.json` 里的 `trigger_token_expires`。\n",
                       labels=("alert",))
    if gap_min >= 30 and not os.environ.get("BTCWATCH_NO_ALERTS") and cooled(st, "watchdog", 360, now_ts):
        open_issue(f"⚠️ btc-watch 定时触发可能中断｜上次采集是 {gap_min:.0f} 分钟前｜{jst:%m/%d %H:%M}",
                   f"## ⚠️ 定时触发可能中断\n\n> **发生了什么**　collect 本该每 5 分钟运行一次，但距离上次运行已经 **{gap_min:.0f} 分钟**。"
                   "这次运行来自 GitHub 的备用排程，说明 cron-job.org 的定时触发可能停了。\n>\n"
                   "> **要做什么**　登录 cron-job.org 看两个任务是否还是启用状态、最近的执行结果是不是 204；"
                   "如果显示 401，说明 GitHub 令牌过期或失效，需要重新生成并替换。\n\n"
                   "在这期间提醒和 AI 分析都会延迟。\n", labels=("alert",))
    web["events24h"] = [e for e in st["events"] if e["ts"] >= now_ts - 86400][-40:]
    tm = BUDGET.report()
    print(f"[time] {json.dumps(tm, ensure_ascii=False)}")
    if tm["total"] >= SLOW_RUN or tm["stopped"]:
        st["slow_runs"] = (st.get("slow_runs") or [])[-49:] + [{"ts": now_ts, **tm}]
    web["health"] = safe("health", lambda: health.build(st, st["events"], errors, now_ts), [], None)
    if not os.environ.get("BTCWATCH_NO_ALERTS"):
        with open(WEB_PATH, "w", encoding="utf-8") as f:
            json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
        if whale_page:
            with open(os.path.join(DATA_DIR, "whales.json"), "w", encoding="utf-8") as f:
                json.dump(whale_page, f, ensure_ascii=False, separators=(",", ":"))
        if c1h_all:
            with open(CANDLES_PATH, "w", encoding="utf-8") as f:
                json.dump({"t": now_ts, "bars": c1h_all}, f, separators=(",", ":"))


    save_state(st)
    print(digest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
