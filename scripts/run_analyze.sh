#!/usr/bin/env bash
# Hourly AI analysis. Builds the prompt, runs Claude Code headless, then hands
# the result to post_report.py (log + optional Issue -> email).
set -uo pipefail

cd "$(dirname "$0")/.."
mkdir -p out data/runs data/reports
rm -f out/kind.txt out/report.md out/context.md out/card.json

MODEL_FAST="${MODEL_FAST:-claude-sonnet-5-5}"
MODEL_DEEP="${MODEL_DEEP:-claude-opus-5-5}"
REQ_MODE="${MODE_INPUT:-auto}"

JST_HOUR=$(TZ=Asia/Tokyo date +%H)
NOW_JST=$(TZ=Asia/Tokyo date "+%Y-%m-%d %H:%M (%a)")

if [ "$REQ_MODE" = "auto" ]; then
  if [ "$JST_HOUR" = "08" ]; then MODE=daily; else MODE=hourly; fi
else
  MODE="$REQ_MODE"
fi

. scripts/plan_feed.sh   # latest plan from the private repo (falls back to the PLAN_CONTEXT secret)
PLAN="${PLAN_CONTEXT:-}"
if [ -z "$PLAN" ]; then
  PLAN="（未设置 PLAN_CONTEXT 密钥：无法取得用户持仓与计划。请照常分析市场，持仓相关栏位写「未设置」。）"
fi

build_prompt () {
  python3 - "$1" <<'PY'
import os, sys
mode = sys.argv[1]
t = open("prompts/analyze.md", encoding="utf-8").read()
t = t.replace("{{NOW_JST}}", os.environ["NOW_JST"]).replace("{{MODE}}", mode)
t = t.replace("{{PLAN}}", os.environ["PLAN"])
# inline the compact digest so the model spends no tool calls on it
try:
    digest = open(os.environ.get("DIGEST_FILE", "data/digest.txt"), encoding="utf-8").read().strip()
except FileNotFoundError:
    digest = "（digest.txt 不存在）"
# recent report log: last 4 entries from today/yesterday, already redacted
import glob, re
logs = sorted(glob.glob("data/reports/*.md"))[-2:]
text = "".join(open(p, encoding="utf-8").read() for p in logs)
entries = re.split(r"\n(?=## \d\d:\d\d )", text)
entries = [e.strip() for e in entries if re.match(r"## \d\d:\d\d ", e.strip())]
# keep only the mode's own sections of the instructions (daily-only rules/templates are skipped hourly)
keep, drop = ("DAILY", "NOTDAILY") if mode == "daily" else ("NOTDAILY", "DAILY")
t = re.sub(r"<!--%s-->.*?<!--/%s-->\n*" % (drop, drop), "", t, flags=re.S)
t = re.sub(r"<!--/?%s-->\n" % keep, "", t)
if mode == "daily":
    recent = "\n".join(entries[-4:]) or "（尚无报告）"
    recent = recent[-6000:]
else:
    # compact history: latest full report + earlier cards + news already reported (24h)
    import json, time
    parts = [entries[-1][-2500:]] if entries else ["（尚无报告）"]
    try:
        feed = json.load(open("data/feed.json", encoding="utf-8"))
    except Exception:
        feed = {}
    cards = []
    for r in feed.get("reports", [])[1:6]:
        cells = "；".join(f"{c.get('k')}:{c.get('v')}" for c in r.get("cells", []))
        cards.append(f"{r.get('date')} {r.get('time')} {r.get('kind')} 重要程度{r.get('level')}（{r.get('why', '')}）{cells}")
    if cards:
        parts.append("之前的卡片：\n" + "\n".join(cards))
    cut = time.time() - 86400
    seen = [f"[{k[:-5]}] {n.get('text', '')[:80]}" for k in ("usdt_news", "crypto_news", "old_news", "flow_news", "voices_news")
            for n in feed.get(k, []) if (n.get("ts") or 0) >= cut]
    if seen:
        parts.append("24 小时内已报告过的新闻：\n" + "\n".join(seen[:20]))
    recent = "\n\n".join(parts)
try:
    context = open("data/context.md", encoding="utf-8").read().strip()
except FileNotFoundError:
    context = "（背景文件不存在）"
t = t.replace("{{DIGEST}}", digest).replace("{{RECENT}}", recent).replace("{{CONTEXT}}", context)
open("out/prompt.txt", "w", encoding="utf-8").write(t)
PY
}

run_claude () {
  local model="$1" mode="$2"
  build_prompt "$mode"
  local start=$(date +%s)
  timeout 1200 claude -p "$(cat out/prompt.txt)" \
    --model "$model" \
    --max-turns 60 \
    --permission-mode acceptEdits \
    --allowedTools "Read,Write,WebSearch,WebFetch" \
    --output-format json \
    > "out/stdout_${mode}.txt" 2> "out/stderr_${mode}.txt"
  local rc=$?
  local dur=$(( $(date +%s) - start ))
  python3 scripts/usage.py "out/stdout_${mode}.txt" "$model" "$mode" "$rc" "$dur" >> out/runs.jsonl
  return $rc
}

# Fresh data snapshot just before the analysis (does not touch the repo's data/ files,
# and does not open alert issues - the collect workflow owns those).
FRESH=/tmp/btcwatch_fresh
mkdir -p "$FRESH"
cp data/state.json "$FRESH/" 2>/dev/null || true
if BTCWATCH_DATA_DIR="$FRESH" BTCWATCH_NO_ALERTS=1 python3 collector.py > out/fresh_collect.txt 2>&1; then
  DIGEST_FILE="$FRESH/digest.txt"
else
  DIGEST_FILE="data/digest.txt"
fi
export NOW_JST PLAN DIGEST_FILE

# Nothing changed since the last AI run? Then skip the model this hour (at most 3 h in a row).
WEBF="$FRESH/web.json"; [ -s "$WEBF" ] || WEBF="data/web.json"
if [ "$MODE" = "hourly" ] && [ "$REQ_MODE" = "auto" ]; then
  if WHY=$(python3 scripts/skip_check.py check "$WEBF"); then
    echo "skip: $WHY"
    python3 scripts/skip_check.py note "$WHY"
    python3 -c 'import json,sys,time; print(json.dumps({"model":"skip","mode":"hourly","rc":0,"seconds":0,"turns":0,"in":0,"cache_w":0,"cache_r":0,"out":0,"usd_equiv":0,"ts":int(time.time()),"why":sys.argv[1]},ensure_ascii=False))' "$WHY" >> data/runs/usage.jsonl
    exit 0
  fi
  echo "run: $WHY"
fi

if [ "$MODE" = "daily" ]; then
  run_claude "$MODEL_DEEP" daily
else
  run_claude "$MODEL_FAST" "$MODE"
  # Escalate: if the fast model judged this an action report, re-check with the deep model.
  if [ "$MODE" = "hourly" ] && [ -f out/kind.txt ] && grep -qi "action" out/kind.txt; then
    cp out/report.md out/report_fast.md 2>/dev/null || true
    cp out/card.json out/card_fast.json 2>/dev/null || true
    rm -f out/kind.txt out/report.md out/context.md out/card.json
    run_claude "$MODEL_DEEP" review
    # fall back to the fast model's report if the review produced nothing
    if [ ! -s out/report.md ] && [ -s out/report_fast.md ]; then
      cp out/report_fast.md out/report.md
      cp out/card_fast.json out/card.json 2>/dev/null || true
      echo "action" > out/kind.txt
    fi
  fi
fi

[ -s out/report.md ] && python3 scripts/skip_check.py mark "$WEBF"
python3 scripts/post_report.py
