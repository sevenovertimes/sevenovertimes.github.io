"""
SevenOvertimes Automated Pipeline Entrypoint.

Usage:
  python -m pipeline.update --mode hourly              # Sync yesterday/today/tomorrow + live games
  python -m pipeline.update --mode daily               # Full 7-day lookback + 7-day lookahead + full rebuild
  python -m pipeline.update --mode backfill --season 2026
  python -m pipeline.update --mode backfill --season 2027
  python -m pipeline.update --mode rebuild-site        # Re-export site/data from existing seasons
"""
from __future__ import annotations

import argparse
import datetime
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.build_site_data import build_all
from pipeline.config import detect_current_season, season_date_bounds
from pipeline.espn_client import sync_dates
from pipeline.model import WinProbModels, compute_season


def _date_range(start: datetime.date, end: datetime.date) -> list[datetime.date]:
    if end < start:
        return []
    days = (end - start).days + 1
    return [start + datetime.timedelta(days=i) for i in range(days)]


def main():
    parser = argparse.ArgumentParser(description="SevenOvertimes automated data updater")
    parser.add_argument(
        "--mode",
        choices=["hourly", "daily", "backfill", "rebuild-site"],
        default="hourly",
    )
    parser.add_argument(
        "--season",
        type=str,
        default="auto",
        help="Season year (e.g. 2026, 2027) or 'auto'",
    )
    parser.add_argument("--workers", type=int, default=12, help="Concurrent HTTP workers")
    parser.add_argument(
        "--no-charts",
        action="store_true",
        help="Skip writing per-game chart JSON files (useful for older backfill seasons)",
    )
    args = parser.parse_args()

    t0 = time.time()
    today = datetime.date.today()
    season = detect_current_season(today) if args.season == "auto" else int(args.season)
    s_start, s_end = season_date_bounds(season)

    print(f"=== SevenOvertimes Pipeline | mode={args.mode} | season={season} | today={today} ===")

    if args.mode == "rebuild-site":
        # Ensure current-season per-game chart JSONs are present before deploying static site!
        from pipeline.config import RAW_CACHE_DIR, SITE_GAMES_DIR
        cur_s = detect_current_season(today)
        cache_db = RAW_CACHE_DIR / f"season_{cur_s}.sqlite"
        existing_charts = sum(1 for _ in SITE_GAMES_DIR.glob("*.json"))
        if existing_charts < 50 and cache_db.exists() and cache_db.stat().st_size >= 100_000:
            print(f"  Exporting current-season ({cur_s}) game charts from {cache_db.name}...")
            models = WinProbModels()
            compute_season(cur_s, models, export_game_charts=True, as_of_date=min(today, season_date_bounds(cur_s)[1]))
        build_all(current_season=cur_s, today=today)
        print(f"Done in {time.time() - t0:.1f}s")
        return

    models = WinProbModels()

    # Self-healing check: if running hourly/daily on a fresh runner without cached season data,
    # automatically promote to a fast current-season backfill (~45s) so cloud runs never produce empty rankings.
    from pipeline.config import RAW_CACHE_DIR
    cache_db = RAW_CACHE_DIR / f"season_{season}.sqlite"
    effective_mode = args.mode
    if args.mode in ("hourly", "daily") and (not cache_db.exists() or cache_db.stat().st_size < 100_000):
        print(f"  No local cache found at {cache_db}; auto-promoting to full season {season} backfill...")
        effective_mode = "backfill"

    if effective_mode == "hourly":
        # Check yesterday, today, tomorrow, and +2 days
        dates = [today + datetime.timedelta(days=d) for d in (-1, 0, 1, 2)]
        dates = [d for d in dates if s_start <= d <= s_end]
        sync_dates(season, dates, fetch_summaries=True, max_workers=args.workers, refresh_teams=False)
        compute_season(season, models, export_game_charts=not args.no_charts, as_of_date=min(today, s_end))

    elif effective_mode == "daily":
        # Check last 7 days + full remaining season schedule (scoreboard-only for future dates, ~5s!)
        start_d = max(s_start, today - datetime.timedelta(days=7))
        dates = _date_range(start_d, s_end)
        sync_dates(season, dates, fetch_summaries=True, max_workers=args.workers, refresh_teams=True)
        compute_season(season, models, export_game_charts=not args.no_charts, as_of_date=min(today, s_end))

    elif effective_mode == "backfill":
        # Full season scan from Nov 1 through end of season (includes full upcoming schedule)
        dates = _date_range(s_start, s_end)
        sync_dates(season, dates, fetch_summaries=True, max_workers=args.workers, refresh_teams=True)
        as_of = min(today, s_end)
        compute_season(season, models, export_game_charts=not args.no_charts, as_of_date=as_of)

    build_all(current_season=detect_current_season(today), today=today)
    print(f"=== Pipeline complete in {time.time() - t0:.1f}s ===")


if __name__ == "__main__":
    main()
