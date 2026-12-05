#!/usr/bin/env bash
# List the project's epics as "KEY<tab>STATUS<tab>SUMMARY", one per line.
#
# Exists purely to keep this cheap. The MCP JQL tool returns full epic
# descriptions no matter what field list you ask for, which can be over
# 100,000 characters. This returns two fields per epic.
#
# JQL: jira.epics_jql from .claude/bug-internal.json, or
#      project = <jira.project> AND issuetype = Epic ORDER BY key ASC

set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=jira-auth.sh
source "$here/jira-auth.sh"

project="$(python3 "$here/config.py" get jira.project)" || exit 3
jql="$(python3 "$here/config.py" get jira.epics_jql --default "project = $project AND issuetype = Epic ORDER BY key ASC")"

curl -sS --fail-with-body -u "$email:$token" \
  --get "$SITE/rest/api/3/search/jql" \
  --data-urlencode "jql=$jql" \
  --data-urlencode 'fields=summary,status' \
  --data-urlencode 'maxResults=100' \
| python3 -c '
import json, sys
for i in json.load(sys.stdin).get("issues", []):
    f = i["fields"]
    print("\t".join([i["key"], f["status"]["name"], f["summary"].strip()]))
'
