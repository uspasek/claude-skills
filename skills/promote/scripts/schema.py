"""Schema diff and classification: which database changes are CRITICAL for a data team.

`diff` (pure) compares two snapshots; `build_snapshot` and `section` build real local
Postgres schemas and assemble the report section; `static_scan` reads the migration files
changed in a commit range for destructive statements and confirmed column renames;
`roll_forward_only` checks a migration file for a "cannot be rolled back" marker (None when
no marker is configured: not checked).

Snapshot shape (views holds materialized views too; a view column is always nullable with no default):
    {"tables": {name: {"columns": {col: {"type", "nullable": bool, "default": str | None}}}},
     "views": {name: {"definition": str, "columns": {col: {"type", "nullable", "default"}}}},
     "checks": {"table.constraint": definition}, "enums": {name: [values]}}

    rows = schema.diff(before, after, scan["renames"])

    python3 schema.py <base_sha> <source_sha>     # the data_model section as JSON
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

import gitutil

LEVEL_RANK = {"CRITICAL": 0, "WARNING": 1, "OK": 2}


def _row(level, kind, table, column="", before="", after=""):
    return {"level": level, "kind": kind, "table": table, "column": column,
            "before": before, "after": after}


def _column_rows(table, name, old, new, rows):
    """Type, nullability and default changes of one column (`old` and `new` are its two sides)."""
    if old.get("type", "") != new.get("type", ""):
        rows.append(_row("CRITICAL", "column_type_changed", table, name,
                         old.get("type", ""), new.get("type", "")))
    if old.get("nullable", True) and not new.get("nullable", True):
        rows.append(_row("WARNING", "column_not_null", table, name))
    elif not old.get("nullable", True) and new.get("nullable", True):
        rows.append(_row("OK", "column_nullable", table, name))
    if old.get("default") is not None and new.get("default") is None:
        rows.append(_row("WARNING", "column_default_removed", table, name))


def _table_rows(table, old_cols, new_cols, renames, rows):
    removed = sorted(set(old_cols) - set(new_cols))
    added = sorted(set(new_cols) - set(old_cols))
    for name in sorted(set(old_cols) & set(new_cols)):
        _column_rows(table, name, old_cols[name], new_cols[name], rows)
    for old in removed:
        new = next((n for n in added if (table, old, n) in renames
                    and old_cols[old].get("type", "") == new_cols[n].get("type", "")), None)
        if new is None:
            rows.append(_row("CRITICAL", "column_removed", table, old))
            continue
        added.remove(new)
        rows.append(_row("CRITICAL", "column_renamed", table, old, old, new))
        _column_rows(table, new, old_cols[old], new_cols[new], rows)
    for name in added:
        rows.append(_row("OK", "column_added", table, name))


def _only_new_columns(definition, table, columns, new_cols):
    """True when the columns a check names (whole words) are all columns added in this diff.

    Such a rule arrives with its column, so it constrains no existing data.
    """
    named = {c for c in columns if re.search(r"(?<!\w)%s(?!\w)" % re.escape(c), definition)}
    return bool(named) and all((table, c) in new_cols for c in named)


def diff(before, after, renames):
    """Classified changes between two snapshots, CRITICAL first, then by table and column."""
    rows = []
    bt, at = before.get("tables", {}), after.get("tables", {})
    for t in bt.keys() - at.keys():
        rows.append(_row("CRITICAL", "table_removed", t))
    for t in at.keys() - bt.keys():
        rows.append(_row("OK", "table_added", t))
    for t in bt.keys() & at.keys():
        _table_rows(t, bt[t].get("columns", {}), at[t].get("columns", {}), renames, rows)

    bv, av = before.get("views", {}), after.get("views", {})
    for v in bv.keys() - av.keys():
        rows.append(_row("CRITICAL", "view_removed", v))
    for v in av.keys() - bv.keys():
        rows.append(_row("OK", "view_added", v))
    for v in bv.keys() & av.keys():  # a view's columns are what a reader selects: same rules as a table
        column_rows = []
        _table_rows(v, bv[v].get("columns", {}), av[v].get("columns", {}), renames, column_rows)
        rows += column_rows
        if not column_rows and bv[v].get("definition") != av[v].get("definition"):
            rows.append(_row("WARNING", "view_changed", v))  # same columns and types, new definition

    gone_or_new = bt.keys() ^ at.keys()
    new_cols = {(r["table"], r["column"]) for r in rows if r["kind"] == "column_added"}
    bc, ac = before.get("checks", {}), after.get("checks", {})
    for key in bc.keys() | ac.keys():
        table, _, name = key.partition(".")
        old, new = bc.get(key), ac.get(key)
        if table in gone_or_new or old == new:
            continue
        if old is None:
            if not _only_new_columns(new, table, at.get(table, {}).get("columns", {}), new_cols):
                rows.append(_row("WARNING", "check_added", table, name, "", new))
        elif new is None:
            rows.append(_row("OK", "check_removed", table, name, old, ""))
        else:
            rows.append(_row("WARNING", "check_changed", table, name, old, new))

    be, ae = before.get("enums", {}), after.get("enums", {})
    for e in be.keys() | ae.keys():
        if be.get(e) != ae.get(e):
            rows.append(_row("WARNING", "enum_changed", e, "",
                             ",".join(be.get(e, [])), ",".join(ae.get(e, []))))

    rows.sort(key=lambda r: (LEVEL_RANK[r["level"]], r["table"], r["column"], r["kind"],
                             r["before"], r["after"]))
    return rows


# ---------------------------------------------------------------- static scan of migrations

_IDENT = re.compile(r"""[\s(]*(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?(?:(?:ColumnDef|Column)::new(?:_with_type)?\(\s*)?
    (?:Alias::new\(\s*"(?P<alias>[^"]+)"\s*(?:\.\w+\(\)\s*)?\)
      |\\?"(?P<dq>[^"\\]+)\\?"
      |`(?P<bt>[^`]+)`
      |'(?P<sq>[^']+)'
      |(?P<path>[A-Za-z_]\w*)::(?P<var>[A-Za-z_]\w*)(?!\w)(?!\s*(?:\(|::))
      |(?P<bare>[A-Za-z_]\w*)(?!\w)(?!\s*(?:\(|::)))""", re.I | re.X)
_TABLE_CTX = re.compile(r"\.table\(|ALTER\s+(?:TABLE|(?:MATERIALIZED\s+)?VIEW)\s+(?:ONLY\s+)?", re.I)
_TYPE_AFTER = re.compile(r"\s+(?:SET\s+DATA\s+)?TYPE\b", re.I)
_TYPE_ANYWHERE = re.compile(r"[^;]{0,120}?\bTYPE\b", re.I)
_COMMA = re.compile(r"\s*,\s*")
_TO = re.compile(r"\s+TO\s+", re.I)

# (kind, keyword regex, how the identifiers are read)
_KEYWORDS = [
    ("rename_column", r"rename_column\s*\(", "rename_code"),
    ("rename_column", r"RENAME\s+COLUMN\b", "rename_sql"),
    ("drop_column", r"drop_column\s*\(", "column"),
    ("drop_column", r"DROP\s+COLUMN\b", "column"),
    ("modify_column", r"modify_column\s*\(", "column"),
    ("alter_column_type", r"ALTER\s+COLUMN\b", "alter_type"),
    ("drop_table", r"drop_table\b", "drop_table_code"),
    ("drop_table", r"Table::drop\s*\(\s*\)", "drop_table_code"),
    ("drop_table", r"DROP\s+TABLE\b", "drop_sql"),
    ("rename_table", r"rename_table\s*\(", "rename_table_code"),
    ("rename_table", r"Table::rename\s*\(\s*\)", "rename_table_code"),
    ("alter_table", r"ALTER\s+TABLE\b", "alter_table_sql"),
    ("alter_view", r"ALTER\s+(?:MATERIALIZED\s+)?VIEW\b", "alter_view_sql"),
    ("drop_view", r"drop_view\b", "drop_view_code"),
    ("drop_view", r"View::drop\s*\(\s*\)", "drop_view_code"),
    ("drop_view", r"DROP\s+(?:MATERIALIZED\s+)?VIEW\b", "drop_sql"),
]
_KEYWORDS = [(k, re.compile(p, re.I), m) for k, p, m in _KEYWORDS]


def _snake(name):
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def _ident(text, pos):
    """Read one identifier at pos (quoted, Alias::new, Enum::Variant, bare), or (None, pos)."""
    m = _IDENT.match(text, pos)
    if not m:
        return None, pos
    end = m.end()
    if m.group("alias") or m.group("dq") or m.group("bt") or m.group("sq"):
        name = m.group("alias") or m.group("dq") or m.group("bt") or m.group("sq")
    elif m.group("path"):
        if m.group("var") == "Entity":  # a sea-orm entity path names no table or column
            return None, pos
        name = _snake(m.group("path") if m.group("var") == "Table" else m.group("var"))
    else:
        name = m.group("bare")
    if text[end:end + 1] == ".":  # schema-qualified: keep the last part
        rest, rend = _ident(text, end + 1)
        if rest:
            return rest, rend
    return name, end


def _table_before(text, pos):
    """The table named by the nearest `.table(X)` / `ALTER TABLE X` before pos, or ""."""
    best = ""
    for m in _TABLE_CTX.finditer(text, 0, pos):
        best = _ident(text, m.end())[0] or ""  # an unreadable nearest table must not fall back to an older one
    return best


def _table_after(text, pos, opener):
    """First `.table(X)` / `.name(X)` within the same statement after pos, or ""."""
    window = text[pos:pos + 300].split(";", 1)[0]
    m = re.search(r"\.%s\(" % opener, window)
    if not m:
        return ""
    return _ident(window, m.end())[0] or ""


_CLAUSE_DROP = re.compile(r"DROP\s+(?!(?:COLUMN|CONSTRAINT|DEFAULT|NOT|IDENTITY|EXPRESSION)\b)", re.I)
_CLAUSE_RENAME_TO = re.compile(r"RENAME\s+TO\b", re.I)
_CLAUSE_RENAME = re.compile(r"RENAME\s+(?!(?:CONSTRAINT|TO|COLUMN)\b)", re.I)
_CLAUSE_ALTER = re.compile(r"ALTER\s+(?!(?:COLUMN|CONSTRAINT)\b)", re.I)
_CLAUSE_SET_SCHEMA = re.compile(r"SET\s+SCHEMA\b", re.I)  # moves the object out of public


def _add(found, kind, table, column, path):
    entry = {"kind": kind, "table": table, "column": column, "file": path}
    if entry not in found["destructive"]:
        found["destructive"].append(entry)


def _split_clauses(stmt):
    out, depth, cur = [], 0, []
    for ch in stmt:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth <= 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return out


def _scan_alter_table(text, pos, path, found):
    """ALTER TABLE t <clause>[, <clause>]: table rename or move to another schema, and the
    COLUMN-less drop/rename/type forms.

    The COLUMN-keyword forms (DROP COLUMN, RENAME COLUMN, ALTER COLUMN) are found by their own
    keywords; DROP CONSTRAINT / DEFAULT / NOT NULL, ADD and RENAME CONSTRAINT are not destructive.
    """
    table, end = _ident(text, pos)
    if not table:
        return
    for clause in _split_clauses(text[end:end + 2000].split(";", 1)[0]):
        clause = clause.lstrip()
        if _CLAUSE_RENAME_TO.match(clause):
            _add(found, "rename_table", table, "", path)
        elif _CLAUSE_SET_SCHEMA.match(clause):
            _add(found, "move_table", table, "", path)
        elif _CLAUSE_DROP.match(clause):
            col, _ = _ident(clause, _CLAUSE_DROP.match(clause).end())
            _add(found, "drop_column", table, col or "", path)
        elif _CLAUSE_RENAME.match(clause):
            old, e = _ident(clause, _CLAUSE_RENAME.match(clause).end())
            sep = _TO.match(clause, e) if old else None
            new = _ident(clause, sep.end())[0] if sep else None
            _add(found, "rename_column", table, old or "", path)
            if old and new:
                found["renames"].add((table, old, new))
        elif _CLAUSE_ALTER.match(clause):
            col, e = _ident(clause, _CLAUSE_ALTER.match(clause).end())
            if col and _TYPE_AFTER.match(clause, e):
                _add(found, "alter_column_type", table, col, path)


def _scan_alter_view(text, pos, path, found):
    """ALTER [MATERIALIZED] VIEW v RENAME TO / SET SCHEMA: a reader loses the view by its name.

    RENAME COLUMN on a view is found by its own keyword (the view is its table context).
    """
    view, end = _ident(text, pos)
    if not view:
        return
    for clause in _split_clauses(text[end:end + 2000].split(";", 1)[0]):
        clause = clause.lstrip()
        if _CLAUSE_RENAME_TO.match(clause):
            _add(found, "rename_view", view, "", path)
        elif _CLAUSE_SET_SCHEMA.match(clause):
            _add(found, "move_view", view, "", path)


def _scan_text(text, path, found):
    for kind, rx, mode in _KEYWORDS:
        for m in rx.finditer(text):
            table = column = ""
            new = None
            if mode in ("column", "rename_code", "rename_sql", "alter_type"):
                column, end = _ident(text, m.end())
                column = column or ""
                table = _table_before(text, m.start())
                if mode == "rename_code" and column:
                    sep = _COMMA.match(text, end)
                    new = _ident(text, sep.end())[0] if sep else None
                elif mode == "rename_sql" and column:
                    sep = _TO.match(text, end)
                    new = _ident(text, sep.end())[0] if sep else None
                elif mode == "alter_type":
                    if column and not _TYPE_AFTER.match(text, end):
                        continue
                    if not column and not _TYPE_ANYWHERE.match(text, m.end()):
                        continue
            elif mode == "alter_table_sql":
                _scan_alter_table(text, m.end(), path, found)
                continue
            elif mode == "alter_view_sql":
                _scan_alter_view(text, m.end(), path, found)
                continue
            elif mode == "rename_table_code":
                table = _table_after(text, m.end(), "table")
            elif mode == "drop_table_code":
                table = _table_after(text, m.end(), "table")
            elif mode == "drop_view_code":
                table = _table_after(text, m.end(), "name")
            elif mode == "drop_sql":  # DROP TABLE | VIEW a, b, ...: every name in the list
                end = m.end()
                while True:
                    name, end = _ident(text, end)
                    _add(found, kind, name or "", "", path)
                    sep = _COMMA.match(text, end) if name else None
                    if not sep:
                        break
                    end = sep.end()
                continue
            _add(found, kind, table, column, path)
            if new and table and column:
                found["renames"].add((table, column, new))


_DOWN_FN = re.compile(r"fn\s+down\s*\(")
_HUNK = re.compile(r"@@ -\S+ \+(\d+)")
_NO_CONFIG_DIFF = ("diff", "--no-color", "--no-ext-diff", "--no-textconv")


_UP_FN = re.compile(r"fn\s+up\s*\(")


def _up_span(text):
    """(start, end) character offsets of the part of a migration that is its up direction.

    Normally everything before `fn down(`. When `fn down(` comes first, everything from
    `fn up(` to the end (cutting at `fn down(` would drop the whole up).
    """
    d = _DOWN_FN.search(text)
    if not d:
        return 0, len(text)
    u = _UP_FN.search(text)
    if u and u.start() > d.start():
        return u.start(), len(text)
    return 0, d.start()


def _up_part(text):
    """The up part of a migration: the undo of a migration is not a change to report."""
    start, end = _up_span(text)
    return text[start:end]


def _added_lines(repo, base_sha, head_sha, path, head_text):
    """Added lines of path that fall inside the up part of the head version."""
    start, end = _up_span(head_text)
    first = head_text.count("\n", 0, start) + 1
    last = head_text.count("\n", 0, end) + 1 if end < len(head_text) else None
    out, lineno = [], None
    for line in gitutil.git(repo, *_NO_CONFIG_DIFF, "--unified=0", base_sha, head_sha,
                            "--", path).splitlines():
        h = _HUNK.match(line)
        if h:
            lineno = int(h.group(1))
        elif lineno is not None and line.startswith("+"):
            if lineno >= first and (last is None or lineno < last):
                out.append(line[1:])
            lineno += 1
    return "\n".join(out)


def static_scan(repo, base_sha, head_sha, migrations_path):
    """Destructive statements and column renames in migrations added or changed in the range.

    Added files are read whole at head_sha; modified files contribute only their added lines.
    Anything inside `fn down(` is skipped. Renamed files count as added (a rename shows as
    delete plus add), so they are scanned whole.
    """
    found = {"renames": set(), "destructive": [], "migrations": []}
    raw = gitutil.git(repo, *_NO_CONFIG_DIFF, "--name-status", "--no-renames", "-z",
                      base_sha, head_sha, "--", migrations_path)
    parts = raw.split("\0")
    for status, path in zip(parts[0::2], parts[1::2]):
        if status not in ("A", "M"):
            continue
        head_text = gitutil.git(repo, "show", "%s:%s" % (head_sha, path))
        if status == "A":
            found["migrations"].append(path)
            text = _up_part(head_text)
        else:
            text = _added_lines(repo, base_sha, head_sha, path, head_text)
        _scan_text(text, path, found)
    found["migrations"].sort()
    return found


def roll_forward_only(repo, sha, file, pattern):
    """True when the regex `pattern` matches `file` as it is at `sha`, False when it does not.

    None (not checked) when there is no pattern or the file cannot be read: an unchecked
    migration must never read as "No".
    """
    if not pattern:
        return None
    try:
        text = gitutil.git(repo, "show", "%s:%s" % (sha, file))
    except gitutil.GitError:
        return None
    return re.search(pattern, text) is not None


# ---------------------------------------------------------------- real schemas and the section

class SchemaBuildError(Exception):
    """A schema could not be built. `reason` is a short fixed string, safe for a client report."""


LOCAL_HOSTS = ("localhost", "127.0.0.1")
DEFAULT_MIGRATIONS_TABLE = "seaql_migrations"
MIGRATE_TIMEOUT = 900
PSQL_TIMEOUT = 30
_DB_LABELS = ("target", "source")
_DB_NAME = re.compile(r"^promote_schema_(target|source)_\d+$")

# Whitespace in defaults, view and check definitions is collapsed so one row is one line.
_QUERIES = {
    "columns": """SELECT c.table_name, c.column_name, c.is_nullable,
    regexp_replace(coalesce(c.column_default, ''), '\\s+', ' ', 'g'), c.data_type,
    coalesce(c.character_maximum_length::text, ''),
    coalesce(c.numeric_precision::text, ''), coalesce(c.numeric_scale::text, ''), c.udt_name
FROM information_schema.columns c
JOIN information_schema.tables t ON t.table_schema = c.table_schema
    AND t.table_name = c.table_name AND t.table_type = 'BASE TABLE'
WHERE c.table_schema = 'public' AND c.table_name <> {mig}
ORDER BY c.table_name, c.ordinal_position""",
    "views": """SELECT name, def FROM (
    SELECT viewname AS name, regexp_replace(definition, '\\s+', ' ', 'g') AS def
    FROM pg_views WHERE schemaname = 'public'
    UNION ALL
    SELECT matviewname, regexp_replace(definition, '\\s+', ' ', 'g')
    FROM pg_matviews WHERE schemaname = 'public') v ORDER BY name""",
    # Views and materialized views alike from pg_attribute (information_schema.columns does not
    # list materialized views), so a view rebuilt as a materialized view compares like with like.
    "view_columns": """SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod)
FROM pg_attribute a
JOIN pg_class c ON c.oid = a.attrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('v', 'm') AND a.attnum > 0 AND NOT a.attisdropped
ORDER BY c.relname, a.attnum""",
    "checks": """SELECT cl.relname, c.conname,
    regexp_replace(pg_get_constraintdef(c.oid), '\\s+', ' ', 'g')
FROM pg_constraint c
JOIN pg_class cl ON cl.oid = c.conrelid
JOIN pg_namespace n ON n.oid = cl.relnamespace
WHERE c.contype = 'c' AND n.nspname = 'public' AND cl.relname <> {mig}
ORDER BY cl.relname, c.conname""",
    "enums": """SELECT t.typname, e.enumlabel
FROM pg_enum e
JOIN pg_type t ON t.oid = e.enumtypid
JOIN pg_namespace n ON n.oid = t.typnamespace
WHERE n.nspname = 'public'
ORDER BY t.typname, e.enumsortorder""",
}


_SECRETS = set()  # admin passwords seen by _parse_admin_url, raw and percent-encoded
_CRED = re.compile(r"(://[^/\s:@]*):[^@\s/]+@")


def _redact(text):
    for secret in sorted(_SECRETS, key=len, reverse=True):
        text = text.replace(secret, "***")
    return _CRED.sub(r"\1:***@", text)


def _note(detail):
    """Raw tool output goes to stderr only (credentials redacted), never into a reason or report."""
    print("promote schema: " + _redact(str(detail).strip()[-2000:]), file=sys.stderr)


def _quote_literal(value):
    return "'" + value.replace("'", "''") + "'"


ALLOWED_QUERY_KEYS = ("sslmode",)  # host, hostaddr, dbname, service ... could redirect the connection


def _parse_admin_url(url):
    invalid = SchemaBuildError("database url is invalid")
    try:
        parts = urlsplit(url)
        port = parts.port
        query = parse_qsl(parts.query, keep_blank_values=True)
    except ValueError:
        raise invalid
    hostpart = parts.netloc.rpartition("@")[2]
    if (parts.scheme not in ("postgres", "postgresql") or not hostpart or "," in hostpart
            or hostpart.startswith(("/", ":")) or "%2f" in hostpart.lower()
            or any(k not in ALLOWED_QUERY_KEYS for k, _ in query)):
        raise invalid
    host = (parts.hostname or "").lower()
    if host not in LOCAL_HOSTS:
        raise SchemaBuildError("database host is not local")
    admin_db = unquote(parts.path.lstrip("/")) or "postgres"
    if not re.fullmatch(r"[A-Za-z0-9_]+", admin_db):  # psql -d reads "a=b" or a URI as a connection string
        raise invalid
    password = unquote(parts.password) if parts.password is not None else None
    if password:
        _SECRETS.update({password, quote(password, safe=""), parts.password})
    return {"parts": parts, "query": urlencode(query), "host": host, "port": str(port or 5432),
            "user": unquote(parts.username or "postgres"), "password": password, "admin_db": admin_db}


def _db_url(admin, name):
    """The admin URL with the database name replaced (credentials kept, never printed)."""
    p = admin["parts"]
    return urlunsplit((p.scheme, p.netloc, "/" + name, admin["query"], ""))


def _run(cmd, reason, **kw):
    """subprocess.run that turns a failure to start into a SchemaBuildError(reason)."""
    try:
        return subprocess.run(cmd, text=True, capture_output=True, **kw)
    except subprocess.TimeoutExpired:
        _note("timed out: " + str(cmd if isinstance(cmd, str) else cmd[0]))
        raise SchemaBuildError(reason)
    except OSError as e:
        _note(e)
        raise SchemaBuildError(reason)


def _migrate(cmd, cwd, env):
    """Run the migrate command in its own process group; on timeout kill the whole group.

    Killing only the shell would leave the migrator holding its database connection.
    """
    try:
        proc = subprocess.Popen(cmd, shell=True, cwd=cwd, env=env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                start_new_session=True)
    except OSError as e:
        _note(e)
        raise SchemaBuildError("migrate command failed")
    try:
        out, err = proc.communicate(timeout=MIGRATE_TIMEOUT)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        proc.communicate()
        _note("migrate command timed out")
        raise SchemaBuildError("migrate command failed")
    return proc.returncode, (err or "") + (out or "")


PSQL_FALLBACKS = ("/opt/homebrew/opt/libpq/bin/psql", "/usr/local/opt/libpq/bin/psql")


def _find_psql(configured):
    """psql to run: the config value, then PATH, then the keg-only libpq locations."""
    for cand in (configured, "psql"):
        if cand and shutil.which(cand):
            return shutil.which(cand)
    for cand in PSQL_FALLBACKS:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    raise SchemaBuildError("psql not found")


def _clean_env():
    """os.environ without libpq's PG* variables: PGHOSTADDR, PGSERVICE and the like would send a
    connection somewhere other than the checked local host."""
    return {k: v for k, v in os.environ.items() if not k.startswith("PG")}


def _psql(admin, db, sql, reason="local Postgres not reachable"):
    env = _clean_env()
    if admin["password"] is not None:
        env["PGPASSWORD"] = admin["password"]
    cmd = [admin["psql"], "-X", "-w", "-v", "ON_ERROR_STOP=1", "-At", "-F", "\t", "-h", admin["host"],
           "-p", admin["port"], "-U", admin["user"], "-d", db, "-c", sql]
    r = _run(cmd, reason, env=env, timeout=PSQL_TIMEOUT)
    if r.returncode != 0:
        _note(r.stderr)
        raise SchemaBuildError(reason)
    return r.stdout


def _column_type(data_type, udt, char_len, precision, scale):
    if data_type in ("USER-DEFINED", "ARRAY"):  # an array's element type is only in udt_name
        return udt
    if char_len:
        return "%s(%s)" % (data_type, char_len)
    if data_type == "numeric" and precision:
        return "%s(%s,%s)" % (data_type, precision, scale or "0")
    return data_type


def _read_snapshot(admin, db, migrations_table):
    mig = _quote_literal(migrations_table)
    snap = {"tables": {}, "views": {}, "checks": {}, "enums": {}}
    out = lambda k: _psql(admin, db, _QUERIES[k].format(mig=mig),
                          "could not read the schema").splitlines()
    for line in out("columns"):
        f = line.split("\t")
        if len(f) != 9:
            raise SchemaBuildError("could not read the schema")
        table, name, nullable, default, dtype, clen, prec, scale, udt = f
        snap["tables"].setdefault(table, {"columns": {}})["columns"][name] = {
            "type": _column_type(dtype, udt, clen, prec, scale),
            "nullable": nullable == "YES",
            "default": default or None}
    view = lambda name: snap["views"].setdefault(name, {"definition": "", "columns": {}})
    for line in out("views"):
        name, _, definition = line.partition("\t")
        view(name)["definition"] = definition
    for line in out("view_columns"):
        f = line.split("\t")
        if len(f) != 3:
            raise SchemaBuildError("could not read the schema")
        view(f[0])["columns"][f[1]] = {"type": f[2], "nullable": True, "default": None}
    for line in out("checks"):
        f = line.split("\t", 2)
        if len(f) != 3:
            raise SchemaBuildError("could not read the schema")
        snap["checks"]["%s.%s" % (f[0], f[1])] = f[2]
    for line in out("enums"):
        name, _, label = line.partition("\t")
        snap["enums"].setdefault(name, []).append(label)
    return snap


def _main_checkout(repo):
    """Absolute path of repo's main checkout (first `git worktree list` entry); repo on failure."""
    try:
        first = gitutil.git(repo, "worktree", "list", "--porcelain").splitlines()[0]
    except (gitutil.GitError, OSError, IndexError):
        return repo
    return first[len("worktree "):] if first.startswith("worktree ") else repo


def build_snapshot(repo, sha, cfg, label):
    """Apply every migration at `sha` to a fresh local database and read its schema.

    The migrate command runs in a temporary checkout of `sha` with DATABASE_URL (the
    throwaway database), PROMOTE_REPO (the main checkout, e.g. for a shared build cache)
    and PROMOTE_SIDE (`target` or `source`) set.

    Raises SchemaBuildError(reason) with a short fixed reason; raw detail goes to stderr. A
    migrate that succeeds but leaves no table in `public` raises too: two empty snapshots
    would otherwise read as a verified "no changes".
    Only the database and worktree this call created are removed, in a finally.
    """
    if label not in _DB_LABELS:
        raise ValueError("label must be one of %s" % (_DB_LABELS,))
    sc = cfg["schema"]
    admin = _parse_admin_url(sc["postgres_url"])
    admin["psql"] = _find_psql(sc.get("psql"))
    name = "promote_schema_%s_%d" % (label, os.getpid())
    assert _DB_NAME.match(name)
    migrations_table = sc.get("migrations_table") or DEFAULT_MIGRATIONS_TABLE
    tmp = tempfile.mkdtemp(prefix="promote-schema-")
    worktree = os.path.join(tmp, "worktree")
    created = added = False
    try:
        _psql(admin, admin["admin_db"], 'CREATE DATABASE "%s"' % name)
        created = True
        try:
            gitutil.git(repo, "-c", "core.hooksPath=/dev/null", "worktree", "add", "--detach",
                        worktree, sha)
        except gitutil.GitError as e:
            _note(e)
            raise SchemaBuildError("could not check out the commit")
        added = True
        env = _clean_env()
        env["DATABASE_URL"] = _db_url(admin, name)
        env["PROMOTE_REPO"] = _main_checkout(repo)
        env["PROMOTE_SIDE"] = label
        rc, output = _migrate(sc["migrate_cmd"], worktree, env)
        if rc != 0:
            _note(output)
            raise SchemaBuildError("migrate command failed")
        snap = _read_snapshot(admin, name, migrations_table)
        if not snap["tables"]:  # a command that ignored DATABASE_URL, or wrote outside public
            raise SchemaBuildError("migrate command created no tables")
        return snap
    finally:
        removed = not added
        if added:
            try:
                gitutil.git(repo, "worktree", "remove", "--force", worktree)
                removed = True
            except (gitutil.GitError, OSError) as e:
                _note(e)
                _note("could not remove worktree %s; remove it by hand" % worktree)
        if removed:
            shutil.rmtree(tmp, ignore_errors=True)
        if created:
            _drop_database(admin, name)


def _drop_database(admin, name):
    """Drop the database this call created; FORCE (PG13+) first, plain DROP where unsupported."""
    for opts in (" WITH (FORCE)", ""):
        try:
            _psql(admin, admin["admin_db"], 'DROP DATABASE IF EXISTS "%s"%s' % (name, opts))
            return
        except SchemaBuildError:
            pass
    _note("could not drop database %s; drop it by hand" % name)


_FALLBACK_KIND = {
    "drop_column": "column_removed", "rename_column": "column_renamed",
    "modify_column": "column_type_changed", "alter_column_type": "column_type_changed",
    "drop_table": "table_removed", "drop_view": "view_removed", "rename_table": "table_removed",
    "move_table": "table_removed", "rename_view": "view_removed", "move_view": "view_removed",
}
_WHOLE_OBJECT = ("drop_table", "rename_table", "move_table", "drop_view", "rename_view", "move_view")


def _fallback_changes(scan):
    """CRITICAL rows from the static scan alone (nothing was compared against a real database)."""
    rows = []
    for d in scan["destructive"]:
        kind = _FALLBACK_KIND.get(d["kind"], d["kind"])
        column, before, after = d["column"], "", ""
        if d["kind"] == "rename_column":
            new = sorted(n for t, o, n in scan["renames"] if t == d["table"] and o == d["column"])
            if new:
                before, after = d["column"], new[0]
        elif d["kind"] in _WHOLE_OBJECT:
            column = ""
        row = _row("CRITICAL", kind, d["table"], column, before, after)
        if row not in rows:
            rows.append(row)
    rows.sort(key=lambda r: (r["table"], r["column"], r["kind"], r["before"], r["after"]))
    return rows


def section(repo, cfg, source_sha, base_sha):
    """The `data_model` object of facts.json: what source_sha changes relative to base_sha.

    base_sha is the merge base of the target and the source (the target itself without drift),
    so a change made only on the target is not reported as removed by the promotion.
    """
    sc = cfg["schema"]
    pattern = sc.get("down_refuses_pattern")
    if pattern:  # a bad regex stops the run before two slow schema builds, not after
        gitutil.config_regex(pattern, "schema.down_refuses_pattern")
    scan = static_scan(repo, base_sha, source_sha, sc["migrations_path"])
    verified, reason = True, None
    try:
        before = build_snapshot(repo, base_sha, cfg, "target")
        after = build_snapshot(repo, source_sha, cfg, "source")
        changes = diff(before, after, scan["renames"])
    except SchemaBuildError as e:
        verified, reason = False, str(e)
        changes = _fallback_changes(scan)
    action = sc.get("critical_action") or ""
    out = []
    for i, c in enumerate(changes, 1):
        out.append({"id": "dm-%d" % i, **c,
                    "action": action if c["level"] == "CRITICAL" else ""})
    return {"verified": verified, "unverified_reason": reason, "changes": out,
            "migrations": [{"name": os.path.basename(m),
                            "roll_forward_only": roll_forward_only(repo, source_sha, m, pattern)}
                           for m in scan["migrations"]]}


def main(argv):
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    import config
    repo = gitutil.toplevel()
    cfg = config.load()
    for key in ("schema.migrate_cmd", "schema.postgres_url", "schema.migrations_path"):
        try:
            config.get(cfg, key)
        except KeyError:
            print("config key missing: " + key, file=sys.stderr)
            return 4
    try:
        base, source = (gitutil.git(repo, "rev-parse", "--verify", a + "^{commit}") for a in argv)
    except gitutil.GitError as e:
        print("promote: %s" % e, file=sys.stderr)
        return 2
    try:
        data = section(repo, cfg, source, base)
    except gitutil.ConfigError as e:
        print("promote: %s" % e, file=sys.stderr)
        return 4
    print(json.dumps(data, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
