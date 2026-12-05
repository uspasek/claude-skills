#!/usr/bin/env bash
# Write <run folder>/media.json: the Jira media id of every image and GIF in the run
# folder, so render.py --post can show them inside the comment.
#
#   bash <skill>/scripts/media.sh KEY-209 <run folder>
#
# Run after attach.sh. No extra upload and no MCP call: the attachment's content URL
# redirects to api.media.atlassian.com/file/<media id>/..., which is the id an inline
# media node needs. A file attached more than once (a rerun) resolves to the newest.

set -euo pipefail

issue="${1:-}"
run="${2:-}"
if [[ -z "$issue" || ! -d "$run" ]]; then
  echo "usage: media.sh <ISSUE-KEY> <run folder>" >&2
  exit 2
fi

source "$(dirname "${BASH_SOURCE[0]}")/jira-auth.sh"

curl -sS --fail-with-body -u "$email:$token" "$SITE/rest/api/3/issue/$issue?fields=attachment" |
  python3 -c '
import json, os, sys
run = sys.argv[1]
newest = {}
for a in json.load(sys.stdin)["fields"]["attachment"]:
    if a["filename"].lower().endswith((".png", ".jpg", ".jpeg", ".gif")) and os.path.isfile(os.path.join(run, a["filename"])):
        if int(a["id"]) > int(newest.get(a["filename"], "0")):
            newest[a["filename"]] = a["id"]
for name, aid in sorted(newest.items()):
    print(aid, name)
' "$run" > "$run/.attachments"

status=0
{
  echo "{"
  first=1
  while read -r aid name; do
    loc=$(curl -sS -o /dev/null -D - -u "$email:$token" "$SITE/rest/api/3/attachment/content/$aid" |
          tr -d '\r' | sed -n 's|^[Ll]ocation: .*/file/\([0-9a-f-]*\)/.*|\1|p')
    if [[ -z "$loc" ]]; then
      echo "no media id for $name (attachment $aid)" >&2
      status=1
      continue
    fi
    [[ $first -eq 1 ]] || echo ","
    first=0
    printf '  "%s": {"id": "%s", "collection": ""}' "$name" "$loc"
  done < "$run/.attachments"
  echo
  echo "}"
} > "$run/media.json"
rm -f "$run/.attachments"

echo "media.json: $(grep -c '"id"' "$run/media.json") file(s)"
exit $status
