# Resolves JIRA_EMAIL and JIRA_API_TOKEN. Sourced, not run.
# Sets: SITE, email, token. Exits non-zero with guidance if it cannot.

_cfg="$(dirname "${BASH_SOURCE[0]}")/config.py"
SITE="$(python3 "$_cfg" get jira.site)" || exit 3
KEYCHAIN_SERVICES=("${JIRA_KEYCHAIN_SERVICE:-}" "$(python3 "$_cfg" get jira.keychain_service --default jira-api-token)" "jira-api-token")

email="${JIRA_EMAIL:-}"
token="${JIRA_API_TOKEN:-}"

if [[ -z "$token" ]]; then
  for svc in "${KEYCHAIN_SERVICES[@]}"; do
    [[ -z "$svc" ]] && continue
    if [[ -n "$email" ]]; then
      token="$(security find-generic-password -s "$svc" -a "$email" -w 2>/dev/null || true)"
    else
      token="$(security find-generic-password -s "$svc" -w 2>/dev/null || true)"
      email="$(security find-generic-password -s "$svc" 2>/dev/null | sed -n 's/.*"acct"<blob>="\(.*\)"/\1/p' || true)"
    fi
    [[ -n "$token" ]] && break
  done
fi

if [[ -n "$token" && -z "$email" ]]; then
  echo "Found a token but no account on it. export JIRA_EMAIL=you@example.com" >&2
  exit 3
fi

if [[ -z "$token" ]]; then
  cat >&2 <<EOF
No Jira API token found. Tried keychain services: ${KEYCHAIN_SERVICES[*]}

First time on this machine:

1. Create a token at https://id.atlassian.com/manage-profile/security/api-tokens
2. Run this FIRST, before copying the token (copying overwrites the clipboard):

     read -rs TOKEN && security add-generic-password -U -s jira-api-token \\
       -a your.name@example.com -w "\$TOKEN"; unset TOKEN

   It waits silently. Now copy the token, paste it, press Enter. Nothing echoes.
3. Check it took (prints metadata, never the token):

     security find-generic-password -s jira-api-token

Already stored it under another name?  JIRA_KEYCHAIN_SERVICE=that-name
Not on macOS, or no keychain?          export JIRA_EMAIL and JIRA_API_TOKEN.
EOF
  exit 4
fi

# Two ways the stored value is wrong while looking fine, both seen in practice.
if [[ "$token" != ATAT* ]]; then
  echo "error: stored value is not an Atlassian token (they start ATAT). It begins \"$(printf '%s' "$token" | cut -c1-6)\", ${#token} chars. Re-store it." >&2
  exit 5
elif [[ ${#token} -eq 128 ]]; then
  echo "error: token is exactly 128 characters, the getpass() truncation length. Re-store it with the read -rs form." >&2
  exit 5
fi
