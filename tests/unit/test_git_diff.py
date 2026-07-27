from ai_sql_reviewer.git.repository import parse_added_ranges


def test_parses_only_nonempty_new_ranges() -> None:
    diff = """@@ -1,2 +1,0 @@
-old
@@ -10,2 +8,4 @@
 line
@@ -20 +20 @@
 line
"""
    assert parse_added_ranges(diff) == [(8, 11), (20, 20)]


def test_new_file_range() -> None:
    assert parse_added_ranges("@@ -0,0 +1,12 @@") == [(1, 12)]
