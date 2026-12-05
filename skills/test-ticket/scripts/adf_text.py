"""Print a Jira issue (REST JSON on stdin) as compact plain text.

Atlassian Document Format is flattened to lines; comments are kept newest-last,
each cut to 600 characters so a long thread cannot flood the context.
"""
import json
import sys


def text(node, out, prefix=""):
    if node is None:
        return
    t = node.get("type")
    if t == "text":
        out.append(node.get("text", ""))
        return
    if t == "hardBreak":
        out.append("\n")
        return
    if t == "mention":
        out.append(node.get("attrs", {}).get("text", "@?"))
        return
    if t in ("inlineCard", "blockCard"):
        out.append(node.get("attrs", {}).get("url", ""))
        return
    kids = node.get("content", [])
    if t == "listItem":
        out.append(prefix)
    if t in ("bulletList", "orderedList"):
        for i, k in enumerate(kids, 1):
            text(k, out, "- " if t == "bulletList" else f"{i}. ")
        return
    for k in kids:
        text(k, out, prefix)
    if t in ("paragraph", "heading", "listItem", "codeBlock", "panel", "tableRow"):
        out.append("\n")


def flat(doc):
    out = []
    text(doc, out)
    lines = [l.rstrip() for l in "".join(out).splitlines()]
    return "\n".join(l for l in lines if l.strip())


f = json.load(sys.stdin)["fields"]
print(f"summary: {f['summary']}")
print(f"type: {f['issuetype']['name']}")
print(f"status: {f['status']['name']}")
env = f.get("environment")
if env:
    print(f"environment: {flat(env) if isinstance(env, dict) else env}")
for link in f.get("issuelinks") or []:
    other = link.get("outwardIssue") or link.get("inwardIssue") or {}
    print(f"link: {link['type']['name']} {other.get('key')} ({other.get('fields', {}).get('status', {}).get('name', '?')})")
print("description:")
print(flat(f.get("description")) or "(empty)")
comments = (f.get("comment") or {}).get("comments", [])
print(f"comments: {len(comments)}")
for c in comments:
    body = flat(c.get("body"))
    if len(body) > 600:
        body = body[:600] + " [...]"
    print(f"--- {c['author']['displayName']}, {c['created'][:16]}")
    print(body)
