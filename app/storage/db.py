from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS companies (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  exchange TEXT NOT NULL,
  code TEXT NOT NULL,
  name TEXT NOT NULL,
  board TEXT NOT NULL,
  industry TEXT,
  updated_at TEXT DEFAULT (datetime('now')),
  UNIQUE(exchange, code)
);

CREATE TABLE IF NOT EXISTS reports (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  company_id INTEGER NOT NULL REFERENCES companies(id),
  fiscal_year INTEGER NOT NULL,
  period TEXT NOT NULL,
  publish_date TEXT NOT NULL,
  title TEXT NOT NULL,
  source TEXT NOT NULL,
  source_id TEXT NOT NULL,
  source_url TEXT NOT NULL,
  created_at TEXT DEFAULT (datetime('now')),
  UNIQUE(source, source_id)
);

CREATE INDEX IF NOT EXISTS idx_reports_company_year_period
  ON reports(company_id, fiscal_year, period);

CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  report_id INTEGER NOT NULL REFERENCES reports(id),
  file_type TEXT NOT NULL,
  path TEXT NOT NULL,
  sha256 TEXT,
  bytes INTEGER,
  downloaded_at TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_files_report_type
  ON files(report_id, file_type);

-- 任务系统（用于后台同步/重建索引等）
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY,
  type TEXT NOT NULL,
  params_json TEXT NOT NULL,
  status TEXT NOT NULL, -- queued/running/success/failed/canceled
  progress_current INTEGER DEFAULT 0,
  progress_total INTEGER DEFAULT 0,
  started_at TEXT,
  ended_at TEXT,
  error_message TEXT
);

CREATE TABLE IF NOT EXISTS task_events (
  task_id TEXT NOT NULL REFERENCES tasks(id),
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT DEFAULT (datetime('now')),
  level TEXT NOT NULL,        -- info/warn/error
  event_type TEXT NOT NULL,   -- progress/log/metric
  payload_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_task_events_task_id_seq
  ON task_events(task_id, seq);

-- 申万行业（一级）与“板块龙头”缓存
CREATE TABLE IF NOT EXISTS sw_sectors_first (
  code TEXT PRIMARY KEY,      -- 形如 801010.SI
  name TEXT NOT NULL,
  updated_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS sw_sector_leaders_first (
  sector_code TEXT NOT NULL REFERENCES sw_sectors_first(code),
  as_of_date TEXT NOT NULL,   -- YYYY-MM-DD（缓存日期）
  rank INTEGER NOT NULL,      -- 1..N
  stock_code TEXT NOT NULL,   -- 形如 600519.SH
  stock_name TEXT NOT NULL,
  market_cap REAL,            -- 市值（单位随来源，一般为亿元）
  PRIMARY KEY(sector_code, as_of_date, rank)
);

CREATE INDEX IF NOT EXISTS idx_sw_sector_leaders_date
  ON sw_sector_leaders_first(as_of_date);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
    conn.commit()


@dataclass
class CompanyRow:
    id: int
    exchange: str
    code: str
    name: str
    board: str
    industry: str | None
    updated_at: str | None = None


@dataclass
class ReportRow:
    id: int
    company_id: int
    fiscal_year: int
    period: str
    publish_date: str
    title: str
    source: str
    source_id: str
    source_url: str
    created_at: str | None = None


@dataclass
class TaskRow:
    id: str
    type: str
    params_json: str
    status: str
    progress_current: int
    progress_total: int
    started_at: str | None = None
    ended_at: str | None = None
    error_message: str | None = None


@dataclass
class TaskEventRow:
    task_id: str
    seq: int
    ts: str
    level: str
    event_type: str
    payload_json: str


@dataclass
class SwSectorRow:
    code: str
    name: str
    updated_at: str | None = None


@dataclass
class SwLeaderRow:
    sector_code: str
    as_of_date: str
    rank: int
    stock_code: str
    stock_name: str
    market_cap: float | None = None


class DB:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.conn = connect(db_path)
        init_db(self.conn)

    def close(self) -> None:
        self.conn.close()

    def upsert_company(
        self, *, exchange: str, code: str, name: str, board: str, industry: str | None
    ) -> int:
        self.conn.execute(
            """
            INSERT INTO companies(exchange, code, name, board, industry)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(exchange, code) DO UPDATE SET
              name=excluded.name,
              board=excluded.board,
              industry=COALESCE(excluded.industry, companies.industry),
              updated_at=datetime('now')
            """,
            (exchange, code, name, board, industry),
        )
        self.conn.commit()
        row = self.conn.execute(
            "SELECT id FROM companies WHERE exchange=? AND code=?",
            (exchange, code),
        ).fetchone()
        assert row is not None
        return int(row["id"])

    def get_company(self, company_id: int) -> CompanyRow | None:
        row = self.conn.execute("SELECT * FROM companies WHERE id=?", (company_id,)).fetchone()
        if not row:
            return None
        return CompanyRow(**dict(row))

    def list_companies(
        self, *, exchange: str | None = None, board: str | None = None, keyword: str | None = None
    ) -> list[CompanyRow]:
        sql = "SELECT * FROM companies WHERE 1=1"
        params: list[Any] = []
        if exchange:
            sql += " AND exchange=?"
            params.append(exchange)
        if board:
            sql += " AND board=?"
            params.append(board)
        if keyword:
            sql += " AND (code LIKE ? OR name LIKE ?)"
            kw = f"%{keyword}%"
            params += [kw, kw]
        sql += " ORDER BY exchange, code"
        rows = self.conn.execute(sql, params).fetchall()
        return [CompanyRow(**dict(r)) for r in rows]

    def insert_report_if_absent(
        self,
        *,
        company_id: int,
        fiscal_year: int,
        period: str,
        publish_date: str,
        title: str,
        source: str,
        source_id: str,
        source_url: str,
    ) -> int | None:
        cur = self.conn.execute(
            """
            INSERT OR IGNORE INTO reports(
              company_id, fiscal_year, period, publish_date, title, source, source_id, source_url
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (company_id, fiscal_year, period, publish_date, title, source, source_id, source_url),
        )
        self.conn.commit()
        if cur.rowcount == 0:
            return None
        row = self.conn.execute(
            "SELECT id FROM reports WHERE source=? AND source_id=?",
            (source, source_id),
        ).fetchone()
        assert row is not None
        return int(row["id"])

    def get_report_id_by_source(self, *, source: str, source_id: str) -> int | None:
        row = self.conn.execute(
            "SELECT id FROM reports WHERE source=? AND source_id=?",
            (source, source_id),
        ).fetchone()
        return int(row["id"]) if row else None

    def get_report(self, report_id: int) -> ReportRow | None:
        row = self.conn.execute("SELECT * FROM reports WHERE id=?", (report_id,)).fetchone()
        if not row:
            return None
        return ReportRow(**dict(row))

    def list_reports(
        self,
        *,
        company_id: int | None = None,
        exchange: str | None = None,
        board: str | None = None,
        fiscal_year: int | None = None,
        period: str | None = None,
    ) -> list[ReportRow]:
        sql = """
        SELECT r.* FROM reports r
        JOIN companies c ON c.id=r.company_id
        WHERE 1=1
        """
        params: list[Any] = []
        if company_id:
            sql += " AND r.company_id=?"
            params.append(company_id)
        if exchange:
            sql += " AND c.exchange=?"
            params.append(exchange)
        if board:
            sql += " AND c.board=?"
            params.append(board)
        if fiscal_year:
            sql += " AND r.fiscal_year=?"
            params.append(fiscal_year)
        if period:
            sql += " AND r.period=?"
            params.append(period)
        sql += " ORDER BY r.publish_date DESC, r.id DESC"
        rows = self.conn.execute(sql, params).fetchall()
        return [ReportRow(**dict(r)) for r in rows]

    def insert_file(
        self,
        *,
        report_id: int,
        file_type: str,
        path: str,
        sha256: str | None,
        bytes_size: int | None,
    ) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO files(report_id, file_type, path, sha256, bytes)
            VALUES (?, ?, ?, ?, ?)
            """,
            (report_id, file_type, path, sha256, bytes_size),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def get_file_path(self, *, report_id: int, file_type: str) -> str | None:
        row = self.conn.execute(
            "SELECT path FROM files WHERE report_id=? AND file_type=? ORDER BY id DESC LIMIT 1",
            (report_id, file_type),
        ).fetchone()
        return str(row["path"]) if row else None

    # -----------------------------
    # tasks / task_events
    # -----------------------------
    def create_task(self, *, task_id: str, type: str, params: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO tasks(id, type, params_json, status, progress_current, progress_total)
            VALUES (?, ?, ?, 'queued', 0, 0)
            """,
            (task_id, type, json.dumps(params, ensure_ascii=False)),
        )
        self.conn.commit()

    def update_task_status(
        self, *, task_id: str, status: str, error_message: str | None = None
    ) -> None:
        if status == "running":
            self.conn.execute(
                "UPDATE tasks SET status=?, started_at=datetime('now') WHERE id=?",
                (status, task_id),
            )
        elif status in {"success", "failed", "canceled"}:
            self.conn.execute(
                "UPDATE tasks SET status=?, ended_at=datetime('now'), error_message=? WHERE id=?",
                (status, error_message, task_id),
            )
        else:
            self.conn.execute("UPDATE tasks SET status=? WHERE id=?", (status, task_id))
        self.conn.commit()

    def update_task_progress(self, *, task_id: str, current: int, total: int) -> None:
        self.conn.execute(
            "UPDATE tasks SET progress_current=?, progress_total=? WHERE id=?",
            (int(current), int(total), task_id),
        )
        self.conn.commit()

    def append_task_event(
        self,
        *,
        task_id: str,
        level: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO task_events(task_id, level, event_type, payload_json)
            VALUES (?, ?, ?, ?)
            """,
            (task_id, level, event_type, json.dumps(payload, ensure_ascii=False)),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def get_task(self, task_id: str) -> TaskRow | None:
        row = self.conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return TaskRow(**dict(row)) if row else None

    def list_tasks(self, *, limit: int = 50) -> list[TaskRow]:
        rows = self.conn.execute(
            "SELECT * FROM tasks ORDER BY COALESCE(started_at, '9999') DESC, rowid DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        return [TaskRow(**dict(r)) for r in rows]

    def list_task_events(
        self, *, task_id: str, after_seq: int = 0, limit: int = 200
    ) -> list[TaskEventRow]:
        rows = self.conn.execute(
            """
            SELECT task_id, seq, ts, level, event_type, payload_json
            FROM task_events
            WHERE task_id=? AND seq>?
            ORDER BY seq ASC
            LIMIT ?
            """,
            (task_id, int(after_seq), int(limit)),
        ).fetchall()
        return [TaskEventRow(**dict(r)) for r in rows]

    # -----------------------------
    # SW sectors/leaders cache
    # -----------------------------
    def upsert_sw_sectors_first(self, sectors: list[dict[str, str]]) -> None:
        self.conn.executemany(
            """
            INSERT INTO sw_sectors_first(code, name, updated_at)
            VALUES (?, ?, datetime('now'))
            ON CONFLICT(code) DO UPDATE SET
              name=excluded.name,
              updated_at=datetime('now')
            """,
            [(s["code"], s["name"]) for s in sectors],
        )
        self.conn.commit()

    def list_sw_sectors_first(self) -> list[SwSectorRow]:
        rows = self.conn.execute(
            "SELECT code, name, updated_at FROM sw_sectors_first ORDER BY code ASC"
        ).fetchall()
        return [SwSectorRow(**dict(r)) for r in rows]

    def replace_sw_leaders_first(
        self, *, sector_code: str, as_of_date: str, leaders: list[SwLeaderRow]
    ) -> None:
        self.conn.execute(
            "DELETE FROM sw_sector_leaders_first WHERE sector_code=? AND as_of_date=?",
            (sector_code, as_of_date),
        )
        self.conn.executemany(
            """
            INSERT INTO sw_sector_leaders_first(sector_code, as_of_date, rank, stock_code, stock_name, market_cap)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    leader.sector_code,
                    leader.as_of_date,
                    leader.rank,
                    leader.stock_code,
                    leader.stock_name,
                    leader.market_cap,
                )
                for leader in leaders
            ],
        )
        self.conn.commit()

    def list_sw_leaders_first(self, *, sector_code: str, as_of_date: str) -> list[SwLeaderRow]:
        rows = self.conn.execute(
            """
            SELECT sector_code, as_of_date, rank, stock_code, stock_name, market_cap
            FROM sw_sector_leaders_first
            WHERE sector_code=? AND as_of_date=?
            ORDER BY rank ASC
            """,
            (sector_code, as_of_date),
        ).fetchall()
        return [SwLeaderRow(**dict(r)) for r in rows]
