"""
Builds all static JSON bundles and CSV exports in `site/data/` from `data/seasons/`.
Everything the frontend needs is pre-packaged for instant static hosting (GitHub Pages / Cloudflare Pages).
"""
from __future__ import annotations

import csv
import datetime
import html
import json
import re
import shutil
from collections import Counter, defaultdict
from pathlib import Path

from pipeline.config import (
    DATA_DIR,
    MODEL_DIR,
    LeagueConfig,
    detect_current_season,
    get_league_config,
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


def build_all(current_season: int | None = None, today: datetime.date | None = None, league: str = "men") -> dict:
    if today is None:
        today = datetime.date.today()
    if current_season is None:
        current_season = detect_current_season(today)

    cfg = get_league_config(league)
    site_data_dir = cfg.site_data_dir
    site_seasons_dir = cfg.site_seasons_dir
    seasons_dir = cfg.seasons_dir

    site_data_dir.mkdir(parents=True, exist_ok=True)
    site_seasons_dir.mkdir(parents=True, exist_ok=True)

    school_meta, city_coords = load_geo_lookups()

    season_files = sorted(seasons_dir.glob("*.json"))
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

        # Copy full season JSON to league site_seasons_dir/{season}.json
        dest = site_seasons_dir / f"{s_num}.json"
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
        cur_obj = json.loads((seasons_dir / f"{current_season}.json").read_text(encoding="utf-8"))

    # Copy lookup tables needed client-side for Win Probability Calculator & Matchup Simulator
    client_model_dir = site_data_dir / "model"
    client_model_dir.mkdir(parents=True, exist_ok=True)
    for fname in ("wp_no_group.json", "wp_matchup_group.json", "prediction_model.json"):
        src = MODEL_DIR / fname
        if src.exists():
            shutil.copy2(src, client_model_dir / fname)

    # Resolve league-specific school metadata (distinct Twitter handles, arenas/capacities, mascots, coaches, NIL)
    merged_meta = _resolve_league_school_metadata(school_meta, cur_obj, cfg, current_season)
    (site_data_dir / "school_metadata.json").write_text(
        json.dumps(merged_meta, separators=(",", ":")), encoding="utf-8"
    )

    tourney_src = (DATA_DIR / "tourney_history.json") if cfg.use_men_archives else (DATA_DIR / "women" / "tourney_history.json")
    if tourney_src.exists():
        shutil.copy2(tourney_src, site_data_dir / "tourney_history.json")
    else:
        (site_data_dir / "tourney_history.json").write_text("{}", encoding="utf-8")

    # Build live coach_history.json + venues_index.json for this league
    _build_coach_and_venue_indexes(season_files, cfg)

    # Export current season CSVs (preserving legacy /data.csv, /todays_games.csv, /ranking_history.csv URLs!)
    if cur_obj:
        _write_team_csv(cur_obj, site_data_dir / "data.csv")
        _write_team_csv(cur_obj, cfg.site_root / "data.csv")
        _write_todays_games_csv(cur_obj, today, site_data_dir / "todays_games.csv")
        _write_todays_games_csv(cur_obj, today, cfg.site_root / "todays_games.csv")
        _write_ranking_history_csv(cur_obj, site_data_dir / "ranking_history.csv")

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
            "league": cfg.league,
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
        (site_data_dir / "daily.json").write_text(
            json.dumps(daily_payload, separators=(",", ":")), encoding="utf-8"
        )

    manifest = {
        "league": cfg.league,
        "current_season": current_season,
        "updated_at": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "today_date": today.isoformat(),
        "seasons": available_seasons,
        "season_summaries": season_summaries,
    }
    (site_data_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    span_str = f"{min(available_seasons)}-{max(available_seasons)}" if available_seasons else "none"
    print(
        f"Built {cfg.league} site data in {site_data_dir}: {len(available_seasons)} seasons "
        f"({span_str}), current={current_season}"
    )
    return manifest


def _modal_home_venues(season_obj: dict | None) -> dict[str, tuple[str, int]]:
    """Return {team_id_str: (modal_venue_name, game_count)} from non-neutral home games."""
    if not season_obj:
        return {}
    counts: dict[str, Counter] = defaultdict(Counter)
    for g in season_obj.get("games") or []:
        if g.get("neut"):
            continue
        vname, _ = normalize_venue_name(g.get("loc") or "")
        if vname and len(vname) >= 3:
            counts[str(g.get("home_id"))][vname] += 1
    return {tid: c.most_common(1)[0] for tid, c in counts.items() if c}


def _resolve_league_school_metadata(
    school_meta: dict,
    cur_obj: dict | None,
    cfg: LeagueConfig,
    current_season: int,
) -> dict:
    """
    Build clean league-specific school_metadata.json from master data/school_metadata.json.
    - Respects explicit `men` / `women` overrides for twitter, arena, capacity, mascot, coach, nil_budget, lat, lon.
    - Never leaks Men's-specific Twitter handles, coaches, or MBB NIL budgets onto Women's pages.
    - Auto-detects differing Women's home arenas from actual ESPN home games when not explicitly overridden.
    """
    lg = cfg.league
    resolved: dict[str, dict] = {}

    # For Women's auto-detection of differing home arenas, compare Women's vs Men's modal home venues
    w_venues: dict[str, tuple[str, int]] = {}
    m_venues: dict[str, tuple[str, int]] = {}
    if lg == "women" and cur_obj:
        w_venues = _modal_home_venues(cur_obj)
        men_sf = DATA_DIR / "seasons" / f"{current_season}.json"
        if men_sf.exists():
            try:
                m_venues = _modal_home_venues(json.loads(men_sf.read_text(encoding="utf-8")))
            except Exception:
                m_venues = {}

    for k, raw in (school_meta or {}).items():
        # Copy shared school attributes (excluding nested men/women sub-objects)
        entry = {fk: fv for fk, fv in raw.items() if fk not in ("men", "women")}
        lg_ov = raw.get(lg) if isinstance(raw.get(lg), dict) else {}

        if lg == "men":
            for fld in ("twitter", "arena", "capacity", "mascot", "coach", "nil_budget", "lat", "lon"):
                if lg_ov.get(fld):
                    entry[fld] = lg_ov[fld]
            if entry.get("twitter") == "TBD":
                entry["twitter"] = ""
        else:
            # Women's: strictly isolate league-specific Twitter, coach, and NIL budget
            entry["coach"] = lg_ov.get("coach") or ""
            entry["twitter"] = lg_ov.get("twitter") or ""
            entry["nil_budget"] = lg_ov.get("nil_budget") or ""
            if lg_ov.get("mascot"):
                entry["mascot"] = lg_ov["mascot"]
            if lg_ov.get("lat") is not None and lg_ov.get("lon") is not None:
                entry["lat"] = lg_ov["lat"]
                entry["lon"] = lg_ov["lon"]

            # Arena & capacity: explicit women override first, else auto-detect differing home arena
            if lg_ov.get("arena"):
                entry["arena"] = lg_ov["arena"]
                entry["capacity"] = lg_ov.get("capacity", "")
            elif k in w_venues and k in m_venues:
                wa, wc = w_venues[k]
                ma, mc = m_venues[k]
                if wc >= 3 and mc >= 3 and wa.lower() != ma.lower():
                    entry["arena"] = wa
                    entry["capacity"] = ""  # Do not display Men's arena capacity for a different Women's venue

        resolved[k] = entry

    # Overlay live current-season coaches from cur_obj
    if cur_obj:
        for t in cur_obj.get("teams") or []:
            k = str(t["team_id"])
            if k not in resolved:
                resolved[k] = {"school": t["team"]}
            if t.get("coach"):
                resolved[k]["coach"] = t["coach"]

    return resolved


def _write_team_csv(season_obj: dict, path: Path):
    cols = [
        "rank", "team", "team_id", "conf", "w", "l", "cw", "cl",
        "rating", "avg_wp", "avg_wp_rank", "sos", "sos_rank",
        "pace", "pace_rank", "kp_pace", "luck", "luck_rank",
        "efg", "tp_pct", "fg_pct", "ft_pct", "to_rate", "off_eff", "def_eff",
        "locks", "locks_pg", "lock_rate", "locks_rank", "stop_pct",
        "crunch_games", "crunch_game_pct", "crunch_w", "crunch_l",
        "crunch_poss_pct", "crunch_stop_pct", "crunch_locks", "crunch_lock_rate",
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


# Canonical NBA arena list & historical name aliases for Venue History unification
NBA_ARENAS: dict[str, str] = {
    "Madison Square Garden": "New York Knicks (NBA)",
    "Barclays Center": "Brooklyn Nets (NBA)",
    "TD Garden": "Boston Celtics (NBA)",
    "Wells Fargo Center": "Philadelphia 76ers (NBA)",
    "Xfinity Mobile Arena": "Philadelphia 76ers (NBA)",
    "Scotiabank Arena": "Toronto Raptors (NBA)",
    "United Center": "Chicago Bulls (NBA)",
    "Rocket Mortgage FieldHouse": "Cleveland Cavaliers (NBA)",
    "Rocket Arena": "Cleveland Cavaliers (NBA)",
    "Little Caesars Arena": "Detroit Pistons (NBA)",
    "Gainbridge Fieldhouse": "Indiana Pacers (NBA)",
    "Fiserv Forum": "Milwaukee Bucks (NBA)",
    "State Farm Arena": "Atlanta Hawks (NBA)",
    "Spectrum Center": "Charlotte Hornets (NBA)",
    "Kaseya Center": "Miami Heat (NBA)",
    "Kia Center": "Orlando Magic (NBA)",
    "Capital One Arena": "Washington Wizards (NBA)",
    "Ball Arena": "Denver Nuggets (NBA)",
    "Target Center": "Minnesota Timberwolves (NBA)",
    "Paycom Center": "Oklahoma City Thunder (NBA)",
    "Moda Center": "Portland Trail Blazers (NBA)",
    "Delta Center": "Utah Jazz (NBA)",
    "Chase Center": "Golden State Warriors (NBA)",
    "Intuit Dome": "LA Clippers (NBA)",
    "Crypto.com Arena": "Los Angeles Lakers (NBA)",
    "Footprint Center": "Phoenix Suns (NBA)",
    "PHX Arena": "Phoenix Suns (NBA)",
    "Golden 1 Center": "Sacramento Kings (NBA)",
    "American Airlines Center": "Dallas Mavericks (NBA)",
    "Toyota Center": "Houston Rockets (NBA)",
    "FedExForum": "Memphis Grizzlies (NBA)",
    "Smoothie King Center": "New Orleans Pelicans (NBA)",
    "Frost Bank Center": "San Antonio Spurs (NBA)",
}

VENUE_ALIASES: dict[str, str] = {
    "staples center": "Crypto.com Arena",
    "quicken loans arena": "Rocket Mortgage FieldHouse",
    "rocket arena": "Rocket Mortgage FieldHouse",
    "bankers life fieldhouse": "Gainbridge Fieldhouse",
    "conseco fieldhouse": "Gainbridge Fieldhouse",
    "verizon center": "Capital One Arena",
    "philips arena": "State Farm Arena",
    "pepsi center": "Ball Arena",
    "time warner cable arena": "Spectrum Center",
    "chesapeake energy arena": "Paycom Center",
    "ford center": "Paycom Center",
    "air canada centre": "Scotiabank Arena",
    "americanairlines arena": "Kaseya Center",
    "ftx arena": "Kaseya Center",
    "miami-dade arena": "Kaseya Center",
    "amway center": "Kia Center",
    "at&t center": "Frost Bank Center",
    "vivint arena": "Delta Center",
    "vivint smart home arena": "Delta Center",
    "energysolutions arena": "Delta Center",
    "talking stick resort arena": "Footprint Center",
    "us airways center": "Footprint Center",
    "phx arena": "Footprint Center",
    "rose garden": "Moda Center",
    "oracle arena": "Oracle Arena (Historic NBA)",
    "palace of auburn hills": "Palace of Auburn Hills (Historic NBA)",
    "bmo harris bradley center": "BMO Harris Bradley Center (Historic NBA)",
    "sprint center": "T-Mobile Center",
    "scottrade center": "Enterprise Center",
    "kfc yum! center": "KFC Yum! Center",
    "toyota center (houston)": "Toyota Center",
}

_PAREN_CITY_RE = re.compile(r"\s*\([^()]*,\s*[A-Z]{2}\)\s*$")


def normalize_venue_name(raw_loc: str) -> tuple[str, str]:
    """Return (canonical_venue_name, city_state_hint) from any 2008-2027 location string."""
    if not raw_loc:
        return "", ""
    s = html.unescape(str(raw_loc)).strip()
    city_hint = ""
    m = _PAREN_CITY_RE.search(s)
    if m:
        city_hint = m.group(0).strip(" ()")
        s = s[: m.start()].strip()
    elif "," in s:
        parts = [p.strip() for p in s.split(",")]
        s = parts[0]
        if len(parts) >= 2:
            city_hint = ", ".join(parts[1:3])
    canon = VENUE_ALIASES.get(s.lower(), s)
    return canon, city_hint


def _build_coach_and_venue_indexes(season_files: list[Path], cfg: LeagueConfig) -> None:
    """Merge 2026+ live coaches into coach_history.json and build league venues_index.json."""
    # 1. Coach history + coaching trees
    if cfg.use_men_archives:
        ch_src = DATA_DIR / "coach_history.json"
        coach_hist: dict[str, list[dict]] = (
            json.loads(ch_src.read_text(encoding="utf-8")) if ch_src.exists() else {}
        )
        th_src = DATA_DIR / "tourney_history.json"
        th_data = json.loads(th_src.read_text(encoding="utf-8")) if th_src.exists() else {}
    else:
        w_ch_src = DATA_DIR / "women" / "coach_history.json"
        coach_hist = (
            json.loads(w_ch_src.read_text(encoding="utf-8")) if w_ch_src.exists() else {}
        )
        w_th_src = DATA_DIR / "women" / "tourney_history.json"
        th_data = json.loads(w_th_src.read_text(encoding="utf-8")) if w_th_src.exists() else {}

    seed_lookup: dict[tuple[int, int], int] = {}
    for tid_s, tobj in th_data.items():
        for app in tobj.get("appearances") or []:
            if app.get("seed") is not None:
                seed_lookup[(int(tid_s), int(app["season"]))] = int(app["seed"])
    # Index existing (coach_lower, season, team_id) and (season, team_id) -> rows for enrichment
    existing_keys = set()
    coach_canon_by_lower = {}
    rows_by_season_tid: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for cname, rows in coach_hist.items():
        coach_canon_by_lower[cname.lower()] = cname
        for r in rows:
            s_k = int(r["season"])
            tid_k = int(r["team_id"])
            if r.get("seed") is None and (tid_k, s_k) in seed_lookup:
                r["seed"] = seed_lookup[(tid_k, s_k)]
            existing_keys.add((cname.lower(), s_k, tid_k))
            rows_by_season_tid[(s_k, tid_k)].append(r)

    # 2. Venue aggregator across all seasons
    venue_stats: dict[str, dict] = {}

    for sf in season_files:
        try:
            s_num = int(sf.stem)
        except ValueError:
            continue
        obj = json.loads(sf.read_text(encoding="utf-8"))

        # Enrich existing historical coach rows with SevenOvertimes rank/rating/sos_rank/conf W-L
        for t in obj.get("teams") or []:
            tid_i = int(t["team_id"])
            matched_rows = rows_by_season_tid.get((s_num, tid_i)) or []
            for r in matched_rows:
                if r.get("rank") is None and t.get("rank") is not None:
                    r["rank"] = t.get("rank")
                if r.get("rating") is None and t.get("rating") is not None:
                    r["rating"] = t.get("rating")
                if r.get("sos_rank") is None and t.get("sos_rank") is not None:
                    r["sos_rank"] = t.get("sos_rank")
                if not r.get("conf") and t.get("conf"):
                    r["conf"] = t.get("conf")
                if len(matched_rows) == 1:
                    if not r.get("cw") and not r.get("cl"):
                        r["cw"] = t.get("cw", 0)
                        r["cl"] = t.get("cl", 0)
                    if not r.get("w") and not r.get("l"):
                        r["w"] = t.get("w", 0)
                        r["l"] = t.get("l", 0)

        # Merge live season coaches (2027+) into coach_history (2008-2026 come from authoritative archive)
        if s_num >= 2027:
            for t in obj.get("teams") or []:
                cname = (t.get("coach") or "").strip()
                if not cname:
                    continue
                clow = cname.lower()
                canonical_c = coach_canon_by_lower.get(clow, cname)
                coach_canon_by_lower[clow] = canonical_c
                key = (clow, s_num, int(t["team_id"]))
                if key not in existing_keys:
                    existing_keys.add(key)
                    coach_hist.setdefault(canonical_c, []).append({
                        "season": s_num,
                        "team_id": int(t["team_id"]),
                        "team": t["team"],
                        "conf": t.get("conf", ""),
                        "w": t.get("w", 0),
                        "l": t.get("l", 0),
                        "cw": t.get("cw", 0),
                        "cl": t.get("cl", 0),
                        "rank": t.get("rank"),
                        "rating": t.get("rating"),
                        "sos_rank": t.get("sos_rank"),
                        "seed": seed_lookup.get((int(t["team_id"]), s_num)),
                    })

        # Accumulate venue stats across all seasons
        for g in obj.get("games") or []:
            vname, city_hint = normalize_venue_name(g.get("loc") or "")
            if not vname or len(vname) < 3:
                continue
            vs = venue_stats.get(vname)
            if vs is None:
                nba_tag = NBA_ARENAS.get(vname, "")
                if not nba_tag and "(Historic NBA)" in vname:
                    nba_tag = "Historic NBA Arena"
                vs = {
                    "venue": vname,
                    "city": city_hint,
                    "nba": nba_tag,
                    "games": 0,
                    "neutral": 0,
                    "first_season": s_num,
                    "last_season": s_num,
                }
                venue_stats[vname] = vs
            vs["games"] += 1
            if g.get("neut"):
                vs["neutral"] += 1
            if city_hint and not vs["city"]:
                vs["city"] = city_hint
            if s_num < vs["first_season"]:
                vs["first_season"] = s_num
            if s_num > vs["last_season"]:
                vs["last_season"] = s_num

    for cname in coach_hist:
        coach_hist[cname].sort(key=lambda x: -x["season"])

    (cfg.site_data_dir / "coach_history.json").write_text(
        json.dumps(coach_hist, separators=(",", ":")), encoding="utf-8"
    )
    trees_src = DATA_DIR / "coaching_trees.json"
    if cfg.use_men_archives and trees_src.exists():
        shutil.copy2(trees_src, cfg.site_data_dir / "coaching_trees.json")
    else:
        (cfg.site_data_dir / "coaching_trees.json").write_text("{}", encoding="utf-8")

    # Export top NBA arenas + top neutral-site venues + popular campus arenas for Venues hub
    venues_sorted = sorted(
        venue_stats.values(),
        key=lambda v: (0 if v["nba"] else 1, -v["neutral"], -v["games"]),
    )
    (cfg.site_data_dir / "venues_index.json").write_text(
        json.dumps(venues_sorted[:250], separators=(",", ":")), encoding="utf-8"
    )
