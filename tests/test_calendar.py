import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from datetime import datetime
import collector as c

CAL = [{"t": "2026-12-10T04:00+09:00", "kind": "FOMC", "name": "FOMC", "note": ""},
       {"t": "2026-12-10T22:30+09:00", "kind": "CPI", "name": "CPI", "note": ""},
       {"t": "bad", "kind": "X", "name": "X"}]
T = int(datetime.fromisoformat("2026-12-10T04:00+09:00").timestamp())


def test_upcoming_sorted_and_drops_old():
    assert [x["kind"] for x in c.calendar_upcoming(CAL, T - 86400 * 5)] == ["FOMC", "CPI"]
    assert [x["kind"] for x in c.calendar_upcoming(CAL, T + 7 * 3600)] == ["CPI"]


def test_reminder_windows():
    cal = c.calendar_upcoming(CAL, T - 30 * 3600)
    assert c.calendar_reminders(cal, T - 30 * 3600) == []
    r = c.calendar_reminders(cal, T - 10 * 3600)
    assert len(r) == 1 and r[0][0].endswith("_86400") and "12/10 04:00" in r[0][1]
    r = c.calendar_reminders(cal, T - 1800)
    assert [k for k, _ in r] == [f"cal_{T}_3600", f"cal_{T + 66600}_86400"]


def test_config_calendar_parses():
    cal = c.calendar_upcoming(c.CFG["calendar"], 0)
    assert len(cal) == len(c.CFG["calendar"]) and all(x["kind"] in ("FOMC", "CPI", "NFP", "BOJ") for x in cal)
