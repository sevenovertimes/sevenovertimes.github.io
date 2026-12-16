"""
Clean, resilient ESPN JSON API client with local SQLite caching.
Supports both Men's (2 x 20-min halves) and Women's (4 x 10-min quarters) NCAA Basketball.
"""
from __future__ import annotations

import datetime
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from pipeline.config import DATA_DIR, get_league_config

ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball"
ESPN_V2_BASE = "https://site.api.espn.com/apis/v2/sports/basketball/mens-college-basketball"

# Normalize ESPN conference shortNames to clean SevenOvertimes conference names
CONF_NAME_MAP = {
    "Am. East": "America East",
    "A10": "Atlantic Ten",
    "Big 12": "Big XII",
    "CUSA": "Conference USA",
    "Ivy": "Ivy League",
    "MVC": "Missouri Valley",
    "Metro": "MAAC",
    "NEC": "Northeast",
    "OVC": "Ohio Valley",
    "Patriot": "Patriot League",
    "SoCon": "Southern",
    "Summit": "Summit League",
    "WCC": "West Coast",
    "UAC": "United Athletic",
}


def make_session() -> requests.Session:
    session = requests.Session()
    retry_kwargs = dict(
        total=4,
        backoff_factor=0.5,
        status_forcelist=[429, 500, 502, 503, 504],
    )
    try:
        retry = Retry(allowed_methods=["GET"], **retry_kwargs)
    except TypeError:
        retry = Retry(method_whitelist=["GET"], **retry_kwargs)
    adapter = HTTPAdapter(max_retries=retry, pool_connections=20, pool_maxsize=20)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "application/json",
    })
    return session


def _parse_clock_to_minutes_left(period_num: int, clock_str: str, league: str = "men") -> float:
    """
    Convert ESPN (period_number, 'MM:SS') into MinutesLeftInGame (40.0 -> 0.0).
      - Men's:   2 regulation halves of 20.0 min (periods 1-2, OT >= 3)
      - Women's: 4 regulation quarters of 10.0 min (periods 1-4, OT >= 5)
    """
    try:
        parts = str(clock_str or "0:00").split(":")
        if len(parts) == 2:
            mins = float(parts[0]) + float(parts[1]) / 60.0
        else:
            mins = float(parts[0]) / 60.0
    except Exception:
        mins = 0.0

    cfg = get_league_config(league)
    if 1 <= period_num <= cfg.reg_periods:
        rem_full_periods = cfg.reg_periods - period_num
        clamped = max(0.0, min(cfg.period_minutes, mins))
        return round(min(40.0, rem_full_periods * cfg.period_minutes + clamped), 3)
    # Overtime plays sit in the < 5 minute high-leverage bucket (0.0 .. min(5, clock))
    return round(max(0.0, min(5.0, mins)), 3)


def _parse_made_att(val: str) -> tuple[int, int]:
    try:
        a, b = str(val).split("-")
        return int(a), int(b)
    except Exception:
        return 0, 0


def _safe_int(v: Any, default: int = 0) -> int:
    try:
        return int(float(v))
    except Exception:
        return default


def _safe_float(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except Exception:
        return default


def load_legacy_team_names() -> dict[int, str]:
    """Load canonical SevenOvertimes team names from data/teams.json for continuity."""
    teams_path = DATA_DIR / "teams.json"
    if not teams_path.exists():
        return {}
    raw = json.loads(teams_path.read_text(encoding="utf-8"))
    out = {}
    for k, v in raw.items():
        try:
            out[int(k)] = v.get("name") or v.get("display_name") or ""
        except Exception:
            pass
    return out


def fetch_season_d1_teams(session: requests.Session, season: int, league: str = "men") -> dict[int, dict]:
    """Fetch all D1 teams & current conference alignments for a given season from ESPN standings."""
    cfg = get_league_config(league)
    legacy_names = load_legacy_team_names()
    url = f"{cfg.espn_v2_base}/standings?season={season}"
    resp = session.get(url, timeout=20)
    resp.raise_for_status()
    data = resp.json()

    teams: dict[int, dict] = {}
    for conf in data.get("children", []):
        raw_short = (conf.get("shortName") or conf.get("name") or "").strip()
        conf_name = CONF_NAME_MAP.get(raw_short, raw_short)
        conf_id = _safe_int(conf.get("id"))
        entries = conf.get("standings", {}).get("entries", [])
        for entry in entries:
            t = entry.get("team", {})
            tid = _safe_int(t.get("id"))
            if not tid:
                continue
            loc_name = (t.get("location") or t.get("shortDisplayName") or t.get("displayName") or "").strip()
            canonical = legacy_names.get(tid) or loc_name
            logos = t.get("logos") or []
            logo_url = logos[0].get("href", "") if logos else ""
            teams[tid] = {
                "id": tid,
                "name": canonical,
                "espn_name": loc_name,
                "display_name": (t.get("displayName") or canonical).strip(),
                "abbr": (t.get("abbreviation") or "").strip(),
                "conf": conf_name,
                "conf_id": conf_id,
                "color": (t.get("color") or "").strip(),
                "logo": logo_url,
            }
    return teams


def fetch_scoreboard_date(session: requests.Session, date_obj: datetime.date, league: str = "men") -> list[dict]:
    """Fetch all D1 games on a single date from ESPN's JSON scoreboard."""
    cfg = get_league_config(league)
    d_str = date_obj.strftime("%Y%m%d")
    url = f"{cfg.espn_base}/scoreboard?dates={d_str}&groups=50&limit=400"
    resp = session.get(url, timeout=20)
    resp.raise_for_status()
    data = resp.json()

    games = []
    for ev in data.get("events", []):
        gid = str(ev.get("id", "")).strip()
        comps = ev.get("competitions") or []
        if not gid or not comps:
            continue
        comp = comps[0]
        competitors = comp.get("competitors") or []
        home_c = next((c for c in competitors if c.get("homeAway") == "home"), None)
        away_c = next((c for c in competitors if c.get("homeAway") == "away"), None)
        if not home_c or not away_c:
            continue

        status_obj = comp.get("status", {})
        status_type = status_obj.get("type", {})
        state = status_type.get("state", "pre")  # pre | in | post
        completed = bool(status_type.get("completed", False))
        # Ignore postponed/canceled games
        status_name = (status_type.get("name") or "").upper()
        if any(x in status_name for x in ("POSTPONED", "CANCELED", "CANCELLED")):
            continue

        home_t = home_c.get("team", {})
        away_t = away_c.get("team", {})
        hid = _safe_int(home_t.get("id"))
        aid = _safe_int(away_t.get("id"))

        venue = comp.get("venue") or {}
        addr = venue.get("address") or {}
        venue_str = venue.get("fullName") or ""
        city_state = ", ".join(p for p in [addr.get("city"), addr.get("state")] if p)
        location = f"{venue_str} ({city_state})" if venue_str and city_state else (venue_str or city_state)

        # Broadcast network
        bcasts = comp.get("broadcasts") or []
        tv = ""
        if bcasts and bcasts[0].get("names"):
            tv = ", ".join(bcasts[0]["names"][:2])

        # Period / OT count (Men: > 2 halves, Women: > 4 quarters)
        period = _safe_int(status_obj.get("period"), 0)
        ots = max(0, period - cfg.reg_periods) if completed else 0

        # Odds if available
        odds_list = comp.get("odds") or []
        odds_details = odds_list[0].get("details", "") if odds_list else ""
        over_under = odds_list[0].get("overUnder") if odds_list else None

        games.append({
            "id": gid,
            "date": date_obj.isoformat(),
            "start_utc": ev.get("date", ""),
            "status": "post" if completed else state,
            "status_detail": status_type.get("shortDetail") or status_type.get("detail") or "",
            "home_id": hid,
            "home_name": (home_t.get("location") or home_t.get("shortDisplayName") or "").strip(),
            "home_abbr": (home_t.get("abbreviation") or "").strip(),
            "home_score": _safe_int(home_c.get("score"), 0),
            "away_id": aid,
            "away_name": (away_t.get("location") or away_t.get("shortDisplayName") or "").strip(),
            "away_abbr": (away_t.get("abbreviation") or "").strip(),
            "away_score": _safe_int(away_c.get("score"), 0),
            "neutral": 1 if comp.get("neutralSite") else 0,
            "conf_game": 1 if comp.get("conferenceCompetition") else 0,
            "ot": ots,
            "location": location,
            "tv": tv,
            "odds": odds_details,
            "ou": over_under,
            "notes": (comp.get("notes") or [{}])[0].get("headline", "") if comp.get("notes") else "",
        })
    return games


def normalize_pbp_orientation(
    plays: list[list],
    home_id: int,
    away_id: int,
    final_hs: int | None = None,
    final_as: int | None = None,
) -> list[list]:
    """
    Detect and fix ESPN play-by-play feeds where homeScore/awayScore are swapped
    relative to the game's home_id/away_id and official final score.
    Play tuple: [period, mins_left, margin, home_score, away_score, team_id, player_id, text].
    """
    if not plays:
        return plays

    aligned = 0
    inverted = 0
    prev_h = 0
    prev_a = 0
    for p in plays:
        if len(p) < 6:
            continue
        hs = _safe_int(p[3], 0)
        as_ = _safe_int(p[4], 0)
        tid = _safe_int(p[5], 0)
        dh = hs - prev_h
        da = as_ - prev_a
        if dh > 0 and da == 0:
            if home_id and tid == home_id:
                aligned += 1
            elif away_id and tid == away_id:
                inverted += 1
        elif da > 0 and dh == 0:
            if away_id and tid == away_id:
                aligned += 1
            elif home_id and tid == home_id:
                inverted += 1
        prev_h, prev_a = hs, as_

    should_swap = False
    if (aligned + inverted) >= 5 and inverted > aligned * 2:
        should_swap = True
    elif (
        final_hs is not None
        and final_as is not None
        and final_hs != final_as
        and inverted >= aligned
    ):
        last_h = _safe_int(plays[-1][3], 0)
        last_a = _safe_int(plays[-1][4], 0)
        if last_h == final_as and last_a == final_hs:
            should_swap = True

    if not should_swap:
        return plays

    return [
        [p[0], p[1], _safe_int(p[4], 0) - _safe_int(p[3], 0), p[4], p[3], *p[5:]]
        for p in plays
    ]


def fetch_game_summary(session: requests.Session, game_id: str, league: str = "men") -> dict | None:
    """Fetch full game summary (PBP, boxscore team stats, player stats, ESPN WP) for a game."""
    cfg = get_league_config(league)
    url = f"{cfg.espn_base}/summary?event={game_id}"
    resp = session.get(url, timeout=20)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    data = resp.json()

    # Determine home/away team IDs and official scores from header
    header_comps = (data.get("header") or {}).get("competitions") or []
    home_id = away_id = 0
    home_score_hdr: int | None = None
    away_score_hdr: int | None = None
    neutral = 0
    conf_game = 0
    if header_comps:
        hc = header_comps[0]
        neutral = 1 if hc.get("neutralSite") else 0
        conf_game = 1 if hc.get("conferenceCompetition") else 0
        for c in hc.get("competitors") or []:
            if c.get("homeAway") == "home":
                home_id = _safe_int(c.get("id"))
                if c.get("score") is not None:
                    home_score_hdr = _safe_int(c.get("score"), 0)
            elif c.get("homeAway") == "away":
                away_id = _safe_int(c.get("id"))
                if c.get("score") is not None:
                    away_score_hdr = _safe_int(c.get("score"), 0)

    # 1. Play-by-play
    # Compact tuple per play: [period, mins_left, margin, home_score, away_score, team_id, player_id, text]
    plays_out = []
    for p in data.get("plays") or []:
        per = _safe_int((p.get("period") or {}).get("number"), 1)
        clk = (p.get("clock") or {}).get("displayValue", "0:00")
        mins_left = _parse_clock_to_minutes_left(per, clk, league=league)
        hs = _safe_int(p.get("homeScore"), 0)
        as_ = _safe_int(p.get("awayScore"), 0)
        margin = hs - as_
        tid = _safe_int((p.get("team") or {}).get("id"), 0)
        parts = p.get("participants") or []
        pid = _safe_int(((parts[0].get("athlete") or {}).get("id") if parts else 0), 0)
        txt = (p.get("text") or "").strip()[:140]
        plays_out.append([per, mins_left, margin, hs, as_, tid, pid, txt])

    plays_out = normalize_pbp_orientation(
        plays_out, home_id, away_id, home_score_hdr, away_score_hdr
    )

    # 2. Team boxscore stats
    box_teams = {}
    box = data.get("boxscore") or {}
    for bt in box.get("teams") or []:
        tid = _safe_int((bt.get("team") or {}).get("id"), 0)
        if not tid:
            continue
        stats_map = {s.get("name"): s.get("displayValue") for s in (bt.get("statistics") or [])}
        fgm, fga = _parse_made_att(stats_map.get("fieldGoalsMade-fieldGoalsAttempted", "0-0"))
        tpm, tpa = _parse_made_att(stats_map.get("threePointFieldGoalsMade-threePointFieldGoalsAttempted", "0-0"))
        ftm, fta = _parse_made_att(stats_map.get("freeThrowsMade-freeThrowsAttempted", "0-0"))
        oreb = _safe_int(stats_map.get("offensiveRebounds"), 0)
        dreb = _safe_int(stats_map.get("defensiveRebounds"), 0)
        ast = _safe_int(stats_map.get("assists"), 0)
        stl = _safe_int(stats_map.get("steals"), 0)
        blk = _safe_int(stats_map.get("blocks"), 0)
        to = _safe_int(stats_map.get("totalTurnovers") or stats_map.get("turnovers"), 0)
        largest_lead = _safe_int(stats_map.get("largestLead"), 0)
        poss = round(max(1.0, fga + 0.475 * fta - oreb + to), 2)
        box_teams[str(tid)] = {
            "fgm": fgm, "fga": fga, "tpm": tpm, "tpa": tpa, "ftm": ftm, "fta": fta,
            "oreb": oreb, "dreb": dreb, "reb": oreb + dreb, "ast": ast,
            "stl": stl, "blk": blk, "to": to, "poss": poss, "largest_lead": largest_lead,
        }

    # 3. Player boxscores
    players_out = []
    for pteam in box.get("players") or []:
        tid = _safe_int((pteam.get("team") or {}).get("id"), 0)
        for stat_grp in pteam.get("statistics") or []:
            keys = [k.lower() for k in (stat_grp.get("keys") or stat_grp.get("names") or [])]
            for ath in stat_grp.get("athletes") or []:
                if ath.get("didNotPlay"):
                    continue
                info = ath.get("athlete") or {}
                pid = _safe_int(info.get("id"), 0)
                if not pid:
                    continue
                vals = ath.get("stats") or []
                kv = dict(zip(keys, vals))
                pts = _safe_int(kv.get("points") or kv.get("pts"), 0)
                reb = _safe_int(kv.get("rebounds") or kv.get("reb"), 0)
                ast = _safe_int(kv.get("assists") or kv.get("ast"), 0)
                stl = _safe_int(kv.get("steals") or kv.get("stl"), 0)
                blk = _safe_int(kv.get("blocks") or kv.get("blk"), 0)
                mins = _safe_int(kv.get("minutes") or kv.get("min"), 0)
                fgm, fga = _parse_made_att(kv.get("fieldgoalsmade-fieldgoalsattempted") or kv.get("fg") or "0-0")
                tpm, tpa = _parse_made_att(kv.get("threepointfieldgoalsmade-threepointfieldgoalsattempted") or kv.get("3pt") or "0-0")
                players_out.append({
                    "pid": pid,
                    "name": (info.get("displayName") or info.get("shortName") or "").strip(),
                    "pos": ((info.get("position") or {}).get("abbreviation") or "").strip(),
                    "tid": tid,
                    "starter": 1 if ath.get("starter") else 0,
                    "min": mins,
                    "pts": pts,
                    "reb": reb,
                    "ast": ast,
                    "stl": stl,
                    "blk": blk,
                    "fgm": fgm,
                    "fga": fga,
                    "tpm": tpm,
                    "tpa": tpa,
                })

    return {
        "game_id": game_id,
        "home_id": home_id,
        "away_id": away_id,
        "neutral": neutral,
        "conf_game": conf_game,
        "plays": plays_out,
        "boxscore": box_teams,
        "players": players_out,
    }


class SeasonCache:
    """Compact SQLite cache per season & league so incremental hourly updates only fetch new/live games."""

    def __init__(self, season: int, league: str = "men"):
        self.season = season
        self.league = get_league_config(league).league
        cfg = get_league_config(self.league)
        self.db_path = cfg.raw_cache_dir / f"season_{season}.sqlite"
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.execute("PRAGMA journal_mode=WAL")
        self._init_schema()

    def _init_schema(self):
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS teams (
                team_id INTEGER PRIMARY KEY,
                name TEXT,
                espn_name TEXT,
                display_name TEXT,
                abbr TEXT,
                conf TEXT,
                conf_id INTEGER,
                color TEXT,
                logo TEXT
            );
            CREATE TABLE IF NOT EXISTS games (
                game_id TEXT PRIMARY KEY,
                game_date TEXT,
                status TEXT,
                meta_json TEXT,
                updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS summaries (
                game_id TEXT PRIMARY KEY,
                is_final INTEGER DEFAULT 0,
                plays_json TEXT,
                boxscore_json TEXT,
                players_json TEXT,
                updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS rosters (
                team_id INTEGER PRIMARY KEY,
                coach TEXT,
                roster_json TEXT,
                updated_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_games_date ON games(game_date);
            CREATE INDEX IF NOT EXISTS idx_games_status ON games(status);
            """
        )
        self.conn.commit()

    def close(self):
        self.conn.close()

    def save_teams(self, teams: dict[int, dict]):
        rows = [
            (
                t["id"], t["name"], t["espn_name"], t["display_name"],
                t["abbr"], t["conf"], t["conf_id"], t["color"], t["logo"],
            )
            for t in teams.values()
        ]
        self.conn.executemany(
            """
            INSERT OR REPLACE INTO teams
            (team_id, name, espn_name, display_name, abbr, conf, conf_id, color, logo)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        self.conn.commit()

    def load_teams(self) -> dict[int, dict]:
        cur = self.conn.execute(
            "SELECT team_id, name, espn_name, display_name, abbr, conf, conf_id, color, logo FROM teams"
        )
        out = {}
        for r in cur.fetchall():
            out[int(r[0])] = {
                "id": int(r[0]), "name": r[1], "espn_name": r[2], "display_name": r[3],
                "abbr": r[4], "conf": r[5], "conf_id": r[6], "color": r[7], "logo": r[8],
            }
        return out

    def upsert_games(self, games: list[dict]):
        now = datetime.datetime.utcnow().isoformat() + "Z"
        rows = [
            (g["id"], g["date"], g["status"], json.dumps(g, separators=(",", ":")), now)
            for g in games
        ]
        self.conn.executemany(
            "INSERT OR REPLACE INTO games (game_id, game_date, status, meta_json, updated_at) VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        self.conn.commit()

    def load_all_games(self) -> list[dict]:
        cur = self.conn.execute("SELECT meta_json FROM games ORDER BY game_date ASC, game_id ASC")
        return [json.loads(r[0]) for r in cur.fetchall()]

    def get_finalized_summary_ids(self) -> set[str]:
        cur = self.conn.execute("SELECT game_id FROM summaries WHERE is_final = 1")
        return {r[0] for r in cur.fetchall()}

    def save_summaries(self, summaries: list[tuple[str, bool, dict]]):
        now = datetime.datetime.utcnow().isoformat() + "Z"
        rows = [
            (
                gid,
                1 if is_final else 0,
                json.dumps(s["plays"], separators=(",", ":")),
                json.dumps(s["boxscore"], separators=(",", ":")),
                json.dumps(s["players"], separators=(",", ":")),
                now,
            )
            for gid, is_final, s in summaries
        ]
        self.conn.executemany(
            """
            INSERT OR REPLACE INTO summaries
            (game_id, is_final, plays_json, boxscore_json, players_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        self.conn.commit()

    def iter_summaries(self):
        cur = self.conn.execute("SELECT game_id, is_final, plays_json, boxscore_json, players_json FROM summaries")
        for r in cur:
            yield (
                r[0],
                bool(r[1]),
                json.loads(r[2] or "[]"),
                json.loads(r[3] or "{}"),
                json.loads(r[4] or "[]"),
            )

    def save_rosters(self, rosters: list[tuple[int, str, dict]]):
        now = datetime.datetime.utcnow().isoformat() + "Z"
        rows = [
            (tid, coach or "", json.dumps(rmap, separators=(",", ":")), now)
            for tid, coach, rmap in rosters
        ]
        self.conn.executemany(
            "INSERT OR REPLACE INTO rosters (team_id, coach, roster_json, updated_at) VALUES (?, ?, ?, ?)",
            rows,
        )
        self.conn.commit()

    def load_rosters(self) -> tuple[dict[int, str], dict[int, dict]]:
        """Returns (coaches_by_tid, player_meta_by_pid)."""
        coaches: dict[int, str] = {}
        players: dict[int, dict] = {}
        try:
            cur = self.conn.execute("SELECT team_id, coach, roster_json FROM rosters")
            for tid, coach, rjson in cur.fetchall():
                if coach:
                    coaches[int(tid)] = coach
                rmap = json.loads(rjson or "{}")
                for pid_s, info in rmap.items():
                    players[int(pid_s)] = info
        except Exception:
            pass
        return coaches, players


def fetch_team_roster(session: requests.Session, team_id: int, league: str = "men") -> tuple[int, str, dict]:
    """Fetch current team roster (player class years FR/SO/JR/SR, position, and head coach)."""
    cfg = get_league_config(league)
    url = f"{cfg.espn_base}/teams/{team_id}/roster"
    resp = session.get(url, timeout=15)
    if resp.status_code == 404:
        return team_id, "", {}
    resp.raise_for_status()
    data = resp.json()

    coach_name = ""
    coaches = data.get("coach") or []
    if coaches and isinstance(coaches, list):
        c0 = coaches[0] or {}
        fn = (c0.get("firstName") or "").strip()
        ln = (c0.get("lastName") or "").strip()
        coach_name = f"{fn} {ln}".strip()

    rmap: dict[str, dict] = {}
    for a in data.get("athletes") or []:
        pid = _safe_int(a.get("id"), 0)
        if not pid:
            continue
        exp = a.get("experience") or {}
        yr = (exp.get("abbreviation") or "").strip().upper()
        # Normalize common ESPN experience abbreviations (FR, SO, JR, SR, GR)
        if not yr:
            dv = (exp.get("displayValue") or "").strip().lower()
            if "fresh" in dv:
                yr = "FR"
            elif "soph" in dv:
                yr = "SO"
            elif "jun" in dv:
                yr = "JR"
            elif "sen" in dv or "grad" in dv:
                yr = "SR"
        pos = ((a.get("position") or {}).get("abbreviation") or "").strip().upper()
        rmap[str(pid)] = {"yr": yr, "pos": pos}
    return team_id, coach_name, rmap


def sync_dates(
    season: int,
    dates: list[datetime.date],
    fetch_summaries: bool = True,
    max_workers: int = 12,
    refresh_teams: bool = True,
    league: str = "men",
) -> dict:
    """
    Sync scoreboard + game summaries for the specified dates into SeasonCache.
    Only fetches summaries for games that are finished (and not yet cached) or currently live.
    """
    t0 = time.time()
    cfg = get_league_config(league)
    tag = f"{cfg.league.upper()} Season {season}"
    session = make_session()
    cache = SeasonCache(season, league=cfg.league)

    d1_teams = cache.load_teams()
    if refresh_teams or not d1_teams:
        try:
            d1_teams = fetch_season_d1_teams(session, season, league=cfg.league)
            cache.save_teams(d1_teams)
            print(f"  [{tag}] Synced {len(d1_teams)} D1 teams from ESPN standings")
        except Exception as e:
            print(f"  [{tag}] Warning: could not refresh standings teams ({e}); using {len(d1_teams)} cached")

    d1_ids = set(d1_teams.keys())

    # 0. Sync team rosters (player class years + current coaches) on daily/backfill or first run
    existing_coaches, existing_players = cache.load_rosters()
    if d1_ids and (refresh_teams or not existing_players):
        t_r = time.time()
        roster_rows = []
        with ThreadPoolExecutor(max_workers=max(12, max_workers)) as ex:
            futs = {ex.submit(fetch_team_roster, session, tid, cfg.league): tid for tid in d1_ids}
            for fut in as_completed(futs):
                try:
                    tid, coach, rmap = fut.result()
                    if coach or rmap:
                        roster_rows.append((tid, coach, rmap))
                except Exception:
                    pass
        if roster_rows:
            cache.save_rosters(roster_rows)
            print(f"  [{tag}] Synced {len(roster_rows)} team rosters/coaches ({time.time() - t_r:.1f}s)")

    # 1. Fetch scoreboards concurrently
    all_games = []
    if dates:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(dates))) as ex:
            futs = {ex.submit(fetch_scoreboard_date, session, d, cfg.league): d for d in dates}
            for fut in as_completed(futs):
                d = futs[fut]
                try:
                    day_games = fut.result()
                    all_games.extend(day_games)
                except Exception as e:
                    print(f"  Warning: scoreboard failed for {d} ({cfg.league}): {e}")
        if all_games:
            cache.upsert_games(all_games)

    print(
        f"  [{tag}] Fetched {len(dates)} scoreboard day(s): "
        f"{len(all_games)} games ({time.time() - t0:.1f}s)"
    )

    # 2. Fetch missing summaries for finished or live D1 games
    fetched_count = 0
    if fetch_summaries:
        finalized = cache.get_finalized_summary_ids()
        cached_games = cache.load_all_games()
        # Fetch summaries for all post-game D1 games missing a finalized summary, plus any live games
        to_fetch = []
        for g in cached_games:
            if g["status"] == "post" and g["id"] not in finalized:
                if not d1_ids or g["home_id"] in d1_ids or g["away_id"] in d1_ids:
                    to_fetch.append((g["id"], True))
            elif g["status"] == "in":
                to_fetch.append((g["id"], False))

        if to_fetch:
            print(f"  [{tag}] Fetching {len(to_fetch)} game summaries (workers={max_workers})...")
            batch = []
            t1 = time.time()
            with ThreadPoolExecutor(max_workers=max_workers) as ex:
                futs = {
                    ex.submit(fetch_game_summary, session, gid, cfg.league): (gid, is_final)
                    for gid, is_final in to_fetch
                }
                done = 0
                for fut in as_completed(futs):
                    gid, is_final = futs[fut]
                    done += 1
                    try:
                        summary = fut.result()
                        if summary is not None:
                            batch.append((gid, is_final, summary))
                            fetched_count += 1
                    except Exception as e:
                        print(f"    Warning: summary failed for {gid} ({cfg.league}): {e}")
                    if len(batch) >= 100:
                        cache.save_summaries(batch)
                        batch.clear()
                    if done % 250 == 0 or done == len(to_fetch):
                        print(f"    ... {done}/{len(to_fetch)} summaries ({time.time() - t1:.1f}s)")
            if batch:
                cache.save_summaries(batch)

    cache.close()
    return {
        "league": cfg.league,
        "season": season,
        "dates_checked": len(dates),
        "games_seen": len(all_games),
        "summaries_fetched": fetched_count,
        "elapsed_s": round(time.time() - t0, 2),
    }
