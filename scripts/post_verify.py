#!/usr/bin/env python3
"""Post the AI verification as a comment on the alert Issue, and log it."""
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from personal import personal_re  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JST = timezone(timedelta(hours=9))
PERSONAL_RE = personal_re()


def read(p):
    try:
        return open(os.path.join(ROOT, p), encoding="utf-8").read().strip()
    except FileNotFoundError:
        return ""


def gh(method, path, data):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}{path}", method=method,
        data=json.dumps(data).encode(),
        headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                 "Accept": "application/vnd.github+json", "User-Agent": "btc-watch"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode() or "{}")


def main():
    issue = os.environ.get("ALERT_ISSUE", "").strip()
    verdict = read("out/verdict.txt").lower()
    body = read("out/verify.md")
    if body.startswith("```"):
        body = body.strip("`").split("\n", 1)[-1]
    now = datetime.now(JST)
    if not body or re.search(PERSONAL_RE, body):
        body = ("## 🔍 核实结果：暂时没有完成\n\nAI 核实没有产生可用的结果"
                + ("（内容含个人信息，已丢弃）" if body else "") + "。下一次 :33 的 AI 巡检会继续判断。")
        verdict = "待定"
    tag = {"排除": "🟢 已排除", "待定": "🟡 待定", "属实": "🔴 属实"}.get(verdict, "🟡 待定")
    body += f"\n\n<sub>btc-watch 自动核实 · {now:%Y-%m-%d %H:%M} 东京时间 · 判定：{tag}</sub>\n"
    if issue and os.environ.get("GITHUB_TOKEN"):
        gh("POST", f"/issues/{issue}/comments", {"body": body})
        if verdict == "排除":
            try:
                gh("POST", f"/issues/{issue}/labels", {"labels": ["已排除"]})
            except Exception as e:  # noqa: BLE001
                print("label failed", e, file=sys.stderr)
    m = re.search(r"/tx/([0-9a-f]{64})", os.environ.get("ALERT_URL", ""))
    keys = ([m.group(1)] if m else []) + ([f"#{issue}"] if issue else [])
    if keys:
        vp = os.path.join(ROOT, "data", "verified.json")
        try:
            ver = json.load(open(vp, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            ver = {}
        concl = re.search(r"核实结果：(.+)", body)
        for k in keys:
            ver[k] = {"verdict": verdict if verdict in ("排除", "待定", "属实") else "待定", "issue": issue,
                      "ts": int(now.timestamp()), "note": (concl.group(1).strip() if concl else "")[:120]}
        with open(vp, "w", encoding="utf-8") as f:
            json.dump(ver, f, ensure_ascii=False, indent=1)
    with open(os.path.join(ROOT, "data", "reports", f"{now:%Y-%m-%d}.md"), "a", encoding="utf-8") as f:
        f.write(f"\n## {now:%H:%M} · verify #{issue} · {tag}\n\n{body}\n")
    print(body)


if __name__ == "__main__":
    main()
