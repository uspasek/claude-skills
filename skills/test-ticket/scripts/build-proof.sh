#!/usr/bin/env bash
# Prove which build an environment is running and whether it carries a ticket's fix.
#
#   bash <skill>/scripts/build-proof.sh KEY-215 DEV
#
# Strategy "ci-deploy-job" (the only one so far): the env runs the head commit of the
# newest push run of ci.workflow on envs.<ENV>.branch whose envs.<ENV>.deploy_job
# succeeded. Repo, workflow, branch, deploy job and suite job all come from the config.
#
# Reads GitHub only (gh, authenticated as you). Prints key: value lines.
# Exit 0  every merged fix PR is in the deployed commit
# Exit 3  a fix PR is not deployed yet, or still open, or no deploy found
# Exit 4  no fix PR found for the ticket (nothing to prove against)
# Exit 5  a GitHub lookup failed; nothing was concluded, rerun it

set -euo pipefail

cfg="$(dirname "${BASH_SOURCE[0]}")/config.py"
key="${1:-}"
env="$(printf '%s' "${2:-}" | tr '[:lower:]' '[:upper:]')"

if [[ ! "$key" =~ ^[A-Za-z]+-[0-9]+$ || -z "$env" ]]; then
  echo "usage: build-proof.sh <ISSUE-KEY> <$(python3 "$cfg" envs | tr ' ' '|')>" >&2
  exit 2
fi

REPO="$(python3 "$cfg" get repo)" || exit 5
WORKFLOW="$(python3 "$cfg" get ci.workflow)" || exit 5
suite_job="$(python3 "$cfg" get ci.suite_job --default test)"
strategy="$(python3 "$cfg" get build_proof.strategy --default ci-deploy-job)"
if [[ "$strategy" != "ci-deploy-job" ]]; then
  echo "verdict: LOOKUP_FAILED (build_proof.strategy '$strategy' is not supported yet)"
  exit 5
fi
branch="$(python3 "$cfg" get "envs.$env.branch" 2>/dev/null)" \
  || { echo "env must be one of: $(python3 "$cfg" envs) (got $env)" >&2; exit 2; }
deploy_job="$(python3 "$cfg" get "envs.$env.deploy_job")" || exit 5

echo "env: $env"
echo "branch: $branch"

# Newest push run on the branch whose deploy job succeeded. A re-run job is
# listed once per attempt; `last` keeps the latest attempt.
#
# A lookup that fails, or comes back without the deploy job at all, is retried
# once and then stops the check (exit 5). Skipping it would fall through to an
# older deploy and report a deployed fix as not deployed.
deployed_sha=""
view_q="
    [.headSha, .url, .status,
     ([.jobs[] | select(.name == \"$deploy_job\") | \"\(.conclusion)|\(.completedAt)\"] | last // \"none|\"),
     ([.jobs[] | select(.name == \"$suite_job\") | .conclusion] | last // \"none\")]
    | join(\" \")"
view_run() {
  local out
  out=$(gh run view -R "$REPO" "$1" --json headSha,url,status,jobs -q "$view_q") || return 1
  read -r _ _ st d _ <<<"$out"
  # A run still going may not list its deploy job yet (reusable workflows add jobs
  # as they start): it has not deployed, so it is skipped, not a failed lookup.
  if [[ "${d%%|*}" == "none" && "$st" != "completed" ]]; then printf 'skip'; return 0; fi
  [[ "${d%%|*}" != "none" ]] || return 1
  printf '%s' "$out"
}
run_ids=$(gh run list -R "$REPO" --workflow "$WORKFLOW" --branch "$branch" --event push \
            --limit 20 --json databaseId -q '.[].databaseId') \
  || { echo "verdict: LOOKUP_FAILED (gh run list failed; rerun the check)"; exit 5; }
for id in $run_ids; do
  line=$(view_run "$id") || { sleep 3; line=$(view_run "$id"); } \
    || { echo "verdict: LOOKUP_FAILED (run $id: lookup failed or has no '$deploy_job' job, twice; rerun the check)"; exit 5; }
  [[ "$line" == "skip" ]] && continue
  read -r sha url _ deploy suite <<<"$line"
  if [[ "${deploy%%|*}" == "success" ]]; then
    deployed_sha="$sha"
    echo "deployed_sha: $sha"
    echo "deployed_at: ${deploy#*|}"
    echo "ci_run: $url"
    # Empty conclusion = suite still running on that commit.
    echo "ci_suite: ${suite:-in_progress}"
    break
  fi
done

if [[ -z "$deployed_sha" ]]; then
  echo "verdict: NO_DEPLOY (no successful '$deploy_job' in the last 20 $branch runs)"
  exit 3
fi

# Fix PRs: the key in the title, e.g. "fix(KEY-nnn)", or the branch, "bugfix/KEY-nnn/...".
# Searching the body as well would pull in promotion and patch PRs that only
# list the ticket.
num="${key#*-}"; proj="${key%-*}"
pattern="(?i)${proj}-${num}([^0-9]|$)"
prs=$(gh pr list -R "$REPO" --state all --search "$key" --limit 30 \
        --json number,title,headRefName,state,mergeCommit \
        -q "[.[] | select((.title | test(\"$pattern\")) or (.headRefName | test(\"$pattern\")))]
            | .[] | \"\(.number) \(.state) \(.mergeCommit.oid // \"-\")\"")

if [[ -z "$prs" ]]; then
  echo "fix_prs: none found for $key"
  echo "verdict: NO_FIX_PR"
  exit 4
fi

status=0
while read -r n state merge; do
  if [[ "$state" != "MERGED" ]]; then
    echo "fix_pr: #$n $state (not merged)"
    status=3
    continue
  fi
  # ahead/identical: the deployed commit has the merge in its history.
  rel=$(gh api "repos/$REPO/compare/$merge...$deployed_sha" -q .status)
  if [[ "$rel" == "ahead" || "$rel" == "identical" ]]; then
    echo "fix_pr: #$n merged ${merge:0:7}, contained"
  else
    echo "fix_pr: #$n merged ${merge:0:7}, NOT contained ($rel)"
    status=3
  fi
done <<<"$prs"

if [[ $status -eq 0 ]]; then
  echo "verdict: FIX_DEPLOYED"
else
  echo "verdict: FIX_NOT_DEPLOYED"
fi
exit $status
