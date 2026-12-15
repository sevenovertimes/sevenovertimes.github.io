"""
Aggregates 2027+ NBA Mock Draft & Big Board rankings from multiple public draft sites
into a consensus projection (`data/nba_mock_draft.json`) for SevenOvertimes Men's Basketball.

Sources:
  1. Tankathon Mock Draft (https://www.tankathon.com/mock_draft)
  2. NBADraft.net Mock Draft (https://www.nbadraft.net/nba-mock-drafts/)
  3. CBS Sports Prospect Rankings (https://www.cbssports.com/nba/draft/prospect-rankings/)
  4. NBADraft.app Consensus Board (https://nbadraft.app/)
"""
from __future__ import annotations

import datetime
import html as _html
import json
import re
import unicodedata
import urllib.request
from pathlib import Path

from pipeline.config import DATA_DIR

OUTPUT_PATH = DATA_DIR / "nba_mock_draft.json"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

SOURCES = [
    {"id": "tankathon", "name": "Tankathon", "url": "https://www.tankathon.com/mock_draft"},
    {"id": "nbadraftnet", "name": "NBADraft.net", "url": "https://www.nbadraft.net/nba-mock-drafts/"},
    {"id": "cbssports", "name": "CBS Sports", "url": "https://www.cbssports.com/nba/draft/prospect-rankings/"},
    {"id": "nbadraftapp", "name": "NBADraft.app", "url": "https://nbadraft.app/"},
]

_SUFFIX_RE = re.compile(r"\b(jr|sr|ii|iii|iv|v)\b\.?", re.I)


def normalize_player_name(name: str) -> str:
    """Canonical lowercase ASCII player name for cross-site and ESPN roster matching."""
    s = _html.unescape(str(name or "")).strip()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = s.replace("'", "").replace("’", "").replace(".", "").replace("-", " ")
    s = _SUFFIX_RE.sub("", s)
    s = re.sub(r"[^a-z0-9 ]+", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def _fetch_html(url: str, timeout: int = 15) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def _strip_tags(s: str) -> str:
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def parse_tankathon(html: str) -> list[dict]:
    """Parse Tankathon Mock Draft (picks 1-60)."""
    out = []
    seen = set()
    pattern = re.compile(
        r'<div class="mock-row-pick-number">\s*(\d+)\s*</div>.*?'
        r'<div class="mock-row-name">(.*?)</div>'
        r'<div class="mock-row-school-position">(.*?)</div>',
        re.S,
    )
    for rk_s, raw_name, raw_sp in pattern.findall(html):
        rk = int(rk_s)
        if rk < 1 or rk > 60 or rk in seen:
            continue
        seen.add(rk)
        name = _strip_tags(raw_name)
        sp = _strip_tags(raw_sp)
        pos, school = "", ""
        if "|" in sp:
            parts = [p.strip() for p in sp.split("|", 1)]
            pos, school = parts[0], parts[1]
        else:
            school = sp
        if name:
            out.append({"rank": rk, "name": name, "school": school, "pos": pos})
    return out


def parse_nbadraftnet(html: str) -> list[dict]:
    """Parse NBADraft.net Mock Draft (picks 1-60; deduplicate duplicate mobile table)."""
    out = []
    seen_ranks = set()
    pattern = re.compile(
        r'<td class="rank">\s*(\d+)\s*</td>.*?'
        r'<td class="player"><a[^>]*>(.*?)</a></td>.*?'
        r'<td class="teamposition">(.*?)</td>.*?'
        r'<td class="school">(.*?)</td>',
        re.S,
    )
    for rk_s, raw_name, raw_pos, raw_school in pattern.findall(html):
        rk = int(rk_s)
        if rk < 1 or rk > 60 or rk in seen_ranks:
            continue
        seen_ranks.add(rk)
        name = _strip_tags(raw_name)
        if name:
            out.append({
                "rank": rk,
                "name": name,
                "school": _strip_tags(raw_school),
                "pos": _strip_tags(raw_pos),
            })
    return out


def parse_cbssports(html: str) -> list[dict]:
    """Parse CBS Sports NBA Draft Prospect Rankings (top 60)."""
    out = []
    seen_ranks = set()
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        if "cell-rank" not in tr or "PlayerName" not in tr:
            continue
        m_rk = re.search(r"cell-rank[^>]*>\s*(\d+)\s*<", tr)
        m_nm = re.search(r"PlayerName[^>]*>\s*(?:<a[^>]*>)?([^<]+)", tr, re.S)
        if not (m_rk and m_nm):
            continue
        rk = int(m_rk.group(1))
        if rk < 1 or rk > 60 or rk in seen_ranks:
            continue
        name = _strip_tags(m_nm.group(1))
        m_sc = re.search(r"cell-school[^>]*>(.*?)</td>", tr, re.S)
        school = _strip_tags(m_sc.group(1)) if m_sc else ""
        if name:
            seen_ranks.add(rk)
            out.append({"rank": rk, "name": name, "school": school, "pos": ""})
    return out


def parse_nbadraftapp(html: str) -> list[dict]:
    """Parse NBADraft.app Consensus Board (top 60)."""
    out = []
    seen_ranks = set()
    row_re = re.compile(
        r'<tr[^>]*class="[^"]*cb-row[^"]*"[^>]*>(.*?)</tr>',
        re.S,
    )
    for row_html in row_re.findall(html):
        m_rk = re.search(r"consensus-hero__td--rank[^>]*>\s*(\d+)\s*<", row_html)
        if not m_rk:
            continue
        rk = int(m_rk.group(1))
        if rk < 1 or rk > 60 or rk in seen_ranks:
            continue
        m_name = re.search(r"consensus-hero__player-name[^>]*>(.*?)</(?:a|span|div)>", row_html, re.S)
        if not m_name:
            m_name = re.search(r'<a[^>]*href="/players/[^"]*"[^>]*>(.*?)</a>', row_html, re.S)
        if not m_name:
            continue
        name = _strip_tags(m_name.group(1))
        m_school = re.search(r"consensus-hero__td--school[^>]*>(.*?)</td>", row_html, re.S)
        school = _strip_tags(m_school.group(1)) if m_school else ""
        if name:
            seen_ranks.add(rk)
            out.append({"rank": rk, "name": name, "school": school, "pos": ""})
    return out


PARSERS = {
    "tankathon": parse_tankathon,
    "nbadraftnet": parse_nbadraftnet,
    "cbssports": parse_cbssports,
    "nbadraftapp": parse_nbadraftapp,
}


def classify_tier(consensus_rank: int) -> tuple[str, str]:
    """Return (tier_code, tier_label) from consensus projected pick rank."""
    if consensus_rank <= 5:
        return "top5", "Top Pick"
    if consensus_rank <= 14:
        return "lottery", "Lottery"
    if consensus_rank <= 30:
        return "first", "1st Round"
    if consensus_rank <= 60:
        return "second", "2nd Round"
    return "watch", "2nd Rd Watch"


def build_draft_consensus(draft_year: int | None = None, save: bool = True) -> dict:
    """Fetch all configured draft sites, aggregate consensus projections, and save JSON."""
    today = datetime.date.today()
    if draft_year is None:
        draft_year = today.year + 1 if today.month >= 7 else today.year

    active_sources = []
    # key = normalized player name -> aggregate bucket
    agg: dict[str, dict] = {}

    for src in SOURCES:
        sid = src["id"]
        try:
            raw_html = _fetch_html(src["url"])
            picks = PARSERS[sid](raw_html)
            if len(picks) < 15:
                print(f"  [nba_draft] {src['name']}: only {len(picks)} picks parsed, skipping")
                continue
            active_sources.append({"id": sid, "name": src["name"], "url": src["url"], "count": len(picks)})
            for item in picks:
                key = normalize_player_name(item["name"])
                if not key:
                    continue
                bucket = agg.get(key)
                if bucket is None:
                    bucket = {
                        "key": key,
                        "name": item["name"],
                        "school": item.get("school", ""),
                        "pos": item.get("pos", ""),
                        "ranks": {},
                    }
                    agg[key] = bucket
                # Prefer Tankathon / CBS cleaner name & school formatting if available
                if sid == "tankathon" or not bucket["school"]:
                    if item.get("school"):
                        bucket["school"] = item["school"]
                if sid == "tankathon" or not bucket["pos"]:
                    if item.get("pos"):
                        bucket["pos"] = item["pos"]
                if sid not in bucket["ranks"]:
                    bucket["ranks"][sid] = item["rank"]
        except Exception as exc:
            print(f"  [nba_draft] {src['name']} fetch failed: {exc}")

    # Graceful fallback: if fewer than 2 sources succeeded, preserve existing committed snapshot
    if len(active_sources) < 2:
        if OUTPUT_PATH.exists():
            print(f"  [nba_draft] Only {len(active_sources)} source(s) live; keeping existing {OUTPUT_PATH.name}")
            return json.loads(OUTPUT_PATH.read_text(encoding="utf-8"))
        return {"draft_year": draft_year, "updated_at": "", "sources": [], "prospects": []}

    n_src = len(active_sources)
    unranked_penalty = 66.0

    prospects = []
    for bucket in agg.values():
        rvals = list(bucket["ranks"].values())
        n_hit = len(rvals)
        avg_rank = sum(rvals) / n_hit
        # Penalized score ensures consensus multi-site prospects rank above 1-site outliers
        score = (sum(rvals) + (n_src - n_hit) * unranked_penalty) / n_src
        prospects.append({
            "key": bucket["key"],
            "name": bucket["name"],
            "school": bucket["school"],
            "pos": bucket["pos"],
            "avg_rank": round(avg_rank, 1),
            "high": min(rvals),
            "low": max(rvals),
            "num_sources": n_hit,
            "ranks": bucket["ranks"],
            "_score": score,
        })

    prospects.sort(key=lambda x: (x["_score"], x["avg_rank"], -x["num_sources"], x["name"]))

    out_list = []
    for idx, p in enumerate(prospects, 1):
        # Include top 60 consensus picks plus any prospect ranked top-45 on at least 1 site (up to 75)
        if idx > 60 and not (p["num_sources"] >= 2 or p["high"] <= 45):
            continue
        if idx > 75:
            break
        tier_code, tier_label = classify_tier(idx)
        out_list.append({
            "rank": idx,
            "tier": tier_code,
            "tier_label": tier_label,
            "key": p["key"],
            "name": p["name"],
            "school": p["school"],
            "pos": p["pos"],
            "avg_rank": p["avg_rank"],
            "high": p["high"],
            "low": p["low"],
            "num_sources": p["num_sources"],
            "ranks": p["ranks"],
        })

    payload = {
        "draft_year": draft_year,
        "updated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sources": active_sources,
        "prospects": out_list,
    }
    if save:
        OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(
            f"Saved {OUTPUT_PATH}: {len(out_list)} consensus prospects for {draft_year} NBA Draft "
            f"from {len(active_sources)} sources ({', '.join(s['name'] for s in active_sources)})"
        )
    return payload


if __name__ == "__main__":
    build_draft_consensus()
