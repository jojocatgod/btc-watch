import json, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import skip_check as sk


def setup(tmp_path, monkeypatch, last, ver=None):
    lp, vp = tmp_path / "last.json", tmp_path / "verified.json"
    lp.write_text(json.dumps(last)); vp.write_text(json.dumps(ver or {}))
    monkeypatch.setattr(sk, "LAST", str(lp)); monkeypatch.setattr(sk, "VERIFIED", str(vp))


def web(events=(), crypto=(), usdt=(), voices=(), price=100.0):
    n = lambda xs: [{"link": x} for x in xs]
    return {"price": price, "events24h": list(events), "voices": n(voices),
            "news": {"crypto": n(crypto), "usdt": n(usdt), "old": []}}


def base(**kw):
    return dict({"ts": int(time.time()) - 600, "price": 100.0, "links": ["a"], "engine": "", "pending": []}, **kw)


def test_quiet_hour_skips(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch, base())
    t = int(time.time())
    evs = [{"ts": t, "c": "🟡", "code": "H", "text": "whale"}, {"ts": t, "c": "🟡", "code": "W", "text": "早期 P2PK 被花费"}]
    skip, why = sk.check(web(evs, crypto=["a", "b", "c"]))
    assert skip, why  # whale + small P2PK + 2 new crypto headlines: not enough


def test_wakes_on_important_things(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch, base())
    t = int(time.time())
    assert not sk.check(web([{"ts": t, "c": "🟡", "code": "W", "text": "Patoshi 特征挖矿奖励 被花费"}]))[0]
    assert not sk.check(web([{"ts": t, "c": "🔴", "code": "X", "text": "x"}]))[0]
    assert not sk.check(web([{"ts": t, "c": "🟡", "code": "CAL", "text": "FOMC"}]))[0]
    assert not sk.check(web(crypto=["b", "c", "d"]))[0]
    assert not sk.check(web(usdt=["u"]))[0]
    assert not sk.check(web(voices=["v"]))[0]
    assert not sk.check(web(price=102.0))[0]


def test_pending_forces_only_once(tmp_path, monkeypatch):
    ver = {"#22": {"verdict": "待定", "ts": 1}}
    setup(tmp_path, monkeypatch, base(), ver)
    assert not sk.check(web())[0]
    setup(tmp_path, monkeypatch, base(pending=["#22"]), ver)
    assert sk.check(web())[0]


def test_three_hour_cap(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch, base(ts=int(time.time()) - 3 * 3600))
    assert not sk.check(web())[0]
