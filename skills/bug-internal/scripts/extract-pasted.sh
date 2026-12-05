#!/usr/bin/env bash
# Pull images pasted into the current Claude Code session back out to real files.
#
# Images pasted into chat never land on disk, so there is no path to hand to
# attach.sh. They are in the session transcript as base64. This digs them out.
#
# Usage: extract-pasted.sh <output-dir> [session-id]
# Without a session id it uses the most recently modified transcript for this
# project, which is the running session in all normal cases.
set -euo pipefail

OUT="${1:?usage: extract-pasted.sh <output-dir> [session-id]}"
SESSION="${2:-}"

PROJ_DIR="$HOME/.claude/projects/$(pwd | tr '/' '-')"
[ -d "$PROJ_DIR" ] || { echo "no transcript dir for this project: $PROJ_DIR" >&2; exit 1; }

if [ -n "$SESSION" ]; then
  TRANSCRIPT="$PROJ_DIR/$SESSION.jsonl"
else
  TRANSCRIPT=$(ls -t "$PROJ_DIR"/*.jsonl 2>/dev/null | head -1)
fi
[ -f "$TRANSCRIPT" ] || { echo "transcript not found: $TRANSCRIPT" >&2; exit 1; }

mkdir -p "$OUT"
echo "reading $TRANSCRIPT" >&2

TRANSCRIPT="$TRANSCRIPT" OUT="$OUT" python3 - <<'PY'
import base64, json, os

transcript, out = os.environ["TRANSCRIPT"], os.environ["OUT"]
found = []


def walk(node):
    if isinstance(node, dict):
        src = node.get("source")
        if node.get("type") == "image" and isinstance(src, dict) and src.get("data"):
            found.append((src.get("media_type", "image/png"), src["data"]))
        for value in node.values():
            walk(value)
    elif isinstance(node, list):
        for value in node:
            walk(value)


with open(transcript) as fh:
    for line in fh:
        try:
            walk(json.loads(line))
        except Exception:
            pass

if not found:
    raise SystemExit("no pasted images in this transcript")

for i, (media_type, data) in enumerate(found):
    ext = media_type.split("/")[-1].replace("jpeg", "jpg")
    path = os.path.join(out, f"pasted_{i}.{ext}")
    with open(path, "wb") as fh:
        fh.write(base64.b64decode(data))
    print(f"{path}  {media_type}  {os.path.getsize(path)} bytes")
PY

echo >&2
echo "Read each file before using it. They are in paste order across the whole" >&2
echo "session, so it will include images from earlier turns. Rename to something" >&2
echo "meaningful before attaching." >&2
