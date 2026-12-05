import io
import json
import os
import shlex
import subprocess
import tempfile
import unittest
from unittest import mock

import helpers
import schema


def col(type_="text", nullable=True, default=None):
    return {"type": type_, "nullable": nullable, "default": default}


def snap(tables=None, views=None, checks=None, enums=None):
    return {"tables": tables or {}, "views": views or {}, "checks": checks or {},
            "enums": enums or {}}


def view(definition, **columns):
    """A view (or materialized view) as a snapshot holds it: definition and typed columns."""
    return {"definition": definition, "columns": {c: col(t) for c, t in columns.items()}}


def kinds(rows):
    return [(r["level"], r["kind"]) for r in rows]


class DiffTests(unittest.TestCase):
    def test_no_changes_is_empty_list(self):
        s = snap({"t": {"columns": {"a": col()}}}, {"v": view("select 1", a="integer")}, {"t.c": "x > 0"},
                 {"e": ["a"]})
        self.assertEqual(schema.diff(s, s, set()), [])

    def test_row_shape(self):
        b = snap({"t": {"columns": {"a": col(), "b": col()}}})
        a = snap({"t": {"columns": {"a": col()}}})
        self.assertEqual(schema.diff(b, a, set()), [
            {"level": "CRITICAL", "kind": "column_removed", "table": "t", "column": "b",
             "before": "", "after": ""}])

    def test_column_removed_is_critical(self):
        b = snap({"t": {"columns": {"a": col(), "b": col()}}})
        a = snap({"t": {"columns": {"a": col()}}})
        self.assertEqual(kinds(schema.diff(b, a, set())), [("CRITICAL", "column_removed")])

    def test_table_removed_is_critical_and_columns_not_listed(self):
        b = snap({"t": {"columns": {"a": col()}}, "u": {"columns": {"x": col()}}},
                 checks={"t.c": "a > 0"})
        a = snap({"u": {"columns": {"x": col()}}})
        rows = schema.diff(b, a, set())
        self.assertEqual(rows, [{"level": "CRITICAL", "kind": "table_removed", "table": "t",
                                 "column": "", "before": "", "after": ""}])

    def test_view_removed_is_critical_and_columns_not_listed(self):
        rows = schema.diff(snap(views={"v": view("select 1", a="integer")}), snap(), set())
        self.assertEqual(rows, [{"level": "CRITICAL", "kind": "view_removed", "table": "v",
                                 "column": "", "before": "", "after": ""}])

    SOLD = "SELECT event_id, count(*) AS sold, max(x) AS last FROM bookings GROUP BY event_id"

    def test_view_losing_a_column_is_critical_column_removed(self):
        b = snap(views={"sold": view(self.SOLD, event_id="integer", sold="bigint", last="integer")})
        a = snap(views={"sold": view("SELECT event_id, count(*) AS sold FROM bookings GROUP BY event_id",
                                     event_id="integer", sold="bigint")})
        self.assertEqual(schema.diff(b, a, set()), [
            {"level": "CRITICAL", "kind": "column_removed", "table": "sold", "column": "last",
             "before": "", "after": ""}])

    def test_view_column_type_change_is_critical(self):
        b = snap(views={"sold": view("x", event_id="integer", sold="bigint")})
        a = snap(views={"sold": view("y", event_id="integer", sold="numeric")})
        self.assertEqual(schema.diff(b, a, set()), [
            {"level": "CRITICAL", "kind": "column_type_changed", "table": "sold", "column": "sold",
             "before": "bigint", "after": "numeric"}])

    def test_view_column_rename_confirmed_by_the_scan_is_column_renamed(self):
        b = snap(views={"sold": view("x", event_id="integer", n="bigint")})
        a = snap(views={"sold": view("y", event_id="integer", sold="bigint")})
        self.assertEqual(kinds(schema.diff(b, a, set())), [("CRITICAL", "column_removed"), ("OK", "column_added")])
        self.assertEqual(kinds(schema.diff(b, a, {("sold", "n", "sold")})), [("CRITICAL", "column_renamed")])

    def test_view_gaining_a_column_is_one_addition_not_a_definition_change(self):
        b = snap(views={"v": view("select a", a="integer")})
        a = snap(views={"v": view("select a, b", a="integer", b="text")})
        self.assertEqual(kinds(schema.diff(b, a, set())), [("OK", "column_added")])

    def test_view_definition_only_change_is_warning_without_definitions(self):
        b = snap(views={"v": view("select a from t where a > 0", a="integer")})
        a = snap(views={"v": view("select a from t where a > 1", a="integer")})
        self.assertEqual(schema.diff(b, a, set()), [
            {"level": "WARNING", "kind": "view_changed", "table": "v", "column": "", "before": "", "after": ""}])
        self.assertEqual(schema.diff(b, b, set()), [])

    def test_type_change_is_critical_with_before_after(self):
        b = snap({"t": {"columns": {"a": col("integer")}}})
        a = snap({"t": {"columns": {"a": col("text")}}})
        self.assertEqual(schema.diff(b, a, set()), [
            {"level": "CRITICAL", "kind": "column_type_changed", "table": "t", "column": "a",
             "before": "integer", "after": "text"}])

    def test_type_and_nullability_change_gives_both_rows(self):
        b = snap({"t": {"columns": {"a": col("integer", True)}}})
        a = snap({"t": {"columns": {"a": col("text", False)}}})
        self.assertEqual(kinds(schema.diff(b, a, set())),
                         [("CRITICAL", "column_type_changed"), ("WARNING", "column_not_null")])

    def test_rename_needs_confirmation(self):
        b = snap({"t": {"columns": {"old": col("integer")}}})
        a = snap({"t": {"columns": {"new": col("integer")}}})
        self.assertEqual(kinds(schema.diff(b, a, set())),
                         [("CRITICAL", "column_removed"), ("OK", "column_added")])
        rows = schema.diff(b, a, {("t", "old", "new")})
        self.assertEqual(rows, [{"level": "CRITICAL", "kind": "column_renamed", "table": "t",
                                 "column": "old", "before": "old", "after": "new"}])

    def test_rename_with_type_change_is_removed_plus_added(self):
        b = snap({"t": {"columns": {"old": col("integer")}}})
        a = snap({"t": {"columns": {"new": col("text")}}})
        rows = schema.diff(b, a, {("t", "old", "new")})
        self.assertEqual(kinds(rows), [("CRITICAL", "column_removed"), ("OK", "column_added")])

    def test_rename_in_other_table_is_not_applied(self):
        b = snap({"t": {"columns": {"old": col()}}})
        a = snap({"t": {"columns": {"new": col()}}})
        rows = schema.diff(b, a, {("other", "old", "new")})
        self.assertEqual(kinds(rows), [("CRITICAL", "column_removed"), ("OK", "column_added")])

    def test_drop_and_readd_with_new_type_is_one_type_change(self):
        b = snap({"t": {"columns": {"a": col("integer")}}})
        a = snap({"t": {"columns": {"a": col("uuid")}}})
        rows = schema.diff(b, a, set())
        self.assertEqual(kinds(rows), [("CRITICAL", "column_type_changed")])

    def test_not_null_and_default_removed_are_warnings(self):
        b = snap({"t": {"columns": {"a": col(nullable=True), "b": col(default="0")}}})
        a = snap({"t": {"columns": {"a": col(nullable=False), "b": col(default=None)}}})
        rows = schema.diff(b, a, set())
        self.assertEqual([(r["level"], r["kind"], r["column"]) for r in rows],
                         [("WARNING", "column_not_null", "a"),
                          ("WARNING", "column_default_removed", "b")])

    def test_check_and_enum_changes(self):
        cols = {"columns": {"a": col(), "b": col(), "c": col()}}
        b = snap({"t": cols}, checks={"t.c1": "CHECK ((a > 0))", "t.c2": "CHECK ((b > 0))"},
                 enums={"u_e": ["x", "y"]})
        a = snap({"t": cols}, checks={"t.c1": "CHECK ((a > 1))", "t.c3": "CHECK ((c > 0))"},
                 enums={"u_e": ["x"]})
        rows = schema.diff(b, a, set())
        self.assertEqual(rows, [
            {"level": "WARNING", "kind": "check_changed", "table": "t", "column": "c1",
             "before": "CHECK ((a > 0))", "after": "CHECK ((a > 1))"},
            {"level": "WARNING", "kind": "check_added", "table": "t", "column": "c3",
             "before": "", "after": "CHECK ((c > 0))"},
            {"level": "WARNING", "kind": "enum_changed", "table": "u_e", "column": "",
             "before": "x,y", "after": "x"},
            {"level": "OK", "kind": "check_removed", "table": "t", "column": "c2",
             "before": "CHECK ((b > 0))", "after": ""}])

    KIND_CHECK = "CHECK (((kind)::text = ANY ((ARRAY['order_shipped'::character varying])::text[])))"

    def test_check_arriving_with_its_new_column_gives_no_row(self):
        b = snap({"alerts": {"columns": {"id": col(), "order_id": col()}}})
        a = snap({"alerts": {"columns": {"id": col(), "order_id": col(), "kind": col()}}},
                 checks={"alerts.alerts_kind_check": self.KIND_CHECK})
        self.assertEqual(kinds(schema.diff(b, a, set())), [("OK", "column_added")])

    def test_check_arriving_with_its_new_table_gives_no_row(self):
        a = snap({"n": {"columns": {"kind": col()}}}, checks={"n.n_kind_check": self.KIND_CHECK})
        self.assertEqual(kinds(schema.diff(snap(), a, set())), [("OK", "table_added")])

    def test_check_matches_column_names_as_whole_words(self):
        b = snap({"t": {"columns": {"kind": col()}}})
        a = snap({"t": {"columns": {"kind": col(), "kind_v2": col()}}},
                 checks={"t.v2_check": "CHECK ((kind_v2 > 0))"})
        self.assertEqual(kinds(schema.diff(b, a, set())), [("OK", "column_added")])

    def test_new_check_on_existing_or_renamed_column_is_check_added(self):
        b = snap({"t": {"columns": {"kind": col(), "old": col()}}})
        for cols, check, renames in (
                ({"kind": col(), "old": col(), "extra": col()}, "CHECK ((extra > 0) OR (kind IS NULL))", set()),
                ({"kind": col(), "renamed": col()}, "CHECK ((renamed > 0))", {("t", "old", "renamed")}),
                ({"kind": col(), "old": col()}, "CHECK (true)", set())):
            rows = schema.diff(b, snap({"t": {"columns": cols}}, checks={"t.k": check}), renames)
            self.assertIn(("WARNING", "check_added"), kinds(rows), check)

    def test_new_check_on_a_table_outside_the_snapshot_is_check_added(self):
        rows = schema.diff(snap(), snap(checks={"ft.c": "CHECK ((a > 0))"}), set())
        self.assertEqual(kinds(rows), [("WARNING", "check_added")])

    def test_check_removed_with_its_table_gives_no_row(self):
        b = snap({"t": {"columns": {"a": col()}}}, checks={"t.c": "CHECK ((a > 0))"})
        self.assertEqual(kinds(schema.diff(b, snap(), set())), [("CRITICAL", "table_removed")])

    def test_additions_are_ok(self):
        b = snap({"t": {"columns": {"a": col(nullable=False)}}})
        a = snap({"t": {"columns": {"a": col(nullable=True), "b": col()}}, "n": {"columns": {}}},
                 views={"v": view("select 1", a="integer")})
        rows = schema.diff(b, a, set())
        self.assertEqual({r["level"] for r in rows}, {"OK"})
        self.assertEqual(sorted(r["kind"] for r in rows),
                         ["column_added", "column_nullable", "table_added", "view_added"])

    def test_ordering_critical_first(self):
        b = snap({"a": {"columns": {"x": col(), "y": col(nullable=True)}},
                  "z": {"columns": {"q": col()}}})
        a = snap({"a": {"columns": {"y": col(nullable=False), "n": col()}}, "m": {"columns": {}}})
        rows = schema.diff(b, a, set())
        self.assertEqual(kinds(rows), [("CRITICAL", "column_removed"), ("CRITICAL", "table_removed"),
                                       ("WARNING", "column_not_null"), ("OK", "column_added"),
                                       ("OK", "table_added")])
        self.assertEqual([r["table"] for r in rows[:2]], ["a", "z"])


class StaticScanTests(unittest.TestCase):
    def test_static_scan_finds_rename_and_drop_in_new_files_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = helpers.make_repo(tmp)
            old = 'Table::alter().table(Alias::new("old_t")).drop_column(Alias::new("ancient"))\n'
            base = helpers.commit(repo, {"migrations/m1.rs": old, "src/lib.rs": "x\n"}, "base")
            helpers.commit(repo, {
                "migrations/m1.rs": old + 'Table::alter().table(Alias::new("bookings"))\n'
                                          '    .drop_column(Alias::new("legacy"))\n',
                "migrations/m2.sql": "ALTER TABLE bookings RENAME COLUMN old_name TO new_name;\n"
                                     "DROP TABLE IF EXISTS tmp_t;\n"
                                     "alter table events alter column price type numeric;\n"
                                     "DROP VIEW report_v;\n",
                "migrations/m3.rs": 'manager.alter_table(Table::alter().table(Bookings::Table)'
                                    '.rename_column(Alias::new("a"), Alias::new("b")).to_owned())\n'
                                    'manager.drop_table(Table::drop().table(Alias::new("gone")).to_owned())\n'
                                    'Table::alter().table(Alias::new("events"))'
                                    '.modify_column(ColumnDef::new(Alias::new("m")).string())\n',
                "src/lib.rs": "DROP TABLE not_a_migration;\n"}, "head")
            head = helpers.git(repo, "rev-parse", "HEAD")
            r = schema.static_scan(repo, base, head, "migrations")
        self.assertEqual(r["migrations"], ["migrations/m2.sql", "migrations/m3.rs"])
        self.assertEqual(r["renames"], {("bookings", "old_name", "new_name"), ("bookings", "a", "b")})
        d = {(x["kind"], x["table"], x["column"], x["file"]) for x in r["destructive"]}
        self.assertEqual(d, {
            ("drop_column", "bookings", "legacy", "migrations/m1.rs"),
            ("rename_column", "bookings", "old_name", "migrations/m2.sql"),
            ("drop_table", "tmp_t", "", "migrations/m2.sql"),
            ("alter_column_type", "events", "price", "migrations/m2.sql"),
            ("drop_view", "report_v", "", "migrations/m2.sql"),
            ("rename_column", "bookings", "a", "migrations/m3.rs"),
            ("drop_table", "gone", "", "migrations/m3.rs"),
            ("modify_column", "events", "m", "migrations/m3.rs"),
        })

    def test_static_scan_unparseable_identifiers_give_empty_strings(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = helpers.make_repo(tmp)
            base = helpers.commit(repo, {"migrations/.keep": ""}, "base")
            head = helpers.commit(repo, {"migrations/m.rs": "manager.drop_column(some_fn());\n"}, "h")
            r = schema.static_scan(repo, base, head, "migrations")
        self.assertEqual(r["destructive"], [
            {"kind": "drop_column", "table": "", "column": "", "file": "migrations/m.rs"}])

    def test_static_scan_nothing_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = helpers.make_repo(tmp)
            base = helpers.commit(repo, {"migrations/m.rs": "drop_column(x)\n"}, "base")
            head = helpers.commit(repo, {"other.txt": "x\n"}, "head")
            r = schema.static_scan(repo, base, head, "migrations")
        self.assertEqual(r, {"renames": set(), "destructive": [], "migrations": []})


def scan_text(text, name="migrations/m.rs"):
    """Scan one added migration file with the given text."""
    with tempfile.TemporaryDirectory() as tmp:
        repo = helpers.make_repo(tmp)
        base = helpers.commit(repo, {"migrations/.keep": ""}, "base")
        head = helpers.commit(repo, {name: text}, "head")
        return schema.static_scan(repo, base, head, "migrations")


def found(r):
    return {(x["kind"], x["table"], x["column"]) for x in r["destructive"]}


class ScanFormTests(unittest.TestCase):
    def test_color_always_does_not_hide_added_lines(self):
        env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "color.ui",
               "GIT_CONFIG_VALUE_0": "always"}
        with tempfile.TemporaryDirectory() as tmp:
            repo = helpers.make_repo(tmp)
            base = helpers.commit(repo, {"migrations/m.rs": "// start\n"}, "base")
            head = helpers.commit(repo, {"migrations/m.rs": "// start\n"
                'Table::alter().table(Alias::new("bookings")).drop_column(Alias::new("legacy"))\n'},
                "head")
            with mock.patch.dict(os.environ, env):
                r = schema.static_scan(repo, base, head, "migrations")
        self.assertEqual(found(r), {("drop_column", "bookings", "legacy")})

    def test_no_invented_identifiers(self):
        r = scan_text('manager.alter_table(Table::alter().table(booking::Entity)'
                      '.drop_column(booking::Column::Legacy))\n'
                      'y.drop_column(Alias::new(name))\n')
        self.assertEqual({(x["table"], x["column"]) for x in r["destructive"]}, {("", "")})

    def test_alias_literal_is_read_even_with_to_owned(self):
        r = scan_text('Table::alter().table(Alias::new("t")).drop_column(Alias::new("c"))\n'
                      'Table::alter().table(Alias::new("u")).drop_column(Alias::new("d".to_owned()))\n')
        self.assertEqual(found(r), {("drop_column", "t", "c"), ("drop_column", "u", "d")})

    def test_table_rename_forms(self):
        r = scan_text('manager.rename_table(Table::rename().table(Old::Table, New::Table))\n'
                      'ALTER TABLE old_t RENAME TO new_t;\n')
        self.assertEqual(found(r), {("rename_table", "old", ""), ("rename_table", "old_t", "")})

    def test_column_less_postgres_forms(self):
        r = scan_text('ALTER TABLE bookings DROP legacy;\n'
                      'ALTER TABLE t RENAME a TO b;\n'
                      'ALTER TABLE u ALTER a TYPE int;\n'
                      'ALTER TABLE v ADD COLUMN z int, DROP y;\n')
        self.assertEqual(found(r), {("drop_column", "bookings", "legacy"),
                                    ("rename_column", "t", "a"),
                                    ("alter_column_type", "u", "a"),
                                    ("drop_column", "v", "y")})
        self.assertEqual(r["renames"], {("t", "a", "b")})

    def test_non_destructive_alter_table_forms_are_not_flagged(self):
        r = scan_text('ALTER TABLE t DROP CONSTRAINT c;\n'
                      'ALTER TABLE t DROP CONSTRAINT IF EXISTS c2;\n'
                      'ALTER TABLE t ALTER COLUMN a DROP DEFAULT;\n'
                      'ALTER TABLE t ALTER COLUMN a DROP NOT NULL;\n'
                      'ALTER TABLE t ALTER COLUMN a SET NOT NULL;\n'
                      'ALTER TABLE t ADD COLUMN b int;\n'
                      'ALTER TABLE t ADD CONSTRAINT k CHECK (a > 0);\n'
                      'ALTER TABLE t RENAME CONSTRAINT k TO k2;\n')
        self.assertEqual(r["destructive"], [])
        self.assertEqual(r["renames"], set())

    def test_view_rename_and_set_schema_are_destructive(self):
        r = scan_text("ALTER VIEW report_v RENAME TO report_v2;\n"
                      "ALTER MATERIALIZED VIEW IF EXISTS sold_mv RENAME TO sold_mv2;\n"
                      "ALTER TABLE bookings SET SCHEMA archive;\n"
                      "ALTER VIEW old_v SET SCHEMA archive;\n"
                      "ALTER TABLE t SET TABLESPACE fast;\n"
                      "ALTER VIEW v2 ALTER COLUMN a SET DEFAULT 0;\n", "migrations/m.sql")
        self.assertEqual(found(r), {("rename_view", "report_v", ""), ("rename_view", "sold_mv", ""),
                                    ("move_table", "bookings", ""), ("move_view", "old_v", "")})

    def test_view_column_rename_names_the_view_not_an_earlier_table(self):
        r = scan_text("ALTER TABLE t ADD COLUMN x int;\nALTER VIEW v RENAME COLUMN a TO b;\n", "migrations/m.sql")
        self.assertEqual(found(r), {("rename_column", "v", "a")})
        self.assertEqual(r["renames"], {("v", "a", "b")})

    def test_sql_drop_column_with_quoted_identifiers(self):
        r = scan_text('ALTER TABLE "bookings" DROP COLUMN "legacy";\n', "migrations/m.sql")
        self.assertEqual(found(r), {("drop_column", "bookings", "legacy")})

    def test_escaped_quote_rust_string(self):
        r = scan_text('db.execute_unprepared("ALTER TABLE \\"bookings\\" DROP COLUMN \\"legacy\\"")\n')
        self.assertEqual(found(r), {("drop_column", "bookings", "legacy")})

    def test_drop_table_and_view_lists_record_every_name(self):
        r = scan_text("DROP TABLE IF EXISTS a, \"b\" CASCADE;\nDROP VIEW v1,v2;\nDROP TABLE c;\n", "migrations/m.sql")
        self.assertEqual(found(r), {("drop_table", "a", ""), ("drop_table", "b", ""), ("drop_table", "c", ""),
                                    ("drop_view", "v1", ""), ("drop_view", "v2", "")})

    def test_plain_sql_drop_column(self):
        r = scan_text("ALTER TABLE bookings DROP COLUMN IF EXISTS legacy;\n", "migrations/m.sql")
        self.assertEqual(found(r), {("drop_column", "bookings", "legacy")})

    def test_down_is_not_scanned_in_new_file(self):
        up_down = ('async fn up(m: &M) { m.create_table(Table::create().table(Alias::new("foo"))); }\n'
                   'async fn down(m: &M) { m.drop_table(Table::drop().table(Alias::new("foo"))); }\n')
        self.assertEqual(scan_text(up_down)["destructive"], [])
        drops_up = ('async fn up(m: &M) { m.drop_table(Table::drop().table(Alias::new("foo"))); }\n'
                    'async fn down(m: &M) { m.create_table(Table::create()); }\n')
        self.assertEqual(found(scan_text(drops_up)), {("drop_table", "foo", "")})

    def test_down_is_not_scanned_in_modified_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = helpers.make_repo(tmp)
            base = helpers.commit(repo, {"migrations/m.rs": "fn up() {\n}\nfn down() {\n}\n"}, "b")
            head = helpers.commit(repo, {"migrations/m.rs":
                'fn up() {\n  t.drop_column(Alias::new("a"));\n}\n'
                'fn down() {\n  t.drop_column(Alias::new("b"));\n}\n'}, "h")
            r = schema.static_scan(repo, base, head, "migrations")
        self.assertEqual(found(r), {("drop_column", "", "a")})


class RollForwardTests(unittest.TestCase):
    def test_roll_forward_only_matches_pattern(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = helpers.make_repo(tmp)
            sha = helpers.commit(repo, {"m/down.rs": "// roll forward only\nfn down() {}\n"}, "c")
            self.assertTrue(schema.roll_forward_only(repo, sha, "m/down.rs", r"roll forward only"))
            self.assertIs(schema.roll_forward_only(repo, sha, "m/down.rs", r"never"), False)
            # no pattern configured, or a file that cannot be read: not checked, never a "No"
            self.assertIsNone(schema.roll_forward_only(repo, sha, "m/down.rs", ""))
            self.assertIsNone(schema.roll_forward_only(repo, sha, "m/down.rs", None))
            self.assertIsNone(schema.roll_forward_only(repo, sha, "m/missing.rs", r"roll"))


class DownBeforeUpTests(unittest.TestCase):
    TEXT = ('fn down() {\n  t.drop_column(Alias::new("old"));\n}\n'
            'fn up() {\n  t.drop_column(Alias::new("gone"));\n}\n')

    def test_new_file_with_down_first_still_scans_up(self):
        r = scan_text(self.TEXT)
        self.assertEqual(found(r), {("drop_column", "", "gone")})

    def test_modified_file_with_down_first_still_scans_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = helpers.make_repo(tmp)
            base = helpers.commit(repo, {"migrations/m.rs": "fn down() {\n}\nfn up() {\n}\n"}, "b")
            head = helpers.commit(repo, {"migrations/m.rs": self.TEXT}, "h")
            r = schema.static_scan(repo, base, head, "migrations")
        self.assertEqual(found(r), {("drop_column", "", "gone")})


# ---------------------------------------------------------------- build and section

PG_URL = "postgres://admin:s3cret@localhost:5432/postgres"


def cfg_for(url=PG_URL, **extra):
    sc = {"migrate_cmd": "run-migrations", "postgres_url": url, "migrations_path": "migrations"}
    sc.update(extra)
    return {"schema": sc}


class Recorder:
    """Stands in for subprocess.run: records every call, answers psql queries from `tables`."""

    def __init__(self, migrate_rc=0, columns=None, fail_on=None, timeout=False, answers=None):
        self.calls, self.migrate_rc = [], migrate_rc
        self.columns = [COL] if columns is None else columns  # a migrate that created one table
        self.answers = answers or {}  # {text the query contains: rows it returns}
        self.fail_on = fail_on
        self.timeout = timeout
        self.killed = False

    def popen(self, cmd, **kw):
        self.calls.append((cmd, kw))
        rec = self

        class Proc:
            pid, returncode = 4242, rec.migrate_rc

            def communicate(self, timeout=None):
                if rec.timeout and timeout:
                    rec.timeout = False
                    raise subprocess.TimeoutExpired(cmd, timeout)
                return "", "boom"

            def kill(self):
                rec.killed = True
        return Proc()

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        out, rc = "", 0
        if os.path.basename(cmd[0]) == "psql":
            sql = cmd[-1]
            if self.fail_on and self.fail_on in sql:
                rc = 1
            elif "information_schema.columns" in sql:
                out = "\n".join("\t".join(c) for c in self.columns)
            else:
                for needle, rows in self.answers.items():
                    if needle in sql:
                        out = "\n".join("\t".join(r) for r in rows)
        return mock.Mock(returncode=rc, stdout=out, stderr="boom")

    def psql_sql(self):
        return [c[-1] for c, _ in self.calls if not isinstance(c, str) and os.path.basename(c[0]) == "psql"]

    def git_args(self):
        out = []
        for c, _ in self.calls:
            if not isinstance(c, str) and c[0] == "git":
                args = c[1:]
                while args[:1] == ["-c"]:
                    args = args[2:]
                out.append(args)
        return out

    def git_raw(self):
        return [c for c, _ in self.calls if not isinstance(c, str) and c[0] == "git"]


COL = ["t", "a", "NO", "", "integer", "", "32", "0", "int4"]


class BuildSnapshotTests(unittest.TestCase):
    def build(self, rec, cfg=None, label="target"):
        self.stderr = io.StringIO()
        with mock.patch("subprocess.run", rec), mock.patch("subprocess.Popen", rec.popen), \
                mock.patch("sys.stderr", self.stderr), \
                mock.patch.object(schema, "_find_psql", return_value="psql"):
            return schema.build_snapshot("/repo", "abc123", cfg or cfg_for(), label)

    def test_refuses_remote_host(self):
        rec = Recorder()
        with self.assertRaises(schema.SchemaBuildError) as cm:
            self.build(rec, cfg_for("postgres://u:p@db.example.com:5432/postgres"))
        self.assertEqual(str(cm.exception), "database host is not local")
        self.assertEqual(rec.calls, [])

    def test_refuses_connection_redirecting_query_parameters(self):
        for q in ("host=prod.db.example.com", "hostaddr=10.0.0.5", "dbname=bookings",
                  "service=prod", "sslmode=require&host=prod.db.example.com"):
            rec = Recorder()
            with self.assertRaises(schema.SchemaBuildError, msg=q) as cm:
                self.build(rec, cfg_for("postgres://u:p@localhost:5432/postgres?" + q))
            self.assertEqual(str(cm.exception), "database url is invalid", q)
            self.assertEqual(rec.calls, [], q)

    def test_refuses_hostless_socket_and_multi_host_urls(self):
        for url in ("postgres:///postgres", "postgres://u:p@%2Fvar%2Frun%2Fpostgresql/postgres",
                    "postgres://u:p@localhost,db.example.com:5432/postgres",
                    "postgres://u:p@:5432/postgres", "mysql://u:p@localhost/x"):
            rec = Recorder()
            with self.assertRaises(schema.SchemaBuildError, msg=url) as cm:
                self.build(rec, cfg_for(url))
            self.assertEqual(str(cm.exception), "database url is invalid", url)
            self.assertEqual(rec.calls, [], url)

    def test_refuses_an_admin_database_name_psql_would_read_as_a_connection_string(self):
        for url in ("postgres://u:p@localhost:5432/host=db.example.com",
                    "postgres://u:p@localhost/postgresql:%2F%2Fdb.example.com%2Fx",
                    "postgres://u:p@localhost/dbname%3Dother", "postgres://u:p@localhost/my db"):
            rec = Recorder()
            with self.assertRaises(schema.SchemaBuildError, msg=url) as cm:
                self.build(rec, cfg_for(url))
            self.assertEqual(str(cm.exception), "database url is invalid", url)
            self.assertEqual(rec.calls, [], url)
        for url, db in (("postgres://u:p@localhost:5432/app_dev2", "app_dev2"), ("postgres://u:p@localhost:5432", "postgres")):
            rec = Recorder()
            self.build(rec, cfg_for(url))
            create = next(c for c, _ in rec.calls if not isinstance(c, str) and c[-1].startswith("CREATE DATABASE"))
            self.assertEqual(create[create.index("-d") + 1], db)

    def test_allowed_sslmode_is_kept_in_child_url(self):
        rec = Recorder()
        self.build(rec, cfg_for(PG_URL + "?sslmode=disable"))
        env = [kw["env"] for c, kw in rec.calls if isinstance(c, str)][0]
        self.assertTrue(env["DATABASE_URL"].endswith("?sslmode=disable"))

    def test_psql_never_prompts_and_has_a_timeout(self):
        rec = Recorder()
        self.build(rec)
        psql = [(c, kw) for c, kw in rec.calls if not isinstance(c, str) and c[0] == "psql"]
        self.assertTrue(psql)
        for c, kw in psql:
            self.assertIn("-w", c)
            self.assertEqual(kw["timeout"], schema.PSQL_TIMEOUT)

    def test_inherited_libpq_variables_never_reach_psql_or_the_migrate_command(self):
        rec = Recorder()
        redirect = {"PGHOSTADDR": "10.0.0.5", "PGSERVICE": "prod", "PGHOST": "db.example.com", "PGPORT": "6543"}
        with mock.patch.dict(os.environ, redirect):
            self.build(rec)
        with_env = [(c, kw["env"]) for c, kw in rec.calls if kw.get("env") is not None]
        self.assertTrue(any(isinstance(c, str) for c, _ in with_env))  # the migrate command
        self.assertTrue(any(not isinstance(c, str) and c[0] == "psql" for c, _ in with_env))
        for c, env in with_env:
            self.assertEqual([k for k in env if k.startswith("PG") and k != "PGPASSWORD"], [], c)

    def test_migrate_timeout_kills_the_process_group_and_still_cleans_up(self):
        rec = Recorder(timeout=True)
        with mock.patch("os.killpg") as killpg:
            with self.assertRaises(schema.SchemaBuildError) as cm:
                self.build(rec)
        self.assertEqual(str(cm.exception), "migrate command failed")
        killpg.assert_called_once()
        self.assertEqual(killpg.call_args[0][0], 4242)
        kw = [kw for c, kw in rec.calls if isinstance(c, str)][0]
        self.assertTrue(kw["start_new_session"])
        self.assertTrue(any(q.startswith("DROP DATABASE") for q in rec.psql_sql()))

    def test_drop_falls_back_to_plain_when_force_is_unsupported(self):
        rec = Recorder(migrate_rc=1, fail_on="WITH (FORCE)")
        with self.assertRaises(schema.SchemaBuildError):
            self.build(rec)
        name = "promote_schema_target_%d" % os.getpid()
        self.assertEqual([q for q in rec.psql_sql() if q.startswith("DROP")],
                         ['DROP DATABASE IF EXISTS "%s" WITH (FORCE)' % name,
                          'DROP DATABASE IF EXISTS "%s"' % name])

    def test_stderr_redacts_the_password_and_url_credentials(self):
        rec = Recorder(migrate_rc=1)

        def popen(cmd, **kw):
            proc = Recorder.popen(rec, cmd, **kw)
            proc.communicate = lambda timeout=None: (
                "", "failed with postgres://admin:s3cret@localhost/x and s3cret and "
                    "postgres://other:hunter2@elsewhere/y")
            return proc
        rec.popen = popen
        with self.assertRaises(schema.SchemaBuildError):
            self.build(rec, cfg_for("postgres://admin:s3cret@localhost:5432/postgres"))
        err = self.stderr.getvalue()
        self.assertIn("failed with", err)
        self.assertNotIn("s3cret", err)
        self.assertNotIn("hunter2", err)

    def test_percent_encoded_password_is_redacted(self):
        text = "bad password p%40ss%2Fw"
        with mock.patch("sys.stderr", io.StringIO()) as err:
            schema._parse_admin_url("postgres://admin:p%40ss%2Fw@localhost/postgres")
            schema._note(text + " and p@ss/w")
        self.assertNotIn("p%40ss%2Fw", err.getvalue())
        self.assertNotIn("p@ss/w", err.getvalue())

    def test_worktree_add_disables_repo_hooks(self):
        rec = Recorder()
        self.build(rec)
        add = [c for c in rec.git_raw() if "worktree" in c and "add" in c][0]
        self.assertEqual(add[1:3], ["-c", "core.hooksPath=/dev/null"])

    def test_database_url_passed_in_child_env_and_points_at_created_db(self):
        rec = Recorder(columns=[COL])
        snap = self.build(rec)
        name = "promote_schema_target_%d" % os.getpid()
        migrate = [(c, kw) for c, kw in rec.calls if isinstance(c, str)]
        self.assertEqual(len(migrate), 1)
        cmd, kw = migrate[0]
        self.assertEqual(cmd, "run-migrations")
        self.assertTrue(kw["shell"])
        self.assertEqual(kw["env"]["DATABASE_URL"],
                         "postgres://admin:s3cret@localhost:5432/" + name)
        self.assertTrue(kw["cwd"].endswith("worktree"))
        self.assertEqual(rec.psql_sql()[0], 'CREATE DATABASE "%s"' % name)
        self.assertEqual(snap["tables"]["t"]["columns"]["a"],
                         {"type": "integer", "nullable": False, "default": None})

    def test_child_env_names_the_main_checkout_and_the_side(self):
        for label in ("target", "source"):
            rec = Recorder()
            with mock.patch.object(schema, "_main_checkout", return_value="/main") as main:
                self.build(rec, label=label)
            main.assert_called_once_with("/repo")
            env = [kw["env"] for c, kw in rec.calls if isinstance(c, str)][0]
            self.assertEqual((env["PROMOTE_REPO"], env["PROMOTE_SIDE"]), ("/main", label))

    def test_main_checkout_is_found_from_inside_a_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = helpers.make_repo(tmp)
            helpers.commit(repo, {"a": "1"}, "init")
            extra = os.path.join(tmp, "extra wt")
            helpers.git(repo, "worktree", "add", "-q", "--detach", extra)
            self.assertEqual(os.path.realpath(schema._main_checkout(extra)), os.path.realpath(repo))
            self.assertEqual(os.path.realpath(schema._main_checkout(repo)), os.path.realpath(repo))

    def test_main_checkout_falls_back_to_the_repo_when_git_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(schema._main_checkout(tmp), tmp)

    def test_password_never_on_a_command_line(self):
        rec = Recorder()
        self.build(rec)
        for cmd, _ in rec.calls:
            if not isinstance(cmd, str):
                self.assertNotIn("s3cret", " ".join(cmd))

    def test_overrides_existing_database_url(self):
        rec = Recorder()
        with mock.patch.dict(os.environ, {"DATABASE_URL": "postgres://prod/real"}):
            self.build(rec)
        env = [kw["env"] for c, kw in rec.calls if isinstance(c, str)][0]
        self.assertIn("promote_schema_target_", env["DATABASE_URL"])

    def test_cleanup_runs_when_migrate_fails(self):
        rec = Recorder(migrate_rc=1)
        with self.assertRaises(schema.SchemaBuildError) as cm:
            self.build(rec, label="source")
        self.assertEqual(str(cm.exception), "migrate command failed")
        name = "promote_schema_source_%d" % os.getpid()
        self.assertEqual([q for q in rec.psql_sql() if "DATABASE" in q],
                         ['CREATE DATABASE "%s"' % name,
                          'DROP DATABASE IF EXISTS "%s" WITH (FORCE)' % name])
        verbs = [tuple(a[:2]) for a in rec.git_args() if a[0] == "worktree"]
        self.assertNotIn(("worktree", "prune"), verbs)
        changing = [v for v in verbs if v != ("worktree", "list")]  # list only reads
        self.assertEqual(changing, [("worktree", "add"), ("worktree", "remove")])
        self.assertIn("--force", [a for a in rec.git_args() if tuple(a[:2]) == ("worktree", "remove")][0])

    def test_failed_create_drops_nothing(self):
        rec = Recorder(fail_on="CREATE DATABASE")
        with self.assertRaises(schema.SchemaBuildError) as cm:
            self.build(rec)
        self.assertEqual(str(cm.exception), "local Postgres not reachable")
        self.assertFalse([q for q in rec.psql_sql() if "DROP" in q])
        self.assertEqual(rec.git_args(), [])

    def test_migrate_that_creates_no_tables_is_not_a_verified_empty_schema(self):
        rec = Recorder(columns=[], answers={"pg_enum": [["mood", "ok"]]})
        with self.assertRaises(schema.SchemaBuildError) as cm:
            self.build(rec)
        self.assertEqual(str(cm.exception), "migrate command created no tables")
        self.assertTrue(any(q.startswith("DROP DATABASE") for q in rec.psql_sql()))

    def test_reason_never_carries_tool_output(self):
        rec = Recorder(migrate_rc=1)
        with self.assertRaises(schema.SchemaBuildError) as cm:
            self.build(rec)
        self.assertNotIn("boom", str(cm.exception))

    def test_parses_types_nullability_defaults_and_skips_nothing(self):
        cols = [["t", "n", "YES", "", "character varying", "255", "", "", "varchar"],
                ["t", "m", "NO", "0.00", "numeric", "", "10", "2", "numeric"],
                ["t", "tags", "YES", "", "ARRAY", "", "", "", "_text"],
                ["t", "kind", "NO", "'a'::kind", "USER-DEFINED", "", "", "", "kind"]]
        c = self.build(Recorder(columns=cols))["tables"]["t"]["columns"]
        self.assertEqual(c["n"], {"type": "character varying(255)", "nullable": True, "default": None})
        self.assertEqual(c["m"], {"type": "numeric(10,2)", "nullable": False, "default": "0.00"})
        self.assertEqual(c["tags"]["type"], "_text")
        self.assertEqual(c["kind"]["type"], "kind")

    def test_reads_view_and_materialized_view_columns(self):
        rec = Recorder(columns=[COL], answers={
            "pg_views": [["sold", " SELECT t.a FROM t;"], ["mv", " SELECT t.b FROM t;"]],
            "pg_attribute": [["sold", "a", "integer"], ["sold", "n", "bigint"], ["mv", "b", "text[]"]]})
        views = self.build(rec)["views"]
        self.assertEqual(views, {
            "sold": {"definition": " SELECT t.a FROM t;", "columns": {"a": col("integer"), "n": col("bigint")}},
            "mv": {"definition": " SELECT t.b FROM t;", "columns": {"b": col("text[]")}}})
        sql = next(q for q in rec.psql_sql() if "pg_attribute" in q)
        self.assertIn("relkind IN ('v', 'm')", sql)
        self.assertIn("NOT a.attisdropped", sql)

    def test_migrations_table_excluded_from_query(self):
        rec = Recorder()
        self.build(rec, cfg_for(migrations_table="my_migs"))
        self.assertTrue(any("<> 'my_migs'" in q for q in rec.psql_sql()))
        rec = Recorder()
        self.build(rec)
        self.assertTrue(any("<> 'seaql_migrations'" in q for q in rec.psql_sql()))


class CliTests(unittest.TestCase):
    def test_wrong_argument_count_is_usage_exit_2(self):
        with mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(schema.main([]), 2)
            self.assertEqual(schema.main(["only-one"]), 2)

    def test_arguments_are_base_then_source(self):
        cfg = cfg_for()
        seen = {}

        def fake_section(repo, c, source, base):
            seen.update(source=source, base=base)
            return {"verified": True}
        out = io.StringIO()
        with mock.patch("gitutil.toplevel", return_value="/repo"), \
                mock.patch("config.load", return_value=cfg), \
                mock.patch("gitutil.git", side_effect=lambda repo, *a: "sha-" + a[-1].split("^")[0]), \
                mock.patch.object(schema, "section", fake_section), mock.patch("sys.stdout", out):
            self.assertEqual(schema.main(["BASE", "SOURCE"]), 0)
        self.assertEqual(seen, {"source": "sha-SOURCE", "base": "sha-BASE"})
        self.assertEqual(json.loads(out.getvalue()), {"verified": True})


class FindPsqlTests(unittest.TestCase):
    def find(self, configured, on_path=(), files=()):
        which = lambda c: c if c in on_path else None
        with mock.patch("shutil.which", which), \
                mock.patch("os.path.isfile", lambda p: p in files), \
                mock.patch("os.access", lambda p, m: True):
            return schema._find_psql(configured)

    def test_config_value_wins(self):
        self.assertEqual(self.find("/x/psql", ["/x/psql", "psql"], schema.PSQL_FALLBACKS), "/x/psql")

    def test_path_before_fallbacks(self):
        self.assertEqual(self.find(None, ["psql"], schema.PSQL_FALLBACKS), "psql")

    def test_unusable_config_value_falls_through(self):
        self.assertEqual(self.find("/nope", ["psql"]), "psql")

    def test_fallbacks_in_order(self):
        self.assertEqual(self.find(None, (), schema.PSQL_FALLBACKS), schema.PSQL_FALLBACKS[0])
        self.assertEqual(self.find(None, (), schema.PSQL_FALLBACKS[1:]), schema.PSQL_FALLBACKS[1])

    def test_none_found(self):
        with self.assertRaises(schema.SchemaBuildError) as cm:
            self.find(None)
        self.assertEqual(str(cm.exception), "psql not found")


class SectionTests(unittest.TestCase):
    def repo_with_migrations(self, tmp, files):
        repo = helpers.make_repo(tmp)
        base = helpers.commit(repo, {"README": "x"}, "base")
        head = helpers.commit(repo, files, "head")
        return repo, base, head

    def run_section(self, repo, cfg, head, base, side_effect):
        with mock.patch.object(schema, "build_snapshot", side_effect=side_effect), \
                mock.patch("sys.stderr"):
            return schema.section(repo, cfg, head, base)

    def test_section_falls_back_to_static_scan_unverified(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, base, head = self.repo_with_migrations(tmp, {
                "migrations/m1.rs": 'fn up() { t.drop_column(Alias::new("a")); }\n'
                                    'fn down() {}\n'})
            err = schema.SchemaBuildError("local Postgres not reachable")
            out = self.run_section(repo, cfg_for(critical_action="tell the data team"),
                                   head, base, err)
        self.assertFalse(out["verified"])
        self.assertEqual(out["unverified_reason"], "local Postgres not reachable")
        self.assertEqual(out["changes"], [{
            "id": "dm-1", "level": "CRITICAL", "kind": "column_removed", "table": "",
            "column": "a", "before": "", "after": "", "action": "tell the data team"}])

    def test_fallback_kind_mapping_and_rename_names(self):
        scan = {"renames": {("t", "old", "new")}, "migrations": [], "destructive": [
            {"kind": "rename_column", "table": "t", "column": "old", "file": "f"},
            {"kind": "modify_column", "table": "t", "column": "x", "file": "f"},
            {"kind": "alter_column_type", "table": "t", "column": "y", "file": "f"},
            {"kind": "drop_table", "table": "u", "column": "", "file": "f"},
            {"kind": "rename_table", "table": "w", "column": "", "file": "f"},
            {"kind": "drop_view", "table": "v", "column": "", "file": "f"},
            {"kind": "rename_view", "table": "rv", "column": "", "file": "f"},
            {"kind": "move_view", "table": "mv", "column": "", "file": "f"},
            {"kind": "move_table", "table": "mt", "column": "", "file": "f"}]}
        rows = {(r["kind"], r["table"], r["column"], r["before"], r["after"])
                for r in schema._fallback_changes(scan)}
        self.assertEqual(rows, {
            ("column_renamed", "t", "old", "old", "new"),
            ("column_type_changed", "t", "x", "", ""),
            ("column_type_changed", "t", "y", "", ""),
            ("table_removed", "u", "", "", ""),
            ("table_removed", "w", "", "", ""),
            ("view_removed", "v", "", "", ""),
            ("view_removed", "rv", "", "", ""),
            ("view_removed", "mv", "", "", ""),
            ("table_removed", "mt", "", "", "")})

    def test_section_fills_action_on_critical_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, base, head = self.repo_with_migrations(tmp, {"migrations/m1.sql": "select 1;\n"})
            before = snap({"t": {"columns": {"a": col(), "b": col()}}})
            after = snap({"t": {"columns": {"a": col(), "c": col()}}})
            out = self.run_section(repo, cfg_for(critical_action="notify"), head, base,
                                   [before, after])
        self.assertTrue(out["verified"])
        self.assertIsNone(out["unverified_reason"])
        self.assertEqual([(c["id"], c["level"], c["kind"], c["action"]) for c in out["changes"]],
                         [("dm-1", "CRITICAL", "column_removed", "notify"),
                          ("dm-2", "OK", "column_added", "")])

    def test_section_without_critical_action_gives_empty_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, base, head = self.repo_with_migrations(tmp, {"migrations/m1.sql": "select 1;\n"})
            out = self.run_section(repo, cfg_for(), head, base,
                                   [snap({"t": {"columns": {"a": col()}}}), snap()])
        self.assertEqual(out["changes"][0]["action"], "")

    def test_section_uses_scanned_renames_in_verified_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, base, head = self.repo_with_migrations(tmp, {
                "migrations/m1.sql": "ALTER TABLE t RENAME COLUMN a TO b;\n"})
            out = self.run_section(repo, cfg_for(), head, base, [
                snap({"t": {"columns": {"a": col()}}}), snap({"t": {"columns": {"b": col()}}})])
        self.assertEqual([c["kind"] for c in out["changes"]], ["column_renamed"])

    def test_invalid_down_refuses_pattern_is_a_config_error_before_any_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, base, head = self.repo_with_migrations(tmp, {"migrations/m1.rs": "fn up() {}\n"})
            with mock.patch.object(schema, "build_snapshot", return_value=snap()) as build, \
                    self.assertRaises(schema.gitutil.ConfigError) as cm:
                schema.section(repo, cfg_for(down_refuses_pattern="(oops"), head, base)
        self.assertIn("schema.down_refuses_pattern", str(cm.exception))
        build.assert_not_called()

    def test_cli_invalid_down_refuses_pattern_exits_4(self):
        err = io.StringIO()
        with mock.patch("gitutil.toplevel", return_value="/repo"), \
                mock.patch("config.load", return_value=cfg_for(down_refuses_pattern="(oops")), \
                mock.patch("gitutil.git", side_effect=lambda repo, *a: "sha"), \
                mock.patch.object(schema, "static_scan", return_value={"renames": set(), "destructive": [],
                                                                       "migrations": ["m/m1.rs"]}), \
                mock.patch.object(schema, "build_snapshot", return_value=snap()), \
                mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stderr", err):
            self.assertEqual(schema.main(["TARGET", "SOURCE"]), 4)
        self.assertIn("schema.down_refuses_pattern", err.getvalue())

    def test_section_without_down_refuses_pattern_checks_no_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, base, head = self.repo_with_migrations(tmp, {"migrations/m1.rs": "fn up() {}\n"})
            out = self.run_section(repo, cfg_for(), head, base, [snap(), snap()])
        self.assertEqual(out["migrations"], [{"name": "m1.rs", "roll_forward_only": None}])

    def test_section_lists_new_migrations_with_roll_forward_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, base, head = self.repo_with_migrations(tmp, {
                "migrations/m1.rs": "fn up() {}\nfn down() { panic!(\"cannot roll back\") }\n",
                "migrations/m2.rs": "fn up() {}\nfn down() {}\n"})
            out = self.run_section(repo, cfg_for(down_refuses_pattern="cannot roll back"),
                                   head, base, [snap(), snap()])
        self.assertEqual(out["migrations"], [{"name": "m1.rs", "roll_forward_only": True},
                                             {"name": "m2.rs", "roll_forward_only": False}])


PROMOTE_PG_URL = os.environ.get("PROMOTE_PG_URL")

SCHEMA_ONE = """
CREATE TYPE mood AS ENUM ('sad', 'ok');
CREATE TABLE seaql_migrations (version text);
CREATE TABLE t (
    a integer NOT NULL,
    b text,
    name varchar(50),
    nick text,
    price numeric(10,2) NOT NULL DEFAULT 0,
    tags text[],
    CONSTRAINT t_a_positive CHECK (a > 0));
CREATE VIEW v AS SELECT a FROM t;
CREATE VIEW sold AS SELECT a, count(*) AS n, max(price) AS last FROM t GROUP BY a;
CREATE VIEW positive AS SELECT a FROM t WHERE a > 0;
CREATE MATERIALIZED VIEW mv AS SELECT a, nick FROM t;
CREATE MATERIALIZED VIEW mv_old AS SELECT a FROM t;
"""
SCHEMA_TWO = """
CREATE TYPE mood AS ENUM ('sad', 'ok', 'happy');
CREATE TABLE seaql_migrations (version text);
CREATE TABLE t (
    a integer NOT NULL,
    name text,
    nick text NOT NULL,
    price numeric(10,2) NOT NULL DEFAULT 0,
    tags text[],
    CONSTRAINT t_a_positive CHECK (a >= 0));
CREATE VIEW v AS SELECT a, name FROM t;
CREATE VIEW sold AS SELECT a, count(*) AS n FROM t GROUP BY a;
CREATE VIEW positive AS SELECT a FROM t WHERE a > 1;
CREATE MATERIALIZED VIEW mv AS SELECT a FROM t;
"""


def _row(level, kind, table, column="", before="", after=""):
    return {"level": level, "kind": kind, "table": table, "column": column,
            "before": before, "after": after}


@unittest.skipUnless(PROMOTE_PG_URL, "set PROMOTE_PG_URL to a local Postgres admin URL")
class RealPostgresTests(unittest.TestCase):
    def test_real_postgres_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = helpers.make_repo(tmp)
            first = helpers.commit(repo, {"schema.sql": SCHEMA_ONE}, "one")
            second = helpers.commit(repo, {"schema.sql": SCHEMA_TWO}, "two")
            psql = schema._find_psql(None)
            cfg = cfg_for(PROMOTE_PG_URL, migrations_path="migrations",
                          migrate_cmd='%s "$DATABASE_URL" -v ON_ERROR_STOP=1 -q -f schema.sql'
                                      % shlex.quote(psql))
            before = schema.build_snapshot(repo, first, cfg, "target")
            after = schema.build_snapshot(repo, second, cfg, "source")
            self.assertNotIn("seaql_migrations", before["tables"])
            cols = before["tables"]["t"]["columns"]
            self.assertEqual(cols["a"], {"type": "integer", "nullable": False, "default": None})
            self.assertEqual(cols["name"]["type"], "character varying(50)")
            self.assertEqual(cols["price"]["type"], "numeric(10,2)")
            self.assertEqual(cols["price"]["default"], "0")
            self.assertEqual(cols["tags"]["type"], "_text")
            self.assertEqual(before["enums"], {"mood": ["sad", "ok"]})
            self.assertEqual({v: sorted(d["columns"]) for v, d in before["views"].items()},
                             {"v": ["a"], "sold": ["a", "last", "n"], "positive": ["a"],
                              "mv": ["a", "nick"], "mv_old": ["a"]})
            self.assertEqual(before["views"]["sold"]["columns"]["n"],
                             {"type": "bigint", "nullable": True, "default": None})
            self.assertEqual(before["views"]["mv"]["columns"]["nick"]["type"], "text")
            rows = schema.diff(before, after, set())
            self.assertEqual(rows, [
                _row("CRITICAL", "column_removed", "mv", "nick"),      # materialized view loses a column
                _row("CRITICAL", "view_removed", "mv_old"),
                _row("CRITICAL", "column_removed", "sold", "last"),    # view loses a column
                _row("CRITICAL", "column_removed", "t", "b"),
                _row("CRITICAL", "column_type_changed", "t", "name",
                     "character varying(50)", "text"),
                _row("WARNING", "enum_changed", "mood", "", "sad,ok", "sad,ok,happy"),
                _row("WARNING", "view_changed", "positive"),           # definition only, columns unchanged
                _row("WARNING", "column_not_null", "t", "nick"),
                _row("WARNING", "check_changed", "t", "t_a_positive",
                     "CHECK ((a > 0))", "CHECK ((a >= 0))"),
                _row("OK", "column_added", "v", "name")])
            self.assertEqual(helpers.git(repo, "worktree", "list").count("\n"), 0)
            admin = schema._parse_admin_url(PROMOTE_PG_URL)
            admin["psql"] = psql
            left = schema._psql(admin, admin["admin_db"],
                                "SELECT datname FROM pg_database WHERE datname LIKE 'promote\\_schema\\_%'")
            self.assertEqual(left.strip(), "")


if __name__ == "__main__":
    unittest.main()
