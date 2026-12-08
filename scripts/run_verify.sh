#!/usr/bin/env bash
# Immediate AI verification of a 🔴 alert; posts the result as a comment on the alert Issue.
set -uo pipefail
cd "$(dirname "$0")/.."
mkdir -p out data/reports
rm -f out/verify.md out/verdict.txt
export NOW_JST=$(TZ=Asia/Tokyo date "+%Y-%m-%d %H:%M (%a)")
. scripts/plan_feed.sh   # latest plan from the private repo (falls back to the PLAN_CONTEXT secret)
export PLAN="${PLAN_CONTEXT:-（未设置）}"
python3 - <<'PY'
import os
t = open("prompts/verify.md", encoding="utf-8").read()
def rd(p, d=""):
    try: return open(p, encoding="utf-8").read().strip()
    except FileNotFoundError: return d
for k, v in {"{{NOW_JST}}": os.environ["NOW_JST"], "{{ALERT}}": os.environ.get("ALERT_TEXT", ""),
             "{{URL}}": os.environ.get("ALERT_URL") or "（无）", "{{DIGEST}}": rd("data/digest.txt"),
             "{{CONTEXT}}": rd("data/context.md", "（无）"), "{{PLAN}}": os.environ["PLAN"]}.items():
    t = t.replace(k, v)
open("out/verify_prompt.txt", "w", encoding="utf-8").write(t)
PY
timeout 900 claude -p "$(cat out/verify_prompt.txt)" \
  --model "${MODEL_DEEP:-claude-opus-5-5}" --max-turns 40 \
  --allowedTools "Read,Write,WebSearch,WebFetch" --permission-mode acceptEdits \
  --output-format json > out/verify_stdout.txt 2> out/verify_stderr.txt
rc=$?
echo "claude rc=$rc"
mkdir -p data/runs
python3 scripts/usage.py out/verify_stdout.txt "${MODEL_DEEP:-claude-opus-5-5}" verify "$rc" 0 > /dev/null
python3 scripts/post_verify.py
