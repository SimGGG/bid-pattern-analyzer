"""Shared configuration for bid analysis project."""

from pathlib import Path

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "bid_analysis.db"
