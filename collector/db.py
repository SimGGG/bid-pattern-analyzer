#!/usr/bin/env python3
"""Database manager for bid analysis SQLite database."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, date
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .schema import (
    SCHEMA_DDL,
    BID_RESULTS_API_MAP,
    NOTICES_API_MAP,
    OPENG_COMPT_API_MAP,
)
from .config import DEFAULT_DB_PATH


class DBManager:
    """SQLite database manager for bid analysis data."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(SCHEMA_DDL)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ─── Core insert operations ──────────────────────────────────

    def _map_record(self, record: Dict[str, Any], api_map: Dict[str, str]) -> Dict[str, Any]:
        """Map API JSON fields to DB columns."""
        mapped = {}
        for api_field, db_col in api_map.items():
            if api_field in record:
                mapped[db_col] = record[api_field]
        return mapped

    def _upsert_rows(
        self,
        table: str,
        rows: List[Dict[str, Any]],
        columns: List[str],
    ) -> int:
        """INSERT OR IGNORE multiple rows. Returns count of newly inserted rows."""
        if not rows:
            return 0
        placeholders = ", ".join(["?"] * len(columns))
        col_names = ", ".join(columns)
        sql = f"INSERT OR IGNORE INTO {table} ({col_names}) VALUES ({placeholders})"

        inserted = 0
        with self._conn() as conn:
            for row in rows:
                vals = [None if row.get(c) == "" else row.get(c) for c in columns]
                cur = conn.execute(sql, vals)
                inserted += cur.rowcount
        return inserted

    def insert_notices(self, api_records: List[Dict[str, Any]]) -> int:
        cols = [
            "bid_ntce_no", "bid_ntce_ord", "bid_clsfc_no", "rbid_no",
            "bid_ntce_nm", "openg_dt", "prtcpt_cnum", "openg_corp_info",
            "progs_div_cd_nm", "input_dt", "prepar_pc_yn",
            "ntce_instt_cd", "ntce_instt_nm", "dmnd_instt_cd", "dmnd_instt_nm",
            "openg_rslt_cn",
        ]
        rows = [self._map_record(r, NOTICES_API_MAP) for r in api_records]
        for row in rows:
            if row.get("prtcpt_cnum") is not None:
                try:
                    row["prtcpt_cnum"] = int(str(row["prtcpt_cnum"]).replace(",", ""))
                except (ValueError, TypeError):
                    row["prtcpt_cnum"] = None
        return self._upsert_rows("notices", rows, cols)

    def insert_bid_results(self, api_records: List[Dict[str, Any]]) -> int:
        cols = [
            "bid_ntce_no", "bid_ntce_ord", "bid_clsfc_no", "rbid_no",
            "ntce_div_cd", "bid_ntce_nm", "prtcpt_cnum",
            "fnl_scsbid_nm", "fnl_scsbid_bizno", "fnl_scsbid_rprs",
            "fnl_scsbid_addr", "fnl_scsbid_tel",
            "fnl_scsbid_amt", "fnl_scsbid_rate",
            "rl_openg_dt", "dmnd_instt_cd", "dmnd_instt_nm",
            "reg_dt", "fnl_scsbid_dt", "fnl_scsbid_chrgr",
        ]
        rows = [self._map_record(r, BID_RESULTS_API_MAP) for r in api_records]
        for row in rows:
            for field in ("prtcpt_cnum",):
                if row.get(field) is not None:
                    try:
                        row[field] = int(str(row[field]).replace(",", ""))
                    except (ValueError, TypeError):
                        row[field] = None
            for field in ("fnl_scsbid_amt", "fnl_scsbid_rate"):
                if row.get(field) is not None:
                    try:
                        row[field] = float(str(row[field]).replace(",", ""))
                    except (ValueError, TypeError):
                        row[field] = None
        return self._upsert_rows("bid_results", rows, cols)

    def insert_openg_compt(self, api_records: List[Dict[str, Any]]) -> int:
        cols = [
            "bid_ntce_no", "bid_ntce_ord", "bid_clsfc_no", "rbid_no",
            "openg_rank", "bidder_bizno",
            "bid_amt", "bid_rate", "rmrk", "bid_amt_url",
            "bid_dt", "lottery_no1", "lottery_no2", "openg_rslt_nm",
        ]
        rows = [self._map_record(r, OPENG_COMPT_API_MAP) for r in api_records]

        # Extract bidder info into bidders table
        bidder_rows = []
        for row in rows:
            if row.get("openg_rank") is not None:
                try:
                    row["openg_rank"] = int(str(row["openg_rank"]).replace(",", ""))
                except (ValueError, TypeError):
                    row["openg_rank"] = None
            for field in ("bid_amt", "bid_rate"):
                if row.get(field) is not None:
                    try:
                        row[field] = float(str(row[field]).replace(",", ""))
                    except (ValueError, TypeError):
                        row[field] = None
            # Collect bidder info, then remove from row
            bizno = row.get("bidder_bizno")
            if bizno:
                bidder_rows.append({
                    "bizno": bizno,
                    "name": row.pop("bidder_nm", None),
                    "rprs_nm": row.pop("bidder_rprs_nm", None),
                })
            else:
                row.pop("bidder_nm", None)
                row.pop("bidder_rprs_nm", None)

        self._upsert_bidders(bidder_rows)
        return self._upsert_rows("openg_compt", rows, cols)

    def _upsert_bidders(self, bidder_rows: List[Dict[str, Any]]) -> None:
        """Insert or update bidder info. Newer non-null values overwrite."""
        if not bidder_rows:
            return
        with self._conn() as conn:
            for b in bidder_rows:
                if not b.get("bizno"):
                    continue
                conn.execute(
                    "INSERT INTO bidders (bizno, name, rprs_nm) VALUES (?, ?, ?) "
                    "ON CONFLICT(bizno) DO UPDATE SET "
                    "name = COALESCE(excluded.name, bidders.name), "
                    "rprs_nm = COALESCE(excluded.rprs_nm, bidders.rprs_nm)",
                    (b["bizno"], b.get("name"), b.get("rprs_nm")),
                )

    # ─── Insert from Korean-header CSV rows (for migration) ─────

    def insert_notices_from_kor(self, kor_records: List[Dict[str, str]], kor_map: Dict[str, str]) -> int:
        """Insert from Korean-header dicts using a kor→db column map."""
        api_records = []
        for rec in kor_records:
            mapped = {}
            for kor_col, val in rec.items():
                db_col = kor_map.get(kor_col)
                if db_col:
                    mapped[db_col] = val
            api_records.append(mapped)
        cols = [
            "bid_ntce_no", "bid_ntce_ord", "bid_clsfc_no", "rbid_no",
            "bid_ntce_nm", "openg_dt", "prtcpt_cnum", "openg_corp_info",
            "progs_div_cd_nm", "input_dt", "prepar_pc_yn",
            "ntce_instt_cd", "ntce_instt_nm", "dmnd_instt_cd", "dmnd_instt_nm",
            "openg_rslt_cn",
        ]
        for row in api_records:
            if row.get("prtcpt_cnum"):
                try:
                    row["prtcpt_cnum"] = int(str(row["prtcpt_cnum"]).replace(",", ""))
                except (ValueError, TypeError):
                    row["prtcpt_cnum"] = None
        return self._upsert_rows("notices", api_records, cols)

    def insert_bid_results_from_kor(self, kor_records: List[Dict[str, str]], kor_map: Dict[str, str]) -> int:
        api_records = []
        for rec in kor_records:
            mapped = {}
            for kor_col, val in rec.items():
                db_col = kor_map.get(kor_col)
                if db_col:
                    mapped[db_col] = val
            api_records.append(mapped)
        cols = [
            "bid_ntce_no", "bid_ntce_ord", "bid_clsfc_no", "rbid_no",
            "ntce_div_cd", "bid_ntce_nm", "prtcpt_cnum",
            "fnl_scsbid_nm", "fnl_scsbid_bizno", "fnl_scsbid_rprs",
            "fnl_scsbid_addr", "fnl_scsbid_tel",
            "fnl_scsbid_amt", "fnl_scsbid_rate",
            "rl_openg_dt", "dmnd_instt_cd", "dmnd_instt_nm",
            "reg_dt", "fnl_scsbid_dt", "fnl_scsbid_chrgr",
        ]
        for row in api_records:
            if row.get("prtcpt_cnum"):
                try:
                    row["prtcpt_cnum"] = int(str(row["prtcpt_cnum"]).replace(",", ""))
                except (ValueError, TypeError):
                    row["prtcpt_cnum"] = None
            for f in ("fnl_scsbid_amt", "fnl_scsbid_rate"):
                if row.get(f):
                    try:
                        row[f] = float(str(row[f]).replace(",", ""))
                    except (ValueError, TypeError):
                        row[f] = None
        return self._upsert_rows("bid_results", api_records, cols)

    def insert_openg_compt_from_kor(self, kor_records: List[Dict[str, str]], kor_map: Dict[str, str]) -> int:
        api_records = []
        for rec in kor_records:
            mapped = {}
            for kor_col, val in rec.items():
                db_col = kor_map.get(kor_col)
                if db_col:
                    mapped[db_col] = val
            api_records.append(mapped)
        cols = [
            "bid_ntce_no", "bid_ntce_ord", "bid_clsfc_no", "rbid_no",
            "openg_rank", "bidder_bizno",
            "bid_amt", "bid_rate", "rmrk", "bid_amt_url",
            "bid_dt", "lottery_no1", "lottery_no2", "openg_rslt_nm",
        ]
        bidder_rows = []
        for row in api_records:
            if row.get("openg_rank"):
                try:
                    row["openg_rank"] = int(str(row["openg_rank"]).replace(",", ""))
                except (ValueError, TypeError):
                    row["openg_rank"] = None
            for f in ("bid_amt", "bid_rate"):
                if row.get(f):
                    try:
                        row[f] = float(str(row[f]).replace(",", ""))
                    except (ValueError, TypeError):
                        row[f] = None
            bizno = row.get("bidder_bizno")
            if bizno:
                bidder_rows.append({
                    "bizno": bizno,
                    "name": row.pop("bidder_nm", None),
                    "rprs_nm": row.pop("bidder_rprs_nm", None),
                })
            else:
                row.pop("bidder_nm", None)
                row.pop("bidder_rprs_nm", None)
        self._upsert_bidders(bidder_rows)
        return self._upsert_rows("openg_compt", api_records, cols)

    # ─── Collection management ───────────────────────────────────

    def get_today_call_count(self) -> int:
        today = date.today().isoformat()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT call_count FROM daily_api_calls WHERE call_date = ?", (today,)
            ).fetchone()
        return row["call_count"] if row else 0

    def increment_api_calls(self, count: int = 1) -> int:
        today = date.today().isoformat()
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO daily_api_calls (call_date, call_count) VALUES (?, ?)"
                " ON CONFLICT(call_date) DO UPDATE SET call_count = call_count + ?",
                (today, count, count),
            )
            row = conn.execute(
                "SELECT call_count FROM daily_api_calls WHERE call_date = ?", (today,)
            ).fetchone()
        return row["call_count"]

    def get_remaining_quota(self, daily_limit: int = 1000) -> int:
        return max(0, daily_limit - self.get_today_call_count())

    # ─── Date range collection tracking ──────────────────────────

    def record_date_range_collection(
        self,
        api_name: str,
        period_start: str,
        period_end: str,
        status: str,
        records_count: int,
        error_msg: Optional[str] = None,
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO date_range_collection "
                "(api_name, period_start, period_end, status, records_count, collected_at, error_msg) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (api_name, period_start, period_end, status, records_count,
                 datetime.now().isoformat(), error_msg),
            )

    def get_collected_date_ranges(self, api_name: str) -> List[Tuple[str, str]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT period_start, period_end FROM date_range_collection "
                "WHERE api_name = ? AND status = 'completed'",
                (api_name,),
            ).fetchall()
        return [(r["period_start"], r["period_end"]) for r in rows]

    # ─── Notice collection queue ─────────────────────────────────

    def build_queue_from_notices(
        self,
        target_biznos: Optional[List[str]] = None,
        competitor_biznos: Optional[List[str]] = None,
    ) -> int:
        """Populate the collection queue from notices table. Returns count of new entries."""
        added = 0
        with self._conn() as conn:
            # Get all 개찰완료 notices not yet in queue
            rows = conn.execute("""
                SELECT n.bid_ntce_no, n.bid_ntce_ord, n.bid_clsfc_no, n.rbid_no, n.prtcpt_cnum
                FROM notices n
                WHERE n.progs_div_cd_nm = '개찰완료'
                AND NOT EXISTS (
                    SELECT 1 FROM notice_collection_queue q
                    WHERE q.bid_ntce_no = n.bid_ntce_no
                    AND q.bid_ntce_ord = n.bid_ntce_ord
                    AND q.bid_clsfc_no = n.bid_clsfc_no
                    AND q.rbid_no = n.rbid_no
                )
            """).fetchall()

            # Also exclude notices already fully collected in openg_compt
            already_collected = set()
            existing = conn.execute(
                "SELECT DISTINCT bid_ntce_no, bid_ntce_ord, bid_clsfc_no, rbid_no FROM openg_compt"
            ).fetchall()
            for e in existing:
                already_collected.add((e["bid_ntce_no"], e["bid_ntce_ord"], e["bid_clsfc_no"], e["rbid_no"]))

            # Determine priority 0 notices (target company won)
            p0_notices = set()
            if target_biznos:
                placeholders = ",".join(["?"] * len(target_biznos))
                p0_rows = conn.execute(
                    f"SELECT bid_ntce_no, bid_ntce_ord, bid_clsfc_no, rbid_no "
                    f"FROM bid_results WHERE fnl_scsbid_bizno IN ({placeholders})",
                    target_biznos,
                ).fetchall()
                for r in p0_rows:
                    p0_notices.add((r["bid_ntce_no"], r["bid_ntce_ord"], r["bid_clsfc_no"], r["rbid_no"]))

            # Priority 1 notices (competitors won)
            p1_notices = set()
            if competitor_biznos:
                placeholders = ",".join(["?"] * len(competitor_biznos))
                p1_rows = conn.execute(
                    f"SELECT bid_ntce_no, bid_ntce_ord, bid_clsfc_no, rbid_no "
                    f"FROM bid_results WHERE fnl_scsbid_bizno IN ({placeholders})",
                    competitor_biznos,
                ).fetchall()
                for r in p1_rows:
                    p1_notices.add((r["bid_ntce_no"], r["bid_ntce_ord"], r["bid_clsfc_no"], r["rbid_no"]))

            # Top 20% by participant count for priority 2
            all_counts = [r["prtcpt_cnum"] for r in rows if r["prtcpt_cnum"]]
            p2_threshold = 0
            if all_counts:
                all_counts_sorted = sorted(all_counts, reverse=True)
                p2_idx = max(0, int(len(all_counts_sorted) * 0.2) - 1)
                p2_threshold = all_counts_sorted[p2_idx]

            for row in rows:
                key = (row["bid_ntce_no"], row["bid_ntce_ord"], row["bid_clsfc_no"], row["rbid_no"])
                if key in already_collected:
                    # Already collected, mark as completed in queue
                    conn.execute(
                        "INSERT OR IGNORE INTO notice_collection_queue "
                        "(bid_ntce_no, bid_ntce_ord, bid_clsfc_no, rbid_no, status, priority, prtcpt_cnum) "
                        "VALUES (?, ?, ?, ?, 'completed', 3, ?)",
                        (*key, row["prtcpt_cnum"]),
                    )
                    continue

                if key in p0_notices:
                    priority = 0
                elif key in p1_notices:
                    priority = 1
                elif row["prtcpt_cnum"] and row["prtcpt_cnum"] >= p2_threshold > 0:
                    priority = 2
                else:
                    priority = 3

                cur = conn.execute(
                    "INSERT OR IGNORE INTO notice_collection_queue "
                    "(bid_ntce_no, bid_ntce_ord, bid_clsfc_no, rbid_no, status, priority, prtcpt_cnum) "
                    "VALUES (?, ?, ?, ?, 'pending', ?, ?)",
                    (*key, priority, row["prtcpt_cnum"]),
                )
                added += cur.rowcount
        return added

    def get_next_pending(self, limit: int = 1) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM notice_collection_queue "
                "WHERE status = 'pending' "
                "ORDER BY priority ASC, ROWID ASC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def update_queue_status(
        self,
        bid_ntce_no: str,
        bid_ntce_ord: str,
        bid_clsfc_no: str,
        rbid_no: str,
        status: str,
        records_count: int = 0,
        error_msg: Optional[str] = None,
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE notice_collection_queue SET status = ?, records_count = ?, "
                "collected_at = ?, error_msg = ?, "
                "retry_count = CASE WHEN ? = 'failed' THEN retry_count + 1 ELSE retry_count END "
                "WHERE bid_ntce_no = ? AND bid_ntce_ord = ? AND bid_clsfc_no = ? AND rbid_no = ?",
                (status, records_count, datetime.now().isoformat(), error_msg,
                 status, bid_ntce_no, bid_ntce_ord, bid_clsfc_no, rbid_no),
            )

    # ─── Session management ──────────────────────────────────────

    def start_session(self, phase: str, target_desc: str) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO collection_sessions (started_at, phase, target_desc, status) "
                "VALUES (?, ?, ?, 'running')",
                (datetime.now().isoformat(), phase, target_desc),
            )
            return cur.lastrowid

    def end_session(self, session_id: int, status: str, api_calls: int, records: int) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE collection_sessions SET ended_at = ?, status = ?, "
                "api_calls_used = ?, records_added = ? WHERE id = ?",
                (datetime.now().isoformat(), status, api_calls, records, session_id),
            )

    # ─── Status / reporting ──────────────────────────────────────

    def get_status(self) -> Dict[str, Any]:
        with self._conn() as conn:
            notices_count = conn.execute("SELECT COUNT(*) c FROM notices").fetchone()["c"]
            bid_results_count = conn.execute("SELECT COUNT(*) c FROM bid_results").fetchone()["c"]
            openg_compt_count = conn.execute("SELECT COUNT(*) c FROM openg_compt").fetchone()["c"]

            queue_stats = conn.execute("""
                SELECT status, COUNT(*) c, SUM(prtcpt_cnum) total_prtcpt
                FROM notice_collection_queue GROUP BY status
            """).fetchall()

            date_ranges = conn.execute(
                "SELECT api_name, COUNT(*) c, SUM(records_count) total "
                "FROM date_range_collection WHERE status='completed' GROUP BY api_name"
            ).fetchall()

            today_calls = self.get_today_call_count()

        return {
            "notices": notices_count,
            "bid_results": bid_results_count,
            "openg_compt": openg_compt_count,
            "today_api_calls": today_calls,
            "queue": {r["status"]: {"count": r["c"], "prtcpt": r["total_prtcpt"]} for r in queue_stats},
            "date_ranges": {r["api_name"]: {"periods": r["c"], "records": r["total"]} for r in date_ranges},
        }
