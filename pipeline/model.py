"""
Core SevenOvertimes Cumulative Win Probability & Analytics Engine.
Zero hardcoded years, zero R dependencies, pure Python + NumPy.
"""
from __future__ import annotations

import datetime
import json
import math
from collections import defaultdict
from pathlib import Path

from pipeline.config import (
    END_A_RANK,
    END_B_RANK,
    MAX_MARGIN,
    MAX_MINUTES,
    MIN_MARGIN,
    MIN_MINUTES,
    MODEL_DIR,
    SEASONS_DIR,
    SITE_GAMES_DIR,
    WP_TIME_BUCKETS,
    WP_WEIGHT_SUM,
)
from pipeline.espn_client import SeasonCache


class WinProbModels:
    """Loads exported SQL Server win probability lookup tables & prediction coefficients."""

    def __init__(self):
        self.wp_no_group: dict[str, dict[str, float]] = json.loads(
            (MODEL_DIR / "wp_no_group.json").read_text(encoding="utf-8")
        )
        self.wp_matchup: dict[str, dict[str, dict[str, float]]] = json.loads(
            (MODEL_DIR / "wp_matchup_group.json").read_text(encoding="utf-8")
        )
        self.avg_wp_margin: dict[str, float] = json.loads(
            (MODEL_DIR / "avg_wp_margin.json").read_text(encoding="utf-8")
        )
        self.pred_model: dict = json.loads(
            (MODEL_DIR / "prediction_model.json").read_text(encoding="utf-8")
        )

    def lookup_play_wp(self, minutes_left: float, margin: int, matchup_group: int | None = None) -> float:
        m_int = max(MIN_MINUTES, min(MAX_MINUTES, int(round(minutes_left))))
        d_int = max(MIN_MARGIN, min(MAX_MARGIN, int(margin)))
        m_key = str(m_int)
        d_key = str(d_int)
        if matchup_group is not None:
            g_tbl = self.wp_matchup.get(str(matchup_group))
            if g_tbl and m_key in g_tbl and d_key in g_tbl[m_key]:
                return g_tbl[m_key][d_key]
        if m_key in self.wp_no_group and d_key in self.wp_no_group[m_key]:
            return self.wp_no_group[m_key][d_key]
        # Fallback logistic approximation if ever outside table
        scale = 0.08 + 0.25 * (1.0 - m_int / 40.0)
        return 1.0 / (1.0 + math.exp(-scale * d_int))

    def lookup_fallback_wp(self, final_margin: int) -> float:
        d_int = max(MIN_MARGIN, min(MAX_MARGIN, int(final_margin)))
        return self.avg_wp_margin.get(str(d_int), 0.5)

    def compute_game_cume_wp(
        self,
        plays: list,
        final_home_margin: int,
        matchup_group: int | None = None,
    ) -> tuple[float, bool]:
        """
        Compute SevenOvertimes weighted cumulative home win probability across 5-minute buckets.
        Returns (home_cume_wp, used_pbp).
        """
        if not plays or len(plays) < 30:
            return self.lookup_fallback_wp(final_home_margin), False

        # Bucket sums and counts for the 8 time buckets
        sums = [0.0] * len(WP_TIME_BUCKETS)
        cnts = [0] * len(WP_TIME_BUCKETS)

        for p in plays:
            mins_left = float(p[1])
            margin = int(p[2])
            wp = self.lookup_play_wp(mins_left, margin, matchup_group)
            for idx, (lo, hi, _w) in enumerate(WP_TIME_BUCKETS):
                if lo <= mins_left < hi:
                    sums[idx] += wp
                    cnts[idx] += 1
                    break

        # Require plays across at least 6 of the 8 buckets (both halves represented)
        populated = sum(1 for c in cnts if c > 0)
        if populated < 6:
            return self.lookup_fallback_wp(final_home_margin), False

        weighted_sum = 0.0
        weight_used = 0.0
        for idx, (_lo, _hi, w) in enumerate(WP_TIME_BUCKETS):
            if cnts[idx] > 0:
                weighted_sum += (sums[idx] / cnts[idx]) * w
                weight_used += w

        if weight_used <= 0:
            return self.lookup_fallback_wp(final_home_margin), False
        return round(weighted_sum / weight_used, 6), True

    def predict_game(
        self,
        home_rating: float,
        away_rating: float,
        home_pace: float,
        away_pace: float,
        is_neutral: int = 0,
        is_conf: int = 0,
    ) -> dict:
        b_m = self.pred_model["margin_coef"]
        b_w = self.pred_model["win_coef"]
        feats = [1.0, home_rating, away_rating, float(is_neutral), float(is_conf)]
        pred_margin = sum(c * x for c, x in zip(b_m, feats))
        logit = sum(c * x for c, x in zip(b_w, feats))
        logit = max(-25.0, min(25.0, logit))
        home_wp = 1.0 / (1.0 + math.exp(-logit))

        avg_pace = (home_pace + away_pace) / 2.0
        # Average PPG proxy (~72) scaled by team pace if pace is in points/possessions
        base_ppg = avg_pace if 50.0 <= avg_pace <= 95.0 else 72.0
        home_pts = round(base_ppg + pred_margin / 2.0)
        away_pts = round(base_ppg - pred_margin / 2.0)
        if home_pts == away_pts:
            if home_wp >= 0.5:
                home_pts += 1
            else:
                away_pts += 1
        return {
            "pred_margin": round(pred_margin, 2),
            "home_wp": round(home_wp, 4),
            "home_pts": int(max(40, home_pts)),
            "away_pts": int(max(40, away_pts)),
        }


def _matchup_group(home_grp: str, away_grp: str) -> int:
    mapping = {
        ("A", "A"): 1, ("A", "B"): 2, ("A", "C"): 3,
        ("B", "A"): 4, ("B", "B"): 5, ("B", "C"): 6,
        ("C", "A"): 7, ("C", "B"): 8, ("C", "C"): 9,
    }
    return mapping.get((home_grp, away_grp), 5)


def _compute_rankings_pass(
    d1_ids: set[int],
    game_records: list[dict],
    game_home_wp: dict[str, float],
    sos_weight: float,
) -> tuple[dict[int, float], dict[int, float], dict[int, float], dict[int, float], dict[int, str]]:
    """
    One pass of SevenOvertimes rankings:
      1. AvgCumeWinProb per team across D1-vs-D1 games
      2. First-order SOS = mean(opponent AvgCumeWinProb)
      3. Rating = AvgCumeWinProb * (1 - sos_weight) + SOS_FirstOrder * sos_weight
      4. Second-order SOS = mean(opponent Rating)
      5. Team_Group: A (1..50), B (51..150), C (151+)
    """
    team_wps: dict[int, list[float]] = defaultdict(list)
    team_opps: dict[int, list[int]] = defaultdict(list)

    for g in game_records:
        hid, aid = g["home_id"], g["away_id"]
        if hid not in d1_ids or aid not in d1_ids:
            continue
        h_wp = game_home_wp.get(g["id"])
        if h_wp is None:
            continue
        team_wps[hid].append(h_wp)
        team_wps[aid].append(1.0 - h_wp)
        team_opps[hid].append(aid)
        team_opps[aid].append(hid)

    avg_wp: dict[int, float] = {}
    for tid in d1_ids:
        wps = team_wps.get(tid)
        avg_wp[tid] = (sum(wps) / len(wps)) if wps else 0.5

    sos_1: dict[int, float] = {}
    for tid in d1_ids:
        opps = team_opps.get(tid)
        sos_1[tid] = (sum(avg_wp[o] for o in opps) / len(opps)) if opps else 0.5

    rating: dict[int, float] = {}
    for tid in d1_ids:
        rating[tid] = avg_wp[tid] * (1.0 - sos_weight) + sos_1[tid] * sos_weight

    sos_2: dict[int, float] = {}
    for tid in d1_ids:
        opps = team_opps.get(tid)
        sos_2[tid] = (sum(rating[o] for o in opps) / len(opps)) if opps else 0.5

    ranked = sorted(d1_ids, key=lambda t: (-rating[t], t))
    groups: dict[int, str] = {}
    for idx, tid in enumerate(ranked, 1):
        if idx <= END_A_RANK:
            groups[tid] = "A"
        elif idx <= END_B_RANK:
            groups[tid] = "B"
        else:
            groups[tid] = "C"

    return avg_wp, sos_1, rating, sos_2, groups


def compute_season(
    season: int,
    models: WinProbModels,
    export_game_charts: bool = True,
    as_of_date: datetime.date | None = None,
) -> dict:
    """
    Compute full SevenOvertimes analytics for `season` from its SeasonCache SQLite DB.
    Writes `data/seasons/{season}.json` and (optionally) `site/data/games/{gid}.json`.
    """
    cache = SeasonCache(season)
    d1_teams = cache.load_teams()
    all_games = cache.load_all_games()
    d1_ids = set(d1_teams.keys())

    # Load all summaries into memory (for one season ~1.5k-5.7k games, fast & clean)
    summaries: dict[str, tuple[list, dict, list]] = {}
    for gid, _is_final, plays, box, players in cache.iter_summaries():
        summaries[gid] = (plays, box, players)
    cache.close()

    completed_games = [g for g in all_games if g["status"] == "post"]
    upcoming_games = [g for g in all_games if g["status"] in ("pre", "in")]

    # Determine season start date dynamically from earliest completed game (no hardcoded dates!)
    if completed_games:
        first_date_str = min(g["date"] for g in completed_games)
        last_date_str = max(g["date"] for g in completed_games)
        first_date = datetime.date.fromisoformat(first_date_str)
        ref_date = as_of_date or datetime.date.fromisoformat(last_date_str)
        days_elapsed = max(0, (ref_date - first_date).days)
    else:
        first_date = datetime.date(season - 1, 11, 3)
        ref_date = as_of_date or datetime.date.today()
        days_elapsed = 0

    # Dynamic SOS weight matching Mark's formula: (31 + 0.275 * days) / 100, bounded cleanly
    sos_weight = max(0.31, min(0.72, (31.0 + 0.275 * days_elapsed) / 100.0))

    # --- PASS 1: Pre-Rank Win Probabilities (no matchup group) ---
    wp_pass1: dict[str, float] = {}
    pbp_flag: dict[str, int] = {}
    for g in completed_games:
        gid = g["id"]
        margin = g["home_score"] - g["away_score"]
        plays = summaries[gid][0] if gid in summaries else []
        h_wp, used_pbp = models.compute_game_cume_wp(plays, margin, matchup_group=None)
        wp_pass1[gid] = h_wp
        pbp_flag[gid] = 1 if used_pbp else 0

    _avg1, _sos1_p1, _rat1, _sos2_p1, groups_p1 = _compute_rankings_pass(
        d1_ids, completed_games, wp_pass1, sos_weight
    )

    # --- PASS 2: Post-Rank Win Probabilities (with Matchup_Group 1..9) ---
    wp_pass2: dict[str, float] = {}
    for g in completed_games:
        gid = g["id"]
        margin = g["home_score"] - g["away_score"]
        plays = summaries[gid][0] if gid in summaries else []
        h_grp = groups_p1.get(g["home_id"], "C")
        a_grp = groups_p1.get(g["away_id"], "C")
        m_grp = _matchup_group(h_grp, a_grp)
        h_wp, used_pbp = models.compute_game_cume_wp(plays, margin, matchup_group=m_grp)
        wp_pass2[gid] = h_wp
        pbp_flag[gid] = 1 if used_pbp else 0

    avg_wp, sos_1, rating, sos_2, groups = _compute_rankings_pass(
        d1_ids, completed_games, wp_pass2, sos_weight
    )

    # --- Team Records, Luck, Pace, Boxscore Stats, Streaks, Leads ---
    wins = defaultdict(int)
    losses = defaultdict(int)
    d1_wins = defaultdict(int)
    d1_losses = defaultdict(int)
    cwins = defaultdict(int)
    closses = defaultdict(int)
    sum_cume_wp = defaultdict(float)
    sum_conf_wp = defaultdict(float)
    pts_for = defaultdict(int)
    pts_against = defaultdict(int)
    games_played = defaultdict(int)

    # Boxscore accumulators
    box_acc = defaultdict(lambda: defaultdict(float))
    # Largest leads / comeback wins
    largest_leads = []
    # Home court streaks (in-season)
    home_results: dict[int, list[tuple[str, bool]]] = defaultdict(list)
    # Player accumulators (WPA + boxscore)
    player_stats: dict[tuple[int, int], dict] = {}  # (pid, tid) -> dict
    double_doubles: dict[tuple[int, int], dict] = {}
    triple_doubles: dict[tuple[int, int], dict] = {}

    game_out_list = []

    for g in completed_games:
        gid = g["id"]
        hid, aid = g["home_id"], g["away_id"]
        hs, as_ = g["home_score"], g["away_score"]
        h_name = d1_teams[hid]["name"] if hid in d1_teams else g["home_name"]
        a_name = d1_teams[aid]["name"] if aid in d1_teams else g["away_name"]
        h_wp = wp_pass2.get(gid)
        a_wp = round(1.0 - h_wp, 4) if h_wp is not None else None
        is_d1 = (hid in d1_ids) and (aid in d1_ids)
        home_won = hs > as_

        # Overall W-L (all games)
        if hid in d1_ids:
            wins[hid] += 1 if home_won else 0
            losses[hid] += 0 if home_won else 1
            pts_for[hid] += hs
            pts_against[hid] += as_
            games_played[hid] += 1
            if not g["neutral"]:
                home_results[hid].append((g["date"], home_won))
        if aid in d1_ids:
            wins[aid] += 0 if home_won else 1
            losses[aid] += 1 if home_won else 0
            pts_for[aid] += as_
            pts_against[aid] += hs
            games_played[aid] += 1

        # D1-vs-D1 luck & conference W-L
        if is_d1 and h_wp is not None:
            d1_wins[hid] += 1 if home_won else 0
            d1_losses[hid] += 0 if home_won else 1
            d1_wins[aid] += 0 if home_won else 1
            d1_losses[aid] += 1 if home_won else 0
            sum_cume_wp[hid] += h_wp
            sum_cume_wp[aid] += (1.0 - h_wp)
            if g["conf_game"]:
                cwins[hid] += 1 if home_won else 0
                closses[hid] += 0 if home_won else 1
                cwins[aid] += 0 if home_won else 1
                closses[aid] += 1 if home_won else 0
                sum_conf_wp[hid] += h_wp
                sum_conf_wp[aid] += (1.0 - h_wp)

        # Boxscore + Play-by-Play WPA + Game Chart Export
        if gid in summaries:
            plays, box, players = summaries[gid]

            # Team boxscore accumulators
            for tid_str, st in box.items():
                tid = int(tid_str)
                if tid in d1_ids:
                    acc = box_acc[tid]
                    acc["gp"] += 1
                    for k in ("fgm", "fga", "tpm", "tpa", "ftm", "fta", "oreb", "dreb", "ast", "to", "poss"):
                        acc[k] += st.get(k, 0)
                    acc["pts"] += hs if tid == hid else as_
                    acc["opp_pts"] += as_ if tid == hid else hs

            # Track largest leads / deficits from PBP
            if plays and is_d1:
                max_h_lead = max(p[2] for p in plays)
                max_a_lead = max(-p[2] for p in plays)
                # Notable comeback: winner trailed by >= 10
                if home_won and max_a_lead >= 10:
                    largest_leads.append({
                        "gid": gid, "date": g["date"],
                        "winner": h_name, "loser": a_name,
                        "score": f"{hs}-{as_}", "deficit": int(max_a_lead),
                        "winner_wp": round(h_wp, 3) if h_wp is not None else None,
                    })
                elif (not home_won) and max_h_lead >= 10:
                    largest_leads.append({
                        "gid": gid, "date": g["date"],
                        "winner": a_name, "loser": h_name,
                        "score": f"{as_}-{hs}", "deficit": int(max_h_lead),
                        "winner_wp": round(a_wp, 3) if a_wp is not None else None,
                    })

            # Player boxscore & double/triple doubles
            pid_to_info = {}
            for pl in players:
                pid, tid = pl["pid"], pl["tid"]
                if tid not in d1_ids:
                    continue
                pid_to_info[pid] = pl
                key = (pid, tid)
                ps = player_stats.get(key)
                if ps is None:
                    ps = {
                        "pid": pid, "name": pl["name"], "pos": pl["pos"],
                        "tid": tid, "team": d1_teams[tid]["name"], "conf": d1_teams[tid]["conf"],
                        "gp": 0, "min": 0, "pts": 0, "reb": 0, "ast": 0, "stl": 0, "blk": 0,
                        "wpa": 0.0,
                    }
                    player_stats[key] = ps
                ps["gp"] += 1
                ps["min"] += pl["min"]
                ps["pts"] += pl["pts"]
                ps["reb"] += pl["reb"]
                ps["ast"] += pl["ast"]
                ps["stl"] += pl["stl"]
                ps["blk"] += pl["blk"]

                cats = sum(1 for v in (pl["pts"], pl["reb"], pl["ast"], pl["stl"], pl["blk"]) if v >= 10)
                if cats >= 2:
                    dd = double_doubles.setdefault(key, {
                        "pid": pid, "name": pl["name"], "team": d1_teams[tid]["name"],
                        "conf": d1_teams[tid]["conf"], "dd": 0, "td": 0,
                    })
                    dd["dd"] += 1
                    if cats >= 3:
                        dd["td"] += 1
                        triple_doubles[key] = dd

            # Player Win Probability Added (WPA) & Game Chart curve
            m_grp = _matchup_group(groups.get(hid, "C"), groups.get(aid, "C"))
            prev_wp = models.lookup_play_wp(40.0, 0, m_grp)
            game_wpa = defaultdict(float)
            curve = []
            for idx_p, p in enumerate(plays):
                per, mins_left, margin, phs, pas, ptid, ppid, ptxt = p
                cur_wp = models.lookup_play_wp(mins_left, margin, m_grp)
                delta = cur_wp - prev_wp
                if ppid and ptid in d1_ids and abs(delta) > 1e-6:
                    # Positive WPA for home player when home WP rises; for away player when home WP falls
                    signed_delta = delta if ptid == hid else -delta
                    game_wpa[(ppid, ptid)] += signed_delta
                    if (ppid, ptid) in player_stats:
                        player_stats[(ppid, ptid)]["wpa"] += signed_delta
                prev_wp = cur_wp

                # Keep curve compact (every play where score changes, or every 3rd play, or last 2 min)
                if export_game_charts:
                    if (
                        idx_p == 0
                        or idx_p == len(plays) - 1
                        or mins_left <= 2.5
                        or idx_p % 2 == 0
                        or abs(delta) >= 0.025
                    ):
                        curve.append([
                            per, round(mins_left, 2), round(cur_wp, 4),
                            margin, f"{pas}-{phs}", ptxt[:80],
                        ])

            if export_game_charts and curve:
                # Top 6 WPA players in this game
                top_wpa = sorted(game_wpa.items(), key=lambda kv: -kv[1])[:8]
                wpa_list = []
                for (ppid, ptid), val in top_wpa:
                    pinfo = pid_to_info.get(ppid, {})
                    wpa_list.append({
                        "pid": ppid,
                        "name": pinfo.get("name", ""),
                        "team": d1_teams[ptid]["name"] if ptid in d1_teams else "",
                        "pts": pinfo.get("pts", 0),
                        "reb": pinfo.get("reb", 0),
                        "ast": pinfo.get("ast", 0),
                        "wpa": round(val * 100.0, 2),
                    })
                chart_obj = {
                    "id": gid,
                    "season": season,
                    "date": g["date"],
                    "home": h_name,
                    "home_id": hid,
                    "home_score": hs,
                    "home_wp": round(h_wp, 4) if h_wp is not None else 0.5,
                    "away": a_name,
                    "away_id": aid,
                    "away_score": as_,
                    "away_wp": round(a_wp, 4) if a_wp is not None else 0.5,
                    "neutral": g["neutral"],
                    "conf_game": g["conf_game"],
                    "ot": g["ot"],
                    "location": g["location"],
                    "matchup_group": m_grp,
                    "curve": curve,
                    "box": {
                        "home": box.get(str(hid), {}),
                        "away": box.get(str(aid), {}),
                    },
                    "wpa_leaders": wpa_list,
                }
                (SITE_GAMES_DIR / f"{gid}.json").write_text(
                    json.dumps(chart_obj, separators=(",", ":")), encoding="utf-8"
                )

        game_out_list.append({
            "id": gid,
            "date": g["date"],
            "home": h_name,
            "home_id": hid,
            "away": a_name,
            "away_id": aid,
            "hs": hs,
            "as": as_,
            "h_wp": round(h_wp, 4) if h_wp is not None else None,
            "a_wp": a_wp,
            "conf": g["conf_game"],
            "neut": g["neutral"],
            "pbp": pbp_flag.get(gid, 0),
            "ot": g["ot"],
            "loc": g["location"],
            "chart": 1 if (export_game_charts and gid in summaries and len(summaries[gid][0]) >= 30) else 0,
        })

    # --- Assemble Team Metrics Table ---
    team_list = []
    for tid, tinfo in d1_teams.items():
        gp = games_played[tid]
        acc = box_acc[tid]
        bgp = acc["gp"]
        pace = round((pts_for[tid] + pts_against[tid]) / (2.0 * gp), 2) if gp > 0 else 70.0
        kp_pace = round(acc["poss"] / bgp, 2) if bgp > 0 else None
        fga = acc["fga"]
        fgm = acc["fgm"]
        tpa = acc["tpa"]
        tpm = acc["tpm"]
        fta = acc["fta"]
        ftm = acc["ftm"]
        two_a = max(0.0, fga - tpa)
        two_m = max(0.0, fgm - tpm)
        efg = round((fgm + 0.5 * tpm) / fga, 4) if fga > 0 else None
        tp_pct = round(tpm / tpa, 4) if tpa > 0 else None
        two_pct = round(two_m / two_a, 4) if two_a > 0 else None
        ft_pct = round(ftm / fta, 4) if fta > 0 else None
        to_rate = round(acc["to"] / acc["poss"], 4) if acc["poss"] > 0 else None
        off_eff = round(100.0 * acc["pts"] / acc["poss"], 2) if acc["poss"] > 0 else None
        def_eff = round(100.0 * acc["opp_pts"] / acc["poss"], 2) if acc["poss"] > 0 else None
        tpa_rate = round(tpa / fga, 4) if fga > 0 else None
        ast_rate = round(acc["ast"] / fgm, 4) if fgm > 0 else None
        orb_pg = round(acc["oreb"] / bgp, 2) if bgp > 0 else None

        luck_val = round(d1_wins[tid] - sum_cume_wp[tid], 3)
        conf_luck_val = round(cwins[tid] - sum_conf_wp[tid], 3)

        team_list.append({
            "team": tinfo["name"],
            "team_id": tid,
            "abbr": tinfo.get("abbr", ""),
            "logo": tinfo.get("logo", ""),
            "conf": tinfo["conf"],
            "group": groups.get(tid, "C"),
            "rating": round(rating.get(tid, 0.5), 4),
            "avg_wp": round(avg_wp.get(tid, 0.5), 4),
            "sos": round(sos_2.get(tid, 0.5), 4),
            "sos_1": round(sos_1.get(tid, 0.5), 4),
            "pace": pace,
            "kp_pace": kp_pace,
            "w": wins[tid],
            "l": losses[tid],
            "cw": cwins[tid],
            "cl": closses[tid],
            "luck": luck_val,
            "conf_luck": conf_luck_val,
            "tp_pct": tp_pct,
            "fg_pct": two_pct,
            "ft_pct": ft_pct,
            "to_rate": to_rate,
            "efg": efg,
            "orb_rate": orb_pg,
            "off_eff": off_eff,
            "def_eff": def_eff,
            "tpa_rate": tpa_rate,
            "ast_rate": ast_rate,
        })

    # Assign ranks across metrics
    def _assign_rank(items, key, rank_key, reverse=True):
        valid = [x for x in items if x.get(key) is not None]
        valid.sort(key=lambda x: (-x[key] if reverse else x[key], x["team"]))
        for idx, x in enumerate(valid, 1):
            x[rank_key] = idx
        for x in items:
            if rank_key not in x:
                x[rank_key] = len(items)

    team_list.sort(key=lambda x: (-x["rating"], x["team"]))
    for idx, t in enumerate(team_list, 1):
        t["rank"] = idx

    _assign_rank(team_list, "avg_wp", "avg_wp_rank", reverse=True)
    _assign_rank(team_list, "sos", "sos_rank", reverse=True)
    _assign_rank(team_list, "pace", "pace_rank", reverse=True)
    _assign_rank(team_list, "luck", "luck_rank", reverse=True)

    team_by_id = {t["team_id"]: t for t in team_list}

    # --- Conference Rankings ---
    conf_buckets = defaultdict(list)
    for t in team_list:
        conf_buckets[t["conf"]].append(t)
    conf_list = []
    for cname, members in conf_buckets.items():
        members_sorted = sorted(members, key=lambda x: -x["rating"])
        ratings = [m["rating"] for m in members_sorted]
        conf_list.append({
            "conf": cname,
            "teams": len(members),
            "avg_rating": round(sum(ratings) / len(ratings), 4),
            "top3_rating": round(sum(ratings[:3]) / min(3, len(ratings)), 4),
            "avg_wp": round(sum(m["avg_wp"] for m in members) / len(members), 4),
            "avg_sos": round(sum(m["sos"] for m in members) / len(members), 4),
            "w": sum(m["w"] for m in members),
            "l": sum(m["l"] for m in members),
            "top_team": members_sorted[0]["team"],
            "top_team_rank": members_sorted[0]["rank"],
        })
    conf_list.sort(key=lambda x: -x["avg_rating"])
    for idx, c in enumerate(conf_list, 1):
        c["rank"] = idx

    # --- Top 250 Player WPA Rankings ---
    players_ranked = sorted(player_stats.values(), key=lambda x: -x["wpa"])[:250]
    players_out = []
    for idx, p in enumerate(players_ranked, 1):
        gp = max(1, p["gp"])
        players_out.append({
            "rank": idx,
            "name": p["name"],
            "team": p["team"],
            "conf": p["conf"],
            "yr": p["pos"],
            "pid": p["pid"],
            "gp": p["gp"],
            "ppg": round(p["pts"] / gp, 1),
            "rpg": round(p["reb"] / gp, 1),
            "apg": round(p["ast"] / gp, 1),
            "wpa": round(p["wpa"], 3),
        })

    # --- Upcoming / Today / Live Game Predictions ---
    predictions_out = []
    for g in upcoming_games:
        hid, aid = g["home_id"], g["away_id"]
        ht = team_by_id.get(hid)
        at = team_by_id.get(aid)
        h_name = ht["team"] if ht else g["home_name"]
        a_name = at["team"] if at else g["away_name"]
        hr = ht["rating"] if ht else 0.40
        ar = at["rating"] if at else 0.40
        hp = ht["pace"] if ht else 70.0
        ap = at["pace"] if at else 70.0
        pred = models.predict_game(hr, ar, hp, ap, g["neutral"], g["conf_game"])
        predictions_out.append({
            "id": g["id"],
            "date": g["date"],
            "start_utc": g.get("start_utc", ""),
            "status": g["status"],
            "status_detail": g.get("status_detail", ""),
            "home": h_name,
            "home_id": hid,
            "home_rank": ht["rank"] if ht else None,
            "home_rec": f"{ht['w']}-{ht['l']}" if ht else "",
            "home_score": g["home_score"],
            "away": a_name,
            "away_id": aid,
            "away_rank": at["rank"] if at else None,
            "away_rec": f"{at['w']}-{at['l']}" if at else "",
            "away_score": g["away_score"],
            "neutral": g["neutral"],
            "conf_game": g["conf_game"],
            "tv": g.get("tv", ""),
            "location": g.get("location", ""),
            "odds": g.get("odds", ""),
            "pred_home": pred["home_pts"],
            "pred_away": pred["away_pts"],
            "pred_margin": pred["pred_margin"],
            "home_wp": pred["home_wp"],
        })

    # --- Daily Rank History (preserve existing history and append/update snapshot dates) ---
    season_path = SEASONS_DIR / f"{season}.json"
    rank_history = {}
    if season_path.exists():
        try:
            prev_obj = json.loads(season_path.read_text(encoding="utf-8"))
            rank_history = prev_obj.get("rank_history") or {}
        except Exception:
            rank_history = {}

    # If rank_history has fewer than 3 snapshots and we have >= 14 days of games,
    # synthesize clean milestone snapshots across the season so trend charts are immediately rich!
    if completed_games:
        all_game_dates = sorted({g["date"] for g in completed_games})
        if len(rank_history) == 0 and len(all_game_dates) >= 10:
            # Sample ~15 evenly spaced milestone dates + final date
            step = max(1, len(all_game_dates) // 14)
            milestones = [all_game_dates[i] for i in range(6, len(all_game_dates), step)]
            if all_game_dates[-1] not in milestones:
                milestones.append(all_game_dates[-1])
            for mdate in milestones:
                sub_games = [g for g in completed_games if g["date"] <= mdate]
                d_el = max(0, (datetime.date.fromisoformat(mdate) - first_date).days)
                sw = max(0.31, min(0.72, (31.0 + 0.275 * d_el) / 100.0))
                _, _, r_sub, _, _ = _compute_rankings_pass(d1_ids, sub_games, wp_pass2, sw)
                ranked_sub = sorted(d1_ids, key=lambda t: (-r_sub[t], d1_teams[t]["name"]))
                for r_idx, tid in enumerate(ranked_sub, 1):
                    rank_history.setdefault(d1_teams[tid]["name"], []).append(
                        [mdate, r_idx, round(r_sub[tid], 4)]
                    )
        else:
            snap_date = (as_of_date or datetime.date.today()).isoformat()
            for t in team_list:
                hist = rank_history.setdefault(t["team"], [])
                if hist and hist[-1][0] == snap_date:
                    hist[-1] = [snap_date, t["rank"], t["rating"]]
                else:
                    hist.append([snap_date, t["rank"], t["rating"]])

    # --- Tools Extras ---
    largest_leads.sort(key=lambda x: (-x["deficit"], x["date"]))
    undefeated = [
        {"rank": t["rank"], "team": t["team"], "team_id": t["team_id"], "conf": t["conf"],
         "w": t["w"], "l": t["l"], "rating": t["rating"], "sos_rank": t["sos_rank"]}
        for t in team_list if t["w"] >= 1 and t["l"] == 0
    ]
    # Current home winning streaks within this season
    home_streaks = []
    for tid, res_list in home_results.items():
        res_list.sort(key=lambda x: x[0])
        streak = 0
        for _d, won in reversed(res_list):
            if won:
                streak += 1
            else:
                break
        if streak >= 3 and tid in team_by_id:
            t = team_by_id[tid]
            home_streaks.append({
                "team": t["team"], "team_id": tid, "conf": t["conf"],
                "rank": t["rank"], "streak": streak,
            })
    home_streaks.sort(key=lambda x: (-x["streak"], x["rank"]))

    dd_list = sorted(double_doubles.values(), key=lambda x: (-x["dd"], -x["td"], x["name"]))[:100]
    td_list = sorted(triple_doubles.values(), key=lambda x: (-x["td"], -x["dd"], x["name"]))[:50]

    season_obj = {
        "season": season,
        "source": "espn_json_api",
        "updated_at": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sos_weight": round(sos_weight, 4),
        "team_count": len(team_list),
        "game_count": len(game_out_list),
        "teams": team_list,
        "conferences": conf_list,
        "games": game_out_list,
        "upcoming": predictions_out,
        "players": players_out,
        "rank_history": rank_history,
        "tools": {
            "comebacks": largest_leads[:75],
            "undefeated": undefeated,
            "home_streaks": home_streaks[:50],
            "double_doubles": dd_list,
            "triple_doubles": td_list,
        },
    }

    season_path.write_text(json.dumps(season_obj, separators=(",", ":")), encoding="utf-8")
    print(
        f"  [Season {season}] Computed {len(team_list)} teams, {len(game_out_list)} final games, "
        f"{len(predictions_out)} upcoming/live, {len(players_out)} WPA players "
        f"(SOS weight={sos_weight:.3f}, Top 3: {', '.join(t['team'] for t in team_list[:3])})"
    )
    return season_obj
