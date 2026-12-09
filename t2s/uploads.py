"""Visitor uploads: CSV, Excel or SQLite files become a private, temporary SQLite database.

Each upload gets an unguessable id that doubles as its database name, so only the
browser that uploaded it can ask about it. Files are deleted after `ttl` and on restart.

CSV and Excel are copied into a fresh database built here, so nothing from the file
runs as SQL. A SQLite file is kept as it is but checked first: it must be a valid
database with plain tables only (no triggers or virtual tables), and it is only ever
opened read-only with trusted_schema off (see execute/sqlite_exec.py).
"""
from __future__ import annotations

import csv
import io
import re
import secrets
import shutil
import sqlite3
import tempfile
import time
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime
from pathlib import Path

PREFIX = "upload_"
SQLITE_MAGIC = b"SQLite format 3\x00"
_ID = re.compile(r"^upload_[a-z0-9]{20}$")


class UploadError(ValueError):
    """A problem with the visitor's file, worded for the visitor."""


# ------------------------------------------------------------------- naming

def safe_name(raw: str, fallback: str) -> str:
    """Turn a header or file name into a plain SQL identifier: 'Employee Name' -> employee_name."""
    s = re.sub(r"[^0-9a-zA-Z]+", "_", str(raw or "").strip()).strip("_").lower()
    if not s:
        s = fallback
    if s[0].isdigit():
        s = "c_" + s
    return s[:60]


def _dedupe(names: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for n in names:
        if n in seen:
            seen[n] += 1
            n = f"{n}_{seen[n]}"
        seen.setdefault(n, 1)
        out.append(n)
    return out


# ------------------------------------------------------------- conversion

def _cell(v):
    if v is None:
        return None
    if isinstance(v, (datetime, date, dtime)):
        return v.isoformat()
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return v
    s = str(v).strip()
    return s if s != "" else None


# "007" stays text in both: a leading zero means an ID or code, not a number.
_INT = re.compile(r"^[+-]?(0|[1-9]\d{0,17})$")
_REAL = re.compile(r"^[+-]?((0|[1-9]\d*)(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


def _column_type(values: list) -> str:
    seen = [v for v in values if v is not None]
    if not seen:
        return "TEXT"
    if all((isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, str) and _INT.match(v))
           for v in seen):
        return "INTEGER"
    if all(isinstance(v, (int, float)) or (isinstance(v, str) and _REAL.match(v)) for v in seen):
        return "REAL"
    return "TEXT"


def _convert(v, typ: str):
    if v is None:
        return None
    if typ == "INTEGER":
        return int(v)
    if typ == "REAL":
        return float(v)
    return v if isinstance(v, str) else str(v)


def _write_table(conn: sqlite3.Connection, table: str, header: list, rows: list[list],
                 max_rows: int) -> dict:
    if not header or all(_cell(h) is None for h in header):
        raise UploadError(f"'{table}' has no header row. The first row should name each column.")
    if len(rows) > max_rows:
        raise UploadError(f"'{table}' has more than {max_rows:,} rows.")
    cols = _dedupe([safe_name(h, f"column_{i + 1}") for i, h in enumerate(header)])
    width = len(cols)
    rows = [(list(r) + [None] * width)[:width] for r in rows]
    rows = [[_cell(v) for v in r] for r in rows if any(_cell(v) is not None for v in r)]
    types = [_column_type([r[i] for r in rows]) for i in range(width)]
    col_sql = ", ".join(f'"{c}" {t}' for c, t in zip(cols, types))
    conn.execute(f'CREATE TABLE "{table}" ({col_sql})')
    conn.executemany(f'INSERT INTO "{table}" VALUES ({", ".join("?" * width)})',
                     ([_convert(v, t) for v, t in zip(r, types)] for r in rows))
    return {"name": table, "rows": len(rows),
            "columns": [{"name": c, "type": t, "from": str(h) if h is not None else ""}
                        for c, t, h in zip(cols, types, header + [None] * (width - len(header)))]}


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise UploadError("Could not read the file's text encoding. Save it as UTF-8 CSV and try again.")


def csv_tables(data: bytes, filename: str, max_rows: int) -> list[tuple[str, list, list[list]]]:
    text = _decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:65536], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    if len(rows) > max_rows + 1:
        raise UploadError(f"'{filename}' has more than {max_rows:,} rows.")
    if not rows:
        raise UploadError(f"'{filename}' is empty.")
    return [(safe_name(Path(filename).stem, "data"), rows[0], rows[1:])]


def excel_tables(data: bytes, filename: str, max_rows: int, max_tables: int):
    try:
        from openpyxl import load_workbook
    except ImportError as e:  # pragma: no cover
        raise UploadError("Excel files are not supported on this server. Upload a CSV instead.") from e
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:
        raise UploadError(f"Could not open '{filename}' as an Excel file (.xlsx).") from e
    out = []
    try:
        for ws in wb.worksheets:
            rows = []
            for row in ws.iter_rows(values_only=True):
                rows.append(list(row))
                if len(rows) > max_rows + 1:
                    raise UploadError(f"Sheet '{ws.title}' has more than {max_rows:,} rows.")
            while rows and all(_cell(v) is None for v in rows[-1]):
                rows.pop()
            while rows and all(_cell(v) is None for v in rows[0]):
                rows.pop(0)
            if rows:
                out.append((safe_name(ws.title, "sheet"), rows[0], rows[1:]))
            if len(out) > max_tables:
                raise UploadError(f"'{filename}' has more than {max_tables} sheets with data.")
    finally:
        wb.close()
    if not out:
        raise UploadError(f"'{filename}' has no data.")
    return out


def check_sqlite(path: Path, max_tables: int) -> list[dict]:
    """Validate a visitor's SQLite file and describe its tables. Raises UploadError."""
    with path.open("rb") as f:
        if f.read(16) != SQLITE_MAGIC:
            raise UploadError("That file is not a SQLite database.")
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            conn.execute("PRAGMA trusted_schema = OFF")
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise UploadError("The SQLite file is damaged.")
            objects = conn.execute("SELECT type, name, sql FROM sqlite_master").fetchall()
            if any(t == "trigger" for t, _, _ in objects):
                raise UploadError("SQLite files with triggers are not accepted.")
            if any(t == "table" and (sql or "").lstrip().upper().startswith("CREATE VIRTUAL")
                   for t, _, sql in objects):
                raise UploadError("SQLite files with virtual tables are not accepted.")
            tables = [n for t, n, _ in objects if t == "table" and not n.startswith("sqlite_")]
            if not tables:
                raise UploadError("The SQLite file has no tables.")
            if len(tables) > max_tables:
                raise UploadError(f"The SQLite file has more than {max_tables} tables.")
            out = []
            for t in tables:
                cols = conn.execute(f'PRAGMA table_info("{t}")').fetchall()
                n = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                out.append({"name": t, "rows": n,
                            "columns": [{"name": c[1], "type": c[2] or "", "from": c[1]} for c in cols]})
            return out
        finally:
            conn.close()
    except sqlite3.DatabaseError as e:
        raise UploadError("Could not open the SQLite file.") from e


# ------------------------------------------------------------------ store

@dataclass
class Upload:
    id: str
    path: Path
    created: float
    expires: float
    owner_ip: str
    kind: str  # "built" (from CSV/Excel) or "sqlite"
    tables: list[dict] = field(default_factory=list)
    files: list[str] = field(default_factory=list)

    def public(self) -> dict:
        return {"id": self.id, "tables": self.tables, "files": self.files,
                "expires_in_s": max(0, int(self.expires - time.time()))}


class UploadStore:
    def __init__(self, root: Path | None = None, *, ttl_s: float = 3600, max_mb: float = 10,
                 max_tables: int = 10, max_rows: int = 200_000, max_active: int = 100,
                 per_ip_per_hour: int = 10):
        self.root = root or Path(tempfile.gettempdir()) / "t2s-uploads"
        shutil.rmtree(self.root, ignore_errors=True)  # nothing survives a restart
        self.root.mkdir(parents=True, exist_ok=True)
        self.ttl_s, self.max_bytes = ttl_s, int(max_mb * 1024 * 1024)
        self.max_tables, self.max_rows = max_tables, max_rows
        self.max_active, self.per_ip_per_hour = max_active, per_ip_per_hour
        self.items: dict[str, Upload] = {}
        self._recent: dict[str, list[float]] = {}

    @staticmethod
    def is_upload(name: str) -> bool:
        return bool(_ID.match(name or ""))

    def get(self, upload_id: str) -> Upload | None:
        u = self.items.get(upload_id)
        return u if u and u.expires > time.time() else None

    def expired(self) -> list[str]:
        now = time.time()
        return [i for i, u in self.items.items() if u.expires <= now]

    def remove(self, upload_id: str) -> None:
        u = self.items.pop(upload_id, None)
        if u:
            u.path.unlink(missing_ok=True)

    def prune_recent(self) -> None:
        """Forget upload timestamps older than an hour (they only feed the per-hour limit)."""
        now = time.time()
        for ip in list(self._recent):
            kept = [t for t in self._recent[ip] if now - t < 3600]
            if kept:
                self._recent[ip] = kept
            else:
                del self._recent[ip]

    def _allow(self, ip: str) -> None:
        if len(self.items) >= self.max_active:
            raise UploadError("The server is holding too many uploads right now. Try again in a few minutes.")
        now = time.time()
        recent = [t for t in self._recent.get(ip, []) if now - t < 3600]
        if len(recent) >= self.per_ip_per_hour:
            raise UploadError(f"You can upload {self.per_ip_per_hour} files an hour. Try again later.")
        recent.append(now)
        self._recent[ip] = recent

    def add(self, data: bytes, filename: str, ip: str, into: str | None = None) -> Upload:
        """Store one file. `into` adds CSV/Excel tables to an earlier upload of the same visitor."""
        if len(data) > self.max_bytes:
            raise UploadError(f"Files can be at most {self.max_bytes // (1024 * 1024)} MB.")
        if not data:
            raise UploadError("The file is empty.")
        ext = Path(filename).suffix.lower()
        is_sqlite = data[:16] == SQLITE_MAGIC
        if ext not in (".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".sqlite", ".sqlite3", ".db") and not is_sqlite:
            raise UploadError("Upload a CSV, Excel (.xlsx) or SQLite file.")

        target = self.get(into) if into else None
        if into and (target is None or target.owner_ip != ip):
            raise UploadError("That upload has expired. Upload your files again.")
        if target is None:
            self._allow(ip)

        if is_sqlite:
            if target is not None:
                raise UploadError("A SQLite file can't be added to other files. Upload it on its own.")
            uid = PREFIX + secrets.token_hex(10)
            path = self.root / f"{uid}.sqlite"
            path.write_bytes(data)
            try:
                tables = check_sqlite(path, self.max_tables)
                conn = sqlite3.connect(path)  # our own copy: switch a WAL file to a plain one
                conn.execute("PRAGMA journal_mode = DELETE")
                conn.close()
            except Exception:
                path.unlink(missing_ok=True)
                raise
            now = time.time()
            up = Upload(uid, path, now, now + self.ttl_s, ip, "sqlite", tables, [filename])
            self.items[uid] = up
            return up

        if ext in (".xlsx", ".xlsm"):
            parsed = excel_tables(data, filename, self.max_rows, self.max_tables)
        else:
            parsed = csv_tables(data, filename, self.max_rows)

        if target is not None:
            if target.kind != "built":
                raise UploadError("Files can't be added to an uploaded SQLite database.")
            up, path = target, target.path
        else:
            uid = PREFIX + secrets.token_hex(10)
            path = self.root / f"{uid}.sqlite"
            now = time.time()
            up = Upload(uid, path, now, now + self.ttl_s, ip, "built")
        existing = {t["name"] for t in up.tables}
        if len(existing) + len(parsed) > self.max_tables:
            raise UploadError(f"At most {self.max_tables} tables per upload.")

        conn = sqlite3.connect(path, isolation_level=None)  # explicit BEGIN: CREATE TABLE rolls back too
        conn.execute("BEGIN")
        try:
            added = []
            for table, header, rows in parsed:
                name = table
                n = 2
                while name in existing:
                    name, n = f"{table}_{n}", n + 1
                existing.add(name)
                added.append(_write_table(conn, name, header, rows, self.max_rows))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            conn.close()
            if target is None:
                path.unlink(missing_ok=True)
            raise
        conn.close()
        up.tables += added
        up.files.append(filename)
        self.items[up.id] = up
        return up
