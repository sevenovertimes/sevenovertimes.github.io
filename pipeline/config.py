"""Configuration and automatic season detection for SevenOvertimes (Men's & Women's)."""
from __future__ import annotations

import datetime
from dataclasses import dataclass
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

VALID_LEAGUES = ("men", "women")


@dataclass(frozen=True)
class LeagueConfig:
    league: str
    label: str
    espn_slug: str
    reg_periods: int
    period_minutes: float
    seasons_dir: Path
    raw_cache_dir: Path
    conf_overrides_path: Path
    site_root: Path
    site_data_dir: Path
    site_seasons_dir: Path
    site_games_dir: Path
    use_men_archives: bool

    @property
    def espn_base(self) -> str:
        return f"https://site.api.espn.com/apis/site/v2/sports/basketball/{self.espn_slug}"

    @property
    def espn_v2_base(self) -> str:
        return f"https://site.api.espn.com/apis/v2/sports/basketball/{self.espn_slug}"


def normalize_league(league: str | None = "men") -> str:
    val = (league or "men").strip().lower()
    if val in ("m", "men", "mens", "mbb"):
        return "men"
    if val in ("w", "women", "womens", "wbb"):
        return "women"
    raise ValueError(f"Unsupported league: {league!r} (expected 'men' or 'women')")


def get_league_config(league: str | None = "men") -> LeagueConfig:
    lg = normalize_league(league)
    if lg == "men":
        cfg = LeagueConfig(
            league="men",
            label="Men's College Basketball",
            espn_slug="mens-college-basketball",
            reg_periods=2,
            period_minutes=20.0,
            seasons_dir=SEASONS_DIR,
            raw_cache_dir=RAW_CACHE_DIR,
            conf_overrides_path=DATA_DIR / "conf_game_overrides.json",
            site_root=SITE_DIR,
            site_data_dir=SITE_DATA_DIR,
            site_seasons_dir=SITE_SEASONS_DIR,
            site_games_dir=SITE_GAMES_DIR,
            use_men_archives=True,
        )
    else:
        w_data = DATA_DIR / "women"
        w_site = SITE_DIR / "women"
        w_site_data = w_site / "data"
        cfg = LeagueConfig(
            league="women",
            label="Women's College Basketball",
            espn_slug="womens-college-basketball",
            reg_periods=4,
            period_minutes=10.0,
            seasons_dir=w_data / "seasons",
            raw_cache_dir=w_data / "raw_cache",
            conf_overrides_path=w_data / "conf_game_overrides.json",
            site_root=w_site,
            site_data_dir=w_site_data,
            site_seasons_dir=w_site_data / "seasons",
            site_games_dir=w_site_data / "games",
            use_men_archives=False,
        )

    for _d in (
        DATA_DIR,
        MODEL_DIR,
        cfg.seasons_dir,
        cfg.raw_cache_dir,
        cfg.site_root,
        cfg.site_data_dir,
        cfg.site_seasons_dir,
        cfg.site_games_dir,
    ):
        _d.mkdir(parents=True, exist_ok=True)
    return cfg


# Ensure core directories exist on import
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
