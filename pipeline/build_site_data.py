"""
Builds all static JSON bundles and CSV exports in `site/data/` from `data/seasons/`.
Everything the frontend needs is pre-packaged for instant static hosting (GitHub Pages / Cloudflare Pages).
"""
from __future__ import annotations

import csv
import datetime
import json
import shutil
from collections import defaultdict
from pathlib import Path

from pipeline.config import (
    DATA_DIR,
    MODEL_DIR,
    SEASONS_DIR,
    SITE_DATA_DIR,
    SITE_SEASONS_DIR,
    detect_current_season,
)
from pipeline.model import classify_quadrant, game_travel_miles, load_geo_lookups


def _enrich_season_resume_and_travel(obj: dict, school_meta: dict, city_coords: dict) -> None:
    """Ensure every season (including 2008-2025 archive) has Q1-Q4 resume & travel distance."""
    teams = obj.get("teams") or []
    games = obj.get("games") or []
    if not teams or not games:
        return
    # Skip if already populated by v3 compute_season
    if teams[0].get("resume") is not None and teams[0].get("travel_rank") is not None:
        return

    rank_by_id = {t["team_id"]: t.get("rank", 365) for t in teams}
    d1_ids = set(rank_by_id.keys())

    resume_acc = defaultdict(lambda: {
        "q1": [0, 0], "q2": [0, 0], "q3": [0, 0], "q4": [0, 0],
        "home": [0, 0], "away": [0, 0], "neut": [0, 0],
        "top25": [0, 0], "top50": [0, 0], "top100": [0, 0],
    })
    miles_tot = defaultdict(float)
    trips_cnt = defaultdict(int)
    longest: dict[int, dict | None] = {}

    for g in games:
        hid, aid = g.get("home_id"), g.get("away_id")
        hs, as_ = g.get("hs", 0), g.get("as", 0)
        is_neut = bool(g.get("neut"))
        home_won = hs > as_
        loc = g.get("loc") or ""

        h_mi = g.get("h_mi")
        if h_mi is None:
            h_mi = game_travel_miles(hid, aid, True, is_neut, loc, school_meta, city_coords) if hid in d1_ids else 0.0
            g["h_mi"] = h_mi
        a_mi = g.get("a_mi")
        if a_mi is None:
            a_mi = game_travel_miles(aid, hid, False, is_neut, loc, school_meta, city_coords) if aid in d1_ids else 0.0
            g["a_mi"] = a_mi

        if hid in d1_ids:
            loc_k = "neut" if is_neut else "home"
            resume_acc[hid][loc_k][0 if home_won else 1] += 1
            if h_mi > 0:
                miles_tot[hid] += h_mi
                trips_cnt[hid] += 1
                if longest.get(hid) is None or h_mi > longest[hid]["miles"]:
                    longest[hid] = {"miles": h_mi, "opp": g.get("away", ""), "loc": loc, "date": g.get("date", "")}
        if aid in d1_ids:
            loc_k = "neut" if is_neut else "away"
            resume_acc[aid][loc_k][1 if home_won else 0] += 1
            if a_mi > 0:
                miles_tot[aid] += a_mi
                trips_cnt[aid] += 1
                if longest.get(aid) is None or a_mi > longest[aid]["miles"]:
                    longest[aid] = {"miles": a_mi, "opp": g.get("home", ""), "loc": loc, "date": g.get("date", "")}

        if hid in d1_ids and aid in d1_ids:
            h_rk = rank_by_id.get(hid, 365)
            a_rk = rank_by_id.get(aid, 365)
            resume_acc[hid][f"q{classify_quadrant(a_rk, True, is_neut)}"][0 if home_won else 1] += 1
            resume_acc[aid][f"q{classify_quadrant(h_rk, False, is_neut)}"][1 if home_won else 0] += 1
            for cutoff, key in ((25, "top25"), (50, "top50"), (100, "top100")):
                if a_rk <= cutoff:
                    resume_acc[hid][key][0 if home_won else 1] += 1
                if h_rk <= cutoff:
                    resume_acc[aid][key][1 if home_won else 0] += 1

    for t in teams:
        tid = t["team_id"]
        t["resume"] = resume_acc[tid]
        tm = round(miles_tot[tid], 1)
        tc = trips_cnt[tid]
        t["travel_miles"] = tm
        t["travel_trips"] = tc
        t["travel_avg"] = round(tm / tc, 1) if tc > 0 else 0.0
        t["longest_trip"] = longest.get(tid)

    ranked_t = sorted(teams, key=lambda x: (-x["travel_miles"], x["team"]))
    for idx, t in enumerate(ranked_t, 1):
        t["travel_rank"] = idx


def build_all(current_season: int | None = None, today: datetime.date | None = None) -> dict:
    if today is None:
        today = datetime.date.today()
    if current_season is None:
        current_season = detect_current_season(today)

    SITE_DATA_DIR.mkdir(parents=True, exist_ok=True)
    SITE_SEASONS_DIR.mkdir(parents=True, exist_ok=True)

    school_meta, city_coords = load_geo_lookups()

    season_files = sorted(SEASONS_DIR.glob("*.json"))
    available_seasons = []
    season_summaries = []
    cur_obj = None

    for sf in season_files:
        try:
            s_num = int(sf.stem)
        except ValueError:
            continue
        obj = json.loads(sf.read_text(encoding="utf-8"))
        _enrich_season_resume_and_travel(obj, school_meta, city_coords)
        available_seasons.append(s_num)

        # Copy full season JSON to site/data/seasons/{season}.json
        dest = SITE_SEASONS_DIR / f"{s_num}.json"
        dest.write_text(json.dumps(obj, separators=(",", ":")), encoding="utf-8")

        top3 = [t["team"] for t in (obj.get("teams") or [])[:3]]
        season_summaries.append({
            "season": s_num,
            "label": f"{s_num - 1}-{str(s_num)[-2:]}",
            "team_count": obj.get("team_count", len(obj.get("teams") or [])),
            "game_count": obj.get("game_count", len(obj.get("games") or [])),
            "top3": top3,
            "updated_at": obj.get("updated_at", ""),
            "source": obj.get("source", ""),
        })

        if s_num == current_season:
            cur_obj = obj

    available_seasons.sort(reverse=True)
    season_summaries.sort(key=lambda x: -x["season"])

    if cur_obj is None and available_seasons:
        current_season = available_seasons[0]
        cur_obj = json.loads((SEASONS_DIR / f"{current_season}.json").read_text(encoding="utf-8"))

    # Copy lookup tables needed client-side for Win Probability Calculator & Matchup Simulator
    client_model_dir = SITE_DATA_DIR / "model"
    client_model_dir.mkdir(parents=True, exist_ok=True)
    for fname in ("wp_no_group.json", "wp_matchup_group.json", "prediction_model.json"):
        src = MODEL_DIR / fname
        if src.exists():
            shutil.copy2(src, client_model_dir / fname)

    # Copy school metadata (overlaying live coaches from current season) & tournament history
    if cur_obj and school_meta:
        merged_meta = {k: dict(v) for k, v in school_meta.items()}
        for t in cur_obj.get("teams") or []:
            k = str(t["team_id"])
            if t.get("coach"):
                if k in merged_meta:
                    merged_meta[k]["coach"] = t["coach"]
                else:
                    merged_meta[k] = {"school": t["team"], "coach": t["coach"]}
        (SITE_DATA_DIR / "school_metadata.json").write_text(
            json.dumps(merged_meta, separators=(",", ":")), encoding="utf-8"
        )
    elif (DATA_DIR / "school_metadata.json").exists():
        shutil.copy2(DATA_DIR / "school_metadata.json", SITE_DATA_DIR / "school_metadata.json")

    tourney_src = DATA_DIR / "tourney_history.json"
    if tourney_src.exists():
        shutil.copy2(tourney_src, SITE_DATA_DIR / "tourney_history.json")

    # Export current season CSVs (preserving legacy /data.csv, /todays_games.csv, /ranking_history.csv URLs!)
    if cur_obj:
        _write_team_csv(cur_obj, SITE_DATA_DIR / "data.csv")
        _write_team_csv(cur_obj, SITE_DATA_DIR.parent / "data.csv")
        _write_todays_games_csv(cur_obj, today, SITE_DATA_DIR / "todays_games.csv")
        _write_todays_games_csv(cur_obj, today, SITE_DATA_DIR.parent / "todays_games.csv")
        _write_ranking_history_csv(cur_obj, SITE_DATA_DIR / "ranking_history.csv")

        # Build today & yesterday focused payloads for instant homepage/tab loading
        today_str = today.isoformat()
        yest_str = (today - datetime.timedelta(days=1)).isoformat()
        tmrw_str = (today + datetime.timedelta(days=1)).isoformat()

        team_by_id = {t["team_id"]: t for t in cur_obj.get("teams") or []}
        all_final = cur_obj.get("games") or []
        all_upcoming = cur_obj.get("upcoming") or []

        today_final = [g for g in all_final if g["date"] == today_str]
        today_up = [g for g in all_upcoming if g["date"] == today_str]
        tmrw_up = [g for g in all_upcoming if g["date"] == tmrw_str]
        yest_final = [g for g in all_final if g["date"] == yest_str]
        # If no games yesterday (e.g. offseason), grab most recent day with games
        if not yest_final and all_final:
            latest_d = max(g["date"] for g in all_final if g["date"] < today_str) if any(g["date"] < today_str for g in all_final) else all_final[-1]["date"]
            yest_str = latest_d
            yest_final = [g for g in all_final if g["date"] == latest_d]

        # Enrich final games with team ranks
        def _enrich_final(gl):
            out = []
            for g in gl:
                ht = team_by_id.get(g["home_id"])
                at = team_by_id.get(g["away_id"])
                out.append({
                    **g,
                    "home_rank": ht["rank"] if ht else None,
                    "away_rank": at["rank"] if at else None,
                    "home_rec": f"{ht['w']}-{ht['l']}" if ht else "",
                    "away_rec": f"{at['w']}-{at['l']}" if at else "",
                })
            # Sort by best matchup (lowest combined rank)
            out.sort(key=lambda x: ((x["home_rank"] or 400) + (x["away_rank"] or 400)))
            return out

        today_up.sort(key=lambda x: ((x.get("home_rank") or 400) + (x.get("away_rank") or 400)))
        tmrw_up.sort(key=lambda x: ((x.get("home_rank") or 400) + (x.get("away_rank") or 400)))

        daily_payload = {
            "season": current_season,
            "updated_at": cur_obj.get("updated_at", datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")),
            "today_date": today_str,
            "yesterday_date": yest_str,
            "tomorrow_date": tmrw_str,
            "today_upcoming": today_up,
            "today_final": _enrich_final(today_final),
            "tomorrow_upcoming": tmrw_up,
            "yesterday_final": _enrich_final(yest_final),
        }
        (SITE_DATA_DIR / "daily.json").write_text(
            json.dumps(daily_payload, separators=(",", ":")), encoding="utf-8"
        )

    manifest = {
        "current_season": current_season,
        "updated_at": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "today_date": today.isoformat(),
        "seasons": available_seasons,
        "season_summaries": season_summaries,
    }
    (SITE_DATA_DIR / "manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    print(
        f"Built site data in {SITE_DATA_DIR}: {len(available_seasons)} seasons "
        f"({min(available_seasons)}-{max(available_seasons)}), current={current_season}"
    )
    return manifest


def _write_team_csv(season_obj: dict, path: Path):
    cols = [
        "rank", "team", "team_id", "conf", "w", "l", "cw", "cl",
        "rating", "avg_wp", "avg_wp_rank", "sos", "sos_rank",
        "pace", "pace_rank", "kp_pace", "luck", "luck_rank",
        "efg", "tp_pct", "fg_pct", "ft_pct", "to_rate", "off_eff", "def_eff",
    ]
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for t in season_obj.get("teams") or []:
            w.writerow(t)


def _write_todays_games_csv(season_obj: dict, today: datetime.date, path: Path):
    today_str = today.isoformat()
    cols = [
        "date", "away_rank", "away", "away_rec", "home_rank", "home", "home_rec",
        "neutral", "conf_game", "pred_away", "pred_home", "pred_margin", "home_wp", "tv",
    ]
    rows = [g for g in (season_obj.get("upcoming") or []) if g["date"] == today_str]
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def _write_ranking_history_csv(season_obj: dict, path: Path):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["season", "team", "date", "rank", "rating"])
        s = season_obj.get("season")
        for team, pts in (season_obj.get("rank_history") or {}).items():
            for d, rk, rt in pts:
                w.writerow([s, team, d, rk, rt])
