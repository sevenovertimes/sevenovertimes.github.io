"""
SevenOvertimes Automated Pipeline Entrypoint (Men's & Women's NCAA Basketball).

Usage:
  python -m pipeline.update --mode hourly --league both
  python -m pipeline.update --mode daily --league both
  python -m pipeline.update --mode backfill --season 2027 --league women
  python -m pipeline.update --mode rebuild-site --league both
"""
from __future__ import annotations

import argparse
import datetime
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.build_site_data import build_all
from pipeline.config import detect_current_season, get_league_config, season_date_bounds
from pipeline.espn_client import sync_dates
from pipeline.model import WinProbModels, compute_season
from pipeline.nba_draft import build_draft_consensus


def _date_range(start: datetime.date, end: datetime.date) -> list[datetime.date]:
    if end < start:
        return []
    days = (end - start).days + 1
    return [start + datetime.timedelta(days=i) for i in range(days)]


def run_league_update(
    league: str,
    mode: str,
    season_arg: str,
    workers: int,
    no_charts: bool,
    today: datetime.date,
) -> None:
    t0 = time.time()
    cfg = get_league_config(league)
    cur_season = detect_current_season(today)
    if season_arg == "auto":
        seasons = [cur_season]
    else:
        seasons = [int(x.strip()) for x in str(season_arg).split(",") if x.strip()]

    print(f"=== SevenOvertimes Pipeline | league={cfg.league} | mode={mode} | seasons={seasons} | today={today} ===")

    if mode == "rebuild-site":
        cur_s = cur_season
        cache_db = cfg.raw_cache_dir / f"season_{cur_s}.sqlite"
        existing_seasons = list(cfg.seasons_dir.glob("*.json"))
        # First-time bootstrap if a league has no season snapshot yet
        if not existing_seasons:
            print(f"  No season snapshots in {cfg.seasons_dir}; bootstrapping {cfg.league} season {cur_s} via backfill...")
            run_league_update(cfg.league, "backfill", str(cur_s), workers, no_charts, today)
            return
        existing_charts = sum(1 for _ in cfg.site_games_dir.glob("*.json"))
        if existing_charts < 50 and cache_db.exists() and cache_db.stat().st_size >= 100_000:
            print(f"  Exporting current-season ({cfg.league} {cur_s}) game charts from {cache_db.name}...")
            models = WinProbModels()
            compute_season(
                cur_s,
                models,
                export_game_charts=True,
                as_of_date=min(today, season_date_bounds(cur_s)[1]),
                league=cfg.league,
            )
        build_all(current_season=cur_s, today=today, league=cfg.league)
        print(f"Done ({cfg.league}) in {time.time() - t0:.1f}s")
        return

    models = WinProbModels()

    for season in seasons:
        s_start, s_end = season_date_bounds(season)
        # Skip per-game chart JSON export on historical seasons so site/games stays fast & compact
        export_charts = (not no_charts) and (season == cur_season)

        # Self-healing check: if running hourly/daily on a fresh runner without cached season data,
        # automatically promote to a fast current-season backfill (~45s) so cloud runs never produce empty rankings.
        cache_db = cfg.raw_cache_dir / f"season_{season}.sqlite"
        effective_mode = mode
        if mode in ("hourly", "daily") and (not cache_db.exists() or cache_db.stat().st_size < 100_000):
            print(f"  No local cache found at {cache_db}; auto-promoting to full {cfg.league} season {season} backfill...")
            effective_mode = "backfill"

        if effective_mode == "hourly":
            # Check yesterday, today, tomorrow, and +2 days
            dates = [today + datetime.timedelta(days=d) for d in (-1, 0, 1, 2)]
            dates = [d for d in dates if s_start <= d <= s_end]
            sync_dates(season, dates, fetch_summaries=True, max_workers=workers, refresh_teams=False, league=cfg.league)
            compute_season(season, models, export_game_charts=export_charts, as_of_date=min(today, s_end), league=cfg.league)

        elif effective_mode == "daily":
            # Check last 7 days + full remaining season schedule (scoreboard-only for future dates, ~5s!)
            start_d = max(s_start, today - datetime.timedelta(days=7))
            dates = _date_range(start_d, s_end)
            sync_dates(season, dates, fetch_summaries=True, max_workers=workers, refresh_teams=True, league=cfg.league)
            compute_season(season, models, export_game_charts=export_charts, as_of_date=min(today, s_end), league=cfg.league)
            if cfg.league == "men" and season == cur_season:
                try:
                    build_draft_consensus(draft_year=cur_season, save=True)
                except Exception as exc:
                    print(f"  [nba_draft] Skipping refresh due to error: {exc}")

        elif effective_mode == "backfill":
            # Full season scan from Nov 1 through end of season (includes full upcoming schedule)
            dates = _date_range(s_start, s_end)
            sync_dates(season, dates, fetch_summaries=True, max_workers=workers, refresh_teams=True, league=cfg.league)
            as_of = min(today, s_end)
            compute_season(season, models, export_game_charts=export_charts, as_of_date=as_of, league=cfg.league)

    build_all(current_season=cur_season, today=today, league=cfg.league)
    print(f"=== Pipeline complete ({cfg.league}) in {time.time() - t0:.1f}s ===")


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
    parser.add_argument(
        "--league",
        choices=["men", "women", "both"],
        default="men",
        help="League to update: men, women, or both",
    )
    parser.add_argument("--workers", type=int, default=12, help="Concurrent HTTP workers")
    parser.add_argument(
        "--no-charts",
        action="store_true",
        help="Skip writing per-game chart JSON files (useful for older backfill seasons)",
    )
    args = parser.parse_args()

    today = datetime.date.today()
    leagues = ["men", "women"] if args.league == "both" else [args.league]
    for lg in leagues:
        run_league_update(
            league=lg,
            mode=args.mode,
            season_arg=args.season,
            workers=args.workers,
            no_charts=args.no_charts,
            today=today,
        )


if __name__ == "__main__":
    main()
