#!/usr/bin/env python3
"""Validation framework for bid pattern analysis (Phase 4).

Provides back-testing, calibration, and data sufficiency metrics.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from collector.config import DEFAULT_DB_PATH


class BackTester:
    """Back-testing framework for bid pattern predictions."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH):
        self.db_path = str(db_path)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _load_openg_with_dates(self) -> pd.DataFrame:
        """Load openg_compt with parsed dates for splitting."""
        conn = self._conn()
        try:
            df = pd.read_sql_query("""
                SELECT oc.bidder_bizno, oc.bid_rate, oc.bid_ntce_no, oc.rmrk,
                       n.openg_dt
                FROM openg_compt oc
                JOIN notices n ON oc.bid_ntce_no = n.bid_ntce_no
                    AND oc.bid_ntce_ord = n.bid_ntce_ord
                    AND oc.bid_clsfc_no = n.bid_clsfc_no
                    AND oc.rbid_no = n.rbid_no
                WHERE oc.bid_rate IS NOT NULL AND n.openg_dt IS NOT NULL
                  AND oc.rmrk = '정상'
            """, conn)
        finally:
            conn.close()
        df["openg_dt_parsed"] = pd.to_datetime(df["openg_dt"], errors="coerce")
        return df.dropna(subset=["openg_dt_parsed"])

    def time_split(
        self,
        split_date: str,
    ) -> Tuple[pd.DataFrame, pd.DataFrame]:
        """
        Split by date. Train = before split_date, Test = on/after.
        """
        df = self._load_openg_with_dates()
        split = pd.Timestamp(split_date)
        return df[df["openg_dt_parsed"] < split].copy(), df[df["openg_dt_parsed"] >= split].copy()

    def notice_split(
        self,
        test_ratio: float = 0.3,
        seed: int = 42,
    ) -> Tuple[pd.DataFrame, pd.DataFrame]:
        """
        Split by notice (random). Useful when data spans a single month.
        Each notice is fully in train OR test (no leakage).
        """
        df = self._load_openg_with_dates()
        notices = df["bid_ntce_no"].unique()
        rng = np.random.RandomState(seed)
        rng.shuffle(notices)
        split_idx = int(len(notices) * (1 - test_ratio))
        train_notices = set(notices[:split_idx])
        train = df[df["bid_ntce_no"].isin(train_notices)].copy()
        test = df[~df["bid_ntce_no"].isin(train_notices)].copy()
        return train, test

    def evaluate_predictions(
        self,
        train_df: pd.DataFrame,
        test_df: pd.DataFrame,
        target_bizno: str,
        ci_level: float = 0.9,
    ) -> Dict:
        """
        Evaluate prediction quality using train data to predict test data.

        For each competitor seen in train data, use their train distribution
        to predict their test bid rates.

        Metrics:
        - Hit Rate: % of test bids falling within predicted CI
        - Coverage: actual coverage of the CI (should match ci_level)
        - Sharpness: average width of the CI (narrower = better)
        - MAPE: mean absolute percentage error of mean prediction
        - Calibration: deviation from expected coverage
        """
        # Get competitors from train data (those who appeared with target)
        target_train_notices = set(
            train_df[train_df["bidder_bizno"] == target_bizno]["bid_ntce_no"]
        )
        if not target_train_notices:
            return {"error": "대상업체의 train 기간 투찰 데이터 없음"}

        # Competitors who co-participated with target in train period
        co_bidders = train_df[
            train_df["bid_ntce_no"].isin(target_train_notices)
        ]["bidder_bizno"].unique()

        results = []
        for bizno in co_bidders:
            if bizno == target_bizno:
                continue

            train_rates = train_df[train_df["bidder_bizno"] == bizno]["bid_rate"]
            test_rates = test_df[test_df["bidder_bizno"] == bizno]["bid_rate"]

            if len(train_rates) < 3 or len(test_rates) == 0:
                continue

            # Predicted CI from train data
            alpha = 1 - ci_level
            ci_lower = train_rates.quantile(alpha / 2)
            ci_upper = train_rates.quantile(1 - alpha / 2)
            pred_mean = train_rates.mean()
            ci_width = ci_upper - ci_lower

            # Test evaluation
            hits = ((test_rates >= ci_lower) & (test_rates <= ci_upper)).sum()
            hit_rate = hits / len(test_rates)

            mape_values = np.abs(test_rates - pred_mean) / np.abs(test_rates)
            mape = mape_values.mean() * 100  # percentage

            results.append({
                "사업자번호": bizno,
                "train건수": len(train_rates),
                "test건수": len(test_rates),
                "예측평균": pred_mean,
                "CI하한": ci_lower,
                "CI상한": ci_upper,
                "CI폭": ci_width,
                "적중률": hit_rate,
                "MAPE(%)": mape,
            })

        if not results:
            return {"error": "평가 가능한 경쟁사 데이터 부족"}

        df_results = pd.DataFrame(results)

        # Aggregate metrics
        avg_hit_rate = df_results["적중률"].mean()
        avg_sharpness = df_results["CI폭"].mean()
        avg_mape = df_results["MAPE(%)"].mean()
        calibration_gap = abs(avg_hit_rate - ci_level)

        return {
            "target_bizno": target_bizno,
            "ci_level": ci_level,
            "n_competitors_evaluated": len(results),
            "metrics": {
                "avg_hit_rate": avg_hit_rate,
                "avg_coverage": avg_hit_rate,
                "expected_coverage": ci_level,
                "calibration_gap": calibration_gap,
                "avg_sharpness": avg_sharpness,
                "avg_mape_pct": avg_mape,
            },
            "detail": df_results,
        }


class DataSufficiencyScorer:
    """Evaluates data sufficiency for reliable pattern analysis."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH):
        self.db_path = str(db_path)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def score_company(self, bizno: str) -> Dict:
        """Score data sufficiency for a single company."""
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT COUNT(*) c, AVG(bid_rate) avg_rate, "
                "       MIN(bid_rate) min_rate, MAX(bid_rate) max_rate "
                "FROM openg_compt WHERE bidder_bizno = ? AND bid_rate IS NOT NULL",
                (bizno,),
            ).fetchone()

            n = row["c"]
            if n == 0:
                return {
                    "bizno": bizno,
                    "n": 0,
                    "grade": "None",
                    "score": 0.0,
                    "message": "투찰 데이터 없음",
                }

            # Date span
            date_row = conn.execute(
                "SELECT MIN(bid_dt) min_dt, MAX(bid_dt) max_dt "
                "FROM openg_compt WHERE bidder_bizno = ? AND bid_dt IS NOT NULL",
                (bizno,),
            ).fetchone()

            # Scoring rubric
            n_score = min(n / 30, 1.0)  # 30+ = full score

            # Time diversity (more months = better)
            distinct_months = conn.execute(
                "SELECT COUNT(DISTINCT SUBSTR(bid_dt, 1, 7)) c "
                "FROM openg_compt WHERE bidder_bizno = ? AND bid_dt IS NOT NULL",
                (bizno,),
            ).fetchone()["c"]
            time_score = min(distinct_months / 4, 1.0)  # 4+ months = full

            # Notice diversity
            distinct_notices = conn.execute(
                "SELECT COUNT(DISTINCT bid_ntce_no) c "
                "FROM openg_compt WHERE bidder_bizno = ?",
                (bizno,),
            ).fetchone()["c"]
            notice_score = min(distinct_notices / 10, 1.0)  # 10+ notices = full

            # Overall score
            overall = 0.5 * n_score + 0.25 * time_score + 0.25 * notice_score

            # Grade
            if overall >= 0.8:
                grade = "High"
            elif overall >= 0.5:
                grade = "Medium"
            else:
                grade = "Low"

            return {
                "bizno": bizno,
                "n": n,
                "distinct_notices": distinct_notices,
                "distinct_months": distinct_months,
                "avg_rate": row["avg_rate"],
                "rate_range": (row["min_rate"], row["max_rate"]),
                "date_range": (date_row["min_dt"], date_row["max_dt"]),
                "n_score": n_score,
                "time_score": time_score,
                "notice_score": notice_score,
                "overall_score": overall,
                "grade": grade,
            }
        finally:
            conn.close()

    def score_analysis_readiness(
        self,
        target_bizno: str,
        competitor_biznos: List[str],
    ) -> Dict:
        """Score overall analysis readiness for target + competitors."""
        target_score = self.score_company(target_bizno)
        comp_scores = [self.score_company(b) for b in competitor_biznos]

        high_count = sum(1 for s in comp_scores if s["grade"] == "High")
        medium_count = sum(1 for s in comp_scores if s["grade"] == "Medium")
        low_count = sum(1 for s in comp_scores if s["grade"] == "Low")
        none_count = sum(1 for s in comp_scores if s["grade"] == "None")

        # Overall readiness
        if target_score["grade"] == "High" and high_count >= 3:
            readiness = "Ready"
        elif target_score["grade"] != "None" and (high_count + medium_count) >= 2:
            readiness = "Partial"
        else:
            readiness = "Insufficient"

        total_data = sum(s["n"] for s in comp_scores) + target_score["n"]

        return {
            "readiness": readiness,
            "target": target_score,
            "competitors": {
                "total": len(competitor_biznos),
                "high": high_count,
                "medium": medium_count,
                "low": low_count,
                "no_data": none_count,
            },
            "total_bid_records": total_data,
            "detail": comp_scores,
        }


class BootstrapKDE:
    """Bootstrap-based KDE confidence intervals for bid rate predictions."""

    @staticmethod
    def bootstrap_ci(
        rates: pd.Series,
        n_bootstrap: int = 200,
        ci_level: float = 0.9,
        grid_points: int = 200,
    ) -> Dict:
        """
        Compute bootstrap confidence interval for KDE of bid rates.

        Returns dict with x_grid, kde_mean, kde_lower, kde_upper.
        """
        from scipy.stats import gaussian_kde

        if len(rates) < 5:
            return {"error": "데이터 부족 (최소 5건 필요)"}

        x_min, x_max = rates.min() - 0.5, rates.max() + 0.5
        x_grid = np.linspace(x_min, x_max, grid_points)

        boot_densities = []
        rng = np.random.RandomState(42)
        for _ in range(n_bootstrap):
            sample = rates.sample(n=len(rates), replace=True, random_state=rng)
            try:
                kde = gaussian_kde(sample.values)
                boot_densities.append(kde(x_grid))
            except Exception:
                continue

        if len(boot_densities) < 10:
            return {"error": "부트스트랩 실패"}

        densities = np.array(boot_densities)
        alpha = 1 - ci_level
        return {
            "x_grid": x_grid,
            "kde_mean": densities.mean(axis=0),
            "kde_lower": np.percentile(densities, alpha / 2 * 100, axis=0),
            "kde_upper": np.percentile(densities, (1 - alpha / 2) * 100, axis=0),
            "ci_level": ci_level,
            "n_bootstrap": len(boot_densities),
            "n_samples": len(rates),
        }

    @staticmethod
    def bootstrap_mean_ci(
        rates: pd.Series,
        n_bootstrap: int = 1000,
        ci_level: float = 0.9,
    ) -> Dict:
        """Bootstrap CI for the mean bid rate."""
        if len(rates) < 3:
            return {"error": "데이터 부족"}
        rng = np.random.RandomState(42)
        boot_means = []
        for _ in range(n_bootstrap):
            sample = rates.sample(n=len(rates), replace=True, random_state=rng)
            boot_means.append(sample.mean())
        alpha = 1 - ci_level
        return {
            "mean": rates.mean(),
            "ci_lower": np.percentile(boot_means, alpha / 2 * 100),
            "ci_upper": np.percentile(boot_means, (1 - alpha / 2) * 100),
            "ci_level": ci_level,
            "std": np.std(boot_means),
        }


def generate_validation_report(
    db_path: Path | str = DEFAULT_DB_PATH,
    target_bizno: str = "",
    competitor_biznos: Optional[List[str]] = None,
    split_date: Optional[str] = None,
) -> Dict:
    """
    Generate comprehensive validation report.

    Automatically selects the best split strategy:
    - If multi-month data exists: time-based split
    - If single month: notice-based random split
    """
    dss = DataSufficiencyScorer(db_path)
    readiness = dss.score_analysis_readiness(
        target_bizno, competitor_biznos or []
    )

    report = {
        "data_sufficiency": readiness,
        "backtest": None,
        "bootstrap_ci": {},
        "split_method": None,
    }

    bt = BackTester(db_path)

    # Try time split first
    if split_date:
        train, test = bt.time_split(split_date)
        if len(train) > 0 and len(test) > 0:
            report["split_method"] = f"time_split({split_date})"
            report["backtest"] = bt.evaluate_predictions(train, test, target_bizno)

    # Fallback: notice-based split (works even with single-month data)
    if report["backtest"] is None:
        train, test = bt.notice_split(test_ratio=0.3)
        if len(train) > 0 and len(test) > 0:
            report["split_method"] = "notice_split(test=30%)"
            report["backtest"] = bt.evaluate_predictions(train, test, target_bizno)

    # Bootstrap CI for key competitors
    if competitor_biznos:
        import sqlite3
        conn = sqlite3.connect(str(db_path))
        try:
            for bizno in competitor_biznos[:10]:
                rates = pd.read_sql_query(
                    "SELECT bid_rate FROM openg_compt "
                    "WHERE bidder_bizno = ? AND bid_rate IS NOT NULL AND rmrk = '정상'",
                    conn, params=(bizno,),
                )["bid_rate"]
                if len(rates) >= 5:
                    report["bootstrap_ci"][bizno] = BootstrapKDE.bootstrap_mean_ci(rates)
        finally:
            conn.close()

    return report
