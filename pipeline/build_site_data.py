"""
Builds all static JSON bundles and CSV exports in `site/data/` from `data/seasons/`.
Everything the frontend needs is pre-packaged for instant static hosting (GitHub Pages / Cloudflare Pages).
"""
from __future__ import annotations

import csv
import datetime
import html
import json
import math
import re
import shutil
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from pipeline.config import (
    DATA_DIR,
    MODEL_DIR,
    LeagueConfig,
    detect_current_season,
    get_league_config,
)
from pipeline.model import (
    apply_trip_chained_travel,
    classify_quadrant,
    load_geo_lookups,
    resolve_game_coords,
)
from pipeline.nba_draft import normalize_player_name
from pipeline.venues import VenueResolver, parse_raw_location


def _repair_archive_conf_records(obj: dict) -> None:
    """
    Repair historical archive seasons (<=2025) where conference realignment or missing
    legacy SQL `conf` flags left a team with a stale conference label or 0-0 / <8 conf games
    (e.g., 2024 BYU 0-0, 2024 Houston American->Big XII, 2025 SMU American->ACC,
    2018-2022 Valparaiso Horizon->MVC, 2008-2011 Nebraska/BYU/Utah/Colorado).
    """
    s_num = int(obj.get("season") or 0)
    if s_num <= 0 or s_num >= 2026:
        return
    teams = obj.get("teams") or []
    games = obj.get("games") or []
    if not teams or not games:
        return

    tbyid = {int(t["team_id"]): t for t in teams}
    repaired_tids: set[int] = set()
    conf_changed = False

    # Pass 1: Detect teams whose listed conf or cw+cl is broken (<8 conf games in a full season)
    for t in teams:
        tot = int(t.get("w", 0)) + int(t.get("l", 0))
        ctot = int(t.get("cw", 0)) + int(t.get("cl", 0))
        cur_conf = (t.get("conf") or "").strip()
        if tot < 12 or ctot >= 8 or cur_conf.lower() in ("ind", "independent", "independents", "indep.", ""):
            continue
        tid = int(t["team_id"])
        jan_mar_confs: Counter = Counter()
        for g in games:
            if g.get("home_id") != tid and g.get("away_id") != tid:
                continue
            dt = str(g.get("date") or "")
            mmdd = dt[5:10]
            if "01-01" <= mmdd <= "03-14":
                oid = g["away_id"] if g["home_id"] == tid else g["home_id"]
                ot = tbyid.get(int(oid))
                oc = (ot.get("conf") or "").strip() if ot else ""
                if oc and oc.lower() not in ("ind", "independent", "independents", "indep."):
                    jan_mar_confs[oc] += 1
        if not jan_mar_confs:
            continue
        top_conf, top_cnt = jan_mar_confs.most_common(1)[0]
        if top_cnt >= 10:
            if top_conf != cur_conf:
                t["conf"] = top_conf
                conf_changed = True
            repaired_tids.add(tid)

    if not repaired_tids:
        return

    # Pass 2: Mark same-conference games for repaired teams (Dec 1 – Mar 14, non-early-MTE) and recompute cw/cl
    for g in games:
        hid = int(g.get("home_id") or 0)
        aid = int(g.get("away_id") or 0)
        if hid not in repaired_tids and aid not in repaired_tids:
            continue
        ht = tbyid.get(hid)
        at = tbyid.get(aid)
        if not ht or not at:
            continue
        hconf = (ht.get("conf") or "").strip()
        aconf = (at.get("conf") or "").strip()
        if hconf and hconf == aconf:
            mmdd = str(g.get("date") or "")[5:10]
            # Regular-season conference play + conference tournaments (Dec 1 - Mar 15, non-neutral in Dec)
            if (mmdd <= "03-15") or (mmdd >= "12-01" and not g.get("neut")):
                g["conf"] = 1
        elif g.get("conf") and hconf != aconf:
            # Previously misflagged because of stale conference assignment (e.g. Houston vs AAC in 2024)
            g["conf"] = 0

    # Recompute cw/cl for every team touched by repaired games (ensuring symmetry for opponents too)
    cw_acc: Counter = Counter()
    cl_acc: Counter = Counter()
    touched_confs = {tbyid[tid].get("conf") for tid in repaired_tids}
    touched_tids = {
        int(t["team_id"])
        for t in teams
        if int(t["team_id"]) in repaired_tids or t.get("conf") in touched_confs
    }
    for g in games:
        if not g.get("conf"):
            continue
        hid = int(g.get("home_id") or 0)
        aid = int(g.get("away_id") or 0)
        home_won = (g.get("hs", 0) or 0) > (g.get("as", 0) or 0)
        if hid in touched_tids:
            if home_won:
                cw_acc[hid] += 1
            else:
                cl_acc[hid] += 1
        if aid in touched_tids:
            if not home_won:
                cw_acc[aid] += 1
            else:
                cl_acc[aid] += 1

    for tid in touched_tids:
        t = tbyid[tid]
        if tid in repaired_tids or (cw_acc[tid] + cl_acc[tid] > int(t.get("cw", 0)) + int(t.get("cl", 0))):
            t["cw"] = int(cw_acc[tid])
            t["cl"] = int(cl_acc[tid])

    # Keep conferences summary aligned if any team's conference changed
    if conf_changed and obj.get("conferences"):
        by_conf: dict[str, list[dict]] = defaultdict(list)
        for t in teams:
            c = (t.get("conf") or "").strip()
            if c:
                by_conf[c].append(t)
        for cobj in obj["conferences"]:
            cname = cobj.get("conf")
            mems = by_conf.get(cname) or []
            if mems:
                mems_sorted = sorted(mems, key=lambda x: -(x.get("rating") or 0.0))
                cobj["teams"] = len(mems)
                cobj["avg_rating"] = round(sum(x.get("rating") or 0.0 for x in mems) / len(mems), 4)
                top3 = mems_sorted[:3]
                cobj["top3_rating"] = round(sum(x.get("rating") or 0.0 for x in top3) / len(top3), 4)
                cobj["avg_sos"] = round(sum(x.get("sos") or 0.0 for x in mems) / len(mems), 4)


def _enrich_season_resume_and_travel(obj: dict, school_meta: dict, city_coords: dict, league: str = "men") -> None:
    """Ensure every season (2008-2027 archive + live) has repaired conf records, Q1-Q4 resume & v2 trip-chained travel."""
    teams = obj.get("teams") or []
    games = obj.get("games") or []
    if not teams or not games:
        return

    _repair_archive_conf_records(obj)

    # Always compute v2_chained travel using the latest school_metadata.json & city_coords.json
    apply_trip_chained_travel(teams, games, school_meta, city_coords, league=league)
    obj["travel_model"] = "v2_chained"

    # Skip resume computation if already populated
    if teams[0].get("resume") is not None:
        return

    rank_by_id = {t["team_id"]: t.get("rank", 365) for t in teams}
    d1_ids = set(rank_by_id.keys())

    resume_acc = defaultdict(lambda: {
        "q1": [0, 0], "q2": [0, 0], "q3": [0, 0], "q4": [0, 0],
        "home": [0, 0], "away": [0, 0], "neut": [0, 0],
        "top25": [0, 0], "top50": [0, 0], "top100": [0, 0],
    })

    for g in games:
        hid, aid = g.get("home_id"), g.get("away_id")
        hs, as_ = g.get("hs", 0), g.get("as", 0)
        is_neut = bool(g.get("neut"))
        home_won = hs > as_

        if hid in d1_ids:
            loc_k = "neut" if is_neut else "home"
            resume_acc[hid][loc_k][0 if home_won else 1] += 1
        if aid in d1_ids:
            loc_k = "neut" if is_neut else "away"
            resume_acc[aid][loc_k][1 if home_won else 0] += 1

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
        t["resume"] = resume_acc[t["team_id"]]


_NCAA_ROUND_CANON: dict[str, str] = {
    "play-in game": "Play-In",
    "play-in": "Play-In",
    "first four": "First Four",
    "round of 64": "Round of 64",
    "1st round": "Round of 64",
    "first round": "Round of 64",
    "round of 32": "Round of 32",
    "2nd round": "Round of 32",
    "second round": "Round of 32",
    "sweet sixteen": "Sweet 16",
    "sweet 16": "Sweet 16",
    "elite eight": "Elite 8",
    "elite 8": "Elite 8",
    "final four": "Final Four",
    "national championship game": "National Championship",
    "national championship": "National Championship",
}


def _normalize_ncaa_round(raw_round: str) -> str:
    s = (raw_round or "").strip()
    if not s:
        return "NCAA Tournament"
    return _NCAA_ROUND_CANON.get(s.lower(), s)


def _build_ncaa_game_lookup(th_data: dict) -> dict[tuple[int, str, str], str]:
    """Return {(season, team_id_str, date_iso): canonical_round} from tourney_history.json."""
    lookup: dict[tuple[int, str, str], str] = {}
    for tid_s, tobj in (th_data or {}).items():
        for g in tobj.get("games") or []:
            s = g.get("season")
            d = (g.get("date") or "").strip()
            if not s or not d:
                continue
            lookup[(int(s), str(tid_s), d)] = _normalize_ncaa_round(g.get("round") or "")
    return lookup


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
    venue_resolver = VenueResolver(school_meta)

    tourney_src = (DATA_DIR / "tourney_history.json") if cfg.use_men_archives else (DATA_DIR / "women" / "tourney_history.json")
    th_data = json.loads(tourney_src.read_text(encoding="utf-8")) if tourney_src.exists() else {}
    ncaa_game_lookup = _build_ncaa_game_lookup(th_data)

    # Process newest -> oldest so latest venue names & city/state hints seed fallback IDs first
    season_files = sorted(seasons_dir.glob("*.json"), reverse=True)
    available_seasons = []
    season_summaries = []
    enriched_seasons: dict[int, dict] = {}
    cur_obj = None

    for sf in season_files:
        try:
            s_num = int(sf.stem)
        except ValueError:
            continue
        obj = json.loads(sf.read_text(encoding="utf-8"))
        _enrich_season_resume_and_travel(obj, school_meta, city_coords, league=cfg.league)
        # Tag NCAA Tournament games + canonical Venue ID (`vid`) on every game
        for g in obj.get("games") or []:
            if g.get("ncaa"):
                g["ncaa"] = _normalize_ncaa_round(str(g["ncaa"]))
            else:
                d_str = g.get("date") or ""
                rnd = (
                    ncaa_game_lookup.get((s_num, str(g.get("home_id", "")), d_str))
                    or ncaa_game_lookup.get((s_num, str(g.get("away_id", "")), d_str))
                )
                if rnd:
                    g["ncaa"] = rnd
            vid, _vn, _vc, _vnba = venue_resolver.resolve(
                g.get("loc") or "",
                home_team_id=g.get("home_id"),
                is_neutral=bool(g.get("neut")),
            )
            if vid:
                g["vid"] = vid
        for g in obj.get("upcoming") or []:
            vid, _vn, _vc, _vnba = venue_resolver.resolve(
                g.get("location") or g.get("loc") or "",
                home_team_id=g.get("home_id"),
                is_neutral=bool(g.get("neutral") or g.get("neut")),
            )
            if vid:
                g["vid"] = vid
        enriched_seasons[s_num] = obj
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

    # Resolve league-specific school metadata (distinct Twitter handles, canonical arenas + arena_vid, mascots, coaches, NIL)
    merged_meta = _resolve_league_school_metadata(school_meta, enriched_seasons, cfg, current_season, venue_resolver)
    (site_data_dir / "school_metadata.json").write_text(
        json.dumps(merged_meta, separators=(",", ":")), encoding="utf-8"
    )

    tourney_src = (DATA_DIR / "tourney_history.json") if cfg.use_men_archives else (DATA_DIR / "women" / "tourney_history.json")
    if tourney_src.exists():
        shutil.copy2(tourney_src, site_data_dir / "tourney_history.json")
    else:
        (site_data_dir / "tourney_history.json").write_text("{}", encoding="utf-8")

    # Build live coach_history.json + venues_index.json + hca_analysis.json for this league
    _build_coach_and_venue_indexes(enriched_seasons, cfg, current_season, venue_resolver)
    _build_hca_analysis(enriched_seasons, merged_meta, cfg, current_season)

    # Export Men's NBA Mock Draft consensus (matched to ESPN player IDs + school-verified)
    _write_nba_mock_draft(cur_obj, cfg)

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

        def _with_coords(g: dict) -> dict:
            loc = g.get("location") or g.get("loc") or ""
            is_neut = bool(g.get("neutral") or g.get("neut"))
            out_g = dict(g)
            if not out_g.get("vid") and loc:
                vid, _vn, _vc, _vnba = venue_resolver.resolve(
                    loc, home_team_id=g.get("home_id"), is_neutral=is_neut
                )
                if vid:
                    out_g["vid"] = vid
            xy = resolve_game_coords(
                g.get("home_id"),
                is_neut,
                loc,
                school_meta,
                city_coords,
                league=cfg.league,
            )
            if xy:
                out_g["lat"] = round(xy[0], 4)
                out_g["lon"] = round(xy[1], 4)
            return out_g

        # Enrich final games with team ranks and venue coordinates
        def _enrich_final(gl):
            out = []
            for g in gl:
                ht = team_by_id.get(g["home_id"])
                at = team_by_id.get(g["away_id"])
                out.append(_with_coords({
                    **g,
                    "home_rank": ht["rank"] if ht else None,
                    "away_rank": at["rank"] if at else None,
                    "home_rec": f"{ht['w']}-{ht['l']}" if ht else "",
                    "away_rec": f"{at['w']}-{at['l']}" if at else "",
                }))
            # Sort by best matchup (lowest combined rank)
            out.sort(key=lambda x: ((x["home_rank"] or 400) + (x["away_rank"] or 400)))
            return out

        today_up_out = [_with_coords(g) for g in today_up]
        tmrw_up_out = [_with_coords(g) for g in tmrw_up]
        today_up_out.sort(key=lambda x: ((x.get("home_rank") or 400) + (x.get("away_rank") or 400)))
        tmrw_up_out.sort(key=lambda x: ((x.get("home_rank") or 400) + (x.get("away_rank") or 400)))

        daily_payload = {
            "league": cfg.league,
            "season": current_season,
            "updated_at": cur_obj.get("updated_at", datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")),
            "today_date": today_str,
            "yesterday_date": yest_str,
            "tomorrow_date": tmrw_str,
            "today_upcoming": today_up_out,
            "today_final": _enrich_final(today_final),
            "tomorrow_upcoming": tmrw_up_out,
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


def _modal_home_venues_by_id(
    season_objs: list[dict],
    venue_resolver: VenueResolver,
) -> dict[str, tuple[str, str, int]]:
    """
    Return {team_id_str: (vid, canonical_venue_name, game_count)} from non-neutral home games.
    Checks seasons in priority order (newest first): uses the first season where a team has >=3
    non-neutral home games, else falls back to the combined counts across provided seasons.
    """
    per_season_counts: list[dict[str, Counter]] = []
    combined: dict[str, Counter] = defaultdict(Counter)
    vid_to_name: dict[str, str] = {}

    for sobj in season_objs:
        sc: dict[str, Counter] = defaultdict(Counter)
        for g in (sobj or {}).get("games") or []:
            if g.get("neut"):
                continue
            vid, vname, _vc, _vnba = venue_resolver.resolve(
                g.get("loc") or "",
                home_team_id=g.get("home_id"),
                is_neutral=False,
            )
            if vid:
                tid_s = str(g.get("home_id"))
                sc[tid_s][vid] += 1
                combined[tid_s][vid] += 1
                if vid not in vid_to_name:
                    vid_to_name[vid] = vname
        per_season_counts.append(sc)

    out: dict[str, tuple[str, str, int]] = {}
    for tid_s, tot_c in combined.items():
        chosen = None
        for sc in per_season_counts:
            if sc.get(tid_s):
                top_vid, top_cnt = sc[tid_s].most_common(1)[0]
                if top_cnt >= 3:
                    chosen = (top_vid, vid_to_name.get(top_vid, ""), top_cnt)
                    break
        if chosen is None and tot_c:
            top_vid, top_cnt = tot_c.most_common(1)[0]
            chosen = (top_vid, vid_to_name.get(top_vid, ""), top_cnt)
        if chosen:
            out[tid_s] = chosen
    return out


def _resolve_league_school_metadata(
    school_meta: dict,
    enriched_seasons: dict[int, dict],
    cfg: LeagueConfig,
    current_season: int,
    venue_resolver: VenueResolver,
) -> dict:
    """
    Build clean league-specific school_metadata.json from master data/school_metadata.json.
    - Respects explicit `men` / `women` overrides for twitter, arena, capacity, mascot, coach, nil_budget, lat, lon.
    - Never leaks Men's-specific Twitter handles, coaches, or MBB NIL budgets onto Women's pages.
    - Syncs each school's `arena` and `arena_vid` to its canonical current home venue so renamed/new
      arenas (e.g. Houston Hofheinz -> Fertitta Center) always link to the full canonical venue history.
    """
    lg = cfg.league
    resolved: dict[str, dict] = {}
    cur_obj = enriched_seasons.get(current_season)
    recent_objs = [
        enriched_seasons[s]
        for s in sorted(enriched_seasons.keys(), reverse=True)[:2]
    ]
    actual_home_venues = _modal_home_venues_by_id(recent_objs, venue_resolver)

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
            if lg_ov.get("arena"):
                entry["arena"] = lg_ov["arena"]
                entry["capacity"] = lg_ov.get("capacity", "")

        # Resolve master/override arena to canonical vid, then reconcile with actual recent home venue
        meta_arena = (entry.get("arena") or "").strip()
        meta_vid, meta_cname, _mc, _mnba = (
            venue_resolver.resolve(meta_arena, home_team_id=k, is_neutral=False)
            if meta_arena and meta_arena.upper() != "TBD"
            else ("", "", "", "")
        )
        explicit_w_arena = (lg == "women" and bool(lg_ov.get("arena")))
        if not explicit_w_arena and k in actual_home_venues:
            act_vid, act_name, act_cnt = actual_home_venues[k]
            if act_cnt >= 3 or not meta_vid:
                # If team moved to a different physical building than school_metadata.json, clear stale capacity
                if meta_vid and act_vid != meta_vid:
                    entry["capacity"] = ""
                entry["arena"] = act_name
                entry["arena_vid"] = act_vid
            else:
                entry["arena"] = meta_cname or meta_arena
                entry["arena_vid"] = meta_vid
        elif explicit_w_arena and "/" in meta_arena and k in actual_home_venues:
            # Multi-venue display label (e.g. UConn WBB "Gampel Pavilion / PeoplesBank Arena"):
            # keep custom label while linking to the primary home venue ID.
            entry["arena_vid"] = actual_home_venues[k][0]
        elif meta_vid:
            entry["arena"] = meta_cname or meta_arena
            entry["arena_vid"] = meta_vid

        resolved[k] = entry

    # Overlay live current-season coaches & ensure every active team has arena_vid
    if cur_obj:
        for t in cur_obj.get("teams") or []:
            k = str(t["team_id"])
            if k not in resolved:
                resolved[k] = {"school": t["team"]}
            if t.get("coach"):
                resolved[k]["coach"] = t["coach"]
            if not resolved[k].get("arena_vid") and k in actual_home_venues:
                act_vid, act_name, _cnt = actual_home_venues[k]
                resolved[k]["arena"] = act_name
                resolved[k]["arena_vid"] = act_vid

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


def _build_coach_and_venue_indexes(
    enriched_seasons: dict[int, dict],
    cfg: LeagueConfig,
    current_season: int,
    venue_resolver: VenueResolver,
) -> None:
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

    for s_num, obj in sorted(enriched_seasons.items()):
        # Enrich existing historical coach rows with SevenOvertimes rank/rating/sos_rank/conf W-L
        for t in obj.get("teams") or []:
            tid_i = int(t["team_id"])
            matched_rows = rows_by_season_tid.get((s_num, tid_i)) or []
            if not matched_rows:
                continue
            t_cw = int(t.get("cw", 0) or 0)
            t_cl = int(t.get("cl", 0) or 0)
            t_conf = (t.get("conf") or "").strip()

            for r in matched_rows:
                if r.get("rank") is None and t.get("rank") is not None:
                    r["rank"] = t.get("rank")
                if r.get("rating") is None and t.get("rating") is not None:
                    r["rating"] = t.get("rating")
                if r.get("sos_rank") is None and t.get("sos_rank") is not None:
                    r["sos_rank"] = t.get("sos_rank")
                if t_conf and (not r.get("conf") or (t_cw + t_cl >= 10 and (int(r.get("cw") or 0) + int(r.get("cl") or 0)) < 8)):
                    r["conf"] = t_conf

            if len(matched_rows) == 1:
                r = matched_rows[0]
                r_ctot = int(r.get("cw") or 0) + int(r.get("cl") or 0)
                if r_ctot == 0 or (s_num <= 2025 and r_ctot < 8 and (t_cw + t_cl) >= 10):
                    r["cw"] = t_cw
                    r["cl"] = t_cl
                if not r.get("w") and not r.get("l"):
                    r["w"] = t.get("w", 0)
                    r["l"] = t.get("l", 0)
            else:
                # Multi-coach season (e.g. 1-game suspension like Mark Few / Gonzaga 2022, or mid-season change)
                row_games = [int(r.get("w") or 0) + int(r.get("l") or 0) for r in matched_rows]
                tot_cg = sum(row_games)
                max_idx = max(range(len(matched_rows)), key=lambda i: row_games[i])
                other_games = tot_cg - row_games[max_idx]
                primary_r = matched_rows[max_idx]
                # If a primary coach coached >=90% of games (acting coach only filled in for 1-2 games),
                # credit the team's conference record to the primary coach when untracked, and null out the acting stub.
                if (
                    tot_cg > 0
                    and other_games <= 2
                    and row_games[max_idx] >= 0.90 * tot_cg
                    and (t_cw + t_cl) > 0
                    and (t_cw + t_cl) <= row_games[max_idx]
                ):
                    if (int(primary_r.get("cw") or 0) + int(primary_r.get("cl") or 0)) == 0:
                        primary_r["cw"] = t_cw
                        primary_r["cl"] = t_cl
                    for i, r in enumerate(matched_rows):
                        if i != max_idx and (int(r.get("cw") or 0) + int(r.get("cl") or 0)) == 0:
                            r["cw"] = None
                            r["cl"] = None
                else:
                    # Genuine mid-season split: show "—" instead of misleading 0-0 when per-coach conf split is untracked
                    for r in matched_rows:
                        if (int(r.get("cw") or 0) + int(r.get("cl") or 0)) == 0:
                            r["cw"] = None
                            r["cl"] = None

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

        # Accumulate canonical venue stats keyed by stable venue ID (`vid`)
        for g in obj.get("games") or []:
            raw_loc = g.get("loc") or ""
            vid, canon_name, canon_city, nba_tag = venue_resolver.resolve(
                raw_loc,
                home_team_id=g.get("home_id"),
                is_neutral=bool(g.get("neut")),
            )
            if not vid:
                continue
            raw_vname, _rc, _rs = parse_raw_location(raw_loc)
            vs = venue_stats.get(vid)
            if vs is None:
                vs = {
                    "id": vid,
                    "venue": canon_name,
                    "aliases": [],
                    "_alias_seen": {canon_name.lower()},
                    "city": canon_city,
                    "nba": nba_tag,
                    "games": 0,
                    "neutral": 0,
                    "ncaa": 0,
                    "first_season": s_num,
                    "last_season": s_num,
                }
                venue_stats[vid] = vs
            else:
                # Prefer the newest season's display name for fallback venues
                if s_num > vs["last_season"] and canon_name and not venue_resolver.aliases_for(vid):
                    vs["venue"] = canon_name
            vs["games"] += 1
            if g.get("neut"):
                vs["neutral"] += 1
            if g.get("ncaa"):
                vs["ncaa"] += 1
            if canon_city and not vs["city"]:
                vs["city"] = canon_city
            if s_num < vs["first_season"]:
                vs["first_season"] = s_num
            if s_num > vs["last_season"]:
                vs["last_season"] = s_num
            # Record meaningful historical/alternate venue names observed in game history
            if raw_vname and raw_vname.lower() not in vs["_alias_seen"] and len(raw_vname) >= 3:
                # Skip trivial case/punctuation/paren-only differences from current name
                raw_norm = re.sub(r"[^a-z0-9]", "", raw_vname.lower())
                cur_norm = re.sub(r"[^a-z0-9]", "", vs["venue"].lower())
                if raw_norm != cur_norm and "(" not in raw_vname:
                    vs["_alias_seen"].add(raw_vname.lower())
                    vs["aliases"].append(raw_vname)

    for cname, rows in coach_hist.items():
        for r in rows:
            # Never show bogus 0-0 conf record on completed historical seasons where team wasn't matched
            if (
                int(r.get("season") or 0) < current_season
                and r.get("cw") == 0
                and r.get("cl") == 0
                and (int(r.get("w") or 0) + int(r.get("l") or 0)) >= 10
                and (r.get("conf") or "").strip().lower() not in ("ind", "independent", "independents", "indep.", "")
            ):
                r["cw"] = None
                r["cl"] = None
        rows.sort(key=lambda x: -x["season"])

    (cfg.site_data_dir / "coach_history.json").write_text(
        json.dumps(coach_hist, separators=(",", ":")), encoding="utf-8"
    )
    trees_src = DATA_DIR / "coaching_trees.json"
    if cfg.use_men_archives and trees_src.exists():
        shutil.copy2(trees_src, cfg.site_data_dir / "coaching_trees.json")
    else:
        (cfg.site_data_dir / "coaching_trees.json").write_text("{}", encoding="utf-8")

    # Finalize aliases (merge curated primary aliases + observed historical names) & export ALL canonical venues
    venues_out = []
    for vs in venue_stats.values():
        cur_low = vs["venue"].lower()
        cur_norm = re.sub(r"[^a-z0-9]", "", cur_low)
        merged_aliases = []
        seen_norms = {cur_norm}
        for a in [*vs["aliases"], *venue_resolver.aliases_for(vs["id"])]:
            if "(" in a and not a.endswith(")"):
                continue
            an = re.sub(r"[^a-z0-9]", "", a.lower())
            if an and an not in seen_norms:
                seen_norms.add(an)
                merged_aliases.append(a)
        rec = {
            "id": vs["id"],
            "venue": vs["venue"],
            "city": vs["city"],
            "nba": vs["nba"],
            "games": vs["games"],
            "neutral": vs["neutral"],
            "ncaa": vs["ncaa"],
            "first_season": vs["first_season"],
            "last_season": vs["last_season"],
        }
        if merged_aliases:
            rec["aliases"] = merged_aliases[:8]
        venues_out.append(rec)

    venues_sorted = sorted(
        venues_out,
        key=lambda v: (0 if v["nba"] else 1, -v["neutral"], -v["games"]),
    )
    (cfg.site_data_dir / "venues_index.json").write_text(
        json.dumps(venues_sorted, separators=(",", ":")), encoding="utf-8"
    )


_SCHOOL_MATCH_ALIASES: dict[str, str] = {
    "uconn": "connecticut",
    "unc": "north carolina",
    "usc": "usc",
    "southern california": "usc",
    "ucla": "ucla",
    "lsu": "lsu",
    "byu": "byu",
    "smu": "smu",
    "tcu": "tcu",
    "ucf": "ucf",
    "unlv": "unlv",
    "vcu": "vcu",
    "ole miss": "ole miss",
    "mississippi": "ole miss",
    "pitt": "pittsburgh",
    "miami fl": "miami",
    "miami (fl)": "miami",
    "nc state": "nc state",
    "north carolina state": "nc state",
    "st johns": "st johns",
    "saint johns": "st johns",
    "st marys": "saint marys",
    "saint marys": "saint marys",
    "florida state": "florida st",
    "michigan state": "michigan st",
    "ohio state": "ohio st",
    "oklahoma state": "oklahoma st",
    "penn state": "penn st",
    "kansas state": "kansas st",
    "iowa state": "iowa st",
    "arizona state": "arizona st",
    "oregon state": "oregon st",
    "washington state": "washington st",
    "san diego state": "san diego st",
    "boise state": "boise st",
    "mississippi state": "mississippi st",
    "colorado state": "colorado st",
    "utah state": "utah st",
    "fresno state": "fresno st",
    "wichita state": "wichita st",
    "texas a&m": "texas am",
}


def _norm_school_match(raw: str) -> str:
    s = re.sub(r"[^a-z0-9 ]+", "", str(raw or "").lower()).strip()
    s = re.sub(r"\s+", " ", s)
    if s in _SCHOOL_MATCH_ALIASES:
        return _SCHOOL_MATCH_ALIASES[s]
    if s.endswith(" state"):
        s = s[:-6] + " st"
    return _SCHOOL_MATCH_ALIASES.get(s, s)


def _schools_compatible(draft_school: str, team_name: str) -> bool:
    if not draft_school:
        return True
    a = _norm_school_match(draft_school)
    b = _norm_school_match(team_name)
    if not a or not b:
        return True
    if a == b:
        return True
    # Allow close prefix match only when one contains the other as whole word
    return a in b.split() or b in a.split() or (len(a) >= 5 and (a in b or b in a))


def _write_nba_mock_draft(cur_obj: dict | None, cfg: LeagueConfig) -> None:
    """Build site/data/nba_mock_draft.json for Men's basketball (empty stub for Women's)."""
    out_path = cfg.site_data_dir / "nba_mock_draft.json"
    if cfg.league != "men":
        out_path.write_text(
            json.dumps({"draft_year": None, "updated_at": "", "sources": [], "prospects": [], "by_pid": {}}, separators=(",", ":")),
            encoding="utf-8",
        )
        return

    src_path = DATA_DIR / "nba_mock_draft.json"
    if not src_path.exists():
        out_path.write_text(
            json.dumps({"draft_year": None, "updated_at": "", "sources": [], "prospects": [], "by_pid": {}}, separators=(",", ":")),
            encoding="utf-8",
        )
        return

    raw = json.loads(src_path.read_text(encoding="utf-8"))
    # Index current-season D1 players from rosters + players list
    roster_by_key: dict[str, list[dict]] = defaultdict(list)
    roster_by_last_school: dict[tuple[str, str], list[dict]] = defaultdict(list)
    if cur_obj:
        for t in cur_obj.get("teams") or []:
            tid = t["team_id"]
            tname = t["team"]
            tkey = _norm_school_match(tname)
            for p in t.get("roster") or []:
                nk = normalize_player_name(p.get("name", ""))
                if not nk:
                    continue
                rec = {"pid": p.get("pid"), "team_id": tid, "team": tname, "name": p.get("name", ""), "nk": nk}
                roster_by_key[nk].append(rec)
                parts = nk.split()
                if len(parts) >= 2:
                    roster_by_last_school[(parts[-1], tkey)].append(rec)

    by_pid: dict[str, dict] = {}
    by_team_name: dict[str, dict] = {}
    enriched_prospects = []

    for pr in raw.get("prospects") or []:
        nk = pr.get("key") or normalize_player_name(pr.get("name", ""))
        dschool = pr.get("school", "")
        matched = None

        # 1. Exact normalized name match with school compatibility check
        cands = roster_by_key.get(nk) or []
        if len(cands) == 1 and _schools_compatible(dschool, cands[0]["team"]):
            matched = cands[0]
        elif len(cands) > 1:
            for c in cands:
                if _schools_compatible(dschool, c["team"]):
                    matched = c
                    break

        # 2. Same-school + same-lastname + first-name prefix fallback (e.g. Neoklis Avdalas -> Neo Avdalas)
        if matched is None and dschool and " " in nk:
            parts = nk.split()
            first, last = parts[0], parts[-1]
            s_cands = roster_by_last_school.get((last, _norm_school_match(dschool))) or []
            for c in s_cands:
                c_first = c["nk"].split()[0]
                if len(first) >= 2 and len(c_first) >= 2 and (first.startswith(c_first) or c_first.startswith(first)):
                    matched = c
                    break

        item = dict(pr)
        if matched:
            item["pid"] = matched["pid"]
            item["team_id"] = matched["team_id"]
            item["team"] = matched["team"]
            if matched["pid"] is not None:
                by_pid[str(matched["pid"])] = item
            by_team_name[f"{matched['team_id']}|{matched['nk']}"] = item
        enriched_prospects.append(item)

    payload = {
        "draft_year": raw.get("draft_year"),
        "updated_at": raw.get("updated_at", ""),
        "sources": raw.get("sources") or [],
        "prospects": enriched_prospects,
        "by_pid": by_pid,
        "by_team_name": by_team_name,
    }
    out_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")


def _solve_unclipped_margin_ratings(
    d1_ids: set[int],
    games: list[dict],
    lam: float = 0.5,
) -> tuple[dict[int, float], float]:
    """Per-season ridge margin regression: margin_ij ~ s_home - s_away + hca * (1 - neut)."""
    tlist = sorted(d1_ids)
    idx = {tid: i for i, tid in enumerate(tlist)}
    n = len(tlist)
    A = np.zeros((n + 1, n + 1), dtype=np.float64)
    b = np.zeros(n + 1, dtype=np.float64)
    for g in games:
        hi = idx[int(g["home_id"])]
        ai = idx[int(g["away_id"])]
        m = float(g["hs"] - g["as"])
        h = 0.0 if g.get("neut") else 1.0
        A[hi, hi] += 1.0
        A[ai, ai] += 1.0
        A[hi, ai] -= 1.0
        A[ai, hi] -= 1.0
        b[hi] += m
        b[ai] -= m
        if h > 0.0:
            A[hi, n] += 1.0
            A[n, hi] += 1.0
            A[ai, n] -= 1.0
            A[n, ai] -= 1.0
            A[n, n] += 1.0
            b[n] += m
    for i in range(n):
        A[i, i] += lam
    x = np.linalg.solve(A, b)
    x[:n] -= float(np.mean(x[:n]))
    return {tlist[i]: float(x[i]) for i in range(n)}, float(x[n])


def _sigmoid_safe(x: float) -> float:
    if x >= 0.0:
        z = math.exp(-min(20.0, x))
        return 1.0 / (1.0 + z)
    z = math.exp(max(-20.0, x))
    return z / (1.0 + z)


def _build_hca_analysis(
    enriched_seasons: dict[int, dict],
    merged_meta: dict,
    cfg: LeagueConfig,
    current_season: int,
) -> None:
    """
    Compute opponent-adjusted Home Court Advantage (by team & season) and Neutral-Site
    'Home Away From Home' advantage (by team x canonical venue ID, proximity, and familiarity).
    Writes `hca_analysis.json` for instant client-side rendering in the HCA & Neutral Tool.
    """
    vi_path = cfg.site_data_dir / "venues_index.json"
    vi_list = json.loads(vi_path.read_text(encoding="utf-8")) if vi_path.exists() else []
    v_by_id = {v["id"]: v for v in vi_list if v.get("id")}

    cur_teams = {}
    if current_season in enriched_seasons:
        for t in enriched_seasons[current_season].get("teams") or []:
            cur_teams[int(t["team_id"])] = t

    season_rows: list[dict] = []
    team_home: dict[int, dict] = defaultdict(lambda: {"name": "", "pts": [], "w": 0, "l": 0})
    team_away: dict[int, dict] = defaultdict(lambda: {"name": "", "pts": [], "w": 0, "l": 0})
    team_neut_venue: dict[tuple[int, str], dict] = defaultdict(lambda: {
        "team": "", "vid": "", "w": 0, "l": 0,
        "pts_res": [], "w_res": [], "exp_pts": [], "act_pts": [],
        "my_mi": [], "opp_mi": [], "seasons": set(),
    })

    # Pre-count non-neutral home games per (tid, vid) across all seasons so mislabeled/own-home-arena
    # games (e.g. St. John's at MSG, Creighton in Omaha, UNM at The Pit) are cleanly identified.
    total_home_at_vid: dict[tuple[int, str], int] = defaultdict(int)
    for _s_num, obj in enriched_seasons.items():
        for g in obj.get("games") or []:
            if not g.get("neut") and g.get("vid"):
                total_home_at_vid[(int(g["home_id"]), str(g["vid"]))] += 1

    prior_neut: dict[tuple[int, str], int] = defaultdict(int)
    neut_reg_rows: list[tuple[float, float, int, int, float, float, float, float]] = []
    all_home_pts: list[float] = []
    all_home_w_res: list[float] = []

    win_scale = 6.15 if cfg.league == "men" else 7.20

    for s_num in sorted(enriched_seasons.keys()):
        obj = enriched_seasons[s_num]
        teams = {int(t["team_id"]): t for t in (obj.get("teams") or [])}
        d1_ids = set(teams.keys())
        d1_games = [
            g for g in (obj.get("games") or [])
            if int(g.get("home_id") or 0) in d1_ids and int(g.get("away_id") or 0) in d1_ids
        ]
        if len(d1_games) < 80:
            continue

        ratings, hca_s = _solve_unclipped_margin_ratings(d1_ids, d1_games, lam=0.5)
        d1_games.sort(key=lambda g: (g.get("date") or "", str(g.get("id") or "")))
        season_rows.append({
            "season": s_num,
            "games": len(d1_games),
            "hca_pts": round(hca_s, 2),
        })

        for g in d1_games:
            hid, aid = int(g["home_id"]), int(g["away_id"])
            vid = str(g.get("vid") or "")
            is_neut = bool(g.get("neut"))
            exp_m = ratings[hid] - ratings[aid]
            exp_w = _sigmoid_safe(exp_m / win_scale)
            act_m = float(g["hs"] - g["as"])
            act_w = 1.0 if g["hs"] > g["as"] else 0.0
            m_res = act_m - exp_m
            w_res = act_w - exp_w
            hname = teams[hid]["team"]
            aname = teams[aid]["team"]

            if not is_neut:
                all_home_pts.append(m_res)
                all_home_w_res.append(w_res)
                th = team_home[hid]
                th["name"] = hname
                th["pts"].append(m_res)
                if act_w > 0.5:
                    th["w"] += 1
                else:
                    th["l"] += 1
                ta = team_away[aid]
                ta["name"] = aname
                ta["pts"].append(-m_res)
                if act_w < 0.5:
                    ta["w"] += 1
                else:
                    ta["l"] += 1
            else:
                h_mi = g.get("h_home_mi")
                a_mi = g.get("a_home_mi")
                h_own = 1.0 if total_home_at_vid[(hid, vid)] >= 5 else 0.0
                a_own = 1.0 if total_home_at_vid[(aid, vid)] >= 5 else 0.0
                if vid and h_mi is not None and a_mi is not None:
                    neut_reg_rows.append((
                        float(h_mi),
                        float(a_mi),
                        prior_neut[(hid, vid)],
                        prior_neut[(aid, vid)],
                        h_own,
                        a_own,
                        m_res,
                        w_res,
                    ))

                for tid, tname, w_a, m_a, m_e, mr, wr, my_m, opp_m in (
                    (hid, hname, act_w, act_m, exp_m, m_res, w_res, h_mi, a_mi),
                    (aid, aname, 1.0 - act_w, -act_m, -exp_m, -m_res, -w_res, a_mi, h_mi),
                ):
                    if not vid:
                        continue
                    # Exclude a team's primary home arena from "neutral" Home Away From Home pairs
                    meta_avid = (merged_meta.get(str(tid)) or {}).get("arena_vid") or ""
                    if meta_avid and vid == meta_avid:
                        continue
                    rec = team_neut_venue[(tid, vid)]
                    rec["team"] = tname
                    rec["vid"] = vid
                    if w_a > 0.5:
                        rec["w"] += 1
                    else:
                        rec["l"] += 1
                    rec["pts_res"].append(mr)
                    rec["w_res"].append(wr)
                    rec["exp_pts"].append(m_e)
                    rec["act_pts"].append(m_a)
                    rec["seasons"].add(s_num)
                    if my_m is not None:
                        rec["my_mi"].append(float(my_m))
                    if opp_m is not None:
                        rec["opp_mi"].append(float(opp_m))

                if vid:
                    prior_neut[(hid, vid)] += 1
                    prior_neut[(aid, vid)] += 1

    avg_hca_pts = float(np.mean(all_home_pts)) if all_home_pts else 0.0
    avg_hca_win_pp = float(np.mean(all_home_w_res)) * 100.0 if all_home_w_res else 0.0

    # Deconfounded neutral-site regression: Proximity vs. Neutral Familiarity vs. Own-Home-As-Neutral
    prox_coef = prox_t = fam_coef = fam_t = own_coef = own_t = 0.0
    if len(neut_reg_rows) >= 50:
        X = np.array([
            [
                math.log1p(r[1]) - math.log1p(r[0]),
                math.log1p(r[2]) - math.log1p(r[3]),
                r[4] - r[5],
            ]
            for r in neut_reg_rows
        ], dtype=np.float64)
        y = np.array([r[6] for r in neut_reg_rows], dtype=np.float64)
        beta, _, _, _ = np.linalg.lstsq(X, y, rcond=None)
        resid = y - X @ beta
        s2 = float(np.sum(resid ** 2) / max(1, len(y) - 3))
        try:
            cov = s2 * np.linalg.inv(X.T @ X)
            se = np.sqrt(np.maximum(1e-12, np.diag(cov)))
            tvals = beta / se
            prox_coef, fam_coef, own_coef = float(beta[0]), float(beta[1]), float(beta[2])
            prox_t, fam_t, own_t = float(tvals[0]), float(tvals[1]), float(tvals[2])
        except np.linalg.LinAlgError:
            pass

    # Proximity buckets (both perspectives on true non-own-home neutral games)
    both_prox = []
    for r in neut_reg_rows:
        if r[4] == 0.0 and r[5] == 0.0:
            both_prox.append((r[0], r[1], r[2], r[3], r[6], r[7]))
            both_prox.append((r[1], r[0], r[3], r[2], -r[6], -r[7]))

    bucket_defs = [
        ("Local (<50 mi) vs. Far (>300 mi)", lambda m, o, mp, op: m < 50 and o > 300),
        ("Close (<100 mi) vs. Far (>400 mi)", lambda m, o, mp, op: m < 100 and o > 400),
        ("Regional (<250 mi) vs. Far (>500 mi)", lambda m, o, mp, op: m < 250 and o > 500),
        ("Closer by 300+ mi (within 300 mi)", lambda m, o, mp, op: m < 300 and (o - m) >= 300),
        ("Repeat visitor (≥10 prior) vs. New (≤2), similar dist", lambda m, o, mp, op: mp >= 10 and op <= 2 and abs(m - o) < 250),
    ]
    prox_buckets = []
    for lbl, fn in bucket_defs:
        sub = [r for r in both_prox if fn(r[0], r[1], r[2], r[3])]
        if len(sub) < 15:
            continue
        pm = float(np.mean([r[4] for r in sub]))
        wm = float(np.mean([r[5] for r in sub])) * 100.0
        se = math.sqrt(float(np.var([r[4] for r in sub], ddof=1)) / len(sub))
        prox_buckets.append({
            "label": lbl,
            "n": len(sub),
            "pts": round(pm, 2),
            "z": round(pm / se, 2) if se > 0 else 0.0,
            "win_res_pp": round(wm, 1),
        })

    # Team HCA table (min 40 home games so Women's 2022-2027 & Men's 2008-2027 both work smoothly)
    min_team_h = 40
    team_rows = []
    for tid, th in team_home.items():
        ta = team_away.get(tid)
        if not ta or len(th["pts"]) < min_team_h or len(ta["pts"]) < 30:
            continue
        hm = float(np.mean(th["pts"]))
        am = float(np.mean(ta["pts"]))
        split_hca = (hm - am) / 2.0
        se = 0.5 * math.sqrt(
            float(np.var(th["pts"], ddof=1)) / len(th["pts"])
            + float(np.var(ta["pts"], ddof=1)) / len(ta["pts"])
        )
        z = (split_hca - avg_hca_pts) / se if se > 0 else 0.0
        ct = cur_teams.get(tid) or {}
        sm_e = merged_meta.get(str(tid)) or {}
        team_rows.append({
            "team_id": tid,
            "team": ct.get("team") or th["name"],
            "conf": ct.get("conf") or "",
            "logo": ct.get("logo") or "",
            "arena": sm_e.get("arena") or "",
            "arena_vid": sm_e.get("arena_vid") or "",
            "hca_pts": round(split_hca, 2),
            "home_pts": round(hm, 2),
            "road_pts": round(am, 2),
            "home_n": len(th["pts"]),
            "road_n": len(ta["pts"]),
            "home_w": th["w"],
            "home_l": th["l"],
            "z": round(z, 2),
        })
    team_rows.sort(key=lambda x: (-x["hca_pts"], -x["z"]))

    # Neutral Team x Venue table (min 5 games so Women's & Men's both have rich filterable data)
    min_nv = 5 if cfg.league == "women" else 6
    nv_rows = []
    for (tid, vid), rec in team_neut_venue.items():
        n = rec["w"] + rec["l"]
        if n < min_nv:
            continue
        vinfo = v_by_id.get(vid) or {}
        # Exclude secondary/former home arenas (e.g. St. John's @ MSG, Seattle @ Connolly Center, Fairfield @ Alumni Hall)
        home_cnt = total_home_at_vid[(tid, vid)]
        if home_cnt >= 20 and home_cnt > n:
            continue
        sm_e = merged_meta.get(str(tid)) or {}
        t_city = f"{sm_e.get('city', '').strip()}, {sm_e.get('state', '').strip()}".strip(", ").lower()
        v_city = (vinfo.get("city") or "").strip().lower()
        avg_my_mi = float(np.mean(rec["my_mi"])) if rec["my_mi"] else None
        if avg_my_mi is not None and avg_my_mi < 5.0 and vinfo.get("neutral", 0) < 30 and (not v_city or v_city == t_city):
            continue
        pm = float(np.mean(rec["pts_res"]))
        wm = float(np.mean(rec["w_res"])) * 100.0
        se = math.sqrt(float(np.var(rec["pts_res"], ddof=1)) / n) if n > 1 else 99.0
        z = pm / se if se > 0 else 0.0
        ct = cur_teams.get(tid) or {}
        nv_rows.append({
            "team_id": tid,
            "team": ct.get("team") or rec["team"],
            "conf": ct.get("conf") or "",
            "logo": ct.get("logo") or "",
            "vid": vid,
            "venue": vinfo.get("venue") or vid,
            "city": vinfo.get("city") or "",
            "n": n,
            "w": rec["w"],
            "l": rec["l"],
            "pts_res": round(pm, 2),
            "exp_pts": round(float(np.mean(rec["exp_pts"])), 1),
            "act_pts": round(float(np.mean(rec["act_pts"])), 1),
            "win_res_pp": round(wm, 1),
            "z": round(z, 2),
            "my_mi": round(avg_my_mi) if avg_my_mi is not None else None,
            "opp_mi": round(float(np.mean(rec["opp_mi"]))) if rec["opp_mi"] else None,
        })
    nv_rows.sort(key=lambda x: (-x["pts_res"], -x["n"]))

    pre_cov = [r["hca_pts"] for r in season_rows if r["season"] <= 2020]
    cov_21 = [r["hca_pts"] for r in season_rows if r["season"] == 2021]
    post_cov = [r["hca_pts"] for r in season_rows if r["season"] >= 2022]
    s_keys = [r["season"] for r in season_rows]
    span_str = f"{min(s_keys)}–{max(s_keys)}" if s_keys else ""

    hca_payload = {
        "league": cfg.league,
        "summary": {
            "season_span": span_str,
            "seasons_count": len(season_rows),
            "total_home_games": len(all_home_pts),
            "total_neutral_games": len(neut_reg_rows),
            "avg_hca_pts": round(avg_hca_pts, 2),
            "avg_hca_win_pp": round(avg_hca_win_pp, 1),
            "pre_covid_hca": round(float(np.mean(pre_cov)), 2) if pre_cov else None,
            "covid_2021_hca": round(cov_21[0], 2) if cov_21 else None,
            "post_covid_hca": round(float(np.mean(post_cov)), 2) if post_cov else None,
            "prox_coef": round(prox_coef, 3),
            "prox_t": round(prox_t, 2),
            "fam_coef": round(fam_coef, 3),
            "fam_t": round(fam_t, 2),
            "own_home_coef": round(own_coef, 3),
            "own_home_t": round(own_t, 2),
        },
        "by_season": season_rows,
        "proximity_buckets": prox_buckets,
        "teams": team_rows,
        "neutral_pairs": nv_rows,
    }
    (cfg.site_data_dir / "hca_analysis.json").write_text(
        json.dumps(hca_payload, separators=(",", ":")), encoding="utf-8"
    )
