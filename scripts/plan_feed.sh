#!/usr/bin/env bash
# Source this (". scripts/plan_feed.sh") before anything that reads PLAN_CONTEXT.
#
# Loads the latest plan from the private repo jojocatgod/btc-watch-plan:
#   - fetched over HTTPS with a read-only token (secret PLAN_FEED_TOKEN)
#   - stored there encrypted (plan.cms, OpenSSL CMS / AES-256), decrypted here with
#     the private key (secret PLAN_FEED_KEY)
#   - kept only in this process's memory: nothing is written to the repo, the
#     temp files are deleted at once, and every line is masked in the logs
# If either secret is missing or anything fails, the PLAN_CONTEXT secret stays in use.

# where the plan came from (no content), so the source can be checked from the repo
plan_feed_mark () {
  mkdir -p data/runs
  echo "$(date -u +%Y-%m-%dT%H:%MZ) $1" > data/runs/plan_source.txt
}

plan_feed_load () {
  if [ -z "${PLAN_FEED_TOKEN:-}" ] || [ -z "${PLAN_FEED_KEY:-}" ]; then
    echo "plan: PLAN_CONTEXT secret (plan feed not configured)"
    plan_feed_mark secret-unconfigured
    return 0
  fi
  local tmp plan
  tmp="$(mktemp -d)"
  chmod 700 "$tmp"
  if curl -fsS --max-time 20 \
       -H "Authorization: Bearer ${PLAN_FEED_TOKEN}" \
       -H "Accept: application/vnd.github.raw+json" \
       -H "X-GitHub-Api-Version: 2022-11-28" \
       "https://api.github.com/repos/jojocatgod/btc-watch-plan/contents/plan.cms" \
       -o "$tmp/plan.cms" 2>/dev/null; then
    (umask 077; printf '%s\n' "${PLAN_FEED_KEY}" > "$tmp/key.pem")
    plan="$(openssl cms -decrypt -inform PEM -in "$tmp/plan.cms" -inkey "$tmp/key.pem" 2>/dev/null)"
  fi
  rm -rf "$tmp"
  if [ -n "${plan:-}" ]; then
    while IFS= read -r line; do
      [ "${#line}" -ge 6 ] && echo "::add-mask::${line}"
    done <<< "$plan"
    export PLAN_CONTEXT="$plan"
    echo "plan: loaded from btc-watch-plan"
    plan_feed_mark feed
  else
    echo "plan: feed unavailable, using PLAN_CONTEXT secret"
    plan_feed_mark secret-fallback
  fi
}
plan_feed_load
