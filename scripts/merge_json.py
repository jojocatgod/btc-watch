#!/usr/bin/env python3
"""Git merge driver for JSON objects keyed by id (data/verified.json).

usage (set up by commit_push.sh): merge_json.py %O %A %B
Writes the merge of ours (%A) and theirs (%B) into %A: keys from both sides are kept;
a key changed on both sides keeps the entry with the larger "ts". Exit 0 = merged."""
import json
import sys


def load(p):
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001 - empty / missing / broken side counts as {}
        return {}


def ts(v):
    return (v or {}).get("ts", 0) if isinstance(v, dict) else 0


def merge(base, ours, theirs):
    out = dict(ours)
    for k, v in theirs.items():
        if k not in out or out[k] == base.get(k) or ts(v) > ts(out[k]):
            out[k] = v
    for k in base:  # removed on one side and untouched on the other -> removed
        if k in out and ((k not in ours and theirs.get(k) == base[k]) or (k not in theirs and ours.get(k) == base[k])):
            del out[k]
    return out


def main():
    o, a, b = sys.argv[1:4]
    out = merge(load(o), load(a), load(b))
    with open(a, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
