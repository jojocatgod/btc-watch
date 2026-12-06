#!/usr/bin/env python3
"""Open a sample 🔴 alert Issue (label: test) so the email format can be checked."""
import json
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import collector  # noqa: E402

web = json.load(open(os.path.join(ROOT, "data", "web.json"), encoding="utf-8"))
digest = open(os.path.join(ROOT, "data", "digest.txt"), encoding="utf-8").read()
jst = datetime.now(collector.JST)
samples = [
    ("🔴", "跌破 38,500（A 区限价单）", "X", None),
    ("🔴", "Patoshi 特征挖矿奖励（疑似中本聪） 被花费：50.00 BTC（2009 年，来源区块 #9,214）于区块 #979,100",
     "W", "https://mempool.space/"),
]
which = sys.argv[1] if len(sys.argv) > 1 else "X"
for color, text, code, url in samples:
    if code != which:
        continue
    title, body = collector.alert_issue(color, text, code, url, web, digest, jst)
    n = collector.open_issue("【预览】" + title, body, labels=("test",))
    print("opened", n, title)
