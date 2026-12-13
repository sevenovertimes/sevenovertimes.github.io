"""
One-time migration script: exports 2008-2025 historical seasons, teams, conferences,
and cumulative win probability lookup tables from local SQL Server into portable JSON.
"""
from __future__ import annotations

import json
import math
import os
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import pyodbc

# Allow running directly as a script
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline.config import DATA_DIR, MODEL_DIR, SEASONS_DIR


def _safe_float(val, default=None, ndigits=4):
    if val is None or val == "":
        return default
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return default
        return round(f, ndigits) if ndigits is not None else f
    except (TypeError, ValueError):
        return default


def _safe_int(val, default=0):
    if val is None or val == "":
        return default
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return default


def export_lookup_tables(cur):
    print("Exporting Win Probability lookup tables...")

    # 1. No-matchup-group lookup (Pre-Rank)
    rows = cur.execute(
        "SELECT MinutesLeftInGame, Margin, pred_winprob "
        "FROM Staging.dbo.WinProbs_Calculated_NoMatchupGroups_20161112"
    ).fetchall()
    wp_no_group = {}
    for mins, margin, wp in rows:
        m_key = str(int(round(float(mins))))
        d_key = str(int(margin))
        wp_no_group.setdefault(m_key, {})[d_key] = round(float(wp), 6)
    (MODEL_DIR / "wp_no_group.json").write_text(
        json.dumps(wp_no_group, separators=(",", ":")), encoding="utf-8"
    )
    print(f"  wp_no_group.json: {len(rows)} entries")

    # 2. Matchup-group lookup (Post-Rank, groups 1..9)
    rows = cur.execute(
        "SELECT Matchup_Group, MinutesLeftInGame, Margin, pred_winprob "
        "FROM Staging.dbo.WinProbs_Calculated_20161106"
    ).fetchall()
    wp_group = {}
    for grp, mins, margin, wp in rows:
        g_key = str(int(grp))
        m_key = str(int(round(float(mins))))
        d_key = str(int(margin))
        wp_group.setdefault(g_key, {}).setdefault(m_key, {})[d_key] = round(float(wp), 6)
    (MODEL_DIR / "wp_matchup_group.json").write_text(
        json.dumps(wp_group, separators=(",", ":")), encoding="utf-8"
    )
    print(f"  wp_matchup_group.json: {len(rows)} entries")

    # 3. AvgWinProbs fallback by final margin
    rows = cur.execute("SELECT Margin, AvgWinProb FROM Basketball.dbo.AvgWinProbs").fetchall()
    avg_wp = {str(int(m)): round(float(wp), 6) for m, wp in rows}
    (MODEL_DIR / "avg_wp_margin.json").write_text(
        json.dumps(avg_wp, separators=(",", ":")), encoding="utf-8"
    )
    print(f"  avg_wp_margin.json: {len(avg_wp)} entries")


def export_teams_and_conferences(cur):
    print("Exporting master teams and conferences...")
    confs = {}
    for row in cur.execute("SELECT ConferenceID, ConferenceName FROM Basketball.dbo.Dimension_Conferences").fetchall():
        confs[int(row[0])] = {
            "id": int(row[0]),
            "name": str(row[1]).strip(),
        }
    try:
        for row in cur.execute(
            "SELECT ConferenceID, ConferenceName, Commissioner, Headquarters, YearFounded "
            "FROM Basketball.dbo.Conference_Metadata"
        ).fetchall():
            cid = int(row[0])
            confs.setdefault(cid, {"id": cid, "name": str(row[1]).strip()})
            confs[cid].update({
                "commissioner": (row[2] or "").strip(),
                "hq": (row[3] or "").strip(),
                "founded": (str(row[4]).strip() if row[4] else ""),
            })
    except Exception:
        pass

    (DATA_DIR / "conferences.json").write_text(
        json.dumps(sorted(confs.values(), key=lambda x: x["name"]), indent=2),
        encoding="utf-8",
    )

    teams = {}
    for row in cur.execute(
        "SELECT ESPNTeamID, RankingTeamName, Team, TeamName, ConferenceName, TeamMascot "
        "FROM Basketball.dbo.Dimension_Teams WHERE ESPNTeamID IS NOT NULL"
    ).fetchall():
        tid = _safe_int(row[0])
        if not tid:
            continue
        rname = (row[1] or row[2] or "").strip()
        teams[str(tid)] = {
            "id": tid,
            "name": rname,
            "display_name": (row[2] or rname).strip(),
            "full_name": (row[3] or rname).strip(),
            "conference": (row[4] or "Independent").strip(),
            "mascot": (row[5] or "").strip(),
        }

    (DATA_DIR / "teams.json").write_text(
        json.dumps(teams, indent=2, sort_keys=True), encoding="utf-8"
    )
    print(f"  teams.json: {len(teams)} D1 teams, conferences.json: {len(confs)} conferences")
    return teams


def export_historical_seasons(cur, teams_by_id):
    print("Exporting historical seasons 2008-2025...")
    name_to_id = {}
    for tid_str, t in teams_by_id.items():
        name_to_id[t["name"].lower()] = int(tid_str)
        name_to_id[t["display_name"].lower()] = int(tid_str)

    # Pre-fetch GameByGameWinProb for all seasons <= 2025
    print("  Loading GameByGameWinProb...")
    gwp_map = {}  # (season, game_id, team_lower) -> cume_wp
    for row in cur.execute(
        "SELECT Season, GameID, TeamName, CumeWinProb FROM Basketball.dbo.GameByGameWinProb WHERE Season <= 2025"
    ).fetchall():
        s = _safe_int(row[0])
        gid = str(row[1]).strip()
        tname = (row[2] or "").strip().lower()
        wp = _safe_float(row[3], None, 4)
        if wp is not None:
            gwp_map[(s, gid, tname)] = wp

    # Fit prediction model on 2015-2025 historical games
    fit_X = []
    fit_margin = []
    fit_win = []

    seasons = [
        int(r[0])
        for r in cur.execute(
            "SELECT DISTINCT Season FROM Basketball.dbo.Dimension_Games WHERE Season <= 2025 ORDER BY Season ASC"
        ).fetchall()
    ]

    for season in seasons:
        # 1. Team Metrics
        tm_rows = cur.execute(
            """
            SELECT Team, ESPNTeamID, Ranking, ConferenceName, Team_Rank, Team_Group,
                   AvgCumeWinProb, AvgCumeWinProb_Rank, StrengthOfSchedule, SOS_Rank,
                   SOS_FirstOrder, Pace, Pace_Rank, KP_Pace, KP_Pace_Rank,
                   Wins, Losses, ConfWins, ConfLosses, Luck, Luck_Rank, ConfLuck,
                   ThreePointAccuracy, TwoPointAccuracy, FreeThrowAccuracy,
                   TurnoverRate, EffectiveFG, OffRebRate, OffEff
            FROM Basketball.dbo.vwTeamMetrics
            WHERE Season = ?
            ORDER BY Team_Rank ASC, Team ASC
            """,
            season,
        ).fetchall()

        team_list = []
        team_rating_map = {}
        team_conf_map = {}
        seen_teams = set()
        for r in tm_rows:
            tname = (r[0] or "").strip()
            if not tname or tname in seen_teams:
                continue
            seen_teams.add(tname)
            tid = _safe_int(r[1]) or name_to_id.get(tname.lower(), 0)
            rating = _safe_float(r[2], 0.5, 4)
            conf = (r[3] or "Independent").strip()
            team_rating_map[tname.lower()] = rating
            team_conf_map[tname.lower()] = conf
            team_list.append({
                "rank": _safe_int(r[4]),
                "team": tname,
                "team_id": tid,
                "conf": conf,
                "group": (r[5] or "C").strip(),
                "rating": rating,
                "avg_wp": _safe_float(r[6], 0.5, 4),
                "avg_wp_rank": _safe_int(r[7]),
                "sos": _safe_float(r[8], 0.5, 4),
                "sos_rank": _safe_int(r[9]),
                "sos_1": _safe_float(r[10], 0.5, 4),
                "pace": _safe_float(r[11], 68.0, 2),
                "pace_rank": _safe_int(r[12]),
                "kp_pace": _safe_float(r[13], None, 2),
                "w": _safe_int(r[15]),
                "l": _safe_int(r[16]),
                "cw": _safe_int(r[17]),
                "cl": _safe_int(r[18]),
                "luck": _safe_float(r[19], 0.0, 3),
                "luck_rank": _safe_int(r[20]),
                "conf_luck": _safe_float(r[21], 0.0, 3),
                "tp_pct": _safe_float(r[22], None, 3),
                "fg_pct": _safe_float(r[23], None, 3),
                "ft_pct": _safe_float(r[24], None, 3),
                "to_rate": _safe_float(r[25], None, 3),
                "efg": _safe_float(r[26], None, 3),
                "orb_rate": _safe_float(r[27], None, 3),
                "off_eff": _safe_float(r[28], None, 2),
            })

        # Re-normalize sequential ranks cleanly
        for idx, t in enumerate(team_list, 1):
            t["rank"] = idx

        # 2. Games
        game_rows = cur.execute(
            """
            SELECT GameID, GameDate, HomeTeam, VisitorTeam, Score,
                   IsConferenceGame, IsNeutralSite, HasPlayByPlay, Overtimes, Location
            FROM Basketball.dbo.Dimension_Games
            WHERE SEASON = ?
            ORDER BY GameDate ASC, GameID ASC
            """,
            season,
        ).fetchall()

        games = []
        for g in game_rows:
            gid = str(g[0]).strip()
            gdate = g[1].strftime("%Y-%m-%d") if g[1] else ""
            # Clean occasional bad dates from legacy imports (e.g. 1900-01-01)
            if not gdate or gdate < f"{season-1}-10-01" or gdate > f"{season}-05-31":
                continue
            home = (g[2] or "").strip()
            away = (g[3] or "").strip()
            score_str = (g[4] or "").strip()
            try:
                parts = score_str.split("-")
                away_sc = int(parts[0].strip())
                home_sc = int(parts[1].strip())
            except Exception:
                continue
            is_conf = 1 if _safe_int(g[5]) else 0
            is_neut = 1 if _safe_int(g[6]) else 0
            has_pbp = 1 if str(g[7] or "").upper() == "Y" else 0
            ots = _safe_int(g[8], 0)
            loc = (g[9] or "").strip()
            h_wp = gwp_map.get((season, gid, home.lower()))
            a_wp = gwp_map.get((season, gid, away.lower()))
            if h_wp is not None and a_wp is None:
                a_wp = round(1.0 - h_wp, 4)
            elif a_wp is not None and h_wp is None:
                h_wp = round(1.0 - a_wp, 4)

            hid = name_to_id.get(home.lower(), 0)
            aid = name_to_id.get(away.lower(), 0)

            games.append({
                "id": gid,
                "date": gdate,
                "home": home,
                "home_id": hid,
                "away": away,
                "away_id": aid,
                "hs": home_sc,
                "as": away_sc,
                "h_wp": h_wp,
                "a_wp": a_wp,
                "conf": is_conf,
                "neut": is_neut,
                "pbp": has_pbp,
                "ot": ots,
                "loc": loc,
            })

            # Collect training rows for prediction model (2015-2025 D1-vs-D1)
            if season >= 2015 and home.lower() in team_rating_map and away.lower() in team_rating_map:
                hr = team_rating_map[home.lower()]
                ar = team_rating_map[away.lower()]
                fit_X.append([1.0, hr, ar, float(is_neut), float(is_conf)])
                fit_margin.append(float(home_sc - away_sc))
                fit_win.append(1.0 if home_sc > away_sc else 0.0)

        # 3. Conference rankings (computed consistently from team_list)
        conf_buckets = defaultdict(list)
        for t in team_list:
            if t["conf"]:
                conf_buckets[t["conf"]].append(t)
        conf_list = []
        for cname, members in conf_buckets.items():
            ratings = sorted([m["rating"] for m in members], reverse=True)
            avg_r = sum(ratings) / len(ratings)
            top3 = sum(ratings[:3]) / min(3, len(ratings))
            avg_wp = sum(m["avg_wp"] for m in members) / len(members)
            avg_sos = sum(m["sos"] for m in members) / len(members)
            tot_w = sum(m["w"] for m in members)
            tot_l = sum(m["l"] for m in members)
            conf_list.append({
                "conf": cname,
                "teams": len(members),
                "avg_rating": round(avg_r, 4),
                "top3_rating": round(top3, 4),
                "avg_wp": round(avg_wp, 4),
                "avg_sos": round(avg_sos, 4),
                "w": tot_w,
                "l": tot_l,
                "top_team": members[0]["team"],
                "top_team_rank": members[0]["rank"],
            })
        conf_list.sort(key=lambda x: x["avg_rating"], reverse=True)
        for idx, c in enumerate(conf_list, 1):
            c["rank"] = idx

        # 4. Top Player Rankings (if available)
        players = []
        pr_rows = cur.execute(
            """
            SELECT TOP 250 Overall_Rank, PlayerName, RankingTeamName, ConferenceName,
                   CurrentAcademicYear, PlayerId, sum_WinProbAdded
            FROM Basketball.dbo.PlayerRankings
            WHERE Season = ?
            ORDER BY Overall_Rank ASC
            """,
            season,
        ).fetchall()
        for p in pr_rows:
            players.append({
                "rank": _safe_int(p[0]),
                "name": (p[1] or "").strip(),
                "team": (p[2] or "").strip(),
                "conf": (p[3] or "").strip(),
                "yr": (p[4] or "").strip(),
                "pid": _safe_int(p[5]),
                "wpa": _safe_float(p[6], 0.0, 3),
            })

        # 5. Daily rank history (sampled weekly for archive compactness, all teams)
        daily_rows = cur.execute(
            """
            SELECT Business_Day, RankingTeamName, Team_Rank, Ranking
            FROM Basketball.dbo.Daily_Rank
            WHERE Season = ? AND Business_Day IS NOT NULL
            ORDER BY Business_Day ASC
            """,
            season,
        ).fetchall()
        by_day = defaultdict(list)
        for drow in daily_rows:
            dstr = drow[0].strftime("%Y-%m-%d")
            by_day[dstr].append((
                (drow[1] or "").strip(),
                _safe_int(drow[2]),
                _safe_float(drow[3], 0.5, 4),
            ))
        all_days = sorted(by_day.keys())
        # Keep every 3rd day + first + last so charts are smooth yet compact
        sampled_days = []
        for idx, d in enumerate(all_days):
            if idx == 0 or idx == len(all_days) - 1 or idx % 3 == 0:
                sampled_days.append(d)
        rank_history = {}
        for d in sampled_days:
            for tname, trank, trat in by_day[d]:
                rank_history.setdefault(tname, []).append([d, trank, trat])

        season_obj = {
            "season": season,
            "source": "sqlserver_archive",
            "updated_at": f"{season}-04-10T00:00:00Z",
            "team_count": len(team_list),
            "game_count": len(games),
            "teams": team_list,
            "conferences": conf_list,
            "games": games,
            "players": players,
            "rank_history": rank_history,
        }
        out_path = SEASONS_DIR / f"{season}.json"
        out_path.write_text(json.dumps(season_obj, separators=(",", ":")), encoding="utf-8")
        print(
            f"  Season {season}: {len(team_list)} teams, {len(games)} games, "
            f"{len(players)} players -> {out_path.stat().st_size // 1024} KB"
        )

    # Fit pure-NumPy linear (margin) + logistic (win prob) prediction model on 2015-2025 archive
    print(f"Fitting prediction model on {len(fit_X)} historical D1 games (2015-2025)...")
    X = np.array(fit_X, dtype=np.float64)
    y_margin = np.array(fit_margin, dtype=np.float64)
    y_win = np.array(fit_win, dtype=np.float64)

    # OLS for margin: y = b0 + b1*home_rating + b2*away_rating + b3*is_neutral + b4*is_conf
    beta_margin, _, _, _ = np.linalg.lstsq(X, y_margin, rcond=None)
    pred_m = X @ beta_margin
    mae = float(np.mean(np.abs(y_margin - pred_m)))
    rmse = float(np.sqrt(np.mean((y_margin - pred_m) ** 2)))

    # Logistic regression via Newton-Raphson (IRLS) for win probability
    w = np.zeros(X.shape[1], dtype=np.float64)
    for _ in range(25):
        z = np.clip(X @ w, -30, 30)
        p = 1.0 / (1.0 + np.exp(-z))
        W = np.maximum(p * (1.0 - p), 1e-6)
        grad = X.T @ (y_win - p)
        H = (X.T * W) @ X + 1e-6 * np.eye(X.shape[1])
        step = np.linalg.solve(H, grad)
        w += step
        if np.max(np.abs(step)) < 1e-8:
            break
    pred_p = 1.0 / (1.0 + np.exp(-np.clip(X @ w, -30, 30)))
    acc = float(np.mean((pred_p >= 0.5) == (y_win >= 0.5)))

    pred_model = {
        "features": ["intercept", "home_rating", "away_rating", "is_neutral", "is_conf"],
        "margin_coef": [round(float(c), 6) for c in beta_margin],
        "win_coef": [round(float(c), 6) for c in w],
        "trained_games": int(len(fit_X)),
        "train_seasons": "2015-2025",
        "margin_mae": round(mae, 3),
        "margin_rmse": round(rmse, 3),
        "win_accuracy": round(acc, 4),
    }
    (MODEL_DIR / "prediction_model.json").write_text(
        json.dumps(pred_model, indent=2), encoding="utf-8"
    )
    print(
        f"  prediction_model.json: margin_coef={pred_model['margin_coef']}, "
        f"MAE={mae:.2f} pts, Win Acc={acc*100:.2f}%"
    )


def main():
    conn = pyodbc.connect(
        "DRIVER={SQL Server};SERVER=localhost;DATABASE=Basketball;Trusted_Connection=yes;"
    )
    cur = conn.cursor()
    export_lookup_tables(cur)
    teams = export_teams_and_conferences(cur)
    export_historical_seasons(cur, teams)
    conn.close()
    print("\nSQL Server historical export complete!")


if __name__ == "__main__":
    main()
