#!/usr/bin/env python3
"""Optimal bidding zone recommendation engine (Phase 3).

Given a new notice, predicts likely competitors and recommends bid rate zones
that maximize winning probability while maintaining profit margin.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from scipy.stats import gaussian_kde

from collector.config import DEFAULT_DB_PATH


class BidOptimizer:
    """Recommends optimal bidding zones based on competitor pattern analysis."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH):
        self.db_path = str(db_path)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def predict_competitors(
        self,
        target_bizno: str,
        dmnd_instt_nm: Optional[str] = None,
        top_n: int = 10,
    ) -> List[Dict]:
        """
        Predict likely competitors for a new notice.

        Uses historical co-participation patterns.
        If dmnd_instt_nm is given, boosts competitors active in that region.
        """
        conn = self._conn()
        try:
            # Get target's historical co-participants and their frequency
            rows = conn.execute("""
                SELECT oc2.bidder_bizno, b.name AS bidder_nm,
                       COUNT(DISTINCT oc2.bid_ntce_no) co_count
                FROM openg_compt oc1
                JOIN openg_compt oc2 ON oc1.bid_ntce_no = oc2.bid_ntce_no
                    AND oc1.bid_ntce_ord = oc2.bid_ntce_ord
                    AND oc1.bid_clsfc_no = oc2.bid_clsfc_no
                    AND oc1.rbid_no = oc2.rbid_no
                LEFT JOIN bidders b ON oc2.bidder_bizno = b.bizno
                WHERE oc1.bidder_bizno = ? AND oc2.bidder_bizno != ?
                GROUP BY oc2.bidder_bizno
                ORDER BY co_count DESC
                LIMIT ?
            """, (target_bizno, target_bizno, top_n * 3)).fetchall()

            competitors = []
            for r in rows:
                comp = {
                    "bizno": r["bidder_bizno"],
                    "name": r["bidder_nm"],
                    "co_count": r["co_count"],
                    "score": r["co_count"],  # base score
                }

                # Region boost
                if dmnd_instt_nm:
                    region_match = conn.execute("""
                        SELECT COUNT(*) c FROM openg_compt oc
                        JOIN notices n ON oc.bid_ntce_no = n.bid_ntce_no
                        WHERE oc.bidder_bizno = ? AND n.dmnd_instt_nm LIKE ?
                    """, (r["bidder_bizno"], f"%{dmnd_instt_nm[:2]}%")).fetchone()
                    if region_match and region_match["c"] > 0:
                        comp["score"] *= 1.5  # 50% boost for regional match

                competitors.append(comp)

            competitors.sort(key=lambda x: x["score"], reverse=True)
            return competitors[:top_n]
        finally:
            conn.close()

    def get_competitor_kde_models(
        self,
        competitor_biznos: List[str],
        min_samples: int = 3,
    ) -> Dict[str, Tuple[gaussian_kde, int]]:
        """Build KDE models for each competitor's valid bid rate distribution."""
        conn = self._conn()
        models = {}
        try:
            for bizno in competitor_biznos:
                rates = pd.read_sql_query(
                    "SELECT bid_rate FROM openg_compt "
                    "WHERE bidder_bizno = ? AND bid_rate IS NOT NULL AND rmrk = '정상'",
                    conn, params=(bizno,),
                )["bid_rate"]

                if len(rates) >= min_samples:
                    try:
                        kde = gaussian_kde(rates.values)
                        models[bizno] = (kde, len(rates))
                    except Exception:
                        pass
            return models
        finally:
            conn.close()

    def simulate_winning_probability(
        self,
        my_rate: float,
        competitor_kdes: Dict[str, Tuple[gaussian_kde, int]],
        n_simulations: int = 5000,
        min_valid_rate: float = 87.745,
    ) -> float:
        """
        Simulate probability of winning at a given bid rate.

        Korean public procurement (적격심사 최저가) rule:
        - Bids below 낙찰하한선 (~87.745%) are disqualified.
        - Among valid bids, the one closest to 예정가격 (from below) wins.
        - This means: highest valid bid rate wins (closest to 100% without exceeding).

        We model each KDE competitor as drawing one bid per simulation.
        Only bids with rmrk='정상' (rate >= min_valid_rate) compete.
        """
        if not competitor_kdes:
            return 1.0

        if my_rate < min_valid_rate:
            return 0.0

        wins = 0
        rng = np.random.RandomState(42)

        for _ in range(n_simulations):
            best_competitor_rate = -1.0
            for bizno, (kde, n_samples) in competitor_kdes.items():
                comp_rate = kde.resample(1, seed=rng)[0, 0]
                # Only valid bids compete
                if comp_rate >= min_valid_rate:
                    best_competitor_rate = max(best_competitor_rate, comp_rate)

            # I win if my rate is higher than all valid competitors
            # (closer to predicted price = higher rate wins)
            if my_rate >= best_competitor_rate:
                wins += 1

        return wins / n_simulations

    def recommend_zones(
        self,
        target_bizno: str,
        competitor_biznos: Optional[List[str]] = None,
        rate_range: Tuple[float, float] = (88.0, 92.0),
        step: float = 0.05,
        n_simulations: int = 3000,
        dmnd_instt_nm: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        Recommend optimal bidding zones with winning probability estimates.

        Returns DataFrame with zones ranked by winning probability.
        """
        # Auto-detect competitors if not provided
        if competitor_biznos is None:
            predicted = self.predict_competitors(
                target_bizno, dmnd_instt_nm=dmnd_instt_nm
            )
            competitor_biznos = [c["bizno"] for c in predicted]

        # Build KDE models
        kdes = self.get_competitor_kde_models(competitor_biznos)
        if not kdes:
            return pd.DataFrame({"info": ["경쟁사 KDE 모델 구축 불가 (데이터 부족)"]})

        # Simulate across rate range
        rates = np.arange(rate_range[0], rate_range[1] + step, step)
        results = []

        for rate in rates:
            win_prob = self.simulate_winning_probability(
                my_rate=rate,
                competitor_kdes=kdes,
                n_simulations=n_simulations,
            )
            results.append({
                "투찰률": round(rate, 3),
                "낙찰확률": win_prob,
                "경쟁사KDE수": len(kdes),
            })

        df = pd.DataFrame(results)

        if not df.empty:
            # Risk-reward: lower rate = higher margin but lower win probability
            max_rate = rate_range[1]
            df["수익마진(bp)"] = (max_rate - df["투찰률"]) * 100  # basis points
            df["기대값"] = df["낙찰확률"] * df["수익마진(bp)"]
            df = df.sort_values("기대값", ascending=False).reset_index(drop=True)
            df["순위"] = range(1, len(df) + 1)

        return df

    def generate_report(
        self,
        target_bizno: str,
        competitor_biznos: Optional[List[str]] = None,
        rate_range: Tuple[float, float] = (89.0, 91.5),
        dmnd_instt_nm: Optional[str] = None,
    ) -> Dict:
        """Generate comprehensive bidding recommendation report."""
        conn = self._conn()
        try:
            # Target info
            target_name_row = conn.execute(
                "SELECT name FROM bidders WHERE bizno = ?",
                (target_bizno,),
            ).fetchone()
            target_name = target_name_row[0] if target_name_row else target_bizno
        finally:
            conn.close()

        # Predict competitors if not given
        if competitor_biznos is None:
            predicted = self.predict_competitors(target_bizno, dmnd_instt_nm)
            competitor_biznos = [c["bizno"] for c in predicted]
            competitor_info = predicted
        else:
            competitor_info = [{"bizno": b} for b in competitor_biznos]

        # KDE models
        kdes = self.get_competitor_kde_models(competitor_biznos)

        # Zone recommendations
        zones_df = self.recommend_zones(
            target_bizno,
            competitor_biznos,
            rate_range=rate_range,
            dmnd_instt_nm=dmnd_instt_nm,
        )

        # Top recommendation
        top_zone = None
        if not zones_df.empty and "낙찰확률" in zones_df.columns:
            best = zones_df.iloc[0]
            top_zone = {
                "추천투찰률": best["투찰률"],
                "예상낙찰확률": best["낙찰확률"],
            }

        # Data sufficiency assessment
        total_kde_samples = sum(n for _, n in kdes.values()) if kdes else 0
        if total_kde_samples >= 100:
            sufficiency = "High"
        elif total_kde_samples >= 30:
            sufficiency = "Medium"
        else:
            sufficiency = "Low"

        # Similar past notices (same institution)
        similar_notices = []
        if dmnd_instt_nm:
            conn = self._conn()
            try:
                rows = conn.execute(
                    "SELECT bid_ntce_no, bid_ntce_nm, fnl_scsbid_rate, fnl_scsbid_nm, prtcpt_cnum "
                    "FROM bid_results WHERE dmnd_instt_nm LIKE ? AND fnl_scsbid_rate IS NOT NULL "
                    "ORDER BY rl_openg_dt DESC LIMIT 10",
                    (f"%{dmnd_instt_nm[:4]}%",),
                ).fetchall()
                for r in rows:
                    similar_notices.append(dict(r))
            finally:
                conn.close()

        return {
            "대상업체": target_name,
            "대상사업자번호": target_bizno,
            "예상경쟁사수": len(competitor_biznos),
            "KDE모델구축수": len(kdes),
            "총투찰데이터": total_kde_samples,
            "데이터충분성": sufficiency,
            "추천": top_zone,
            "구간분석": zones_df,
            "경쟁사목록": competitor_info,
            "유사과거공고": similar_notices,
        }
