#!/usr/bin/env bash
# Commit the given paths and push to main, retrying when other bots pushed first.
#   bash scripts/commit_push.sh "<commit message>" <path>...
#
# - Only the listed paths are committed; any other tracked file the run touched
#   (e.g. data/runs/plan_source.txt) is auto-stashed during the rebase instead of
#   blocking it ("cannot pull with rebase: You have unstaged changes").
# - Missing paths are skipped, not fatal.
# - Concurrent writes to the shared logs (usage.jsonl, reports/*.md, verified.json) are merged
#   by the drivers in .gitattributes instead of failing the rebase.
# - Exits 1 (the workflow step turns red) if the commit never reaches the remote,
#   so a lost result can no longer hide behind a green run.
# Env (tests): PUSH_BRANCH (main), PUSH_TRIES (5), PUSH_SLEEP (7 seconds).
set -uo pipefail

msg="$1"; shift
branch="${PUSH_BRANCH:-main}"
tries="${PUSH_TRIES:-5}"
pause="${PUSH_SLEEP:-7}"

# merge drivers named in .gitattributes: append-only logs use git's built-in union;
# verified.json merges by key; plan_source.txt keeps the version being pushed
here="$(cd "$(dirname "$0")" && pwd)"
git config merge.jsondict.name "merge JSON objects by key"
git config merge.jsondict.driver "python3 '$here/merge_json.py' %O %A %B"
git config merge.takenew.name "keep the version being pushed"
git config merge.takenew.driver "cp %B %A"

git config user.name >/dev/null || git config user.name "btc-watch-bot"
git config user.email >/dev/null || git config user.email "btc-watch-bot@users.noreply.github.com"

for p in "$@"; do
  git add -A -- "$p" 2>/dev/null || true
done
if git diff --cached --quiet; then
  echo "no changes"
  exit 0
fi
git commit -q -m "$msg"

for i in $(seq 1 "$tries"); do
  if git pull --rebase --autostash -q origin "$branch" && git push -q origin "HEAD:$branch"; then
    echo "pushed: $msg (try $i)"
    exit 0
  fi
  git rebase --abort 2>/dev/null || true
  echo "push try $i/$tries failed" >&2
  [ "$i" -lt "$tries" ] && sleep "$pause"
done
echo "::error::push failed after $tries tries: $msg"
exit 1
