#!/usr/bin/env python3
"""Bidding pattern analysis module.

Analyzes bid rate distributions using HHI, KDE, and statistical measures.
Supports full bidding history analysis (not limited to co-participated notices).
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from scipy.stats import gaussian_kde

from collector.config import DEFAULT_DB_PATH


def calc_hhi(rates: pd.Series, bin_width: float = 0.1) -> float:
    """Calculate Herfindahl-Hirschman Index for bid rate distribution."""
    if len(rates) < 2:
        return np.nan
    lo = np.floor(rates.min() / bin_width) * bin_width
    hi = np.ceil(rates.max() / bin_width) * bin_width
    bins = np.arange(lo, hi + bin_width, bin_width)
    counts, _ = np.histogram(rates, bins=bins)
    counts = counts[counts > 0]
    if counts.sum() == 0:
        return np.nan
    shares = counts / counts.sum()
    return float((shares ** 2).sum())


def find_peak_bin(rates: pd.Series, bin_width: float = 0.1) -> Tuple[float, float]:
    """Find the most concentrated bin and its share."""
    if len(rates) < 2:
        return np.nan, np.nan
    lo = np.floor(rates.min() / bin_width) * bin_width
    hi = np.ceil(rates.max() / bin_width) * bin_width
    bins = np.arange(lo, hi + bin_width, bin_width)
    counts, edges = np.histogram(rates, bins=bins)
    if counts.sum() == 0:
        return np.nan, np.nan
    idx = counts.argmax()
    return float(edges[idx]), float(counts[idx] / counts.sum())


def analyze_bid_pattern(
    rates: pd.Series,
    company_name: str = "",
    bizno: str = "",
    label: str = "",
    bin_width: float = 0.1,
) -> Dict:
    """Analyze bid rate pattern for a single company."""
    if len(rates) == 0:
        return {}

    hhi = calc_hhi(rates, bin_width)
    peak_start, peak_share = find_peak_bin(rates, bin_width)

    result = {
        "업체명": company_name,
        "사업자번호": bizno,
        "구분": label,
        "투찰건수": len(rates),
        "평균(%)": rates.mean(),
        "표준편차": rates.std(),
        "최솟값": rates.min(),
        "Q1": rates.quantile(0.25),
        "중앙값": rates.median(),
        "Q3": rates.quantile(0.75),
        "최댓값": rates.max(),
        "HHI": hhi,
        "최빈구간": (
            f"{peak_start:.1f}~{peak_start + bin_width:.1f}%"
            if not np.isnan(peak_start)
            else "-"
        ),
        "최빈집중도": peak_share,
    }

    # Data sufficiency score
    n = len(rates)
    if n >= 30:
        result["데이터충분성"] = "High"
    elif n >= 10:
        result["데이터충분성"] = "Medium"
    else:
        result["데이터충분성"] = "Low"

    return result


def analyze_time_series(
    df: pd.DataFrame,
    date_col: str = "openg_dt",
    rate_col: str = "bid_rate",
    freq: str = "M",
) -> pd.DataFrame:
    """Analyze bid rate trend over time (monthly)."""
    if df.empty or date_col not in df.columns:
        return pd.DataFrame()

    ts = df.copy()
    ts[date_col] = pd.to_datetime(ts[date_col], errors="coerce")
    ts = ts.dropna(subset=[date_col, rate_col])
    if ts.empty:
        return pd.DataFrame()

    ts["period"] = ts[date_col].dt.to_period(freq)
    grouped = ts.groupby("period")[rate_col].agg(["count", "mean", "std", "median"])
    grouped.columns = ["투찰건수", "평균투찰률", "표준편차", "중앙값"]
    return grouped.reset_index()


def estimate_kde(
    rates: pd.Series,
    grid_points: int = 500,
    bw_method: Optional[str | float] = None,
) -> Tuple[np.ndarray, np.ndarray]:
    """Estimate kernel density for bid rates.

    Returns (x_grid, density) arrays.
    """
    if len(rates) < 2:
        return np.array([]), np.array([])

    try:
        kde = gaussian_kde(rates.values, bw_method=bw_method)
        x_min = rates.min() - 0.5
        x_max = rates.max() + 0.5
        x_grid = np.linspace(x_min, x_max, grid_points)
        density = kde(x_grid)
        return x_grid, density
    except Exception:
        return np.array([]), np.array([])


def find_optimal_zones(
    competitor_patterns: List[Dict],
    target_pattern: Optional[Dict] = None,
    bin_width: float = 0.1,
    rate_range: Tuple[float, float] = (85.0, 95.0),
) -> pd.DataFrame:
    """
    Find optimal bidding zones by analyzing gaps in competitor distributions.

    Returns DataFrame with zones ranked by opportunity score.
    """
    # Create grid of bid rate bins
    bins = np.arange(rate_range[0], rate_range[1] + bin_width, bin_width)
    zone_scores = []

    for i in range(len(bins) - 1):
        zone_start = bins[i]
        zone_end = bins[i + 1]

        # Count competitors with significant activity in this zone
        competitor_density = 0
        competitors_in_zone = 0

        for cp in competitor_patterns:
            rates = cp.get("_rates")
            if rates is None or len(rates) == 0:
                continue
            in_zone = ((rates >= zone_start) & (rates < zone_end)).sum()
            zone_share = in_zone / len(rates) if len(rates) > 0 else 0
            competitor_density += zone_share
            if in_zone > 0:
                competitors_in_zone += 1

        # Lower density = better opportunity
        avg_density = competitor_density / max(len(competitor_patterns), 1)

        zone_scores.append({
            "구간시작": zone_start,
            "구간끝": zone_end,
            "구간": f"{zone_start:.1f}~{zone_end:.1f}%",
            "경쟁사밀도": avg_density,
            "진입경쟁사수": competitors_in_zone,
            "기회점수": 1.0 - avg_density,  # Higher = better opportunity
        })

    df = pd.DataFrame(zone_scores)
    if df.empty:
        return df
    return df.sort_values("기회점수", ascending=False).reset_index(drop=True)


class PatternAnalyzer:
    """High-level pattern analysis coordinator using DB data."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH):
        self.db_path = str(db_path)

    def analyze_company(
        self,
        bizno: str,
        bin_width: float = 0.1,
        valid_only: bool = True,
    ) -> Dict:
        """Analyze a single company's full bidding pattern from DB.

        Args:
            valid_only: True면 rmrk='정상'인 유효 투찰만 분석 (기본값)
        """
        import sqlite3

        conn = sqlite3.connect(self.db_path)
        try:
            rmrk_filter = "AND rmrk = '정상'" if valid_only else ""
            df = pd.read_sql_query(
                f"SELECT bid_rate, bid_dt, bid_ntce_no FROM openg_compt "
                f"WHERE bidder_bizno = ? AND bid_rate IS NOT NULL {rmrk_filter}",
                conn,
                params=(bizno,),
            )
        finally:
            conn.close()

        if df.empty:
            return {"업체명": bizno, "사업자번호": bizno, "투찰건수": 0}

        conn = sqlite3.connect(self.db_path)
        try:
            name_row = conn.execute(
                "SELECT name FROM bidders WHERE bizno = ?", (bizno,),
            ).fetchone()
            name = name_row[0] if name_row else bizno
        finally:
            conn.close()

        result = analyze_bid_pattern(
            df["bid_rate"], company_name=name, bizno=bizno, bin_width=bin_width
        )
        result["_rates"] = df["bid_rate"]
        result["_df"] = df
        return result

    def analyze_competitors(
        self,
        target_bizno: str,
        competitor_biznos: List[str],
        bin_width: float = 0.1,
    ) -> pd.DataFrame:
        """Analyze target + competitors and return summary DataFrame."""
        all_patterns = []

        # Target
        target = self.analyze_company(target_bizno, bin_width)
        if target.get("투찰건수", 0) > 0:
            target["구분"] = "★ 대상"
            all_patterns.append(target)

        # Competitors
        for bizno in competitor_biznos:
            pattern = self.analyze_company(bizno, bin_width)
            if pattern.get("투찰건수", 0) > 0:
                pattern["구분"] = "경쟁사"
                all_patterns.append(pattern)

        if not all_patterns:
            return pd.DataFrame()

        # Build summary DataFrame (exclude internal fields)
        show_cols = [
            "구분", "업체명", "투찰건수", "데이터충분성",
            "평균(%)", "표준편차", "최솟값", "Q1", "중앙값", "Q3", "최댓값",
            "HHI", "최빈구간", "최빈집중도",
        ]
        df = pd.DataFrame(all_patterns)
        available_cols = [c for c in show_cols if c in df.columns]
        return df[available_cols]

    def find_optimal_zones(
        self,
        target_bizno: str,
        competitor_biznos: List[str],
        bin_width: float = 0.1,
        rate_range: Tuple[float, float] = (85.0, 95.0),
    ) -> pd.DataFrame:
        """Find optimal bidding zones based on competitor pattern analysis."""
        competitor_patterns = []
        for bizno in competitor_biznos:
            pattern = self.analyze_company(bizno, bin_width)
            if pattern.get("투찰건수", 0) > 0:
                competitor_patterns.append(pattern)

        target_pattern = self.analyze_company(target_bizno, bin_width)

        return find_optimal_zones(
            competitor_patterns=competitor_patterns,
            target_pattern=target_pattern,
            bin_width=bin_width,
            rate_range=rate_range,
        )
