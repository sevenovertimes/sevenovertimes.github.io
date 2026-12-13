"""Configuration and automatic season detection for SevenOvertimes."""
from __future__ import annotations

import datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
MODEL_DIR = DATA_DIR / "model"
SEASONS_DIR = DATA_DIR / "seasons"
RAW_CACHE_DIR = DATA_DIR / "raw_cache"
SITE_DIR = ROOT_DIR / "site"
SITE_DATA_DIR = SITE_DIR / "data"
SITE_SEASONS_DIR = SITE_DATA_DIR / "seasons"
SITE_GAMES_DIR = SITE_DATA_DIR / "games"

# Ensure core directories exist
for _d in (
    DATA_DIR,
    MODEL_DIR,
    SEASONS_DIR,
    RAW_CACHE_DIR,
    SITE_DIR,
    SITE_DATA_DIR,
    SITE_SEASONS_DIR,
    SITE_GAMES_DIR,
):
    _d.mkdir(parents=True, exist_ok=True)


def detect_current_season(today: datetime.date | None = None) -> int:
    """
    Auto-detect the active NCAA basketball season year (SevenOvertimes/ESPN convention).
    Example: Nov 2026 - Apr 2027 -> Season 2027.
    During the offseason (May - Sep), stays on the most recently completed season.
    Starting October 1, advances to the upcoming season (year + 1).
    """
    if today is None:
        today = datetime.date.today()
    return today.year + 1 if today.month >= 10 else today.year


def season_date_bounds(season: int) -> tuple[datetime.date, datetime.date]:
    """Return inclusive (start_date, end_date) covering an entire NCAA season."""
    # Regular season starts first Monday of November (earliest Nov 1), ends mid-April
    return datetime.date(season - 1, 11, 1), datetime.date(season, 4, 15)


# Rank group thresholds (matching Basketball.dbo.RankSettings)
END_A_RANK = 50
END_B_RANK = 150

# Time-bucket weights for cumulative win probability (sum = 4.7)
# Buckets are (min_minutes_inclusive, max_minutes_exclusive, weight)
WP_TIME_BUCKETS = [
    (35.0, 999.0, 0.1),
    (30.0, 35.0, 0.2),
    (25.0, 30.0, 0.3),
    (20.0, 25.0, 0.4),
    (15.0, 20.0, 0.8),
    (10.0, 15.0, 0.9),
    (5.0, 10.0, 1.0),
    (-999.0, 5.0, 1.0),
]
WP_WEIGHT_SUM = sum(w for _, _, w in WP_TIME_BUCKETS)  # 4.7

# Clamp bounds for margin and minutes in lookup tables
MIN_MARGIN = -30
MAX_MARGIN = 30
MIN_MINUTES = 0
MAX_MINUTES = 40
