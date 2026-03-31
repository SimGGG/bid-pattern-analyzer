#!/usr/bin/env python3
"""Competitor identification module using bipartite graph analysis.

Reads from SQLite database instead of CSV, supports full bidding history for B.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import pandas as pd
import numpy as np

from collector.config import DEFAULT_DB_PATH


class CompetitorAnalyzer:
    """Identifies and scores competitors from bid data."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH):
        self.db_path = str(db_path)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def get_target_info(self, target_bizno: str) -> Dict:
        """Get summary info for target company."""
        conn = self._conn()
        try:
            # From bid_results (낙찰 이력)
            wins = conn.execute(
                "SELECT COUNT(*) c, AVG(fnl_scsbid_rate) avg_rate "
                "FROM bid_results WHERE fnl_scsbid_bizno = ?",
                (target_bizno,),
            ).fetchone()

            name_row = conn.execute(
                "SELECT fnl_scsbid_nm FROM bid_results WHERE fnl_scsbid_bizno = ? LIMIT 1",
                (target_bizno,),
            ).fetchone()

            # From openg_compt (투찰 이력)
            bids = conn.execute(
                "SELECT COUNT(*) c, AVG(bid_rate) avg_rate "
                "FROM openg_compt WHERE bidder_bizno = ?",
                (target_bizno,),
            ).fetchone()

            return {
                "bizno": target_bizno,
                "name": name_row["fnl_scsbid_nm"] if name_row else target_bizno,
                "win_count": wins["c"],
                "win_avg_rate": wins["avg_rate"],
                "bid_count": bids["c"],
                "bid_avg_rate": bids["avg_rate"],
            }
        finally:
            conn.close()

    def identify_competitors(
        self,
        target_bizno: str,
        top_n: int = 20,
        min_co_participation: int = 1,
        weights: Tuple[float, float, float] = (0.4, 0.4, 0.2),
    ) -> pd.DataFrame:
        """
        Identify competitors of target company using bipartite graph analysis.

        Scoring: w1 * co_participation_rate + w2 * jaccard + w3 * region_overlap

        Returns DataFrame sorted by score descending.
        """
        w1, w2, w3 = weights
        conn = self._conn()
        try:
            # 1. Target's notice set (from openg_compt)
            target_notices = set()
            rows = conn.execute(
                "SELECT DISTINCT bid_ntce_no FROM openg_compt WHERE bidder_bizno = ?",
                (target_bizno,),
            ).fetchall()
            for r in rows:
                target_notices.add(r["bid_ntce_no"])

            # Also add notices where target won (from bid_results)
            rows = conn.execute(
                "SELECT DISTINCT bid_ntce_no FROM bid_results WHERE fnl_scsbid_bizno = ?",
                (target_bizno,),
            ).fetchall()
            for r in rows:
                target_notices.add(r["bid_ntce_no"])

            if not target_notices:
                return pd.DataFrame()

            # 2. Build company → notices mapping from openg_compt
            company_notices: Dict[str, Set[str]] = defaultdict(set)
            company_names: Dict[str, str] = {}

            # Only query notices that overlap with target for co-participation calculation
            # But also track total notice count per company
            placeholders = ",".join(["?"] * len(target_notices))
            rows = conn.execute(
                f"SELECT oc.bidder_bizno, b.name AS bidder_nm, oc.bid_ntce_no "
                f"FROM openg_compt oc "
                f"LEFT JOIN bidders b ON oc.bidder_bizno = b.bizno "
                f"WHERE oc.bid_ntce_no IN ({placeholders})",
                list(target_notices),
            ).fetchall()

            for r in rows:
                bizno = r["bidder_bizno"]
                company_notices[bizno].add(r["bid_ntce_no"])
                if bizno not in company_names:
                    company_names[bizno] = r["bidder_nm"] or bizno

            # 3. Get total notice count per company (for Jaccard denominator)
            company_total: Dict[str, int] = {}
            # From openg_compt
            all_companies = set(company_notices.keys()) - {target_bizno}
            if all_companies:
                placeholders_c = ",".join(["?"] * len(all_companies))
                rows = conn.execute(
                    f"SELECT bidder_bizno, COUNT(DISTINCT bid_ntce_no) c "
                    f"FROM openg_compt WHERE bidder_bizno IN ({placeholders_c}) "
                    f"GROUP BY bidder_bizno",
                    list(all_companies),
                ).fetchall()
                for r in rows:
                    company_total[r["bidder_bizno"]] = r["c"]

                # Supplement with bid_results (notices they won but may not be in openg_compt)
                rows = conn.execute(
                    f"SELECT fnl_scsbid_bizno, COUNT(DISTINCT bid_ntce_no) c "
                    f"FROM bid_results WHERE fnl_scsbid_bizno IN ({placeholders_c}) "
                    f"GROUP BY fnl_scsbid_bizno",
                    list(all_companies),
                ).fetchall()
                for r in rows:
                    bizno = r["fnl_scsbid_bizno"]
                    company_total[bizno] = max(company_total.get(bizno, 0), r["c"])

            # 4. Region extraction from notices (demand institution)
            region_map: Dict[str, str] = {}
            시도_list = [
                "서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종",
                "경기", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주",
            ]
            rows = conn.execute(
                "SELECT bid_ntce_no, dmnd_instt_nm FROM notices"
            ).fetchall()
            for r in rows:
                name = r["dmnd_instt_nm"] or ""
                region = "기타"
                for sido in 시도_list:
                    if sido in name:
                        region = sido
                        break
                region_map[r["bid_ntce_no"]] = region

            # supplement from bid_results
            rows = conn.execute(
                "SELECT bid_ntce_no, dmnd_instt_nm FROM bid_results"
            ).fetchall()
            for r in rows:
                if r["bid_ntce_no"] not in region_map:
                    name = r["dmnd_instt_nm"] or ""
                    region = "기타"
                    for sido in 시도_list:
                        if sido in name:
                            region = sido
                            break
                    region_map[r["bid_ntce_no"]] = region

            target_regions = {region_map.get(n, "기타") for n in target_notices}

            # 5. Score each competitor
            scores = []
            for bizno, participated in company_notices.items():
                if bizno == target_bizno:
                    continue

                co_participated = target_notices & participated
                if len(co_participated) < min_co_participation:
                    continue

                # Co-participation rate
                co_rate = len(co_participated) / len(target_notices)

                # Jaccard (using total notice count for better accuracy)
                total_b = company_total.get(bizno, len(participated))
                union_size = len(target_notices) + total_b - len(co_participated)
                jaccard = len(co_participated) / union_size if union_size > 0 else 0

                # Region overlap
                co_regions = {region_map.get(n, "기타") for n in co_participated}
                region_score = (
                    len(co_regions & target_regions) / max(len(target_regions), 1)
                )

                total_score = w1 * co_rate + w2 * jaccard + w3 * region_score

                scores.append({
                    "사업자번호": bizno,
                    "업체명": company_names.get(bizno, bizno),
                    "공동참여수": len(co_participated),
                    "공동참여율": co_rate,
                    "전체투찰수": total_b,
                    "Jaccard": jaccard,
                    "지역중복도": region_score,
                    "종합점수": total_score,
                })

            df = pd.DataFrame(scores)
            if df.empty:
                return df
            return df.sort_values("종합점수", ascending=False).head(top_n).reset_index(drop=True)

        finally:
            conn.close()

    def get_bidder_full_history(
        self,
        bidder_bizno: str,
        valid_only: bool = True,
    ) -> pd.DataFrame:
        """
        Get a bidder's FULL bidding history from openg_compt,
        regardless of co-participation with any target company.

        Args:
            valid_only: True면 rmrk='정상'인 유효 투찰만 반환 (기본값)
        """
        conn = self._conn()
        try:
            rmrk_filter = "AND oc.rmrk = '정상'" if valid_only else ""
            df = pd.read_sql_query(
                f"SELECT oc.bid_ntce_no, oc.bid_rate, oc.bid_amt, oc.bid_dt, "
                f"       oc.openg_rank, oc.rmrk, b.name AS bidder_nm, oc.openg_rslt_nm, "
                f"       n.bid_ntce_nm, n.openg_dt, n.prtcpt_cnum, n.dmnd_instt_nm "
                f"FROM openg_compt oc "
                f"LEFT JOIN bidders b ON oc.bidder_bizno = b.bizno "
                f"LEFT JOIN notices n ON oc.bid_ntce_no = n.bid_ntce_no "
                f"   AND oc.bid_ntce_ord = n.bid_ntce_ord "
                f"   AND oc.bid_clsfc_no = n.bid_clsfc_no "
                f"   AND oc.rbid_no = n.rbid_no "
                f"WHERE oc.bidder_bizno = ? AND oc.bid_rate IS NOT NULL {rmrk_filter}",
                conn,
                params=(bidder_bizno,),
            )
            return df
        finally:
            conn.close()

    def discover_potential_competitors(
        self,
        target_bizno: str,
        top_n: int = 20,
    ) -> pd.DataFrame:
        """
        Phase 2-3: Discover potential competitors who haven't co-participated
        with A but are active in the same regions/institutions.

        Uses bid_results (낙찰목록) which covers ALL notices, not just those
        with OPENG_COMPT data collected.
        """
        conn = self._conn()
        try:
            # Target's active regions and institutions
            target_instt = conn.execute(
                "SELECT DISTINCT dmnd_instt_cd FROM bid_results WHERE fnl_scsbid_bizno = ?",
                (target_bizno,),
            ).fetchall()
            target_instt_set = {r["dmnd_instt_cd"] for r in target_instt if r["dmnd_instt_cd"]}

            시도_list = [
                "서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종",
                "경기", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주",
            ]

            def extract_region(name: str) -> str:
                for sido in 시도_list:
                    if sido in name:
                        return sido
                return "기타"

            target_regions = set()
            for r in conn.execute(
                "SELECT dmnd_instt_nm FROM bid_results WHERE fnl_scsbid_bizno = ?",
                (target_bizno,),
            ).fetchall():
                target_regions.add(extract_region(r["dmnd_instt_nm"] or ""))

            # Known competitors (already identified via co-participation)
            known = set()
            rows = conn.execute(
                "SELECT DISTINCT oc2.bidder_bizno FROM openg_compt oc1 "
                "JOIN openg_compt oc2 ON oc1.bid_ntce_no = oc2.bid_ntce_no "
                "WHERE oc1.bidder_bizno = ? AND oc2.bidder_bizno != ?",
                (target_bizno, target_bizno),
            ).fetchall()
            for r in rows:
                known.add(r["bidder_bizno"])

            # Find companies winning in same institutions/regions (from bid_results)
            candidates = []
            if target_instt_set:
                placeholders = ",".join(["?"] * len(target_instt_set))
                rows = conn.execute(
                    f"SELECT fnl_scsbid_bizno bizno, fnl_scsbid_nm name, "
                    f"  COUNT(*) win_count, "
                    f"  COUNT(DISTINCT dmnd_instt_cd) instt_overlap, "
                    f"  AVG(fnl_scsbid_rate) avg_rate "
                    f"FROM bid_results "
                    f"WHERE dmnd_instt_cd IN ({placeholders}) "
                    f"  AND fnl_scsbid_bizno != ? AND fnl_scsbid_bizno IS NOT NULL "
                    f"GROUP BY fnl_scsbid_bizno "
                    f"ORDER BY win_count DESC LIMIT ?",
                    list(target_instt_set) + [target_bizno, top_n * 5],
                ).fetchall()

                for r in rows:
                    bizno = r["bizno"]
                    region = extract_region(r["name"] or "")
                    region_match = 1.0 if region in target_regions else 0.0
                    instt_score = r["instt_overlap"] / len(target_instt_set)
                    # Weighted score
                    score = 0.5 * instt_score + 0.3 * min(r["win_count"] / 10, 1.0) + 0.2 * region_match
                    candidates.append({
                        "사업자번호": bizno,
                        "업체명": r["name"],
                        "동일기관낙찰수": r["win_count"],
                        "기관중복도": instt_score,
                        "평균낙찰률": r["avg_rate"],
                        "기존경쟁사": "Y" if bizno in known else "N",
                        "잠재점수": score,
                    })

            df = pd.DataFrame(candidates)
            if df.empty:
                return df
            return df.sort_values("잠재점수", ascending=False).head(top_n).reset_index(drop=True)
        finally:
            conn.close()

    def get_competition_intensity(self, target_bizno: str) -> Dict:
        """Calculate competition intensity metrics for target company."""
        conn = self._conn()
        try:
            # Average competitors per notice
            rows = conn.execute("""
                SELECT oc.bid_ntce_no, COUNT(*) participants,
                       SUM(CASE WHEN oc.rmrk = '정상' THEN 1 ELSE 0 END) valid_bids
                FROM openg_compt oc
                WHERE oc.bid_ntce_no IN (
                    SELECT DISTINCT bid_ntce_no FROM openg_compt WHERE bidder_bizno = ?
                )
                GROUP BY oc.bid_ntce_no
            """, (target_bizno,)).fetchall()

            if not rows:
                return {"notices": 0}

            participants = [r["participants"] for r in rows]
            valid_bids = [r["valid_bids"] for r in rows]

            return {
                "notices": len(rows),
                "avg_participants": sum(participants) / len(participants),
                "avg_valid_bids": sum(valid_bids) / len(valid_bids),
                "max_participants": max(participants),
                "min_participants": min(participants),
                "competition_level": (
                    "매우 높음" if sum(valid_bids) / len(valid_bids) > 200
                    else "높음" if sum(valid_bids) / len(valid_bids) > 50
                    else "보통" if sum(valid_bids) / len(valid_bids) > 20
                    else "낮음"
                ),
            }
        finally:
            conn.close()

    def get_all_biznos_in_openg(self) -> List[str]:
        """Get list of all unique company biznos in openg_compt."""
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT DISTINCT bidder_bizno FROM openg_compt"
            ).fetchall()
            return [r["bidder_bizno"] for r in rows]
        finally:
            conn.close()
