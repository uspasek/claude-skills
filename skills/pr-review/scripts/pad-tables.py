"""Hand-pad every Markdown table in a file to its column max-width, in place.

Usage: python3 -I pad-tables.py <file.md>
"""
import sys

path = sys.argv[1]
lines = open(path).read().split("\n")


def is_divider(cells):
    return all(c and set(c) <= set("-:") for c in cells)


i = 0
while i < len(lines):
    if not lines[i].startswith("|"):
        i += 1
        continue
    start = i
    while i < len(lines) and lines[i].startswith("|"):
        i += 1
    block = range(start, i)
    rows = [[c.strip() for c in lines[j].strip().strip("|").split("|")] for j in block]
    widths = [
        max(len(r[c]) for r in rows if c < len(r) and not is_divider(r))
        for c in range(len(rows[0]))
    ]
    for j, r in zip(block, rows):
        if is_divider(r):
            lines[j] = "| " + " | ".join("-" * w for w in widths) + " |"
        else:
            lines[j] = "| " + " | ".join(c.ljust(w) for c, w in zip(r, widths)) + " |"

open(path, "w").write("\n".join(lines))
