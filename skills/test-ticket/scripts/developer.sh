#!/usr/bin/env bash
# Find the developer who worked a ticket, from its Jira changelog.
#
#   bash <skill>/scripts/developer.sh KEY-205
#
# First rule that yields a person wins:
#   1. whoever was assignee when the ticket last left the in-progress status
#   2. whoever last moved it to a ready-for-test status
#   3. whoever last moved it to the in-progress status
# Status names come from the config: developer.in_progress (default "In Progress")
# and developer.ready (default: every statuses[].match).
# The reporter is never used. Prints key: value lines.
# Exit 0 found, exit 5 no rule matched (ask the user, never guess).
#
# Jira credentials: see jira-auth.sh.

set -euo pipefail

key="${1:-}"
if [[ ! "$key" =~ ^[A-Za-z]+-[0-9]+$ ]]; then
  echo "usage: developer.sh <ISSUE-KEY>" >&2
  exit 2
fi

source "$(dirname "${BASH_SOURCE[0]}")/jira-auth.sh"

cfg="$(dirname "${BASH_SOURCE[0]}")/config.py"
export TT_IN_PROGRESS="$(python3 "$cfg" get developer.in_progress --default "In Progress")"
export TT_READY="$(python3 "$cfg" get developer.ready --default "$(python3 "$cfg" get statuses | python3 -c 'import json,sys; print(json.dumps([m for s in json.load(sys.stdin) for m in s["match"]]))')")"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

curl -sS --fail-with-body -u "$email:$token" \
  "$SITE/rest/api/3/issue/$key?fields=assignee,reporter,status" >"$tmp/issue.json"

# The changelog endpoint pages oldest-first.
start=0
while :; do
  curl -sS --fail-with-body -u "$email:$token" \
    "$SITE/rest/api/3/issue/$key/changelog?startAt=$start&maxResults=100" >"$tmp/page-$start.json"
  read -r last total <<<"$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["isLast"], d["total"])' "$tmp/page-$start.json")"
  [[ "$last" == "True" ]] && break
  start=$((start + 100))
  (( start >= total )) && break
done

python3 - "$tmp" <<'EOF'
import glob, json, os, sys

tmp = sys.argv[1]
IN_PROGRESS = os.environ["TT_IN_PROGRESS"]
READY = set(json.loads(os.environ["TT_READY"]))
issue = json.load(open(os.path.join(tmp, "issue.json")))["fields"]
histories = []
for p in sorted(glob.glob(os.path.join(tmp, "page-*.json")),
                key=lambda p: int(p.rsplit("-", 1)[1].split(".")[0])):
    histories += json.load(open(p))["values"]
histories.sort(key=lambda h: h["created"])

def person(name, acct):
    return {"name": name, "accountId": acct} if acct else None

# Assignee at creation: the "from" of the first assignee change, else today's.
assignee_changes = [i for h in histories for i in h["items"] if i.get("field") == "assignee"]
if assignee_changes:
    cur = person(assignee_changes[0].get("fromString"), assignee_changes[0].get("from"))
else:
    a = issue.get("assignee") or {}
    cur = person(a.get("displayName"), a.get("accountId"))

left_in_progress = to_ready = to_in_progress = None
for h in histories:
    before = cur  # assignee before this history's own changes apply
    for i in h["items"]:
        if i.get("field") == "status":
            author = person(h["author"]["displayName"], h["author"]["accountId"])
            if i.get("fromString") == IN_PROGRESS:
                left_in_progress = (before, h["created"])
            if i.get("toString") in READY:
                to_ready = (author, h["created"])
            if i.get("toString") == IN_PROGRESS:
                to_in_progress = (author, h["created"])
    for i in h["items"]:
        if i.get("field") == "assignee":
            cur = person(i.get("toString"), i.get("to"))

rules = [
    (f"assignee when it last left {IN_PROGRESS}", left_in_progress),
    ("moved it to a ready-for-test status", to_ready),
    (f"moved it to {IN_PROGRESS}", to_in_progress),
]
reporter = (issue.get("reporter") or {}).get("displayName", "-")
print(f"status: {issue['status']['name']}")
print(f"reporter: {reporter} (never used)")
for why, hit in rules:
    if hit and hit[0]:
        print(f"developer: {hit[0]['name']}")
        print(f"accountId: {hit[0]['accountId']}")
        print(f"rule: {why}, {hit[1]}")
        sys.exit(0)
print("developer: NOT FOUND (no rule matched; ask the user)")
sys.exit(5)
EOF
