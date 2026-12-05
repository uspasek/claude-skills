#!/usr/bin/env bash
# Attach files to a Jira issue.
#
#   ./attach.sh ABC-40 ~/Downloads/recording.mov screenshot.png
#
# Credentials are never passed as arguments and never stored in the repo.
# See jira-auth.sh for how the token is found and what to do if it is missing.

set -euo pipefail

issue="${1:-}"
shift || true

if [[ -z "$issue" || $# -eq 0 ]]; then
  echo "usage: attach.sh <ISSUE-KEY> <file> [file...]" >&2
  exit 2
fi

# shellcheck source=jira-auth.sh
source "$(dirname "${BASH_SOURCE[0]}")/jira-auth.sh"

status=0
for f in "$@"; do
  if [[ ! -f "$f" ]]; then
    echo "missing: $f" >&2
    status=1
    continue
  fi
  size=$(stat -f%z "$f" 2>/dev/null || stat -c%s "$f")   # BSD, then GNU
  printf 'uploading %s (%s bytes) to %s ... ' "$(basename "$f")" "$size" "$issue"
  body=$(curl -sS --fail-with-body \
      -u "$email:$token" \
      -X POST \
      -H "X-Atlassian-Token: no-check" \
      -F "file=@$f" \
      "$SITE/rest/api/3/issue/$issue/attachments" 2>&1) || {
    echo "FAILED"
    echo "$body" >&2
    status=1
    continue
  }
  echo "ok"
done

exit $status
