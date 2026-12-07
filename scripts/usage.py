#!/usr/bin/env python3
"""Read Claude Code's --output-format json result; print one runs.jsonl line and append
token usage to data/runs/usage.jsonl (committed, so cost can be reviewed over time)."""
import json
import os
import sys
import time

path, model, mode, rc, dur = sys.argv[1:6]
try:
    j = json.load(open(path, encoding="utf-8"))
except Exception:  # noqa: BLE001
    j = {}
u = j.get("usage") or {}
row = {"model": model, "mode": mode, "rc": int(rc), "seconds": int(dur) or round((j.get("duration_ms") or 0) / 1000),
       "turns": j.get("num_turns"), "in": u.get("input_tokens"), "cache_w": u.get("cache_creation_input_tokens"),
       "cache_r": u.get("cache_read_input_tokens"), "out": u.get("output_tokens"),
       "usd_equiv": j.get("total_cost_usd")}
print(json.dumps(row))
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.makedirs(os.path.join(root, "data", "runs"), exist_ok=True)
with open(os.path.join(root, "data", "runs", "usage.jsonl"), "a", encoding="utf-8") as f:
    f.write(json.dumps(dict(row, ts=int(time.time()))) + "\n")
