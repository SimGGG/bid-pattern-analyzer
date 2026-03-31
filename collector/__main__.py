#!/usr/bin/env python3
"""
Incremental data collector for bid analysis.

Automatically determines what to collect next based on DB state.
Respects daily API quota (1,000 calls/day).

Usage:
    python -m collector                    # Auto-mode: collect what's needed
    python -m collector --status           # Show collection status
    python -m collector --phase date-range # Collect date-range APIs only
    python -m collector --phase openg-compt # Collect OPENG_COMPT only
    python -m collector --dry-run          # Show plan without API calls
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .db import DBManager
from .api import (
    fetch_json,
    fetch_operation_paginated,
    load_env_file,
    month_ranges,
    normalize_items,
    as_int,
    resolve_service_key,
)

BASE_URL = "http://apis.data.go.kr/1230000/as/ScsbidInfoService"

# Default collection period: from 2025-07-01 to today
DEFAULT_START = "2025-07-01"
DEFAULT_END = dt.date.today().isoformat()
DAILY_LIMIT = 1000
NUM_OF_ROWS = 999
TIMEOUT = 30
RETRIES = 5
PAUSE_SEC = 0.1


class Collector:
    """Stateful, resumable data collector."""

    def __init__(
        self,
        db: DBManager,
        service_key: str,
        daily_limit: int = DAILY_LIMIT,
        dry_run: bool = False,
    ):
        self.db = db
        self.service_key = service_key
        self.daily_limit = daily_limit
        self.dry_run = dry_run
        self._session_calls = 0
        self._session_records = 0

    @property
    def remaining_quota(self) -> int:
        return self.db.get_remaining_quota(self.daily_limit)

    def _check_quota(self, needed: int = 1) -> bool:
        return self.remaining_quota >= needed

    def _track_call(self, count: int = 1) -> None:
        self.db.increment_api_calls(count)
        self._session_calls += count

    # ─── Date-range API collection ───────────────────────────────

    def _find_uncollected_periods(
        self, api_name: str, start_date: dt.date, end_date: dt.date
    ) -> List[Tuple[str, str]]:
        """Find monthly periods not yet collected."""
        all_periods = month_ranges(start_date, end_date)
        collected = set(self.db.get_collected_date_ranges(api_name))

        uncollected = []
        for bgn, end in all_periods:
            # Normalize: month_ranges returns YYYYMMDD0000/YYYYMMDD2359
            # date_range_collection stores YYYYMMDD
            bgn_date = bgn[:8]
            end_date_str = end[:8]
            if (bgn_date, end_date_str) not in collected:
                uncollected.append((bgn, end))
        return uncollected

    def collect_date_range_api(
        self,
        api_name: str,
        operation_name: str,
        inqry_div: str,
        start_date: dt.date,
        end_date: dt.date,
    ) -> int:
        """Collect a date-range API for uncollected monthly periods."""
        uncollected = self._find_uncollected_periods(api_name, start_date, end_date)
        if not uncollected:
            print(f"  [{api_name}] 모든 기간 수집 완료")
            return 0

        total_inserted = 0
        for bgn, end in uncollected:
            if not self._check_quota():
                print(f"  [quota] 일일 한도 도달. 내일 계속합니다.")
                break

            bgn_date = bgn[:8]
            end_date_str = end[:8]
            print(f"  [{api_name}] {bgn_date}~{end_date_str} 수집 중...", end=" ", flush=True)

            if self.dry_run:
                print("(dry-run, skip)")
                continue

            try:
                params = {
                    "ServiceKey": self.service_key,
                    "type": "json",
                    "inqryDiv": inqry_div,
                    "inqryBgnDt": bgn,
                    "inqryEndDt": end,
                }
                endpoint = f"{BASE_URL}/{operation_name}"
                records = []
                page = 1
                while True:
                    if not self._check_quota():
                        break
                    p = dict(params)
                    p["pageNo"] = str(page)
                    p["numOfRows"] = str(NUM_OF_ROWS)

                    payload = fetch_json(endpoint, p, timeout=TIMEOUT, retries=RETRIES)
                    self._track_call()

                    resp = payload.get("response", {})
                    header = resp.get("header", {})
                    body = resp.get("body", {})

                    if str(header.get("resultCode", "")) != "00":
                        raise RuntimeError(f"API error: {header.get('resultMsg', '')}")

                    total_count = as_int(body.get("totalCount"), 0)
                    items = normalize_items(body)
                    records.extend(items)

                    if total_count <= 0 or page * NUM_OF_ROWS >= total_count or not items:
                        break
                    page += 1
                    time.sleep(PAUSE_SEC)

                # Insert into DB
                if api_name == "getScsbidListSttusCnstwk":
                    inserted = self.db.insert_bid_results(records)
                else:
                    inserted = self.db.insert_notices(records)

                total_inserted += inserted
                self._session_records += inserted

                self.db.record_date_range_collection(
                    api_name=api_name,
                    period_start=bgn_date,
                    period_end=end_date_str,
                    status="completed",
                    records_count=len(records),
                )
                print(f"API {len(records):,}건, 신규 {inserted:,}건")

            except Exception as exc:
                print(f"오류: {exc}")
                self.db.record_date_range_collection(
                    api_name=api_name,
                    period_start=bgn_date,
                    period_end=end_date_str,
                    status="failed",
                    records_count=0,
                    error_msg=str(exc),
                )

        return total_inserted

    # ─── OPENG_COMPT collection ──────────────────────────────────

    def collect_openg_compt(self, batch_size: int = 50) -> int:
        """Collect OPENG_COMPT for queued notices, priority order."""
        total_inserted = 0

        while self._check_quota():
            pending = self.db.get_next_pending(limit=batch_size)
            if not pending:
                print("  [OPENG_COMPT] 큐에 대기 항목 없음")
                break

            for item in pending:
                if not self._check_quota():
                    print(f"  [quota] 일일 한도 도달. 내일 계속합니다.")
                    return total_inserted

                ntce_no = item["bid_ntce_no"]
                ntce_ord = item["bid_ntce_ord"]
                clsfc_no = item["bid_clsfc_no"]
                rbid_no = item["rbid_no"]
                prtcpt = item.get("prtcpt_cnum") or 0
                priority = item.get("priority", 3)

                label = f"P{priority} {ntce_no}"
                if self.dry_run:
                    est_calls = max(1, (prtcpt + NUM_OF_ROWS - 1) // NUM_OF_ROWS) if prtcpt else 1
                    print(f"  [dry-run] {label} (참가 ~{prtcpt}업체, ~{est_calls}호출)")
                    continue

                try:
                    params = {
                        "ServiceKey": self.service_key,
                        "type": "json",
                        "bidNtceNo": ntce_no,
                    }
                    if ntce_ord and ntce_ord != "0":
                        params["bidNtceOrd"] = ntce_ord
                    if clsfc_no and clsfc_no != "0":
                        params["bidClsfcNo"] = clsfc_no
                    if rbid_no and rbid_no != "0":
                        params["rbidNo"] = rbid_no

                    endpoint = f"{BASE_URL}/getOpengResultListInfoOpengCompt"
                    records = []
                    page = 1

                    while True:
                        if not self._check_quota():
                            break
                        p = dict(params)
                        p["pageNo"] = str(page)
                        p["numOfRows"] = str(NUM_OF_ROWS)

                        payload = fetch_json(endpoint, p, timeout=TIMEOUT, retries=RETRIES)
                        self._track_call()

                        resp = payload.get("response", {})
                        header = resp.get("header", {})
                        body = resp.get("body", {})

                        result_code = str(header.get("resultCode", ""))
                        if result_code != "00":
                            raise RuntimeError(
                                f"resultCode={result_code}, msg={header.get('resultMsg', '')}"
                            )

                        total_count = as_int(body.get("totalCount"), 0)
                        items = normalize_items(body)
                        records.extend(items)

                        if total_count <= 0 or page * NUM_OF_ROWS >= total_count or not items:
                            break
                        page += 1
                        time.sleep(PAUSE_SEC)

                    inserted = self.db.insert_openg_compt(records)
                    total_inserted += inserted
                    self._session_records += inserted

                    self.db.update_queue_status(
                        ntce_no, ntce_ord, clsfc_no, rbid_no,
                        status="completed",
                        records_count=len(records),
                    )
                    # Progress indicator
                    sys.stdout.write(f"\r  [OPENG_COMPT] {label}: {len(records)}건 수집 "
                                     f"(quota 잔여: {self.remaining_quota})")
                    sys.stdout.flush()

                except Exception as exc:
                    self.db.update_queue_status(
                        ntce_no, ntce_ord, clsfc_no, rbid_no,
                        status="failed",
                        error_msg=str(exc)[:500],
                    )
                    print(f"\n  [오류] {ntce_no}: {exc}")

                time.sleep(PAUSE_SEC)

        print()  # newline after progress
        return total_inserted


def print_status(db: DBManager) -> None:
    """Print collection status report."""
    status = db.get_status()
    today_calls = status["today_api_calls"]
    remaining = max(0, DAILY_LIMIT - today_calls)

    print("=" * 60)
    print("  수집 현황 리포트")
    print("=" * 60)
    print(f"  날짜: {dt.date.today().isoformat()}")
    print(f"  오늘 API 호출: {today_calls:,}/{DAILY_LIMIT:,} (잔여: {remaining:,})")

    print(f"\n[핵심 테이블]")
    print(f"  notices:      {status['notices']:,}건")
    print(f"  bid_results:  {status['bid_results']:,}건")
    print(f"  openg_compt:  {status['openg_compt']:,}건")

    if status["date_ranges"]:
        print(f"\n[날짜범위 API 수집 이력]")
        for api, info in status["date_ranges"].items():
            short_name = api.replace("getScsbidListSttusCnstwk", "낙찰목록").replace(
                "getOpengResultListInfoCnstwk", "개찰결과목록"
            )
            print(f"  {short_name}: {info['periods']}개 기간, {info['records']:,}건")

    queue = status.get("queue", {})
    if queue:
        print(f"\n[OPENG_COMPT 수집 큐]")
        total = sum(v["count"] for v in queue.values())
        completed = queue.get("completed", {}).get("count", 0)
        pending = queue.get("pending", {}).get("count", 0)
        failed = queue.get("failed", {}).get("count", 0)
        pct = (completed / total * 100) if total > 0 else 0
        print(f"  전체: {total:,}건")
        print(f"  완료: {completed:,}건 ({pct:.1f}%)")
        print(f"  대기: {pending:,}건")
        if failed:
            print(f"  실패: {failed:,}건")
        if pending > 0:
            est_days = pending / DAILY_LIMIT
            print(f"  예상 소요: ~{est_days:.0f}일")
    print("=" * 60)


def main() -> int:
    parser = argparse.ArgumentParser(description="입찰 데이터 증분 수집기")
    parser.add_argument("--status", action="store_true", help="수집 현황만 출력")
    parser.add_argument("--phase", choices=["date-range", "openg-compt", "auto"],
                        default="auto", help="수집 단계 (기본: auto)")
    parser.add_argument("--start-date", default=DEFAULT_START, help=f"수집 시작일 (기본: {DEFAULT_START})")
    parser.add_argument("--end-date", default=DEFAULT_END, help=f"수집 종료일 (기본: {DEFAULT_END})")
    parser.add_argument("--target-bizno", help="대상업체 사업자번호 (우선순위 0)")
    parser.add_argument("--competitor-biznos", help="경쟁사 사업자번호 (쉼표 구분, 우선순위 1)")
    parser.add_argument("--daily-limit", type=int, default=DAILY_LIMIT, help="일일 API 한도")
    parser.add_argument("--dry-run", action="store_true", help="API 호출 없이 계획만 출력")
    parser.add_argument("--rebuild-queue", action="store_true", help="수집 큐 재구축")
    parser.add_argument("--env-file", default=".env", help=".env 파일 경로")
    parser.add_argument("--db-path", default=None, help="DB 파일 경로")
    args = parser.parse_args()

    # Initialize
    env_map = load_env_file(Path(args.env_file))
    service_key = resolve_service_key(env_map)
    db = DBManager(args.db_path) if args.db_path else DBManager()

    if args.status:
        print_status(db)
        return 0

    collector = Collector(
        db=db,
        service_key=service_key,
        daily_limit=args.daily_limit,
        dry_run=args.dry_run,
    )

    start_date = dt.datetime.strptime(args.start_date, "%Y-%m-%d").date()
    end_date = dt.datetime.strptime(args.end_date, "%Y-%m-%d").date()

    session_id = db.start_session(
        phase=args.phase,
        target_desc=f"{args.start_date}~{args.end_date}, limit={args.daily_limit}"
                    + (", dry-run" if args.dry_run else ""),
    )

    try:
        # ── Phase decision ──
        do_date_range = args.phase in ("date-range", "auto")
        do_openg_compt = args.phase in ("openg-compt", "auto")

        # ── Step 1: Date-range APIs ──
        if do_date_range:
            print("\n[Phase A] 날짜범위 API 수집")

            print("\n 1) 낙찰목록 (getScsbidListSttusCnstwk)")
            collector.collect_date_range_api(
                api_name="getScsbidListSttusCnstwk",
                operation_name="getScsbidListSttusCnstwk",
                inqry_div="1",
                start_date=start_date,
                end_date=end_date,
            )

            print("\n 2) 개찰결과목록 (getOpengResultListInfoCnstwk)")
            collector.collect_date_range_api(
                api_name="getOpengResultListInfoCnstwk",
                operation_name="getOpengResultListInfoCnstwk",
                inqry_div="1",
                start_date=start_date,
                end_date=end_date,
            )

        # ── Step 2: Build/rebuild queue ──
        if do_openg_compt or args.rebuild_queue:
            print("\n[Queue] OPENG_COMPT 수집 큐 구축")
            target_biznos = [args.target_bizno] if args.target_bizno else None
            competitor_biznos = (
                args.competitor_biznos.split(",") if args.competitor_biznos else None
            )
            added = db.build_queue_from_notices(
                target_biznos=target_biznos,
                competitor_biznos=competitor_biznos,
            )
            print(f"  큐에 {added:,}건 추가")

        # ── Step 3: OPENG_COMPT collection ──
        if do_openg_compt:
            print("\n[Phase B] OPENG_COMPT 수집")
            if not collector._check_quota():
                print("  일일 quota 소진. 내일 다시 실행하세요.")
            else:
                collector.collect_openg_compt()

        # ── Final status ──
        final_status = "completed" if not args.dry_run else "dry_run"
        if not collector._check_quota():
            final_status = "quota_reached"

        db.end_session(
            session_id,
            status=final_status,
            api_calls=collector._session_calls,
            records=collector._session_records,
        )

    except KeyboardInterrupt:
        print("\n\n[중단] 사용자에 의해 중단됨. 다음 실행 시 자동 재개됩니다.")
        db.end_session(session_id, "interrupted", collector._session_calls, collector._session_records)
        return 1
    except Exception as exc:
        print(f"\n[오류] {exc}")
        db.end_session(session_id, "error", collector._session_calls, collector._session_records)
        raise

    print()
    print_status(db)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print(f"오류: {exc}", file=sys.stderr)
        raise SystemExit(1)
