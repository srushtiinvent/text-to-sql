"""Visitor uploads: CSV / Excel / SQLite become a private, temporary, read-only database."""
import io
import sqlite3
import time

import pytest

from t2s.execute.sqlite_exec import SQLiteExecutor
from t2s.uploads import UploadError, UploadStore, safe_name


@pytest.fixture
def store(tmp_path):
    return UploadStore(tmp_path / "up", ttl_s=60, max_mb=1, max_tables=3, max_rows=100,
                       max_active=5, per_ip_per_hour=4)


def rows(up, sql):
    return SQLiteExecutor(up.path).run(sql).rows


def test_safe_names():
    assert safe_name("Employee Name", "x") == "employee_name"
    assert safe_name("  2024 Salary (INR) ", "x") == "c_2024_salary_inr"
    assert safe_name("%%%", "column_3") == "column_3"


def test_csv_becomes_typed_table(store):
    data = b"Employee Name,Dept,Salary,Rating,Emp ID\nAsha,HR,50000,4.5,007\nRavi,IT,62000,3.9,012\n,,,,\n"
    up = store.add(data, "Staff List.csv", "1.1.1.1")
    t = up.tables[0]
    assert t["name"] == "staff_list" and t["rows"] == 2
    assert [(c["name"], c["type"]) for c in t["columns"]] == [
        ("employee_name", "TEXT"), ("dept", "TEXT"), ("salary", "INTEGER"),
        ("rating", "REAL"), ("emp_id", "TEXT")]           # "007" keeps its leading zero
    assert rows(up, "SELECT SUM(salary), MAX(emp_id) FROM staff_list") == [(112000, "012")]


def test_semicolon_csv_and_duplicate_headers(store):
    up = store.add("name;name;city\nA;B;Pune\n".encode(), "x.csv", "1.1.1.1")
    assert [c["name"] for c in up.tables[0]["columns"]] == ["name", "name_2", "city"]


def test_excel_sheets_become_tables(store):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Employees"
    ws.append(["Name", "Joined"])
    ws.append(["Asha", "2024-01-05"])
    wb.create_sheet("Empty")
    ws2 = wb.create_sheet("Leave Records")
    ws2.append(["Name", "Days"])
    ws2.append(["Asha", 3])
    buf = io.BytesIO()
    wb.save(buf)
    up = store.add(buf.getvalue(), "hr.xlsx", "1.1.1.1")
    assert [t["name"] for t in up.tables] == ["employees", "leave_records"]
    assert rows(up, "SELECT days FROM leave_records") == [(3,)]


def test_more_files_go_into_the_same_upload(store):
    up = store.add(b"a\n1\n", "one.csv", "1.1.1.1")
    up2 = store.add(b"b\n2\n", "one.csv", "1.1.1.1", into=up.id)
    assert up2.id == up.id and [t["name"] for t in up2.tables] == ["one", "one_2"]
    with pytest.raises(UploadError):  # someone else can't add to it
        store.add(b"c\n3\n", "x.csv", "9.9.9.9", into=up.id)


def test_failed_add_leaves_upload_unchanged(store):
    up = store.add(b"a\n1\n", "one.csv", "1.1.1.1")
    with pytest.raises(UploadError):
        store.add(b"h\n" + b"1\n" * 150, "big.csv", "1.1.1.1", into=up.id)  # > max_rows
    assert rows(up, "SELECT name FROM sqlite_master WHERE type='table'") == [("one",)]


def _sqlite_bytes(tmp_path, ddl):
    p = tmp_path / "x.db"
    conn = sqlite3.connect(p)
    conn.executescript(ddl)
    conn.close()
    return p.read_bytes()


def test_sqlite_upload_is_read_only(store, tmp_path):
    data = _sqlite_bytes(tmp_path, "CREATE TABLE t(id INTEGER PRIMARY KEY, v TEXT); INSERT INTO t VALUES (1,'x');")
    up = store.add(data, "my.sqlite", "1.1.1.1")
    assert up.tables[0]["name"] == "t" and up.tables[0]["rows"] == 1
    assert rows(up, "SELECT v FROM t") == [("x",)]
    with pytest.raises(Exception):
        SQLiteExecutor(up.path).run("DELETE FROM t")


def test_sqlite_with_trigger_is_rejected(store, tmp_path):
    data = _sqlite_bytes(tmp_path, "CREATE TABLE t(a); CREATE TRIGGER tr AFTER INSERT ON t BEGIN SELECT 1; END;")
    with pytest.raises(UploadError, match="triggers"):
        store.add(data, "evil.sqlite", "1.1.1.1")
    assert not list(store.root.iterdir())  # nothing left behind


@pytest.mark.parametrize("data,name,msg", [
    (b"", "a.csv", "empty"),
    (b"x" * (1024 * 1024 + 1), "a.csv", "at most"),
    (b"hello", "a.pdf", "CSV, Excel"),
    (b"SQLite format 3\x00garbage", "a.db", "SQLite"),
])
def test_bad_files(store, data, name, msg):
    with pytest.raises(UploadError, match=msg):
        store.add(data, name, "1.1.1.1")


def test_limits_per_ip_and_expiry(store):
    for _ in range(4):
        store.add(b"a\n1\n", "a.csv", "2.2.2.2")
    with pytest.raises(UploadError, match="an hour"):
        store.add(b"a\n1\n", "a.csv", "2.2.2.2")
    up = store.add(b"a\n1\n", "a.csv", "3.3.3.3")
    up.expires = time.time() - 1
    assert store.get(up.id) is None and up.id in store.expired()
    store.remove(up.id)
    assert not up.path.exists()


def test_ids_are_private_and_recognised(store):
    up = store.add(b"a\n1\n", "a.csv", "1.1.1.1")
    assert UploadStore.is_upload(up.id) and len(up.id) == len("upload_") + 20
    assert not UploadStore.is_upload("shop") and not UploadStore.is_upload("upload_../../etc")
