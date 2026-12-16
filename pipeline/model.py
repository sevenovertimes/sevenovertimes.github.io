"""
Core SevenOvertimes Cumulative Win Probability & Analytics Engine (v3).

Key principles:
  - Preserves Mark Bashuk's core Seven Overtimes concept: evaluating every game by its
    late-weighted Cumulative Win Probability across 5-minute buckets rather than final score.
  - Uses a smooth, symmetric, neutral-frame Brownian-motion win probability surface integrated
    over actual elapsed clock time (eliminating home-court bias, discrete A/B/C rank cliffs,
    and circular pre-game matchup-group feedback loops in team ratings).
  - Solves full-graph opponent adjustments via Ridge-Regularized Logit Regression
    (`logit(CumeWP) ~ theta_home - theta_away + hca * is_home`) with matrix-free Conjugate
    Gradient (infinite-hop SOS convergence, natural early-season shrinkage, explicit home/road/
    neutral separation, zero BLAS deadlock risk).
  - Maps team strength back to the intuitive 0.000-1.000 scale (`sigmoid(theta)` = expected
    neutral-court Cumulative Win Probability vs. an average D1 opponent).
"""
from __future__ import annotations

import datetime
import html as _html
import json
import math
import re
from collections import defaultdict
from pathlib import Path

import numpy as np

from pipeline.config import (
    DATA_DIR,
    END_A_RANK,
    END_B_RANK,
    MAX_MARGIN,
    MAX_MINUTES,
    MIN_MARGIN,
    MIN_MINUTES,
    MODEL_DIR,
    WP_TIME_BUCKETS,
    get_league_config,
)
from pipeline.espn_client import SeasonCache, normalize_pbp_orientation

# Smooth neutral-frame Win Probability dispersion (points over 40-min regulation)
SIGMA_40 = 14.5
# L2 ridge penalty in logit(CumeWP) space (optimal from zero-leakage walk-forward backtests)
LOGIT_RIDGE_LAMBDA = 1.8
# Symmetric logit clamp for game-level CumeWP (prevents +/-inf on 100% blowouts)
CUME_WP_CLIP = 0.015

# Keywords in ESPN game notes indicating an early-season MTE / classic (non-conference)
_MTE_NOTE_KEYWORDS = (
    "players era", "maui", "atlantis", "invitational", "classic", "challenge",
    "showcase", "shootout", "tip-off", "tipoff", "festival", "holiday",
    "cancun", "bahamas", "cayman", "emerald coast", "charleston", "empire",
    "gotham", "sunshine", "myrtle beach", "boardwalk", "espn events",
    "rady children", "hall of fame", "third place", "fifth place",
    "seventh place", "consolation", "fort myers", "paradise jam", "diamond head",
    "wooden legacy", "phil knight", "acrisure", "sanford pentagon", "barclays",
)


def load_conf_overrides(league: str = "men") -> tuple[set[str], set[str]]:
    """Load manual non_conf_ids and conf_ids from league conf_game_overrides.json."""
    p = get_league_config(league).conf_overrides_path
    if not p.exists():
        return set(), set()
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
        return set(obj.get("non_conf_ids", {}).keys()), set(obj.get("conf_ids", {}).keys())
    except Exception:
        return set(), set()


def classify_conference_game(
    g: dict,
    d1_teams: dict[int, dict],
    non_conf_ids: set[str],
    conf_ids: set[str],
) -> tuple[bool, str | None]:
    """
    Determine whether a game truly counts as a conference game.
    Excludes early-season MTE / neutral-site tournament matchups between same-conference foes
    even when ESPN mistakenly sets conferenceCompetition=true.
    Returns (is_conf_game, flag_reason_or_None).
    """
    gid = str(g.get("id", ""))
    if gid in non_conf_ids:
        return False, None
    if gid in conf_ids:
        return True, None

    hid, aid = g.get("home_id"), g.get("away_id")
    ht = d1_teams.get(hid)
    at = d1_teams.get(aid)
    if not ht or not at:
        return False, None
    hc, ac = ht.get("conf", ""), at.get("conf", "")
    if not hc or hc != ac or hc == "Independent":
        return False, None

    dt = str(g.get("date") or "")
    mo = int(dt[5:7]) if len(dt) >= 7 and dt[5:7].isdigit() else 1
    is_neut = bool(g.get("neutral"))
    notes = (g.get("notes") or "").strip()
    nl = notes.lower()
    espn_flag = bool(g.get("conf_game"))

    # 1. Any November neutral-site game between conference foes is an MTE (non-conference)
    if mo == 11 and is_neut:
        return False, None

    # 2. Pre-March games tagged with an MTE / classic / showcase event headline
    if mo in (11, 12, 1, 2) and notes:
        if any(kw in nl for kw in _MTE_NOTE_KEYWORDS) and "conference" not in nl:
            return False, f"Auto-excluded MTE/Classic: {notes}"

    # 3. Pre-March neutral-site game with NO manual override -> flag for review!
    if mo in (11, 12, 1, 2) and is_neut:
        return espn_flag, f"Unreviewed pre-March neutral same-conf game ({hc})"

    # 4. November non-neutral game between conference foes -> flag if ESPN says conf
    if mo == 11 and espn_flag:
        return True, f"Unreviewed November same-conf game ({hc})"

    return espn_flag, None


def detect_ncaa_tournament_round(notes: str, date_str: str = "") -> str | None:
    """Detect D1 NCAA Tournament games from ESPN scoreboard notes and return canonical round name."""
    if not notes:
        return None
    if date_str and len(date_str) >= 7 and date_str[5:7] not in ("03", "04"):
        return None
    nl = str(notes).strip().lower()
    if not nl:
        return None
    # Exclude other postseason tournaments and non-D1 championships
    if any(
        ex in nl
        for ex in (
            "nit", "wnit", "wbit", "cbi", "cit", "crown", "vegas 16",
            "division ii", "division iii", "d-ii", "d-iii", "naia",
        )
    ):
        return None
    if not (
        "ncaa" in nl
        or "men's basketball championship" in nl
        or "women's basketball championship" in nl
    ):
        return None
    if "national championship" in nl or "championship game" in nl:
        return "National Championship"
    if "final four" in nl or "national semifinal" in nl:
        return "Final Four"
    if "elite 8" in nl or "elite eight" in nl or "regional final" in nl:
        return "Elite 8"
    if "sweet 16" in nl or "sweet sixteen" in nl or "regional semifinal" in nl:
        return "Sweet 16"
    if "round of 32" in nl or "2nd round" in nl or "second round" in nl:
        return "Round of 32"
    if "round of 64" in nl or "1st round" in nl or "first round" in nl:
        return "Round of 64"
    if "first four" in nl or "play-in" in nl:
        return "First Four"
    return "NCAA Tournament"


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in statute miles between two (lat, lon) coordinates."""
    r = 3958.7613
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


_LOC_CITY_STATE_RE = re.compile(r"\(([^,()]+),\s*([A-Z]{2})\)")
_LOC_PLAIN_CITY_STATE_RE = re.compile(r"([A-Za-z .'-]+),\s*([A-Z]{2})\b")

# Curated coordinates for MTE / international / major neutral-site arenas & cities
# (also resolves older 2008-2025 SQL-archive venue strings that omit "(City, ST)")
SPECIAL_VENUE_COORDS: list[tuple[str, tuple[float, float]]] = [
    # Hawaii & Pacific
    ("lahaina", (20.8800, -156.6825)),
    ("maui", (20.8800, -156.6825)),
    ("stan sheriff", (21.2943, -157.8185)),
    ("simpli-fi arena", (21.2943, -157.8185)),
    ("simplifi arena", (21.2943, -157.8185)),
    ("honolulu", (21.3069, -157.8583)),
    ("anchorage", (61.2181, -149.9003)),
    ("sullivan arena", (61.2039, -149.8732)),
    # Caribbean, Mexico & International MTEs
    ("imperial arena", (25.0844, -77.3210)),
    ("baha mar", (25.0725, -77.3970)),
    ("nassau", (25.0443, -77.3504)),
    ("bahamas", (25.0443, -77.3504)),
    ("bimini", (25.7280, -79.2972)),
    ("riviera maya", (20.8380, -86.8750)),
    ("cancun", (21.1619, -86.8515)),
    ("cabo san lucas", (22.8905, -109.9167)),
    ("los cabos", (22.8905, -109.9167)),
    ("elridge blake", (18.3419, -64.9307)),
    ("uvi sports", (18.3419, -64.9307)),
    ("charlotte amalie", (18.3419, -64.9307)),
    ("saint thomas", (18.3419, -64.9307)),
    ("st. thomas", (18.3419, -64.9307)),
    ("virgin islands", (18.3419, -64.9307)),
    ("john gray gymnasium", (19.2869, -81.3674)),
    ("george town", (19.2869, -81.3674)),
    ("cayman", (19.2869, -81.3674)),
    ("guillermo angulo", (18.3808, -65.9574)),
    ("carolina, puerto rico", (18.3808, -65.9574)),
    ("ruben rodriguez", (18.3986, -66.1557)),
    ("bayamon", (18.3986, -66.1557)),
    ("san juan capistrano", (33.5017, -117.6626)),
    ("san juan", (18.4655, -66.1057)),
    ("puerto rico", (18.4275, -66.0611)),
    ("montego bay", (18.4762, -77.8939)),
    ("jamaica", (18.4762, -77.8939)),
    ("palazzo dello sport", (41.8256, 12.4666)),
    ("rome, italy", (41.9028, 12.4964)),
    ("scotiabank arena", (43.6435, -79.3791)),
    ("toronto", (43.6532, -79.3832)),
    ("vancouver", (49.2827, -123.1207)),
    ("montreal", (45.5017, -73.5673)),
    ("london", (51.5072, -0.1276)),
    ("paris", (48.8566, 2.3522)),
    ("belfast", (54.5973, -5.9301)),
    ("dublin", (53.3498, -6.2603)),
    # Major US Neutral-Site / NBA / Conference Tourney / NCAA Arenas
    ("madison square garden", (40.7505, -73.9934)),
    ("barclays center", (40.6826, -73.9754)),
    ("prudential center", (40.7336, -74.1711)),
    ("mgm grand", (36.1026, -115.1703)),
    ("t-mobile arena", (36.1029, -115.1785)),
    ("thomas & mack", (36.1050, -115.1445)),
    ("orleans arena", (36.1024, -115.2020)),
    ("michelob ultra", (36.0908, -115.1790)),
    ("lee's family forum", (36.0209, -115.0837)),
    ("dollar loan center", (36.0209, -115.0837)),
    ("t-mobile center", (39.0975, -94.5802)),
    ("sprint center", (39.0975, -94.5802)),
    ("gainbridge fieldhouse", (39.7639, -86.1555)),
    ("bankers life", (39.7639, -86.1555)),
    ("lucas oil stadium", (39.7601, -86.1639)),
    ("spectrum center", (35.2251, -80.8392)),
    ("bridgestone arena", (36.1592, -86.7785)),
    ("capital one arena", (38.8981, -77.0209)),
    ("verizon center", (38.8981, -77.0209)),
    ("carefirst arena", (38.8469, -76.9949)),
    ("mohegan sun", (41.4916, -72.0915)),
    ("acrisure arena", (33.7634, -116.3088)),
    ("dickies arena", (32.7405, -97.3694)),
    ("ocean center", (29.2274, -81.0085)),
    ("wide world of sports", (28.3372, -81.5562)),
    ("state farm field house", (28.3372, -81.5562)),
    ("hp field house", (28.3372, -81.5562)),
    ("lake buena vista", (28.3772, -81.5707)),
    ("enterprise center", (38.6268, -90.2026)),
    ("scottrade center", (38.6268, -90.2026)),
    ("rocket arena", (41.4965, -81.6882)),
    ("rocket mortgage", (41.4965, -81.6882)),
    ("quicken loans", (41.4965, -81.6882)),
    ("fiserv forum", (43.0451, -87.9174)),
    ("bmo harris", (43.0436, -87.9172)),
    ("state farm arena", (33.7573, -84.3963)),
    ("philips arena", (33.7573, -84.3963)),
    ("gateway center", (33.6432, -84.4586)),
    ("college park, ga", (33.6534, -84.4494)),
    ("td arena", (32.7834, -79.9369)),
    ("htc center", (33.7945, -79.0138)),
    ("pensacola bay center", (30.4150, -87.2098)),
    ("idaho central arena", (43.6156, -116.2023)),
    ("harrah's cherokee", (35.5975, -82.5553)),
    ("boardwalk hall", (39.3550, -74.4383)),
    ("propst arena", (34.7263, -86.5905)),
    ("suncoast credit union", (26.5557, -81.8944)),
    ("freedom hall", (36.3228, -82.3458)),
    ("mcarthur center", (27.7145, -82.6873)),
    ("st. petersburg, fl", (27.7676, -82.6403)),
    ("united center", (41.8807, -87.6742)),
    ("td garden", (42.3662, -71.0621)),
    ("wells fargo center", (39.9012, -75.1720)),
    ("xfinity mobile arena", (39.9012, -75.1720)),
    ("palestra", (39.9513, -75.1886)),
    ("american airlines center", (32.7905, -96.8103)),
    ("toyota center", (29.7508, -95.3621)),
    ("footprint center", (33.4457, -112.0712)),
    ("phx arena", (33.4457, -112.0712)),
    ("crypto.com arena", (34.0430, -118.2673)),
    ("staples center", (34.0430, -118.2673)),
    ("intuit dome", (33.9447, -118.3426)),
    ("chase center", (37.7680, -122.3877)),
    ("target center", (44.9795, -93.2761)),
    ("ball arena", (39.7487, -105.0077)),
    ("delta center", (40.7683, -111.9011)),
    ("frost bank center", (29.4270, -98.4375)),
    ("alamodome", (29.4170, -98.4789)),
    ("smoothie king center", (29.9490, -90.0821)),
    ("fedexforum", (35.1382, -90.0506)),
    ("ppg paints arena", (40.4396, -79.9892)),
    ("paycom center", (35.4634, -97.5151)),
    ("moda center", (45.5316, -122.6668)),
    ("golden 1 center", (38.5802, -121.4997)),
    ("kaseya center", (25.7814, -80.1870)),
    ("kia center", (28.5392, -81.3839)),
    ("amway center", (28.5392, -81.3839)),
    ("little caesars arena", (42.3411, -83.0553)),
    ("climate pledge arena", (47.6221, -122.3540)),
    ("colonial hall", (37.7840, -80.3082)),
    ("sanford pentagon", (43.5882, -96.7478)),
    ("liontree arena", (32.8858, -117.2414)),
    ("dayton arena", (39.7354, -84.2000)),
    ("brookshire grocery", (32.5159, -93.7026)),
    ("amerant bank arena", (26.1584, -80.3256)),
    ("sunrise, fl", (26.1669, -80.2566)),
    ("farmers branch, tx", (32.9265, -96.8961)),
    ("new york, ny", (40.7128, -74.0060)),
    ("st. louis, mo", (38.6270, -90.1994)),
    ("washington, dc", (38.9072, -77.0369)),
]


def parse_city_state(location: str) -> tuple[str, str] | None:
    if not location:
        return None
    loc = _html.unescape(str(location))
    m = _LOC_CITY_STATE_RE.search(loc)
    if m:
        return m.group(1).strip().lower(), m.group(2).strip().upper()
    m = _LOC_PLAIN_CITY_STATE_RE.search(loc)
    if m:
        return m.group(1).strip().lower(), m.group(2).strip().upper()
    return None


def resolve_venue_coords(location: str, city_coords: dict) -> tuple[float, float] | None:
    """Resolve (lat, lon) for any domestic or international neutral/road venue string."""
    if not location:
        return None
    loc_clean = _html.unescape(str(location)).strip()
    ll = loc_clean.lower()

    # 1. Exact/substring match on curated MTE, international, and major neutral-site venues
    for kw, coords in SPECIAL_VENUE_COORDS:
        if kw in ll:
            return coords

    # 2. US (City, ST) lookup with punctuation normalization (St./Saint, Ft./Fort, Mt./Mount)
    cs = parse_city_state(loc_clean)
    if cs:
        city, st = cs
        candidates = [city]
        if city.startswith("st. "):
            candidates.extend(["saint " + city[4:], "st " + city[4:]])
        elif city.startswith("st "):
            candidates.extend(["saint " + city[3:], "st. " + city[3:]])
        elif city.startswith("saint "):
            candidates.extend(["st. " + city[6:], "st " + city[6:]])
        if city.startswith("ft. "):
            candidates.append("fort " + city[4:])
        elif city.startswith("fort "):
            candidates.append("ft. " + city[5:])
        if city.startswith("mt. "):
            candidates.append("mount " + city[4:])
        if city == "new york":
            candidates.append("new york city")
        for c in candidates:
            cc = city_coords.get(f"{c}|{st}")
            if cc:
                return float(cc[0]), float(cc[1])
    return None


def load_geo_lookups() -> tuple[dict, dict]:
    """Load school_metadata.json and city_coords.json for distance calculations."""
    meta_path = DATA_DIR / "school_metadata.json"
    city_path = DATA_DIR / "city_coords.json"
    school_meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    city_coords = json.loads(city_path.read_text(encoding="utf-8")) if city_path.exists() else {}
    return school_meta, city_coords


def _school_lat_lon(sm: dict | None, league: str = "men") -> tuple[float, float] | None:
    if not sm:
        return None
    lg_ov = sm.get(league) if isinstance(sm.get(league), dict) else {}
    lat = lg_ov.get("lat") if lg_ov.get("lat") is not None else sm.get("lat")
    lon = lg_ov.get("lon") if lg_ov.get("lon") is not None else sm.get("lon")
    if lat is None or lon is None:
        return None
    return float(lat), float(lon)


def resolve_game_coords(
    home_id: int | None,
    is_neutral: bool,
    location: str,
    school_meta: dict,
    city_coords: dict,
    league: str = "men",
) -> tuple[float, float] | None:
    """Resolve (lat, lon) for a game's venue for display / proximity search."""
    c_loc = resolve_venue_coords(location, city_coords)
    if is_neutral:
        return c_loc
    c_home = _school_lat_lon(school_meta.get(str(home_id)), league=league) if home_id is not None else None
    if c_home and c_loc:
        # Prefer exact campus arena coordinates when in the same metro; otherwise trust ESPN venue city
        if haversine_miles(c_home[0], c_home[1], c_loc[0], c_loc[1]) <= 45.0:
            return c_home
        return c_loc
    return c_home or c_loc


def _game_venue_coords(
    team_id: int,
    opp_id: int,
    is_home: bool,
    is_neutral: bool,
    location: str,
    school_meta: dict,
    city_coords: dict,
    league: str = "men",
) -> tuple[float, float] | None:
    if is_home and not is_neutral:
        c = _school_lat_lon(school_meta.get(str(team_id)), league=league)
        if c:
            return c
    if not is_neutral:
        c2 = _school_lat_lon(school_meta.get(str(opp_id)), league=league)
        if c2:
            return c2
    return resolve_venue_coords(location, city_coords)


def game_travel_miles(
    team_id: int,
    opp_id: int,
    is_home: bool,
    is_neutral: bool,
    location: str,
    school_meta: dict,
    city_coords: dict,
    league: str = "men",
) -> float:
    """One-way great-circle distance from campus to game venue (0 for home games)."""
    if is_home and not is_neutral:
        return 0.0
    c1 = _school_lat_lon(school_meta.get(str(team_id)), league=league)
    if not c1:
        return 0.0
    c2 = _game_venue_coords(team_id, opp_id, is_home, is_neutral, location, school_meta, city_coords, league=league)
    if not c2:
        return 0.0
    dist = haversine_miles(c1[0], c1[1], c2[0], c2[1])
    return round(dist, 1) if dist >= 5.0 else 0.0


def apply_trip_chained_travel(
    teams: list[dict],
    games: list[dict],
    school_meta: dict,
    city_coords: dict,
    league: str = "men",
) -> None:
    """
    Compute realistic trip-chained round-trip travel itinerary for every D1 team in a season:
      - Multi-day tournament stays (e.g. Maui Invitational, Bahamas, NCAA weekends, <=4 days apart
        within 15 mi of previous venue) count the flight ONCE on arrival (`tleg='trip'`), and `0 mi`
        (`tleg='stay'`) for subsequent games at the same site, while preserving `from_home` distance!
      - Inter-city road swings (`tleg='swing'`) are ONLY chained for genuine far-from-home regional
        swings (<=3 days apart, <=250 mi hop between venues, both venues >=500 mi from campus, and
        hop <= 40% of the shorter distance from campus — e.g. Hawaii playing San Diego -> LA or
        coast-to-coast conference travel partners). All other back-to-back road games assume the
        team returns home between games and count as separate trips.
      - Season `travel_miles` = total round-trip air/road miles flown (outbound + chained legs + return home).
      - Also stores `travel_oneway` (unique outbound/chained miles) and `travel_trips` (distinct trips).
    """
    if not teams or not games:
        return

    d1_ids = {int(t["team_id"]) for t in teams}
    team_games: dict[int, list[tuple[str, str, int, dict, bool]]] = defaultdict(list)

    for idx, g in enumerate(games):
        hid, aid = int(g.get("home_id") or 0), int(g.get("away_id") or 0)
        dt = str(g.get("date") or "")
        gid = str(g.get("id") or idx)
        if hid in d1_ids:
            team_games[hid].append((dt, gid, idx, g, True))
        if aid in d1_ids:
            team_games[aid].append((dt, gid, idx, g, False))

    def _parse_date(s: str) -> datetime.date | None:
        try:
            return datetime.date.fromisoformat(s[:10])
        except Exception:
            return None

    stats_by_tid: dict[int, dict] = {}
    for tid in d1_ids:
        entries = sorted(team_games.get(tid) or [], key=lambda x: (x[0], x[1]))
        home_xy = _school_lat_lon(school_meta.get(str(tid)), league=league)
        if not home_xy:
            # Fallback for newly-reclassified D1 schools missing school_metadata coords:
            # infer campus coordinates from their non-neutral home games.
            for _dt_str, _gid, _idx, g, is_home in entries:
                if is_home and not g.get("neut") and g.get("loc"):
                    home_xy = resolve_venue_coords(g.get("loc") or "", city_coords)
                    if home_xy:
                        break

        cur_xy = home_xy
        cur_date: datetime.date | None = None
        prev_dist_home = 0.0
        on_road = False
        rt_miles = 0.0
        oneway_miles = 0.0
        trips = 0
        longest: dict | None = None

        for dt_str, _gid, _idx, g, is_home in entries:
            is_neut = bool(g.get("neut"))
            loc = g.get("loc") or ""
            opp_id = int(g.get("away_id") or 0) if is_home else int(g.get("home_id") or 0)
            opp_name = g.get("away", "") if is_home else g.get("home", "")
            g_date = _parse_date(dt_str)

            mi_key = "h_mi" if is_home else "a_mi"
            home_key = "h_home_mi" if is_home else "a_home_mi"
            leg_key = "h_tleg" if is_home else "a_tleg"

            if not home_xy:
                g[mi_key] = 0.0
                g[home_key] = 0.0
                g[leg_key] = "home" if (is_home and not is_neut) else ""
                continue

            if is_home and not is_neut:
                if on_road and cur_xy:
                    ret = haversine_miles(cur_xy[0], cur_xy[1], home_xy[0], home_xy[1])
                    if ret >= 5.0:
                        rt_miles += ret
                g[mi_key] = 0.0
                g[home_key] = 0.0
                g[leg_key] = "home"
                cur_xy = home_xy
                cur_date = g_date
                prev_dist_home = 0.0
                on_road = False
                continue

            game_xy = _game_venue_coords(tid, opp_id, is_home, is_neut, loc, school_meta, city_coords, league=league)
            if not game_xy:
                g[mi_key] = 0.0
                g[home_key] = 0.0
                g[leg_key] = ""
                continue

            dist_home_raw = haversine_miles(home_xy[0], home_xy[1], game_xy[0], game_xy[1])
            dist_home = round(dist_home_raw, 1) if dist_home_raw >= 5.0 else 0.0
            g[home_key] = dist_home

            if dist_home == 0.0:
                # Local neutral site (< 5 mi from campus)
                if on_road and cur_xy:
                    ret = haversine_miles(cur_xy[0], cur_xy[1], home_xy[0], home_xy[1])
                    if ret >= 5.0:
                        rt_miles += ret
                g[mi_key] = 0.0
                g[leg_key] = "local"
                cur_xy = home_xy
                cur_date = g_date
                prev_dist_home = 0.0
                on_road = False
                continue

            gap_days = (g_date - cur_date).days if (g_date and cur_date) else 99
            hop = haversine_miles(cur_xy[0], cur_xy[1], game_xy[0], game_xy[1]) if (on_road and cur_xy is not None) else 99999.0
            is_same_site_stay = on_road and (0 <= gap_days <= 4) and (hop < 15.0)
            is_regional_swing = (
                on_road
                and (0 <= gap_days <= 3)
                and (15.0 <= hop <= 250.0)
                and (prev_dist_home >= 500.0)
                and (dist_home >= 500.0)
                and (hop <= 0.40 * min(prev_dist_home, dist_home))
            )

            if is_same_site_stay:
                leg_mi = 0.0
                leg_tag = "stay"
            elif is_regional_swing:
                leg_mi = round(hop, 1)
                leg_tag = "swing"
                rt_miles += leg_mi
                oneway_miles += leg_mi
            else:
                # Return home from previous trip before departing on new trip
                if on_road and cur_xy:
                    ret = haversine_miles(cur_xy[0], cur_xy[1], home_xy[0], home_xy[1])
                    if ret >= 5.0:
                        rt_miles += ret
                leg_mi = dist_home
                leg_tag = "trip"
                trips += 1
                rt_miles += leg_mi
                oneway_miles += leg_mi

            g[mi_key] = leg_mi
            g[leg_key] = leg_tag
            if longest is None or dist_home > longest["miles"]:
                longest = {"miles": dist_home, "opp": opp_name, "loc": _html.unescape(loc), "date": dt_str}

            cur_xy = game_xy
            cur_date = g_date
            prev_dist_home = dist_home
            on_road = True

        # Return flight home after final road/neutral game of the season
        if on_road and cur_xy and home_xy:
            ret = haversine_miles(cur_xy[0], cur_xy[1], home_xy[0], home_xy[1])
            if ret >= 5.0:
                rt_miles += ret

        tm = round(rt_miles, 1)
        ow = round(oneway_miles, 1)
        stats_by_tid[tid] = {
            "travel_miles": tm,
            "travel_oneway": ow,
            "travel_trips": trips,
            "travel_avg": round(tm / trips, 1) if trips > 0 else 0.0,
            "longest_trip": longest,
        }

    for t in teams:
        tid = int(t["team_id"])
        st = stats_by_tid.get(tid) or {"travel_miles": 0.0, "travel_oneway": 0.0, "travel_trips": 0, "travel_avg": 0.0, "longest_trip": None}
        t.update(st)

    ranked_t = sorted(teams, key=lambda x: (-(x.get("travel_miles") or 0.0), x["team"]))
    for idx, t in enumerate(ranked_t, 1):
        t["travel_rank"] = idx


def classify_quadrant(opp_rank: int | None, is_home: bool, is_neutral: bool) -> int:
    """NCAA NET quadrant classification using Seven Overtimes opponent rank."""
    rk = opp_rank or 365
    if is_neutral:
        if rk <= 50:
            return 1
        if rk <= 100:
            return 2
        if rk <= 200:
            return 3
        return 4
    if is_home:
        if rk <= 30:
            return 1
        if rk <= 75:
            return 2
        if rk <= 160:
            return 3
        return 4
    # Away game
    if rk <= 75:
        return 1
    if rk <= 135:
        return 2
    if rk <= 240:
        return 3
    return 4


_LOCK_IGNORE_RE = re.compile(
    r"\b(timeout|official tv|end of|start of|jump ball|substitution|subbing|technical|delay of game|ejected|steal|block)\b",
    re.I,
)
_LOCK_DEF_RE = re.compile(r"\bdefensive rebound\b", re.I)
_LOCK_OFF_RE = re.compile(
    r"\b(made|missed|offensive rebound|turnover|layup|jumper|dunk|three point|free throw|shot clock|traveling|bad pass|lost ball|offensive foul)\b",
    re.I,
)


def analyze_game_locks(
    plays: list,
    hid: int,
    aid: int,
    reg_periods: int = 2,
) -> dict[int, dict] | None:
    """
    Segment a game's play-by-play into defensive possessions for home & away teams and compute:
      - Defensive stops (0 points allowed on an opponent's possession)
      - Locks (3 consecutive defensive stops, non-overlapping: 6 straight stops = 2 Locks)
      - Crunch Time exposure & Crunch Time Locks (last 5:00 of regulation or OT with |margin| <= 5)
    """
    if not plays or len(plays) < 30 or not hid or not aid:
        return None

    other = {hid: aid, aid: hid}
    possessions: list[tuple[int, int, int, bool]] = []  # (off_tid, def_tid, pts_scored, is_crunch)

    cur_off: int | None = None
    cur_per: int | None = None
    start_score = (0, 0)
    start_crunch = False
    prev_hs, prev_as = 0, 0

    def close_poss(end_hs: int, end_as: int) -> None:
        nonlocal cur_off
        if cur_off is None:
            return
        pts = (end_hs - start_score[0]) if cur_off == hid else (end_as - start_score[1])
        possessions.append((cur_off, other[cur_off], max(0, pts), start_crunch))
        cur_off = None

    for p in plays:
        per, mins_left, _margin, hs, as_, tid, _pid, txt = p
        tl = (txt or "").lower()

        if cur_per is not None and per != cur_per:
            close_poss(prev_hs, prev_as)
        cur_per = per

        d_hs = hs - prev_hs
        d_as = as_ - prev_as
        play_off: int | None = None
        if d_hs > 0 and d_as == 0:
            play_off = hid
        elif d_as > 0 and d_hs == 0:
            play_off = aid
        elif tid in other:
            if _LOCK_IGNORE_RE.search(tl):
                prev_hs, prev_as = hs, as_
                continue
            if _LOCK_DEF_RE.search(tl):
                play_off = other[tid]
            elif _LOCK_OFF_RE.search(tl):
                play_off = tid

        if play_off is None:
            prev_hs, prev_as = hs, as_
            continue

        if cur_off is None:
            cur_off = play_off
            start_score = (prev_hs, prev_as)
            start_crunch = (mins_left <= 5.0 or per > reg_periods) and abs(prev_hs - prev_as) <= 5
        elif play_off != cur_off:
            close_poss(prev_hs, prev_as)
            cur_off = play_off
            start_score = (prev_hs, prev_as)
            start_crunch = (mins_left <= 5.0 or per > reg_periods) and abs(prev_hs - prev_as) <= 5

        if tid in other and (("defensive rebound" in tl) or ("turnover" in tl and "foul" not in tl)):
            close_poss(hs, as_)

        prev_hs, prev_as = hs, as_

    close_poss(prev_hs, prev_as)
    if len(possessions) < 40:
        return None

    out: dict[int, dict] = {}
    for tid in (hid, aid):
        tot_poss = 0
        def_poss = 0
        def_stops = 0
        locks = 0
        consec = 0
        crunch_poss = 0
        crunch_def_poss = 0
        crunch_def_stops = 0
        crunch_locks = 0
        in_crunch = False

        for off_t, def_t, pts, is_cr in possessions:
            tot_poss += 1
            if is_cr:
                crunch_poss += 1
                in_crunch = True
            if def_t == tid:
                def_poss += 1
                is_stop = (pts == 0)
                if is_stop:
                    def_stops += 1
                    consec += 1
                    if consec >= 3:
                        locks += 1
                        if is_cr:
                            crunch_locks += 1
                        consec = 0
                else:
                    consec = 0
                if is_cr:
                    crunch_def_poss += 1
                    if is_stop:
                        crunch_def_stops += 1

        out[tid] = {
            "tot_poss": tot_poss,
            "def_poss": def_poss,
            "def_stops": def_stops,
            "locks": locks,
            "crunch_game": 1 if in_crunch else 0,
            "crunch_poss": crunch_poss,
            "crunch_def_poss": crunch_def_poss,
            "crunch_def_stops": crunch_def_stops,
            "crunch_locks": crunch_locks,
        }
    return out


def neutral_play_wp(mins_left: float, margin: int, sigma_40: float = SIGMA_40) -> float:
    """
    Smooth, symmetric, monotonic neutral-court win probability from scoreboard + clock.
    Guarantees:
      - margin == 0 -> exactly 0.5000 at every minute
      - wp(t, -d) == 1 - wp(t, d)
      - strictly monotonic in both margin and remaining time
    """
    if mins_left <= 0.0:
        if margin > 0:
            return 1.0
        if margin < 0:
            return 0.0
        return 0.5
    sd = sigma_40 * math.sqrt(max(mins_left, 0.25) / 40.0)
    z = margin / sd
    x = max(-20.0, min(20.0, 1.702 * z))
    return 1.0 / (1.0 + math.exp(-x))


def live_play_wp(
    mins_left: float,
    margin: int,
    pregame_spread: float = 0.0,
    sigma_40: float = SIGMA_40,
) -> float:
    """
    Continuous in-game win probability for live game charts & player WPA.
    Smoothly blends pre-game expected margin (`pregame_spread * (t / 40)`) with the live
    scoreboard so charts start at the true pre-game win probability and converge smoothly
    to the final buzzer with zero discrete A/B/C rank cliffs.
    """
    if mins_left <= 0.0:
        if margin > 0:
            return 1.0
        if margin < 0:
            return 0.0
        return 0.5
    t_frac = max(0.0, min(1.0, mins_left / 40.0))
    expected_final_margin = margin + pregame_spread * t_frac
    sd = sigma_40 * math.sqrt(max(mins_left, 0.25) / 40.0)
    z = expected_final_margin / sd
    x = max(-20.0, min(20.0, 1.702 * z))
    return 1.0 / (1.0 + math.exp(-x))


class WinProbModels:
    """SevenOvertimes v3 Win Probability & Symmetric Game Prediction Engine."""

    def __init__(self):
        # Keep legacy tables loaded only if needed by auxiliary tools
        pred_path = MODEL_DIR / "prediction_model.json"
        self.pred_model: dict = (
            json.loads(pred_path.read_text(encoding="utf-8")) if pred_path.exists() else {}
        )

    def lookup_play_wp(
        self,
        minutes_left: float,
        margin: int,
        pregame_spread: float = 0.0,
    ) -> float:
        return live_play_wp(minutes_left, margin, pregame_spread=pregame_spread, sigma_40=SIGMA_40)

    def lookup_fallback_wp(self, final_margin: int) -> float:
        """Clean symmetric fallback CumeWP when play-by-play is unavailable."""
        x = max(-20.0, min(20.0, float(final_margin) / (SIGMA_40 * 0.65)))
        return round(1.0 / (1.0 + math.exp(-x)), 6)

    def compute_game_cume_wp(
        self,
        plays: list,
        final_home_margin: int,
        matchup_group: int | None = None,
    ) -> tuple[float, bool]:
        """
        Compute SevenOvertimes v3 time-integrated neutral Cumulative Win Probability
        across Mark's late-weighted 5-minute buckets [0.1, 0.2, 0.3, 0.4, 0.8, 0.9, 1.0, 1.0].
        Returns (home_cume_wp, used_pbp).
        """
        if not plays or len(plays) < 30:
            return self.lookup_fallback_wp(final_home_margin), False

        sums = [0.0] * len(WP_TIME_BUCKETS)
        wts = [0.0] * len(WP_TIME_BUCKETS)
        n_p = len(plays)

        for i, p in enumerate(plays):
            t_cur = float(p[1])
            margin = int(p[2])
            if i + 1 < n_p:
                t_nxt = float(plays[i + 1][1])
                dt = max(0.02, min(2.5, t_cur - t_nxt)) if t_cur >= t_nxt else 0.05
            else:
                dt = max(0.02, min(0.5, t_cur))
            wp = neutral_play_wp(t_cur, margin, sigma_40=SIGMA_40)
            for idx, (lo, hi, _w) in enumerate(WP_TIME_BUCKETS):
                if lo <= t_cur < hi:
                    sums[idx] += wp * dt
                    wts[idx] += dt
                    break

        # Require plays across at least 6 of the 8 buckets (both halves represented)
        populated = sum(1 for w in wts if w > 0.0)
        if populated < 6:
            return self.lookup_fallback_wp(final_home_margin), False

        # Small final-buzzer anchor (0.25 min in the 0-5 min bucket) so actual outcome breaks dead ties
        final_wp = 1.0 if final_home_margin > 0 else (0.0 if final_home_margin < 0 else 0.5)
        sums[-1] += final_wp * 0.25
        wts[-1] += 0.25

        weighted_sum = 0.0
        weight_used = 0.0
        for idx, (_lo, _hi, w) in enumerate(WP_TIME_BUCKETS):
            if wts[idx] > 0.0:
                weighted_sum += (sums[idx] / wts[idx]) * w
                weight_used += w

        if weight_used <= 0.0:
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
        home_theta: float | None = None,
        away_theta: float | None = None,
    ) -> dict:
        """
        Symmetric calibrated game predictor using v3 logit ratings (`theta_h - theta_a`)
        and explicit home-court advantage. Perfectly symmetric on neutral courts!
        """
        if home_theta is None:
            hr_c = max(0.01, min(0.99, float(home_rating)))
            home_theta = math.log(hr_c / (1.0 - hr_c))
        if away_theta is None:
            ar_c = max(0.01, min(0.99, float(away_rating)))
            away_theta = math.log(ar_c / (1.0 - ar_c))

        diff = home_theta - away_theta
        is_home = 0.0 if is_neutral else 1.0

        # Calibrated symmetric v3 coefficients (from 2026 walk-forward out-of-sample fit)
        m_slope = float(self.pred_model.get("v3_margin_slope", 7.85))
        m_hca = float(self.pred_model.get("v3_margin_hca", 3.35))
        w_slope = float(self.pred_model.get("v3_win_slope", 1.18))
        w_hca = float(self.pred_model.get("v3_win_hca", 0.52))

        pred_margin = m_slope * diff + m_hca * is_home
        logit = max(-20.0, min(20.0, w_slope * diff + w_hca * is_home))
        home_wp = 1.0 / (1.0 + math.exp(-logit))

        avg_pace = (home_pace + away_pace) / 2.0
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


def _solve_logit_ridge_rankings(
    d1_ids: set[int],
    game_records: list[dict],
    game_home_wp: dict[str, float],
    lam: float = LOGIT_RIDGE_LAMBDA,
) -> tuple[dict[int, float], dict[int, float], dict[int, float], dict[int, float], dict[int, float], dict[int, str], float]:
    """
    Full-graph Ridge-Regularized Logit Solver on Cumulative Win Probabilities:
      logit(y_ij) = theta_i - theta_j + hca * is_home_ij + eps
    Solved matrix-free with Jacobi-preconditioned Conjugate Gradient (~2ms, zero BLAS deadlock).

    Returns:
      avg_wp:  raw mean neutral CumeWP per team
      sos_1:   mean opponent raw avg_wp
      rating:  sigmoid(theta_i) in (0, 1) — expected neutral CumeWP vs. average D1 team
      sos_2:   mean opponent converged rating (true full-graph SOS)
      theta:   unbounded zero-mean logit strength per team
      groups:  A (1..50), B (51..150), C (151+)
      hca:     estimated home-court advantage in logit units
    """
    tlist = sorted(d1_ids)
    tidx = {t: i for i, t in enumerate(tlist)}
    n = len(tlist)

    team_wps: dict[int, list[float]] = defaultdict(list)
    team_opps: dict[int, list[int]] = defaultdict(list)

    rows_h: list[int] = []
    rows_a: list[int] = []
    rows_n: list[float] = []
    rows_z: list[float] = []

    for g in game_records:
        hid, aid = g["home_id"], g["away_id"]
        if hid not in tidx or aid not in tidx:
            continue
        h_wp = game_home_wp.get(g["id"])
        if h_wp is None:
            continue
        team_wps[hid].append(h_wp)
        team_wps[aid].append(1.0 - h_wp)
        team_opps[hid].append(aid)
        team_opps[aid].append(hid)

        yc = max(CUME_WP_CLIP, min(1.0 - CUME_WP_CLIP, float(h_wp)))
        rows_h.append(tidx[hid])
        rows_a.append(tidx[aid])
        rows_n.append(0.0 if g.get("neutral") else 1.0)
        rows_z.append(math.log(yc / (1.0 - yc)))

    avg_wp: dict[int, float] = {
        tid: (sum(team_wps[tid]) / len(team_wps[tid])) if team_wps[tid] else 0.5
        for tid in d1_ids
    }
    sos_1: dict[int, float] = {
        tid: (sum(avg_wp[o] for o in team_opps[tid]) / len(team_opps[tid])) if team_opps[tid] else 0.5
        for tid in d1_ids
    }

    if not rows_h:
        theta = {tid: 0.0 for tid in d1_ids}
        rating = {tid: 0.5 for tid in d1_ids}
        sos_2 = {tid: 0.5 for tid in d1_ids}
        groups = {tid: "C" for tid in d1_ids}
        return avg_wp, sos_1, rating, sos_2, theta, groups, 0.45

    H = np.array(rows_h, dtype=np.int32)
    A = np.array(rows_a, dtype=np.int32)
    N = np.array(rows_n, dtype=np.float64)
    Z = np.array(rows_z, dtype=np.float64)

    # Normal equations: (X^T X + diag(lam,...,lam, 1.0)) x = X^T Z
    b = np.zeros(n + 1, dtype=np.float64)
    np.add.at(b, H, Z)
    np.add.at(b, A, -Z)
    b[n] = float(np.sum(Z * N))

    diag = np.full(n + 1, lam, dtype=np.float64)
    np.add.at(diag, H, 1.0)
    np.add.at(diag, A, 1.0)
    diag[n] = float(np.sum(N * N)) + 1.0
    inv_diag = 1.0 / diag

    def matvec(vec: np.ndarray) -> np.ndarray:
        diff = vec[H] - vec[A] + vec[n] * N
        out = np.zeros(n + 1, dtype=np.float64)
        np.add.at(out, H, diff)
        np.add.at(out, A, -diff)
        out[:n] += lam * vec[:n]
        out[n] = float(np.sum(diff * N)) + vec[n]
        return out

    x = np.zeros(n + 1, dtype=np.float64)
    r = b - matvec(x)
    z = inv_diag * r
    p = z.copy()
    rz = float(np.dot(r, z))
    for _ in range(60):
        if rz < 1e-12:
            break
        Ap = matvec(p)
        alpha = rz / (float(np.dot(p, Ap)) + 1e-18)
        x += alpha * p
        r -= alpha * Ap
        z = inv_diag * r
        rz_new = float(np.dot(r, z))
        p = z + (rz_new / (rz + 1e-18)) * p
        rz = rz_new

    x[:n] -= float(np.mean(x[:n]))
    hca = float(x[n])

    theta: dict[int, float] = {tlist[i]: float(x[i]) for i in range(n)}
    rating: dict[int, float] = {
        tid: 1.0 / (1.0 + math.exp(-max(-15.0, min(15.0, theta[tid]))))
        for tid in d1_ids
    }
    sos_2: dict[int, float] = {
        tid: (sum(rating[o] for o in team_opps[tid]) / len(team_opps[tid])) if team_opps[tid] else 0.5
        for tid in d1_ids
    }

    ranked = sorted(d1_ids, key=lambda t: (-theta[t], t))
    groups: dict[int, str] = {}
    for idx, tid in enumerate(ranked, 1):
        if idx <= END_A_RANK:
            groups[tid] = "A"
        elif idx <= END_B_RANK:
            groups[tid] = "B"
        else:
            groups[tid] = "C"

    return avg_wp, sos_1, rating, sos_2, theta, groups, hca


def compute_season(
    season: int,
    models: WinProbModels,
    export_game_charts: bool = True,
    as_of_date: datetime.date | None = None,
    league: str = "men",
) -> dict:
    """
    Compute full SevenOvertimes v3 analytics for `season` & `league` from its SeasonCache SQLite DB.
    Writes league season JSON and (optionally) per-game chart JSONs.
    """
    cfg = get_league_config(league)
    cache = SeasonCache(season, league=cfg.league)
    d1_teams = cache.load_teams()
    all_games = cache.load_all_games()
    coaches_by_tid, roster_players = cache.load_rosters()
    d1_ids = set(d1_teams.keys())

    summaries: dict[str, tuple[list, dict, list]] = {}
    for gid, _is_final, plays, box, players in cache.iter_summaries():
        summaries[gid] = (plays, box, players)
    cache.close()

    school_meta, city_coords = load_geo_lookups()
    non_conf_ids, conf_ids = load_conf_overrides(league=cfg.league)
    flagged_conf_games: list[dict] = []

    completed_games = [g for g in all_games if g["status"] == "post"]
    upcoming_games = [g for g in all_games if g["status"] in ("pre", "in")]

    # Guard against ESPN PBP feeds with inverted homeScore/awayScore (including cached SQLite games)
    pbp_swapped_cnt = 0
    for g in completed_games:
        gid = g["id"]
        if gid in summaries:
            plays, box, players = summaries[gid]
            norm_plays = normalize_pbp_orientation(
                plays, g["home_id"], g["away_id"], g["home_score"], g["away_score"]
            )
            if norm_plays is not plays:
                summaries[gid] = (norm_plays, box, players)
                pbp_swapped_cnt += 1
    if pbp_swapped_cnt:
        print(f"  [pbp] Corrected inverted ESPN homeScore/awayScore on {pbp_swapped_cnt} {cfg.league} games")

    # --- Compute Clean Neutral Time-Integrated Cumulative Win Probabilities ---
    wp_clean: dict[str, float] = {}
    pbp_flag: dict[str, int] = {}
    for g in completed_games:
        gid = g["id"]
        margin = g["home_score"] - g["away_score"]
        plays = summaries[gid][0] if gid in summaries else []
        h_wp, used_pbp = models.compute_game_cume_wp(plays, margin)
        wp_clean[gid] = h_wp
        pbp_flag[gid] = 1 if used_pbp else 0

    # --- Full-Graph Logit-Ridge Opponent Adjustment ---
    avg_wp, sos_1, rating, sos_2, theta, groups, hca_logit = _solve_logit_ridge_rankings(
        d1_ids, completed_games, wp_clean, lam=LOGIT_RIDGE_LAMBDA
    )

    # Pre-assign ranks so Resume (Q1-Q4) can use final team ranks directly
    ranked_ids = sorted(d1_ids, key=lambda t: (-theta[t], d1_teams[t]["name"]))
    rank_by_id = {tid: idx for idx, tid in enumerate(ranked_ids, 1)}

    # --- Team Records, Luck, Pace, Boxscore, Resume (Q1-Q4), Travel Distance, Player WPA ---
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

    # Resume accumulators per team
    resume_acc = defaultdict(lambda: {
        "q1": [0, 0], "q2": [0, 0], "q3": [0, 0], "q4": [0, 0],
        "home": [0, 0], "away": [0, 0], "neut": [0, 0],
        "top25": [0, 0], "top50": [0, 0], "top100": [0, 0],
    })
    # Travel accumulators per team
    travel_miles_tot = defaultdict(float)
    travel_trips_cnt = defaultdict(int)
    longest_trip: dict[int, dict | None] = {}

    box_acc = defaultdict(lambda: defaultdict(float))
    lock_acc = defaultdict(lambda: defaultdict(int))
    largest_leads = []
    home_results: dict[int, list[tuple[str, bool]]] = defaultdict(list)
    player_stats: dict[tuple[int, int], dict] = {}
    double_doubles: dict[tuple[int, int], dict] = {}
    triple_doubles: dict[tuple[int, int], dict] = {}

    game_out_list = []

    for g in completed_games:
        gid = g["id"]
        hid, aid = g["home_id"], g["away_id"]
        hs, as_ = g["home_score"], g["away_score"]
        h_name = d1_teams[hid]["name"] if hid in d1_teams else g["home_name"]
        a_name = d1_teams[aid]["name"] if aid in d1_teams else g["away_name"]
        h_wp = wp_clean.get(gid)
        a_wp = round(1.0 - h_wp, 4) if h_wp is not None else None
        is_d1 = (hid in d1_ids) and (aid in d1_ids)
        home_won = hs > as_
        is_neut = bool(g["neutral"])
        true_conf, conf_flag_reason = classify_conference_game(g, d1_teams, non_conf_ids, conf_ids)
        if conf_flag_reason:
            flagged_conf_games.append({
                "id": gid, "date": g["date"], "status": "post",
                "matchup": f"{a_name} vs {h_name}", "conf": d1_teams.get(hid, {}).get("conf", ""),
                "loc": g.get("location", ""), "notes": g.get("notes", ""),
                "counted_as_conf": true_conf, "reason": conf_flag_reason,
            })

        # Travel distances
        h_miles = game_travel_miles(hid, aid, True, is_neut, g.get("location", ""), school_meta, city_coords, league=cfg.league) if hid in d1_ids else 0.0
        a_miles = game_travel_miles(aid, hid, False, is_neut, g.get("location", ""), school_meta, city_coords, league=cfg.league) if aid in d1_ids else 0.0

        if hid in d1_ids and h_miles > 0:
            travel_miles_tot[hid] += h_miles
            travel_trips_cnt[hid] += 1
            lt = longest_trip.get(hid)
            if lt is None or h_miles > lt["miles"]:
                longest_trip[hid] = {"miles": h_miles, "opp": a_name, "loc": g.get("location", ""), "date": g["date"]}
        if aid in d1_ids and a_miles > 0:
            travel_miles_tot[aid] += a_miles
            travel_trips_cnt[aid] += 1
            lt = longest_trip.get(aid)
            if lt is None or a_miles > lt["miles"]:
                longest_trip[aid] = {"miles": a_miles, "opp": h_name, "loc": g.get("location", ""), "date": g["date"]}

        # Overall W-L + Home/Away/Neutral splits
        if hid in d1_ids:
            wins[hid] += 1 if home_won else 0
            losses[hid] += 0 if home_won else 1
            pts_for[hid] += hs
            pts_against[hid] += as_
            games_played[hid] += 1
            loc_key = "neut" if is_neut else "home"
            resume_acc[hid][loc_key][0 if home_won else 1] += 1
            if not is_neut:
                home_results[hid].append((g["date"], home_won))
        if aid in d1_ids:
            wins[aid] += 0 if home_won else 1
            losses[aid] += 1 if home_won else 0
            pts_for[aid] += as_
            pts_against[aid] += hs
            games_played[aid] += 1
            loc_key = "neut" if is_neut else "away"
            resume_acc[aid][loc_key][1 if home_won else 0] += 1

        # D1-vs-D1 luck, conference W-L, and Q1-Q4 resume splits
        if is_d1 and h_wp is not None:
            d1_wins[hid] += 1 if home_won else 0
            d1_losses[hid] += 0 if home_won else 1
            d1_wins[aid] += 0 if home_won else 1
            d1_losses[aid] += 1 if home_won else 0
            sum_cume_wp[hid] += h_wp
            sum_cume_wp[aid] += (1.0 - h_wp)

            h_rk = rank_by_id.get(hid, 365)
            a_rk = rank_by_id.get(aid, 365)

            q_h = f"q{classify_quadrant(a_rk, True, is_neut)}"
            q_a = f"q{classify_quadrant(h_rk, False, is_neut)}"
            resume_acc[hid][q_h][0 if home_won else 1] += 1
            resume_acc[aid][q_a][1 if home_won else 0] += 1

            for cutoff, key in ((25, "top25"), (50, "top50"), (100, "top100")):
                if a_rk <= cutoff:
                    resume_acc[hid][key][0 if home_won else 1] += 1
                if h_rk <= cutoff:
                    resume_acc[aid][key][1 if home_won else 0] += 1

            if true_conf:
                cwins[hid] += 1 if home_won else 0
                closses[hid] += 0 if home_won else 1
                cwins[aid] += 0 if home_won else 1
                closses[aid] += 1 if home_won else 0
                sum_conf_wp[hid] += h_wp
                sum_conf_wp[aid] += (1.0 - h_wp)

        # Boxscore + Play-by-Play WPA + Locks & Crunch Time + Continuous Game Chart Export
        g_locks_h = None
        g_locks_a = None
        g_crunch = 0
        if gid in summaries:
            plays, box, players = summaries[gid]

            glk = analyze_game_locks(plays, hid, aid, reg_periods=cfg.reg_periods)
            if glk:
                g_locks_h = glk[hid]["locks"]
                g_locks_a = glk[aid]["locks"]
                g_crunch = 1 if glk[hid]["crunch_game"] else 0
                for tid, won_flag in ((hid, home_won), (aid, not home_won)):
                    if tid in d1_ids:
                        la = lock_acc[tid]
                        st = glk[tid]
                        la["gp"] += 1
                        la["tot_poss"] += st["tot_poss"]
                        la["def_poss"] += st["def_poss"]
                        la["def_stops"] += st["def_stops"]
                        la["locks"] += st["locks"]
                        la["crunch_games"] += st["crunch_game"]
                        if st["crunch_game"]:
                            if won_flag:
                                la["crunch_w"] += 1
                            else:
                                la["crunch_l"] += 1
                        la["crunch_poss"] += st["crunch_poss"]
                        la["crunch_def_poss"] += st["crunch_def_poss"]
                        la["crunch_def_stops"] += st["crunch_def_stops"]
                        la["crunch_locks"] += st["crunch_locks"]

            for tid_str, st in box.items():
                tid = int(tid_str)
                if tid in d1_ids:
                    acc = box_acc[tid]
                    acc["gp"] += 1
                    for k in ("fgm", "fga", "tpm", "tpa", "ftm", "fta", "oreb", "dreb", "ast", "to", "poss"):
                        acc[k] += st.get(k, 0)
                    acc["pts"] += hs if tid == hid else as_
                    acc["opp_pts"] += as_ if tid == hid else hs

            if plays and is_d1:
                max_h_lead = max(p[2] for p in plays)
                max_a_lead = max(-p[2] for p in plays)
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

            pid_to_info = {}
            for pl in players:
                pid, tid = pl["pid"], pl["tid"]
                if tid not in d1_ids:
                    continue
                pid_to_info[pid] = pl
                key = (pid, tid)
                ps = player_stats.get(key)
                if ps is None:
                    rmeta = roster_players.get(pid) or {}
                    ps = {
                        "pid": pid,
                        "name": pl["name"],
                        "yr": rmeta.get("yr", ""),
                        "pos": rmeta.get("pos") or pl.get("pos", ""),
                        "tid": tid,
                        "team": d1_teams[tid]["name"],
                        "conf": d1_teams[tid]["conf"],
                        "gp": 0, "min": 0, "pts": 0, "reb": 0, "ast": 0, "stl": 0, "blk": 0,
                        "wpa": 0.0,
                        "cgp": 0, "cmin": 0, "cpts": 0, "creb": 0, "cast": 0, "cstl": 0, "cblk": 0,
                        "cwpa": 0.0,
                    }
                    player_stats[key] = ps
                ps["gp"] += 1
                ps["min"] += pl["min"]
                ps["pts"] += pl["pts"]
                ps["reb"] += pl["reb"]
                ps["ast"] += pl["ast"]
                ps["stl"] += pl["stl"]
                ps["blk"] += pl["blk"]
                if true_conf:
                    ps["cgp"] += 1
                    ps["cmin"] += pl["min"]
                    ps["cpts"] += pl["pts"]
                    ps["creb"] += pl["reb"]
                    ps["cast"] += pl["ast"]
                    ps["cstl"] += pl["stl"]
                    ps["cblk"] += pl["blk"]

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

            # Continuous pre-game spread for live game win-prob chart & player WPA
            pre_spread = 0.0
            if hid in theta and aid in theta:
                pre_spread = 7.85 * (theta[hid] - theta[aid]) + (0.0 if is_neut else 3.35)
            prev_wp = models.lookup_play_wp(40.0, 0, pregame_spread=pre_spread)
            game_wpa = defaultdict(float)
            curve = []
            for idx_p, p in enumerate(plays):
                per, mins_left, margin, phs, pas, ptid, ppid, ptxt = p
                cur_wp = models.lookup_play_wp(mins_left, margin, pregame_spread=pre_spread)
                delta = cur_wp - prev_wp
                if ppid and ptid in d1_ids and abs(delta) > 1e-6:
                    signed_delta = delta if ptid == hid else -delta
                    game_wpa[(ppid, ptid)] += signed_delta
                    if (ppid, ptid) in player_stats:
                        player_stats[(ppid, ptid)]["wpa"] += signed_delta
                        if true_conf:
                            player_stats[(ppid, ptid)]["cwpa"] += signed_delta
                prev_wp = cur_wp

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
                    "league": cfg.league,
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
                    "pregame_spread": round(pre_spread, 1),
                    "curve": curve,
                    "box": {
                        "home": box.get(str(hid), {}),
                        "away": box.get(str(aid), {}),
                    },
                    "wpa_leaders": wpa_list,
                }
                (cfg.site_games_dir / f"{gid}.json").write_text(
                    json.dumps(chart_obj, separators=(",", ":")), encoding="utf-8"
                )

        game_rec = {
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
            "conf": 1 if true_conf else 0,
            "neut": g["neutral"],
            "pbp": pbp_flag.get(gid, 0),
            "ot": g["ot"],
            "loc": g["location"],
            "h_mi": h_miles,
            "a_mi": a_miles,
            "locks_h": g_locks_h,
            "locks_a": g_locks_a,
            "crunch": g_crunch,
            "chart": 1 if (export_game_charts and gid in summaries and len(summaries[gid][0]) >= 30) else 0,
        }
        ncaa_round = detect_ncaa_tournament_round(g.get("notes") or "", g.get("date") or "")
        if ncaa_round:
            game_rec["ncaa"] = ncaa_round
        game_out_list.append(game_rec)

    # --- Per-Team Roster Player Stats (all players on every D1 team, sorted by PPG desc) ---
    roster_by_tid: dict[int, list[dict]] = defaultdict(list)
    for p in player_stats.values():
        gp = max(1, p["gp"])
        row = {
            "pid": p["pid"],
            "name": p["name"],
            "yr": p["yr"],
            "pos": p["pos"],
            "gp": p["gp"],
            "mpg": round(p["min"] / gp, 1),
            "ppg": round(p["pts"] / gp, 1),
            "rpg": round(p["reb"] / gp, 1),
            "apg": round(p["ast"] / gp, 1),
            "spg": round(p["stl"] / gp, 1),
            "bpg": round(p["blk"] / gp, 1),
            "wpa": round(p["wpa"], 3),
        }
        if p["cgp"] > 0:
            cgp = p["cgp"]
            row.update({
                "cgp": cgp,
                "cmpg": round(p["cmin"] / cgp, 1),
                "cppg": round(p["cpts"] / cgp, 1),
                "crpg": round(p["creb"] / cgp, 1),
                "capg": round(p["cast"] / cgp, 1),
                "cspg": round(p["cstl"] / cgp, 1),
                "cbpg": round(p["cblk"] / cgp, 1),
                "cwpa": round(p["cwpa"], 3),
            })
        roster_by_tid[p["tid"]].append(row)
    for tid in roster_by_tid:
        roster_by_tid[tid].sort(key=lambda x: (-x["ppg"], -x["wpa"], x["name"]))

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

        t_miles = round(travel_miles_tot[tid], 1)
        t_trips = travel_trips_cnt[tid]
        t_avg = round(t_miles / t_trips, 1) if t_trips > 0 else 0.0

        la = lock_acc[tid]
        lgp = la["gp"]
        dposs = la["def_poss"]
        tposs = la["tot_poss"]
        cdposs = la["crunch_def_poss"]
        locks_tot = la["locks"]
        locks_pg = round(locks_tot / lgp, 2) if lgp > 0 else None
        lock_rate = round(100.0 * locks_tot / dposs, 2) if dposs > 0 else None
        stop_pct = round(la["def_stops"] / dposs, 4) if dposs > 0 else None
        crunch_games = la["crunch_games"]
        crunch_game_pct = round(crunch_games / lgp, 4) if lgp > 0 else None
        crunch_poss = la["crunch_poss"]
        crunch_poss_pct = round(crunch_poss / tposs, 4) if tposs > 0 else None
        crunch_locks = la["crunch_locks"]
        crunch_stop_pct = round(la["crunch_def_stops"] / cdposs, 4) if cdposs > 0 else None
        crunch_lock_rate = round(100.0 * crunch_locks / cdposs, 2) if cdposs > 0 else None

        team_list.append({
            "team": tinfo["name"],
            "team_id": tid,
            "abbr": tinfo.get("abbr", ""),
            "logo": tinfo.get("logo", ""),
            "conf": tinfo["conf"],
            "coach": coaches_by_tid.get(tid) or ((school_meta.get(str(tid)) or {}).get("coach", "") if cfg.use_men_archives else ""),
            "group": groups.get(tid, "C"),
            "rating": round(rating.get(tid, 0.5), 4),
            "theta": round(theta.get(tid, 0.0), 4),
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
            "resume": resume_acc[tid],
            "travel_miles": t_miles,
            "travel_trips": t_trips,
            "travel_avg": t_avg,
            "longest_trip": longest_trip.get(tid),
            "locks": locks_tot if lgp > 0 else None,
            "locks_pg": locks_pg,
            "lock_rate": lock_rate,
            "def_poss": dposs if lgp > 0 else None,
            "stop_pct": stop_pct,
            "crunch_games": crunch_games if lgp > 0 else None,
            "crunch_game_pct": crunch_game_pct,
            "crunch_w": la["crunch_w"] if lgp > 0 else None,
            "crunch_l": la["crunch_l"] if lgp > 0 else None,
            "crunch_poss": crunch_poss if lgp > 0 else None,
            "crunch_poss_pct": crunch_poss_pct,
            "crunch_def_poss": cdposs if lgp > 0 else None,
            "crunch_stop_pct": crunch_stop_pct,
            "crunch_locks": crunch_locks if lgp > 0 else None,
            "crunch_lock_rate": crunch_lock_rate,
            "roster": roster_by_tid.get(tid, []),
        })

    def _assign_rank(items, key, rank_key, reverse=True):
        valid = [x for x in items if x.get(key) is not None]
        valid.sort(key=lambda x: (-x[key] if reverse else x[key], x["team"]))
        for idx, x in enumerate(valid, 1):
            x[rank_key] = idx
        for x in items:
            if rank_key not in x:
                x[rank_key] = len(items)

    team_list.sort(key=lambda x: (-x["theta"], x["team"]))
    for idx, t in enumerate(team_list, 1):
        t["rank"] = idx

    _assign_rank(team_list, "avg_wp", "avg_wp_rank", reverse=True)
    _assign_rank(team_list, "sos", "sos_rank", reverse=True)
    _assign_rank(team_list, "pace", "pace_rank", reverse=True)
    _assign_rank(team_list, "luck", "luck_rank", reverse=True)
    apply_trip_chained_travel(team_list, game_out_list, school_meta, city_coords, league=cfg.league)
    _assign_rank(team_list, "lock_rate", "locks_rank", reverse=True)

    team_by_id = {t["team_id"]: t for t in team_list}

    # --- Conference Rankings ---
    conf_buckets = defaultdict(list)
    for t in team_list:
        conf_buckets[t["conf"]].append(t)
    conf_list = []
    for cname, members in conf_buckets.items():
        members_sorted = sorted(members, key=lambda x: -x["theta"])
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

    # --- Top 400 Player WPA Rankings (with real Class Year FR/SO/JR/SR + Position) ---
    players_ranked = sorted(player_stats.values(), key=lambda x: -x["wpa"])[:400]
    players_out = []
    for idx, p in enumerate(players_ranked, 1):
        gp = max(1, p["gp"])
        prow = {
            "rank": idx,
            "name": p["name"],
            "team": p["team"],
            "team_id": p["tid"],
            "conf": p["conf"],
            "yr": p["yr"],
            "pos": p["pos"],
            "pid": p["pid"],
            "gp": p["gp"],
            "ppg": round(p["pts"] / gp, 1),
            "rpg": round(p["reb"] / gp, 1),
            "apg": round(p["ast"] / gp, 1),
            "wpa": round(p["wpa"], 3),
        }
        if p["cgp"] > 0:
            cgp = p["cgp"]
            prow.update({
                "cgp": cgp,
                "cppg": round(p["cpts"] / cgp, 1),
                "crpg": round(p["creb"] / cgp, 1),
                "capg": round(p["cast"] / cgp, 1),
                "cwpa": round(p["cwpa"], 3),
            })
        players_out.append(prow)

    # --- Top 400 Conference-Game Player WPA Rankings ---
    conf_players_ranked = sorted(
        (p for p in player_stats.values() if p["cgp"] > 0),
        key=lambda x: -x["cwpa"],
    )[:400]
    conf_players_out = []
    for idx, p in enumerate(conf_players_ranked, 1):
        cgp = max(1, p["cgp"])
        conf_players_out.append({
            "rank": idx,
            "name": p["name"],
            "team": p["team"],
            "team_id": p["tid"],
            "conf": p["conf"],
            "yr": p["yr"],
            "pos": p["pos"],
            "pid": p["pid"],
            "gp": p["cgp"],
            "ppg": round(p["cpts"] / cgp, 1),
            "rpg": round(p["creb"] / cgp, 1),
            "apg": round(p["cast"] / cgp, 1),
            "wpa": round(p["cwpa"], 3),
        })

    # --- Upcoming / Today / Live Game Predictions + Projected Final & Conf Records ---
    predictions_out = []
    exp_rem_w = defaultdict(float)
    exp_rem_l = defaultdict(float)
    exp_rem_cw = defaultdict(float)
    exp_rem_cl = defaultdict(float)

    for g in upcoming_games:
        hid, aid = g["home_id"], g["away_id"]
        ht = team_by_id.get(hid)
        at = team_by_id.get(aid)
        h_name = ht["team"] if ht else g["home_name"]
        a_name = at["team"] if at else g["away_name"]
        hr = ht["rating"] if ht else 0.40
        ar = at["rating"] if at else 0.40
        hth = ht["theta"] if ht else -0.40
        ath = at["theta"] if at else -0.40
        hp = ht["pace"] if ht else 70.0
        ap = at["pace"] if at else 70.0
        # Non-D1 opponents: give D1 team high baseline win prob (~96%)
        if ht and not at:
            pred = {"home_pts": round(hp + 12), "away_pts": round(hp - 12), "pred_margin": 24.0, "home_wp": 0.96}
        elif at and not ht:
            pred = {"home_pts": round(ap - 12), "away_pts": round(ap + 12), "pred_margin": -24.0, "home_wp": 0.04}
        else:
            pred = models.predict_game(hr, ar, hp, ap, g["neutral"], g["conf_game"], home_theta=hth, away_theta=ath)

        hwp = pred["home_wp"]
        awp = 1.0 - hwp
        is_conf_g, up_flag_reason = classify_conference_game(g, d1_teams, non_conf_ids, conf_ids)
        if up_flag_reason:
            flagged_conf_games.append({
                "id": g["id"], "date": g["date"], "status": g["status"],
                "matchup": f"{a_name} vs {h_name}", "conf": (ht or {}).get("conf", ""),
                "loc": g.get("location", ""), "notes": g.get("notes", ""),
                "counted_as_conf": is_conf_g, "reason": up_flag_reason,
            })
        if ht:
            exp_rem_w[hid] += hwp
            exp_rem_l[hid] += awp
            if is_conf_g:
                exp_rem_cw[hid] += hwp
                exp_rem_cl[hid] += awp
        if at:
            exp_rem_w[aid] += awp
            exp_rem_l[aid] += hwp
            if is_conf_g:
                exp_rem_cw[aid] += awp
                exp_rem_cl[aid] += hwp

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
            "conf_game": 1 if is_conf_g else 0,
            "tv": g.get("tv", ""),
            "location": g.get("location", ""),
            "odds": g.get("odds", ""),
            "pred_home": pred["home_pts"],
            "pred_away": pred["away_pts"],
            "pred_margin": pred["pred_margin"],
            "home_wp": pred["home_wp"],
        })

    predictions_out.sort(key=lambda x: (x["date"], x.get("start_utc", ""), x["id"]))

    # Attach projected final overall & conference records to every team
    for t in team_list:
        tid = t["team_id"]
        t["proj_w"] = round(t["w"] + exp_rem_w[tid], 1)
        t["proj_l"] = round(t["l"] + exp_rem_l[tid], 1)
        t["proj_cw"] = round(t["cw"] + exp_rem_cw[tid], 1)
        t["proj_cl"] = round(t["cl"] + exp_rem_cl[tid], 1)

    # --- Daily Rank History (regenerate milestone trend on clean v3 engine) ---
    season_path = cfg.seasons_dir / f"{season}.json"
    rank_history = {}
    if season_path.exists():
        try:
            prev_obj = json.loads(season_path.read_text(encoding="utf-8"))
            # Reset history if upgrading from legacy v2 -> v3 engine
            if prev_obj.get("algo_version") == "v3_logit_ridge_cume_wp":
                rank_history = prev_obj.get("rank_history") or {}
        except Exception:
            rank_history = {}

    if completed_games:
        all_game_dates = sorted({g["date"] for g in completed_games})
        if len(rank_history) == 0 and len(all_game_dates) >= 10:
            step = max(1, len(all_game_dates) // 14)
            milestones = [all_game_dates[i] for i in range(6, len(all_game_dates), step)]
            if all_game_dates[-1] not in milestones:
                milestones.append(all_game_dates[-1])
            for mdate in milestones:
                sub_games = [g for g in completed_games if g["date"] <= mdate]
                _, _, r_sub, _, th_sub, _, _ = _solve_logit_ridge_rankings(
                    d1_ids, sub_games, wp_clean, lam=LOGIT_RIDGE_LAMBDA
                )
                ranked_sub = sorted(d1_ids, key=lambda t: (-th_sub[t], d1_teams[t]["name"]))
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
        "league": cfg.league,
        "season": season,
        "algo_version": "v3_logit_ridge_cume_wp",
        "travel_model": "v2_chained",
        "source": "espn_json_api",
        "updated_at": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "hca_logit": round(hca_logit, 4),
        "team_count": len(team_list),
        "game_count": len(game_out_list),
        "teams": team_list,
        "conferences": conf_list,
        "games": game_out_list,
        "upcoming": predictions_out,
        "players": players_out,
        "conf_players": conf_players_out,
        "rank_history": rank_history,
        "tools": {
            "comebacks": largest_leads[:75],
            "undefeated": undefeated,
            "home_streaks": home_streaks[:50],
            "double_doubles": dd_list,
            "triple_doubles": td_list,
        },
        "flagged_conf_games": flagged_conf_games,
    }

    if flagged_conf_games:
        print(f"  [{cfg.league.upper()} Season {season}] FLAGGED {len(flagged_conf_games)} ambiguous conference game(s):")
        for fg in flagged_conf_games:
            print(f"    - {fg['date']} {fg['matchup']} ({fg['conf']}) [{fg['id']}]: {fg['reason']} -> conf={fg['counted_as_conf']}")

    season_path.write_text(json.dumps(season_obj, separators=(",", ":")), encoding="utf-8")
    print(
        f"  [{cfg.league.upper()} Season {season}] v3 Computed {len(team_list)} teams, {len(game_out_list)} final games, "
        f"{len(predictions_out)} upcoming/live, {len(players_out)} WPA players "
        f"(HCA={hca_logit:.3f}, Top 3: {', '.join(t['team'] for t in team_list[:3])})"
    )
    return season_obj
