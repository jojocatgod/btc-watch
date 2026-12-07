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
recent = "\n".join(e.strip() for e in entries[-4:] if e.strip()) or "（尚无报告）"
if len(recent) > 6000:
    recent = recent[-6000:]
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

python3 scripts/post_report.py
