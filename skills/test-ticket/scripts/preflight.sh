#!/usr/bin/env bash
# Everything the skill needs before the browser opens, in one call:
# the ticket (as plain text), the build proof, the old build (an env still without
# the fix), the developer, and the smoke cache.
#
#   bash <skill>/scripts/preflight.sh KEY-215 DEV
#
# The lookups run in parallel. Each block keeps its own script's exit code,
# printed as "<block>_exit: N", so nothing is hidden behind this wrapper.
# Env may be omitted: the ticket block is printed first so the env can be chosen,
# then run build-proof.sh on its own.

set -uo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
key="${1:-}"
env="$(printf '%s' "${2:-}" | tr '[:lower:]' '[:upper:]')"

if [[ ! "$key" =~ ^[A-Za-z]+-[0-9]+$ ]]; then
  echo "usage: preflight.sh <ISSUE-KEY> [DEV|QA|UAT]" >&2
  exit 2
fi

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

ticket() {
    source "$here/jira-auth.sh"
  curl -sS --fail-with-body -u "$email:$token" \
    "$SITE/rest/api/3/issue/$key?fields=summary,status,issuetype,description,comment,issuelinks,environment" \
    | python3 "$here/adf_text.py"
}

python3 "$here/config.py" check >/dev/null || { python3 "$here/config.py" check; exit 3; }

{ ticket >"$tmp/ticket" 2>&1; echo "ticket_exit: $?" >>"$tmp/ticket"; } &
{ bash "$here/developer.sh" "$key" >"$tmp/dev" 2>&1; echo "developer_exit: $?" >>"$tmp/dev"; } &
if [[ -n "$env" ]]; then
  { bash "$here/build-proof.sh" "$key" "$env" >"$tmp/build" 2>&1; echo "build_exit: $?" >>"$tmp/build"; } &
  # The other envs, nearest first down the ladder: one without the fix runs the old
  # build, where a bug's repro should still show the bug.
  # Ladder = envs in config order (e.g. DEV QA UAT): the ones after <ENV> first
  # (promotion runs downstream, so they are likelier to be older), then the ones before.
  read -ra ladder <<<"$(python3 "$here/config.py" envs)"
  after="" before=""; seen=0
  for e in "${ladder[@]}"; do
    if [[ "$e" == "$env" ]]; then seen=1; continue; fi
    if (( seen )); then after="$after $e"; else before="$e $before"; fi
  done
  others="$(echo $after $before)"
  for e in $others; do
    { bash "$here/build-proof.sh" "$key" "$e" >"$tmp/old-$e" 2>&1; } &
  done
fi
wait

echo "## ticket";    cat "$tmp/ticket"
echo; echo "## developer"; cat "$tmp/dev"
if [[ -n "$env" ]]; then
  echo; echo "## build"; cat "$tmp/build"

  echo; echo "## old build"
  old=""
  for e in $others; do
    if grep -q '^verdict: FIX_NOT_DEPLOYED' "$tmp/old-$e"; then
      old="$e $(sed -n 's/^deployed_sha: //p' "$tmp/old-$e" | cut -c1-9) (fix not on it)"
      break
    fi
  done
  if [[ -n "$old" ]]; then
    echo "old_build: $old"
  elif grep -q '^verdict: NO_FIX_PR' "$tmp/build"; then
    echo "old_build: none (no fix PR, so no old build to compare)"
  elif grep -q '^verdict: \(LOOKUP_FAILED\|NO_DEPLOY\)' "$tmp"/old-*; then
    echo "old_build: unknown (a lookup failed; rerun build-proof.sh $key <ENV> for: $others)"
  else
    all="$env $others"; all="${all% }"; echo "old_build: none (the fix is on every env: ${all// /, })"
  fi

  # Smoke cache: a PASS on this env in the last 60 minutes is reused.
  main="$(python3 "$here/config.py" main)"
  cache="$main/.local/test-runs/smoke-$env.txt"
  echo; echo "## smoke"
  if [[ -f "$cache" ]] && (( $(date +%s) - $(stat -f%m "$cache" 2>/dev/null || stat -c%Y "$cache") < 3600 )); then
    echo "smoke: cached $(cat "$cache")"
  else
    echo "smoke: needed (write 'PASS <time>' to $cache after it passes)"
  fi
fi
