/* Seven Overtimes — Modern Static Analytics App (2008–Present) */
(function () {
  "use strict";

  const LEAGUE = (document.documentElement.dataset.league === "women" || /\/women(\/|$)/.test(window.location.pathname)) ? "women" : "men";
  const IS_WOMEN = LEAGUE === "women";
  const REG_PERIODS = IS_WOMEN ? 4 : 2;
  const ESPN_SPORT_SLUG = IS_WOMEN ? "womens-college-basketball" : "mens-college-basketball";
  const ASSET_PREFIX = IS_WOMEN ? "../" : "";

  const POWER_CONFS = new Set(["ACC", "Big XII", "Big East", "Big Ten", "SEC", "Pac-12"]);

  // Feature flags: flip to `true` in February/March to show these pages in top navigation.
  // (Pages can also be previewed anytime via #tourney and #bracketology.)
  const FEATURES = {
    tourneyCentral: false,
    bracketology: false,
  };

  const state = {
    manifest: null,
    daily: null,
    seasonCache: new Map(), // season -> full season JSON
    modelCache: {},         // wp_no_group, wp_matchup_group, prediction_model
    schoolMeta: null,       // data/school_metadata.json
    tourneyHistory: null,   // data/tourney_history.json
    coachHistory: null,     // data/coach_history.json
    coachingTrees: null,    // data/coaching_trees.json
    venuesIndex: null,      // data/venues_index.json
    venuesById: null,       // Map(vid -> venue entry)
    venuesByName: null,     // Map(lower name/alias -> venue entry)
    hcaAnalysis: null,      // data/hca_analysis.json
    nbaDraft: null,         // data/nba_mock_draft.json (Men's current season)
    currentSeason: null,
    charts: [],             // active Chart.js instances to clean up on navigation
    rankFilter: { search: "", conf: "", pill: "all", sortKey: "rank", sortDir: "asc", mobileFull: false },
    statsFilter: { search: "", conf: "", view: "all", sortKey: "off_eff", sortDir: "desc" },
    playerFilter: { search: "", confs: [], yr: "", confOnly: false, draftOnly: false, sortKey: "rank", sortDir: "asc" },
    confSort: { sortKey: "rank", sortDir: "asc" },
    toolTab: "simulator",
    nearMe: (() => {
      try {
        const saved = JSON.parse(sessionStorage.getItem("so_near_me") || "null");
        if (saved && typeof saved.lat === "number" && typeof saved.lon === "number") {
          return {
            lat: saved.lat,
            lon: saved.lon,
            label: saved.label || "your location",
            radius: saved.radius != null ? Number(saved.radius) : 100,
            source: saved.source || "saved",
          };
        }
      } catch {}
      return { lat: null, lon: null, label: "", radius: 100, source: "" };
    })(),
  };

  const $ = (sel, root = document) => root.querySelector(sel);
  const esc = (s) =>
    String(s != null ? s : "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  const fmtPct = (v, digits = 1) => (v == null || isNaN(v) ? "—" : (v * 100).toFixed(digits) + "%");
  const fmtDec = (v, digits = 3) => (v == null || isNaN(v) ? "—" : Number(v).toFixed(digits));
  const fmtSigned = (v, digits = 2) => {
    if (v == null || isNaN(v)) return "—";
    const n = Number(v);
    return (n > 0 ? "+" : "") + n.toFixed(digits);
  };
  const fmtDateShort = (iso) => {
    if (!iso) return "";
    const parts = iso.split("-");
    return parts.length === 3 ? `${Number(parts[1])}/${Number(parts[2])}/${parts[0].slice(2)}` : iso;
  };
  const fmtUpdated = (iso) => {
    if (!iso) return "Updated recently";
    try {
      const d = new Date(iso);
      return "Updated " + d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
    } catch {
      return "Updated " + iso.slice(0, 10);
    }
  };
  function getSeasonSpan() {
    const seasons = (state.manifest && state.manifest.seasons) || [state.currentSeason];
    const minS = Math.min(...seasons);
    const maxS = Math.max(...seasons);
    return minS === maxS ? `${maxS - 1}–${String(maxS).slice(-2)}` : `${minS}–${maxS}`;
  }
  function getSeasonCountText() {
    const n = ((state.manifest && state.manifest.seasons) || []).length || 1;
    return n === 1 ? "Current Season" : `All ${n} Seasons`;
  }
  function normalizeMascotFamily(raw) {
    let s = String(raw || "").trim();
    if (!s) return "";
    // Group "Lady Tigers" -> "Tigers", "Lady Bulldogs" -> "Bulldogs", etc. while keeping display mascot intact
    if (/^lady\s+/i.test(s) && s.length > 5) {
      const stripped = s.replace(/^lady\s+/i, "").trim();
      if (stripped.toLowerCase() !== "griz" && stripped.toLowerCase() !== "vols") s = stripped;
    }
    return s;
  }
  function mascotLink(mascotRaw, label) {
    const fam = normalizeMascotFamily(mascotRaw);
    if (!fam) return esc(label || mascotRaw || "");
    return `<a href="#mascot/${encodeURIComponent(fam)}" title="View all ${esc(fam)} rankings &amp; matchup history">${esc(label || mascotRaw)}</a>`;
  }

  function destroyCharts() {
    while (state.charts.length) {
      try { state.charts.pop().destroy(); } catch {}
    }
  }

  async function fetchJson(url) {
    const res = await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status} loading ${url}`);
    return res.json();
  }

  async function getSeason(season) {
    const s = Number(season);
    if (state.seasonCache.has(s)) return state.seasonCache.get(s);
    const data = await fetchJson(`data/seasons/${s}.json`);
    state.seasonCache.set(s, data);
    return data;
  }

  async function getModel(name) {
    if (state.modelCache[name]) return state.modelCache[name];
    const data = await fetchJson(`data/model/${name}.json`);
    state.modelCache[name] = data;
    return data;
  }

  async function getSchoolMeta() {
    if (state.schoolMeta) return state.schoolMeta;
    state.schoolMeta = await fetchJson("data/school_metadata.json").catch(() => ({}));
    return state.schoolMeta;
  }

  async function getTourneyHistory() {
    if (state.tourneyHistory) return state.tourneyHistory;
    state.tourneyHistory = await fetchJson("data/tourney_history.json").catch(() => ({}));
    return state.tourneyHistory;
  }

  async function getCoachHistory() {
    if (state.coachHistory) return state.coachHistory;
    state.coachHistory = await fetchJson("data/coach_history.json").catch(() => ({}));
    return state.coachHistory;
  }

  async function getCoachingTrees() {
    if (state.coachingTrees) return state.coachingTrees;
    state.coachingTrees = await fetchJson("data/coaching_trees.json").catch(() => ({}));
    return state.coachingTrees;
  }

  async function getVenuesIndex() {
    if (state.venuesIndex) return state.venuesIndex;
    const list = await fetchJson("data/venues_index.json").catch(() => ([]));
    state.venuesIndex = Array.isArray(list) ? list : [];
    state.venuesById = new Map();
    state.venuesByName = new Map();
    for (const v of state.venuesIndex) {
      if (v.id) state.venuesById.set(String(v.id).toLowerCase(), v);
      if (v.venue) {
        const vl = v.venue.toLowerCase();
        if (!state.venuesByName.has(vl)) state.venuesByName.set(vl, v);
      }
      for (const al of v.aliases || []) {
        const alLow = String(al).toLowerCase();
        if (alLow && !state.venuesByName.has(alLow)) state.venuesByName.set(alLow, v);
      }
    }
    return state.venuesIndex;
  }

  async function getHcaAnalysis() {
    if (state.hcaAnalysis) return state.hcaAnalysis;
    state.hcaAnalysis = await fetchJson("data/hca_analysis.json").catch(() => null);
    return state.hcaAnalysis;
  }

  async function getNbaMockDraft() {
    if (IS_WOMEN) return null;
    if (state.nbaDraft !== null) return state.nbaDraft;
    state.nbaDraft = await fetchJson("data/nba_mock_draft.json").catch(() => ({ draft_year: null, sources: [], prospects: [], by_pid: {}, by_team_name: {} }));
    return state.nbaDraft;
  }

  function normPlayerKeyJS(name) {
    return String(name || "")
      .normalize("NFKD")
      .replace(/[\u0300-\u036f]/g, "")
      .replace(/['’.]/g, "")
      .replace(/-/g, " ")
      .replace(/\b(jr|sr|ii|iii|iv|v)\b/gi, "")
      .replace(/[^a-z0-9 ]+/gi, " ")
      .toLowerCase()
      .replace(/\s+/g, " ")
      .trim();
  }

  function getPlayerDraftInfo(p, season, draftData, teamIdOverride = null) {
    if (IS_WOMEN || !draftData || !draftData.draft_year) return null;
    if (Number(season) !== Number(draftData.draft_year)) return null;
    const byPid = draftData.by_pid || {};
    if (p.pid != null && byPid[String(p.pid)]) return byPid[String(p.pid)];
    const byTN = draftData.by_team_name || {};
    const tid = teamIdOverride != null ? teamIdOverride : p.team_id;
    if (tid != null && p.name) {
      const k = `${tid}|${normPlayerKeyJS(p.name)}`;
      if (byTN[k]) return byTN[k];
    }
    return null;
  }

  function formatDraftTooltip(info, draftData) {
    if (!info) return "";
    const srcNameById = {};
    for (const s of (draftData && draftData.sources) || []) srcNameById[s.id] = s.name;
    const rankParts = Object.entries(info.ranks || {}).map(([sid, rk]) => `${srcNameById[sid] || sid} #${rk}`);
    const rangeStr = info.high === info.low ? `#${info.high}` : `#${info.high}–#${info.low}`;
    const yr = (draftData && draftData.draft_year) ? `${draftData.draft_year} ` : "";
    return `${yr}NBA Mock Draft Consensus #${info.rank} (${info.tier_label} · Avg ${info.avg_rank}, Range ${rangeStr})${rankParts.length ? " — " + rankParts.join(", ") : ""}`;
  }

  function nbaDraftBadge(info, draftData, compact = false) {
    if (!info) return "";
    const clsMap = {
      top5: "badge-draft-top5",
      lottery: "badge-draft-lottery",
      first: "badge-draft-first",
      second: "badge-draft-second",
      watch: "badge-draft-watch",
    };
    const cls = clsMap[info.tier] || "badge-draft-watch";
    const tip = formatDraftTooltip(info, draftData);
    let label = info.tier_label;
    if (info.tier === "top5") label = compact ? `Top Pick #${info.rank}` : `Top Pick · #${info.rank}`;
    else if (info.tier === "lottery") label = compact ? `Lottery #${info.rank}` : `Lottery · #${info.rank}`;
    else if (info.tier === "first") label = compact ? `1st Rd #${info.rank}` : `1st Rd · #${info.rank}`;
    else if (info.tier === "second") label = compact ? `2nd Rd #${info.rank}` : `2nd Rd · #${info.rank}`;
    else label = "2nd Rd Watch";
    return `<span class="badge ${cls}" title="${esc(tip)}">${esc(label)}</span>`;
  }

  function playerLink(name, pid, teamId, season) {
    const tPart = teamId != null ? encodeURIComponent(String(teamId)) : "0";
    const pPart = pid != null ? encodeURIComponent(String(pid)) : encodeURIComponent(String(name || ""));
    return `<a href="#player/${season}/${tPart}/${pPart}" class="player-link"><strong>${esc(name)}</strong></a>`;
  }

  function normYrCode(v) {
    const s = String(v || "").trim().toUpperCase();
    if (s === "FR" || s === "FRESHMAN") return "FR";
    if (s === "SO" || s === "SOPHOMORE") return "SO";
    if (s === "JR" || s === "JUNIOR") return "JR";
    if (s === "SR" || s === "SENIOR" || s === "GR" || s === "GRAD") return "SR";
    return s;
  }

  const VENUE_ALIASES_JS = {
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
    "sprint center": "T-Mobile Center",
    "scottrade center": "Enterprise Center",
    "toyota center (houston)": "Toyota Center",
  };

  function normalizeVenueName(raw) {
    if (!raw) return "";
    let s = String(raw).replace(/&amp;/g, "&").trim();
    s = s.replace(/\s*\([^()]*,\s*[A-Z]{2}\)\s*$/, "").trim();
    if (s.indexOf(",") !== -1) s = s.split(",")[0].trim();
    return VENUE_ALIASES_JS[s.toLowerCase()] || s;
  }

  function venueLink(rawLoc, labelOverride, vid) {
    if (!rawLoc && !vid) return "—";
    const canon = normalizeVenueName(rawLoc || "");
    const resolved =
      (vid && state.venuesById && state.venuesById.get(String(vid).toLowerCase())) ||
      (canon && state.venuesByName && state.venuesByName.get(canon.toLowerCase())) ||
      null;
    const targetKey = vid || (resolved && resolved.id) || canon;
    const tipName = (resolved && resolved.venue) || canon || rawLoc || targetKey;
    if (!targetKey) return esc(labelOverride || rawLoc || "—");
    return `<a href="#venue/${encodeURIComponent(targetKey)}" title="View all-time game history at ${esc(tipName)}">${esc(labelOverride || rawLoc || tipName)}</a>`;
  }

  function coachLink(name) {
    if (!name) return "—";
    return `<a href="#coach/${encodeURIComponent(name)}" title="View coaching history & tree for ${esc(name)}"><strong>${esc(name)}</strong></a>`;
  }

  function teamLink(teamName, teamId, season, logo) {
    const img = logo ? `<img class="team-logo" src="${esc(logo)}" alt="" loading="lazy" onerror="this.style.display='none'">` : "";
    const idParam = teamId || encodeURIComponent(teamName);
    return `<a class="team-cell" href="#team/${season}/${idParam}">${img}<span>${esc(teamName)}</span></a>`;
  }

  function confLink(confName, season) {
    return `<a href="#conference/${season}/${encodeURIComponent(confName)}">${esc(confName)}</a>`;
  }

  function luckBadge(v) {
    if (v == null || isNaN(v)) return "—";
    const cls = v >= 0.75 ? "badge-pos" : v <= -0.75 ? "badge-neg" : "badge-neu";
    return `<span class="badge ${cls}">${fmtSigned(v, 2)}</span>`;
  }

  function wpBar(wp) {
    if (wp == null || isNaN(wp)) return "—";
    const pct = Math.max(0, Math.min(100, wp * 100));
    return `<div class="wp-bar-wrap">
      <div class="wp-bar"><div class="wp-bar-fill" style="width:${pct.toFixed(1)}%"></div></div>
      <span>${pct.toFixed(1)}%</span>
    </div>`;
  }

  function sortItems(items, key, dir) {
    const mult = dir === "asc" ? 1 : -1;
    return [...items].sort((a, b) => {
      const va = a[key];
      const vb = b[key];
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      if (typeof va === "string" && typeof vb === "string") return mult * va.localeCompare(vb);
      return mult * (Number(va) - Number(vb));
    });
  }

  function setActiveNav(route) {
    document.querySelectorAll("#main-nav .nav-link").forEach((el) => {
      const r = el.dataset.route;
      el.classList.toggle("active", r === route || (route === "team" && r === "rankings") || (route === "conference" && r === "conferences") || (route === "game" && r === "today"));
    });
  }

  // ==================== VIEWS ====================

  async function renderRankings() {
    setActiveNav("rankings");
    const app = $("#app");
    const season = state.currentSeason;
    const data = await getSeason(season);
    const teams = data.teams || [];

    const top1 = teams[0];
    const bestSos = [...teams].sort((a, b) => a.sos_rank - b.sos_rank)[0];
    const luckiest = [...teams].sort((a, b) => b.luck - a.luck)[0];
    const unluckiest = [...teams].sort((a, b) => a.luck - b.luck)[0];
    const confs = [...new Set(teams.map((t) => t.conf).filter(Boolean))].sort();

    app.innerHTML = `
      <div class="rankings-layout">
        <div class="kpi-grid rankings-kpi">
          ${top1
            ? `<a class="card kpi-card kpi-card-link" href="#team/${season}/${top1.team_id}">
                 <div class="kpi-label">#1 Overall (${season - 1}-${String(season).slice(-2)})</div>
                 <div class="kpi-value">${esc(top1.team)}</div>
                 <div class="kpi-sub">Rating ${fmtDec(top1.rating, 4)} · (${top1.w}-${top1.l})</div>
               </a>`
            : `<div class="card kpi-card"><div class="kpi-label">#1 Overall</div><div class="kpi-value">—</div></div>`}
          ${bestSos
            ? `<a class="card kpi-card kpi-card-link" href="#team/${season}/${bestSos.team_id}">
                 <div class="kpi-label">Toughest Schedule (#1 SOS)</div>
                 <div class="kpi-value">${esc(bestSos.team)}</div>
                 <div class="kpi-sub">SOS ${fmtDec(bestSos.sos, 4)} · Rank #${bestSos.rank}</div>
               </a>`
            : `<div class="card kpi-card"><div class="kpi-label">Toughest Schedule (#1 SOS)</div><div class="kpi-value">—</div></div>`}
          ${luckiest
            ? `<a class="card kpi-card kpi-card-link" href="#team/${season}/${luckiest.team_id}">
                 <div class="kpi-label">Luckiest Team</div>
                 <div class="kpi-value">${esc(luckiest.team)}</div>
                 <div class="kpi-sub">${fmtSigned(luckiest.luck, 2)} wins vs Cume WP</div>
               </a>`
            : `<div class="card kpi-card"><div class="kpi-label">Luckiest Team</div><div class="kpi-value">—</div></div>`}
          ${unluckiest
            ? `<a class="card kpi-card kpi-card-link" href="#team/${season}/${unluckiest.team_id}">
                 <div class="kpi-label">Unluckiest Team</div>
                 <div class="kpi-value">${esc(unluckiest.team)}</div>
                 <div class="kpi-sub">${fmtSigned(unluckiest.luck, 2)} wins vs Cume WP</div>
               </a>`
            : `<div class="card kpi-card"><div class="kpi-label">Unluckiest Team</div><div class="kpi-value">—</div></div>`}
          <div class="card kpi-card">
            <div class="kpi-label">Season Coverage</div>
            <div class="kpi-value">${(data.game_count || 0).toLocaleString()}</div>
            <div class="kpi-sub">${teams.length} D1 teams · ${data.algo_version === "v3_logit_ridge_cume_wp" ? "v3 Logit-Ridge CumeWP" : "Complete Archive"}</div>
          </div>
        </div>

        <div class="rankings-main">
          <div class="toolbar rk-toolbar">
            <div class="toolbar-group rk-search-row">
              <input id="rk-search" class="input" type="search" placeholder="Search team or conf..." value="${esc(state.rankFilter.search)}" />
              <select id="rk-conf" class="select">
                <option value="">All Confs (${confs.length})</option>
                ${confs.map((c) => `<option value="${esc(c)}" ${state.rankFilter.conf === c ? "selected" : ""}>${esc(c)}</option>`).join("")}
              </select>
              <button id="rk-mobile-full" class="pill-btn mobile-only ${state.rankFilter.mobileFull ? "active" : ""}" type="button">${state.rankFilter.mobileFull ? "Compact" : "Full Stats"}</button>
            </div>
            <div class="toolbar-group rk-pills-row">
              ${[
                ["all", "All D1"],
                ["top25", "Top 25"],
                ["power", "Power Confs"],
                ["undefeated", "Undefeated"],
                ["unlucky", "Unluckiest"],
                ["lucky", "Luckiest"],
              ]
                .map(([id, lbl]) => `<button class="pill-btn ${state.rankFilter.pill === id ? "active" : ""}" data-pill="${id}">${lbl}</button>`)
                .join("")}
              <a class="btn btn-secondary mobile-hide-btn" href="data.csv" download>CSV</a>
            </div>
          </div>

          <div class="table-wrap">
            <table class="data-table ${state.rankFilter.mobileFull ? "" : "rk-mobile-compact"}" id="rankings-table">
              <thead>
                <tr>
                  <th data-sort="rank">Rk</th>
                  <th data-sort="team">Team</th>
                  <th data-sort="conf" class="m-hide">Conf</th>
                  <th data-sort="w" class="num m-hide">W-L</th>
                  <th data-sort="cw" class="num m-hide">Conf</th>
                  <th data-sort="rating" class="num m-hide">Rating</th>
                  <th data-sort="avg_wp" class="num"><span class="d-only">Avg Win Prob</span><span class="m-only">Avg. Win Prob</span></th>
                  <th data-sort="sos" class="num m-hide">SOS</th>
                  <th data-sort="pace" class="num m-hide">Pace</th>
                  <th data-sort="luck" class="num m-hide">Luck</th>
                  <th data-sort="efg" class="num m-hide">eFG%</th>
                  <th data-sort="off_eff" class="num m-hide">Off Eff</th>
                </tr>
              </thead>
              <tbody id="rankings-tbody"></tbody>
            </table>
          </div>
        </div>
      </div>
    `;

    function drawRows() {
      const f = state.rankFilter;
      const q = f.search.trim().toLowerCase();
      let list = teams.filter((t) => {
        if (q && !t.team.toLowerCase().includes(q) && !t.conf.toLowerCase().includes(q)) return false;
        if (f.conf && t.conf !== f.conf) return false;
        if (f.pill === "top25" && t.rank > 25) return false;
        if (f.pill === "power" && !POWER_CONFS.has(t.conf)) return false;
        if (f.pill === "undefeated" && !(t.w >= 1 && t.l === 0)) return false;
        return true;
      });
      if (f.pill === "unlucky") list = sortItems(list, "luck", "asc").slice(0, 40);
      else if (f.pill === "lucky") list = sortItems(list, "luck", "desc").slice(0, 40);
      else list = sortItems(list, f.sortKey, f.sortDir);

      document.querySelectorAll("#rankings-table thead th").forEach((th) => {
        th.classList.remove("sort-asc", "sort-desc");
        if (th.dataset.sort === f.sortKey) th.classList.add(f.sortDir === "asc" ? "sort-asc" : "sort-desc");
      });

      const tbody = $("#rankings-tbody");
      if (!list.length) {
        tbody.innerHTML = `<tr><td colspan="12" class="empty-state">No teams match your current filter.</td></tr>`;
        return;
      }
      tbody.innerHTML = list
        .map(
          (t) => `<tr>
            <td class="rank-num">${t.rank}</td>
            <td>
              <div class="rk-team-wrap">
                ${teamLink(t.team, t.team_id, season, t.logo)}
                <div class="rk-mobile-sub">${t.w}-${t.l} · ${esc(t.conf)}</div>
              </div>
            </td>
            <td class="m-hide">${confLink(t.conf, season)}</td>
            <td class="num m-hide">${t.w}-${t.l}</td>
            <td class="num m-hide">${t.cw}-${t.cl}</td>
            <td class="num m-hide"><strong>${fmtDec(t.rating, 4)}</strong></td>
            <td class="num"><span class="d-only">${fmtPct(t.avg_wp, 1)}<span class="sub-rank">${t.avg_wp_rank || ""}</span></span><span class="m-only"><strong>${fmtPct(t.avg_wp, 1)}</strong></span></td>
            <td class="num m-hide">${fmtDec(t.sos, 3)}<span class="sub-rank">${t.sos_rank || ""}</span></td>
            <td class="num m-hide">${fmtDec(t.pace, 1)}<span class="sub-rank">${t.pace_rank || ""}</span></td>
            <td class="num m-hide">${luckBadge(t.luck)}<span class="sub-rank">${t.luck_rank || ""}</span></td>
            <td class="num m-hide">${t.efg ? fmtPct(t.efg, 1) : "—"}</td>
            <td class="num m-hide">${t.off_eff ? fmtDec(t.off_eff, 1) : "—"}</td>
          </tr>`
        )
        .join("");
    }

    $("#rk-mobile-full").addEventListener("click", () => {
      state.rankFilter.mobileFull = !state.rankFilter.mobileFull;
      $("#rankings-table").classList.toggle("rk-mobile-compact", !state.rankFilter.mobileFull);
      $("#rk-mobile-full").classList.toggle("active", state.rankFilter.mobileFull);
      $("#rk-mobile-full").textContent = state.rankFilter.mobileFull ? "Compact" : "Full Stats";
    });

    $("#rk-search").addEventListener("input", (e) => {
      state.rankFilter.search = e.target.value;
      drawRows();
    });
    $("#rk-conf").addEventListener("change", (e) => {
      state.rankFilter.conf = e.target.value;
      drawRows();
    });
    document.querySelectorAll("[data-pill]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.rankFilter.pill = btn.dataset.pill;
        document.querySelectorAll("[data-pill]").forEach((b) => b.classList.toggle("active", b === btn));
        drawRows();
      });
    });
    document.querySelectorAll("#rankings-table thead th[data-sort]").forEach((th) => {
      th.addEventListener("click", () => {
        const key = th.dataset.sort;
        if (state.rankFilter.sortKey === key) {
          state.rankFilter.sortDir = state.rankFilter.sortDir === "asc" ? "desc" : "asc";
        } else {
          state.rankFilter.sortKey = key;
          state.rankFilter.sortDir = key === "rank" || key === "team" || key === "conf" ? "asc" : "desc";
        }
        if (state.rankFilter.pill === "lucky" || state.rankFilter.pill === "unlucky") state.rankFilter.pill = "all";
        drawRows();
      });
    });

    drawRows();
  }

  function haversineMiles(lat1, lon1, lat2, lon2) {
    const r = 3958.7613;
    const toRad = (deg) => (deg * Math.PI) / 180;
    const p1 = toRad(lat1);
    const p2 = toRad(lat2);
    const dp = toRad(lat2 - lat1);
    const dl = toRad(lon2 - lon1);
    const a = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
    return 2 * r * Math.asin(Math.min(1, Math.sqrt(a)));
  }

  function fmtDistance(mi) {
    if (mi == null || isNaN(mi)) return "";
    return mi < 10 ? `${mi.toFixed(1)} mi` : `${Math.round(mi).toLocaleString()} mi`;
  }

  function saveNearMeState() {
    try {
      if (state.nearMe.lat != null && state.nearMe.lon != null) {
        sessionStorage.setItem("so_near_me", JSON.stringify(state.nearMe));
      }
    } catch {}
  }

  function getGameCoords(g, schoolMeta) {
    if (g.lat != null && g.lon != null) return [Number(g.lat), Number(g.lon)];
    const isNeut = Boolean(g.neutral || g.neut);
    if (!isNeut && schoolMeta && g.home_id != null) {
      const sm = schoolMeta[String(g.home_id)];
      if (sm && sm.lat != null && sm.lon != null) return [Number(sm.lat), Number(sm.lon)];
    }
    return null;
  }

  async function lookupManualLocation(rawQuery, schoolMeta) {
    const q = String(rawQuery || "").trim();
    if (!q) return null;

    // 1. Fast path for 5-digit US ZIP codes via Zippopotam.us
    if (/^\d{5}$/.test(q)) {
      try {
        const res = await fetch(`https://api.zippopotam.us/us/${q}`);
        if (res.ok) {
          const data = await res.json();
          const place = data.places && data.places[0];
          if (place && place.latitude && place.longitude) {
            const pName = place["place name"] || "";
            const stAbbr = place["state abbreviation"] || "";
            return {
              lat: Number(place.latitude),
              lon: Number(place.longitude),
              label: pName && stAbbr ? `${pName}, ${stAbbr} (${q})` : q,
            };
          }
        }
      } catch {}
    }

    // 2. General City, State / place lookup via OpenStreetMap Nominatim
    try {
      const url = `https://nominatim.openstreetmap.org/search?format=json&limit=1&countrycodes=us,ca&q=${encodeURIComponent(q)}`;
      const res = await fetch(url, { headers: { Accept: "application/json" } });
      if (res.ok) {
        const arr = await res.json();
        if (Array.isArray(arr) && arr.length && arr[0].lat && arr[0].lon) {
          const parts = String(arr[0].display_name || q).split(",").map((s) => s.trim()).filter(Boolean);
          const cleanLabel = parts.length >= 2 ? `${parts[0]}, ${parts[1]}` : (parts[0] || q);
          return {
            lat: Number(arr[0].lat),
            lon: Number(arr[0].lon),
            label: cleanLabel,
          };
        }
      }
    } catch {}

    // 3. Offline / local fallback against school_metadata.json (ZIP, City/State, or School name)
    if (schoolMeta) {
      const ql = q.toLowerCase();
      const entries = Object.values(schoolMeta);
      const match =
        entries.find((m) => m && m.lat != null && m.lon != null && String(m.zip || "").trim() === q) ||
        entries.find((m) => m && m.lat != null && m.lon != null && `${m.city || ""}, ${m.state || ""}`.toLowerCase() === ql) ||
        entries.find((m) => m && m.lat != null && m.lon != null && (m.city || "").toLowerCase() === ql) ||
        entries.find((m) => m && m.lat != null && m.lon != null && (m.school || "").toLowerCase() === ql) ||
        entries.find((m) => m && m.lat != null && m.lon != null && `${m.city || ""}, ${m.state || ""}`.toLowerCase().includes(ql));
      if (match) {
        return {
          lat: Number(match.lat),
          lon: Number(match.lon),
          label: match.city && match.state ? `${match.city}, ${match.state}` : (match.school || q),
        };
      }
    }
    return null;
  }

  function renderGameCardUpcoming(g, season, distMiles = null) {
    const isLive = g.status === "in";
    const favHome = g.home_wp >= 0.5;
    const favName = favHome ? g.home : g.away;
    const favProb = favHome ? g.home_wp : 1 - g.home_wp;
    const spread = Math.abs(g.pred_margin).toFixed(1);
    const timeStr = g.status_detail || (g.start_utc ? new Date(g.start_utc).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : "");
    const metaTags = `${g.neutral ? "Neutral" : ""}${g.conf_game ? (g.neutral ? " · Conf" : "Conf") : ""}`;
    const distBadge = distMiles != null ? `<span class="badge badge-dist" title="Straight-line distance to venue">${fmtDistance(distMiles)}</span>` : "";

    return `<div class="game-card">
      <div class="game-card-head">
        <span>${isLive ? `<span class="badge badge-live">LIVE</span> ` : ""}${esc(timeStr)}${g.tv ? ` · ${esc(g.tv)}` : ""}</span>
        <span class="game-card-head-right">${distBadge}${metaTags ? `<span>${metaTags}</span>` : ""}</span>
      </div>
      <div class="game-team-row">
        <div class="game-team-name">
          <span class="game-rank">${g.away_rank ? "#" + g.away_rank : ""}</span>
          <a href="#team/${season}/${g.away_id}">${esc(g.away)}</a>
          <span class="sub-rank">${esc(g.away_rec)}</span>
        </div>
        <div class="game-score">${isLive ? g.away_score : `<span class="sub-rank">Pred</span> ${g.pred_away}`}</div>
      </div>
      <div class="game-team-row">
        <div class="game-team-name">
          <span class="game-rank">${g.home_rank ? "#" + g.home_rank : ""}</span>
          <a href="#team/${season}/${g.home_id}">${esc(g.home)}</a>
          <span class="sub-rank">${esc(g.home_rec)}</span>
        </div>
        <div class="game-score">${isLive ? g.home_score : `<span class="sub-rank">Pred</span> ${g.pred_home}`}</div>
      </div>
      <div class="game-card-foot">
        <span><strong>${esc(favName)}</strong> -${spread} (${(favProb * 100).toFixed(0)}%)${g.location ? ` · ${venueLink(g.location, null, g.vid)}` : ""}</span>
        <span>${g.odds ? `Line: ${esc(g.odds)}` : ""}</span>
      </div>
    </div>`;
  }

  function renderGameCardFinal(g, season, distMiles = null) {
    const homeWon = g.hs > g.as;
    const hWp = g.h_wp != null ? g.h_wp : 0.5;
    const aWp = g.a_wp != null ? g.a_wp : 1 - hWp;
    const winWp = homeWon ? hWp : aWp;
    const upsetDeserved = winWp < 0.45;
    const distBadge = distMiles != null ? `<span class="badge badge-dist" title="Straight-line distance to venue">${fmtDistance(distMiles)}</span>` : "";
    return `<div class="game-card">
      <div class="game-card-head">
        <span>Final${g.ot ? (g.ot > 1 ? ` (${g.ot}OT)` : " (OT)") : ""}${g.neut ? " · Neutral" : ""}${g.conf ? " · Conf" : ""}</span>
        <span class="game-card-head-right">${distBadge}${upsetDeserved ? `<span class="badge badge-neg">Won w/ ${(winWp * 100).toFixed(0)}% Cume WP</span>` : `<span>Winner Cume WP: <strong>${(winWp * 100).toFixed(1)}%</strong></span>`}</span>
      </div>
      <div class="game-team-row">
        <div class="game-team-name">
          <span class="game-rank">${g.away_rank ? "#" + g.away_rank : ""}</span>
          <a href="#team/${season}/${g.away_id}">${esc(g.away)}</a>
          <span class="sub-rank">${(aWp * 100).toFixed(1)}% WP</span>
        </div>
        <div class="game-score ${!homeWon ? "winner" : ""}">${g.as}</div>
      </div>
      <div class="game-team-row">
        <div class="game-team-name">
          <span class="game-rank">${g.home_rank ? "#" + g.home_rank : ""}</span>
          <a href="#team/${season}/${g.home_id}">${esc(g.home)}</a>
          <span class="sub-rank">${(hWp * 100).toFixed(1)}% WP</span>
        </div>
        <div class="game-score ${homeWon ? "winner" : ""}">${g.hs}</div>
      </div>
      <div class="game-card-foot">
        <span>${g.loc ? venueLink(g.loc, null, g.vid) : ""}</span>
        ${g.chart ? `<a class="btn btn-secondary" style="padding:3px 9px;font-size:.75rem" href="#game/${g.id}">Win Prob Chart →</a>` : `<span>${g.pbp ? "PBP Scored" : "Margin Est."}</span>`}
      </div>
    </div>`;
  }

  async function renderToday() {
    setActiveNav("today");
    const app = $("#app");
    const d = state.daily;
    if (!d) {
      app.innerHTML = `<div class="empty-state">No daily schedule loaded yet.</div>`;
      return;
    }
    const s = d.season;
    const up = d.today_upcoming || [];
    const fin = d.today_final || [];
    const tmrw = d.tomorrow_upcoming || [];
    let activeMode = "all";
    let nearStatusMsg = "";
    let nearStatusError = false;
    let locating = false;

    app.innerHTML = `
      <div class="toolbar">
        <h2 class="section-title">Today's Games &amp; Predictions (${fmtDateShort(d.today_date)})</h2>
        <div class="toolbar-group">
          <button class="pill-btn active" data-tfilter="all">All (${up.length + fin.length})</button>
          <button class="pill-btn" data-tfilter="top25">Top 25 Involved</button>
          <button class="pill-btn" data-tfilter="close">Projected Close (&le;4 pts)</button>
          <button class="pill-btn pill-near" data-tfilter="near" id="near-me-btn">
            <svg class="pin-icon" viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path fill="currentColor" d="M8 1.5A4.5 4.5 0 0 0 3.5 6c0 3.1 4.5 8.5 4.5 8.5S12.5 9.1 12.5 6A4.5 4.5 0 0 0 8 1.5zm0 6.2a1.7 1.7 0 1 1 0-3.4 1.7 1.7 0 0 1 0 3.4z"/></svg>
            Games Near Me
          </button>
          <a class="btn btn-secondary" href="todays_games.csv" download>CSV</a>
        </div>
      </div>
      <div id="near-me-bar" class="card near-bar" style="display:none">
        <div class="near-bar-row">
          <div id="near-status" class="near-status"></div>
          <div class="near-controls">
            <select id="near-radius" class="select" aria-label="Search radius">
              <option value="25">Within 25 mi</option>
              <option value="50">Within 50 mi</option>
              <option value="100">Within 100 mi</option>
              <option value="250">Within 250 mi</option>
              <option value="500">Within 500 mi</option>
              <option value="0">All (Closest First)</option>
            </select>
            <form id="near-form" class="near-form">
              <input id="near-input" class="input" type="text" placeholder="ZIP or City, ST (e.g. 89101 or Durham, NC)" aria-label="Enter ZIP code or City and State" />
              <button class="btn btn-secondary" type="submit" id="near-go-btn">Set Location</button>
            </form>
            <button class="btn" type="button" id="near-gps-btn">Use My Location</button>
          </div>
        </div>
      </div>
      <div id="today-content"></div>
      <div id="tomorrow-section"></div>
    `;

    const nearBar = $("#near-me-bar");
    const nearStatus = $("#near-status");
    const nearRadiusSel = $("#near-radius");
    const nearInput = $("#near-input");
    const nearGpsBtn = $("#near-gps-btn");
    const nearGoBtn = $("#near-go-btn");
    nearRadiusSel.value = String(state.nearMe.radius);

    function annotateWithDist(list, schoolMeta) {
      const { lat, lon } = state.nearMe;
      if (lat == null || lon == null) return [];
      const out = [];
      for (const g of list) {
        const xy = getGameCoords(g, schoolMeta);
        if (!xy) continue;
        const dist = haversineMiles(lat, lon, xy[0], xy[1]);
        out.push({ g, dist });
      }
      out.sort((a, b) => a.dist - b.dist || ((a.g.home_rank || 400) + (a.g.away_rank || 400)) - ((b.g.home_rank || 400) + (b.g.away_rank || 400)));
      return out;
    }

    function updateNearBarStatus(todayCount, tmrwCount) {
      if (locating) {
        nearStatus.innerHTML = `<span class="near-status-text">Detecting your location...</span>`;
        return;
      }
      if (nearStatusMsg) {
        nearStatus.innerHTML = `<span class="${nearStatusError ? "near-status-err" : "near-status-text"}">${esc(nearStatusMsg)}</span>`;
        return;
      }
      if (state.nearMe.lat != null && state.nearMe.lon != null) {
        const rad = Number(state.nearMe.radius);
        const radTxt = rad > 0 ? `within ${rad} mi` : "sorted by distance";
        nearStatus.innerHTML = `<span class="near-status-text">Showing <strong>${todayCount}</strong> game${todayCount === 1 ? "" : "s"} today ${radTxt} of <strong>${esc(state.nearMe.label || "your location")}</strong>${tmrwCount != null ? ` · ${tmrwCount} tomorrow` : ""}</span>`;
      } else {
        nearStatus.innerHTML = `<span class="near-status-text">Click <strong>Use My Location</strong> or enter a ZIP code / City, State to find nearby games.</span>`;
      }
    }

    async function drawToday(mode) {
      activeMode = mode;
      nearBar.style.display = mode === "near" ? "" : "none";

      if (mode === "near") {
        // Ensure schoolMeta is available as a fallback if daily.json omits coords on any game
        const needsFallback = [...up, ...fin, ...tmrw].some((g) => g.lat == null || g.lon == null);
        const schoolMeta = needsFallback ? await getSchoolMeta() : state.schoolMeta;

        if (state.nearMe.lat == null || state.nearMe.lon == null) {
          updateNearBarStatus(0, null);
          $("#today-content").innerHTML = locating
            ? `<div class="card empty-state">Detecting your location to find nearby college basketball games...</div>`
            : `<div class="card empty-state">Share your browser location or enter a ZIP code / City, State above to see games near you.</div>`;
          $("#tomorrow-section").innerHTML = "";
          return;
        }

        const rad = Number(state.nearMe.radius);
        const allUpNear = annotateWithDist(up, schoolMeta);
        const allFinNear = annotateWithDist(fin, schoolMeta);
        const allTmrwNear = annotateWithDist(tmrw, schoolMeta);

        const filtUp = rad > 0 ? allUpNear.filter((x) => x.dist <= rad) : allUpNear;
        const filtFin = rad > 0 ? allFinNear.filter((x) => x.dist <= rad) : allFinNear;
        const filtTmrw = rad > 0 ? allTmrwNear.filter((x) => x.dist <= rad) : allTmrwNear;

        updateNearBarStatus(filtUp.length + filtFin.length, filtTmrw.length);

        let html = "";
        if (filtUp.length) {
          html += `<div class="games-grid">${filtUp.map((x) => renderGameCardUpcoming(x.g, s, x.dist)).join("")}</div>`;
        }
        if (filtFin.length) {
          html += `<h3 class="section-title" style="margin-top:22px">Completed Today Near You (${filtFin.length})</h3>
                   <div class="games-grid">${filtFin.map((x) => renderGameCardFinal(x.g, s, x.dist)).join("")}</div>`;
        }
        if (!html) {
          const allTodayNear = [...allUpNear, ...allFinNear].sort((a, b) => a.dist - b.dist);
          const closest = allTodayNear[0];
          const nextRad = rad > 0 && rad < 250 ? 250 : (rad > 0 && rad < 500 ? 500 : 0);
          html = `<div class="card empty-state">
            <div>No games within <strong>${rad} miles</strong> of <strong>${esc(state.nearMe.label || "your location")}</strong> on ${fmtDateShort(d.today_date)}.</div>
            ${
              closest
                ? `<div style="margin-top:8px;font-size:.86rem">Closest game today: <strong>${esc(closest.g.away)} at ${esc(closest.g.home)}</strong> (${fmtDistance(closest.dist)} away${closest.g.location || closest.g.loc ? ` · ${esc(closest.g.location || closest.g.loc)}` : ""})</div>`
                : ""
            }
            <div style="margin-top:14px;display:flex;gap:8px;justify-content:center;flex-wrap:wrap">
              ${nextRad > 0 ? `<button class="btn" type="button" data-expand-radius="${nextRad}">Expand to ${nextRad} mi</button>` : ""}
              <button class="btn btn-secondary" type="button" data-expand-radius="0">Show All Sorted by Distance</button>
            </div>
          </div>`;
        }
        $("#today-content").innerHTML = html;

        // Wire empty-state expand buttons if rendered
        document.querySelectorAll("[data-expand-radius]").forEach((eb) => {
          eb.addEventListener("click", () => {
            state.nearMe.radius = Number(eb.dataset.expandRadius);
            nearRadiusSel.value = String(state.nearMe.radius);
            saveNearMeState();
            drawToday("near");
          });
        });

        // Tomorrow's nearby slate
        if (tmrw.length) {
          const radLabel = rad > 0 ? `${filtTmrw.length} within ${rad} mi` : `${filtTmrw.length} games, closest first`;
          $("#tomorrow-section").innerHTML = `
            <h3 class="section-title" style="margin-top:28px">Tomorrow's Nearby Slate (${fmtDateShort(d.tomorrow_date)} · ${radLabel})</h3>
            ${
              filtTmrw.length
                ? `<div class="games-grid">${filtTmrw.slice(0, 30).map((x) => renderGameCardUpcoming(x.g, s, x.dist)).join("")}</div>`
                : `<div class="card empty-state">No games within ${rad} miles tomorrow (${fmtDateShort(d.tomorrow_date)}).</div>`
            }
          `;
        } else {
          $("#tomorrow-section").innerHTML = "";
        }
        return;
      }

      // Standard filters (All / Top 25 / Projected Close)
      const filtUp = up.filter((g) => {
        if (mode === "top25") return (g.home_rank && g.home_rank <= 25) || (g.away_rank && g.away_rank <= 25);
        if (mode === "close") return Math.abs(g.pred_margin) <= 4.0;
        return true;
      });
      const filtFin = fin.filter((g) => {
        if (mode === "top25") return (g.home_rank && g.home_rank <= 25) || (g.away_rank && g.away_rank <= 25);
        if (mode === "close") return Math.abs(g.hs - g.as) <= 5;
        return true;
      });
      let html = "";
      if (filtUp.length) {
        html += `<div class="games-grid">${filtUp.map((g) => renderGameCardUpcoming(g, s)).join("")}</div>`;
      }
      if (filtFin.length) {
        html += `<h3 class="section-title" style="margin-top:22px">Completed Today (${filtFin.length})</h3>
                 <div class="games-grid">${filtFin.map((g) => renderGameCardFinal(g, s)).join("")}</div>`;
      }
      if (!html) html = `<div class="card empty-state">No games match this filter for ${fmtDateShort(d.today_date)}.</div>`;
      $("#today-content").innerHTML = html;

      $("#tomorrow-section").innerHTML = tmrw.length
        ? `<h3 class="section-title" style="margin-top:28px">Tomorrow's Slate (${fmtDateShort(d.tomorrow_date)} · ${tmrw.length} games)</h3>
           <div class="games-grid">${tmrw.slice(0, 30).map((g) => renderGameCardUpcoming(g, s)).join("")}</div>`
        : "";
    }

    function requestBrowserLocation() {
      if (!navigator.geolocation) {
        nearStatusMsg = "Geolocation is not supported in this browser. Enter a ZIP code or City, State instead.";
        nearStatusError = true;
        drawToday("near");
        nearInput.focus();
        return;
      }
      locating = true;
      nearStatusMsg = "";
      nearStatusError = false;
      nearGpsBtn.disabled = true;
      drawToday("near");

      navigator.geolocation.getCurrentPosition(
        (pos) => {
          locating = false;
          nearGpsBtn.disabled = false;
          state.nearMe.lat = pos.coords.latitude;
          state.nearMe.lon = pos.coords.longitude;
          state.nearMe.label = "your location";
          state.nearMe.source = "gps";
          nearStatusMsg = "";
          nearStatusError = false;
          saveNearMeState();
          if (activeMode === "near") drawToday("near");
        },
        (err) => {
          locating = false;
          nearGpsBtn.disabled = false;
          if (err && err.code === 1) {
            nearStatusMsg = "Location permission was denied. Enter a ZIP code or City, State to find nearby games.";
          } else if (err && err.code === 3) {
            nearStatusMsg = "Location lookup timed out. Try again or enter a ZIP code or City, State.";
          } else {
            nearStatusMsg = "Could not determine your location automatically. Enter a ZIP code or City, State instead.";
          }
          nearStatusError = true;
          if (activeMode === "near") {
            drawToday("near");
            nearInput.focus();
          }
        },
        { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 }
      );
    }

    nearRadiusSel.addEventListener("change", () => {
      state.nearMe.radius = Number(nearRadiusSel.value);
      saveNearMeState();
      if (activeMode === "near") drawToday("near");
    });

    nearGpsBtn.addEventListener("click", () => {
      requestBrowserLocation();
    });

    $("#near-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const q = nearInput.value.trim();
      if (!q) {
        nearInput.focus();
        return;
      }
      nearGoBtn.disabled = true;
      nearStatusMsg = `Looking up "${q}"...`;
      nearStatusError = false;
      updateNearBarStatus(0, null);
      const schoolMeta = await getSchoolMeta();
      const found = await lookupManualLocation(q, schoolMeta);
      nearGoBtn.disabled = false;
      if (!found) {
        nearStatusMsg = `Could not find "${q}". Try a 5-digit US ZIP code or "City, ST" (e.g. "Las Vegas, NV").`;
        nearStatusError = true;
        updateNearBarStatus(0, null);
        return;
      }
      state.nearMe.lat = found.lat;
      state.nearMe.lon = found.lon;
      state.nearMe.label = found.label;
      state.nearMe.source = "manual";
      nearStatusMsg = "";
      nearStatusError = false;
      saveNearMeState();
      drawToday("near");
    });

    document.querySelectorAll("[data-tfilter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.dataset.tfilter;
        document.querySelectorAll("[data-tfilter]").forEach((b) => b.classList.toggle("active", b === btn));
        if (mode === "near" && (state.nearMe.lat == null || state.nearMe.lon == null) && !locating) {
          requestBrowserLocation();
        } else {
          nearStatusMsg = "";
          nearStatusError = false;
          drawToday(mode);
        }
      });
    });
    drawToday("all");
  }

  async function renderYesterday() {
    setActiveNav("yesterday");
    const app = $("#app");
    const d = state.daily;
    if (!d) return;
    const games = d.yesterday_final || [];
    const s = d.season;
    app.innerHTML = `
      <div class="toolbar">
        <h2 class="section-title">Yesterday's Games (${fmtDateShort(d.yesterday_date)} · ${games.length} games)</h2>
        <div class="toolbar-group">
          <button class="pill-btn active" data-yfilter="all">All (${games.length})</button>
          <button class="pill-btn" data-yfilter="top25">Top 25</button>
          <button class="pill-btn" data-yfilter="lucky">Won w/ &lt;50% Cume WP</button>
        </div>
      </div>
      <div id="yest-grid" class="games-grid"></div>
    `;

    function draw(mode) {
      const list = games.filter((g) => {
        if (mode === "top25") return (g.home_rank && g.home_rank <= 25) || (g.away_rank && g.away_rank <= 25);
        if (mode === "lucky") {
          const winWp = g.hs > g.as ? g.h_wp : g.a_wp;
          return winWp != null && winWp < 0.5;
        }
        return true;
      });
      $("#yest-grid").innerHTML = list.length
        ? list.map((g) => renderGameCardFinal(g, s)).join("")
        : `<div class="card empty-state">No games match this filter.</div>`;
    }
    document.querySelectorAll("[data-yfilter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("[data-yfilter]").forEach((b) => b.classList.toggle("active", b === btn));
        draw(btn.dataset.yfilter);
      });
    });
    draw("all");
  }

  async function renderTeam(seasonParam, teamParam) {
    setActiveNav("team");
    const season = Number(seasonParam) || state.currentSeason;
    const [data, allMeta, allTourney, allCoachHist, draftData] = await Promise.all([
      getSeason(season),
      getSchoolMeta(),
      getTourneyHistory(),
      getCoachHistory(),
      getNbaMockDraft(),
    ]);
    const decoded = decodeURIComponent(teamParam || "");
    const team =
      data.teams.find((t) => String(t.team_id) === decoded) ||
      data.teams.find((t) => t.team.toLowerCase() === decoded.toLowerCase());

    const app = $("#app");
    if (!team) {
      app.innerHTML = `<div class="card empty-state">Team not found in Season ${season}. <a href="#rankings">Back to Rankings</a></div>`;
      return;
    }

    const meta = (allMeta && allMeta[String(team.team_id)]) || {};
    const tourney = (allTourney && allTourney[String(team.team_id)]) || { appearances: [], games: [] };
    // Resolve exact head coach for this specific season (so historical team pages show that year's coach, not today's)
    let histCoachName = "";
    if (allCoachHist) {
      const seasonMatches = [];
      for (const [cname, crows] of Object.entries(allCoachHist)) {
        for (const cr of crows || []) {
          if (Number(cr.season) === Number(season) && Number(cr.team_id) === Number(team.team_id)) {
            seasonMatches.push({ cname, w: cr.w || 0 });
          }
        }
      }
      if (seasonMatches.length) {
        seasonMatches.sort((a, b) => b.w - a.w);
        histCoachName = seasonMatches[0].cname;
      }
    }
    const coachName = season < state.manifest.current_season
      ? (histCoachName || team.coach || "")
      : (team.coach || histCoachName || meta.coach || "");
    const arenaLabel = meta.arena
      ? `${meta.arena}${meta.capacity ? ` (Cap. ${meta.capacity})` : ""}${meta.city && meta.state ? ` · ${meta.city}, ${meta.state}` : ""}`
      : (meta.city && meta.state ? `${meta.city}, ${meta.state}` : "");

    const teamByName = new Map(data.teams.map((t) => [t.team.toLowerCase(), t]));
    const teamById = new Map(data.teams.map((t) => [t.team_id, t]));
    const games = (data.games || []).filter(
      (g) => (team.team_id && (g.home_id === team.team_id || g.away_id === team.team_id)) ||
             g.home.toLowerCase() === team.team.toLowerCase() ||
             g.away.toLowerCase() === team.team.toLowerCase()
    );
    const upcoming = (data.upcoming || []).filter(
      (g) => g.home_id === team.team_id || g.away_id === team.team_id
    );
    const hist = (data.rank_history && data.rank_history[team.team]) || [];

    const classifyQuad = (rk, isHome, isNeut) => {
      const r = rk || 365;
      if (isNeut) return r <= 50 ? 1 : r <= 100 ? 2 : r <= 200 ? 3 : 4;
      if (isHome) return r <= 30 ? 1 : r <= 75 ? 2 : r <= 160 ? 3 : 4;
      return r <= 75 ? 1 : r <= 135 ? 2 : r <= 240 ? 3 : 4;
    };

    // Build enriched game rows for Resume (Best Wins / Bad Losses / Quad filters) and Travel Log
    const enrichedGames = games.map((g) => {
      const isHome = (team.team_id && g.home_id === team.team_id) || g.home.toLowerCase() === team.team.toLowerCase();
      const oppName = isHome ? g.away : g.home;
      const oppId = isHome ? g.away_id : g.home_id;
      const oppObj = teamById.get(oppId) || teamByName.get(oppName.toLowerCase());
      const myScore = isHome ? g.hs : g.as;
      const oppScore = isHome ? g.as : g.hs;
      const won = myScore > oppScore;
      const myWp = isHome ? g.h_wp : g.a_wp;
      const miles = isHome ? (g.h_mi || 0) : (g.a_mi || 0);
      const fromHome = isHome ? (g.h_home_mi != null ? g.h_home_mi : miles) : (g.a_home_mi != null ? g.a_home_mi : miles);
      const tleg = isHome ? (g.h_tleg || "") : (g.a_tleg || "");
      const siteLabel = g.neut ? "N" : isHome ? "vs" : "@";
      const oppRank = oppObj ? oppObj.rank : null;
      const isD1 = Boolean(oppObj && myWp != null);
      const quad = isD1 ? classifyQuad(oppRank, isHome, Boolean(g.neut)) : null;
      return { g, isHome, oppName, oppId, oppObj, oppRank, isD1, quad, myScore, oppScore, won, myWp, miles, fromHome, tleg, siteLabel };
    });

    const bestWins = enrichedGames
      .filter((x) => x.won && x.oppRank != null)
      .sort((a, b) => a.oppRank - b.oppRank)
      .slice(0, 6);
    const badLosses = enrichedGames
      .filter((x) => !x.won && (x.oppRank == null || x.oppRank > 75))
      .sort((a, b) => (b.oppRank || 999) - (a.oppRank || 999))
      .slice(0, 6);
    const travelTrips = enrichedGames.filter((x) => x.miles > 0 || !x.isHome || x.g.neut);

    const res = team.resume || {};
    const fmtWL = (pair) => (pair ? `${pair[0]}-${pair[1]}` : "0-0");
    const tWins = (tourney.games || []).filter((x) => x.won === true).length;
    const tLosses = (tourney.games || []).filter((x) => x.won === false).length;
    const bestSeed = (tourney.appearances || []).reduce((mn, a) => (a.seed != null && (mn == null || a.seed < mn) ? a.seed : mn), null);

    // Classic Seven Overtimes record breakdowns (computed dynamically across ALL 20 seasons!)
    const recGrp = { t25: [0, 0], t50: [0, 0], t100: [0, 0], t200: [0, 0], t201: [0, 0] };
    const recSite = { home: [0, 0], away: [0, 0], neut: [0, 0] };
    const recWp = { wp80: [0, 0], wp60: [0, 0], wp40: [0, 0], wp20: [0, 0], wp0: [0, 0] };
    const recMo = { 11: [0, 0], 12: [0, 0], 1: [0, 0], 2: [0, 0], 3: [0, 0], 4: [0, 0] };

    for (const x of enrichedGames) {
      const idx = x.won ? 0 : 1;
      // Record by Site (all games)
      if (x.g.neut) recSite.neut[idx]++;
      else if (x.isHome) recSite.home[idx]++;
      else recSite.away[idx]++;

      // Record vs Team Groupings (D1 games)
      if (x.oppRank != null) {
        if (x.oppRank <= 25) recGrp.t25[idx]++;
        else if (x.oppRank <= 50) recGrp.t50[idx]++;
        else if (x.oppRank <= 100) recGrp.t100[idx]++;
        else if (x.oppRank <= 200) recGrp.t200[idx]++;
        else recGrp.t201[idx]++;
      }

      // Record by Cumulative Win Prob bucket
      if (x.myWp != null) {
        if (x.myWp >= 0.8) recWp.wp80[idx]++;
        else if (x.myWp >= 0.6) recWp.wp60[idx]++;
        else if (x.myWp >= 0.4) recWp.wp40[idx]++;
        else if (x.myWp >= 0.2) recWp.wp20[idx]++;
        else recWp.wp0[idx]++;
      }

      // Record by Month
      if (x.g.date && x.g.date.length >= 7) {
        const mo = Number(x.g.date.slice(5, 7));
        if (recMo[mo]) recMo[mo][idx]++;
      }
    }
    const hasApr = recMo[4][0] + recMo[4][1] > 0;

    const enrollVal = meta.undergrad_enrollment || meta.enrollment || "";
    const schoolStatsParts = [
      enrollVal ? `<strong>${esc(enrollVal)}</strong>` : "",
      meta.endowment ? `<strong>${esc(meta.endowment)}</strong>` : "",
    ].filter(Boolean);
    const schoolStatsLbl = enrollVal && meta.endowment
      ? "Enrollment · Endowment"
      : (enrollVal ? "Undergrad Enrollment" : "Endowment");

    const nilBudgetHtml = meta.nil_budget
      ? `<a href="${meta.nil_source_url ? esc(meta.nil_source_url) : "#about/nil"}" ${meta.nil_source_url ? 'target="_blank" rel="noopener"' : ""} title="${esc(meta.nil_tier || "View NIL estimate methodology & sources")}"><strong>${esc(meta.nil_budget)}</strong></a>`
      : "";
    const nilCollectiveHtml = meta.nil_url
      ? `<a href="${esc(meta.nil_url)}" target="_blank" rel="noopener">${esc(meta.nil_name || "Collective")} ↗</a>`
      : (meta.nil_name ? `<span>${esc(meta.nil_name)}</span>` : "");
    const nilCombined = [nilBudgetHtml, nilCollectiveHtml].filter(Boolean).join(`<span class="meta-sep"> · </span>`);

    const metaPills = [
      arenaLabel ? `<div class="meta-item"><span class="meta-lbl">Arena</span><div class="meta-val"><strong>${meta.arena ? venueLink(meta.arena, arenaLabel, meta.arena_vid) : esc(arenaLabel)}</strong></div></div>` : "",
      coachName ? `<div class="meta-item"><span class="meta-lbl">Head Coach</span><div class="meta-val">${coachLink(coachName)}</div></div>` : "",
      schoolStatsParts.length ? `<div class="meta-item"><span class="meta-lbl">${schoolStatsLbl}</span><div class="meta-val">${schoolStatsParts.join(`<span class="meta-sep"> · </span>`)}</div></div>` : "",
      nilCombined ? `<div class="meta-item"><span class="meta-lbl">${IS_WOMEN ? "Est. WBB NIL" : "Est. MBB NIL"}</span><div class="meta-val">${nilCombined}</div></div>` : "",
      meta.uniform ? `<div class="meta-item"><span class="meta-lbl">Apparel</span><div class="meta-val"><a href="#apparel/${encodeURIComponent(meta.uniform)}"><strong>${esc(meta.uniform)}</strong></a></div></div>` : "",
      meta.twitter ? `<div class="meta-item"><span class="meta-lbl">X</span><div class="meta-val"><a href="https://x.com/${encodeURIComponent(meta.twitter)}" target="_blank" rel="noopener"><strong>@${esc(meta.twitter)}</strong></a></div></div>` : "",
    ].filter(Boolean);

    const hasProj = team.proj_w != null && upcoming.length > 0;
    const projOverallStr = hasProj ? `${Math.round(team.proj_w)}-${Math.round(team.proj_l)} (${fmtDec(team.proj_w, 1)}-${fmtDec(team.proj_l, 1)})` : `${team.w}-${team.l}`;
    const projConfStr = hasProj ? `${Math.round(team.proj_cw)}-${Math.round(team.proj_cl)} (${fmtDec(team.proj_cw, 1)}-${fmtDec(team.proj_cl, 1)})` : `${team.cw}-${team.cl}`;

    const teamRoster = (team.roster && team.roster.length)
      ? team.roster.slice()
      : (data.players || [])
          .filter((p) => (p.team_id && p.team_id === team.team_id) || (p.team && p.team.toLowerCase() === team.team.toLowerCase()))
          .map((p) => ({ ...p, mpg: null, spg: null, bpg: null }));
    const showDraftCol = Boolean(!IS_WOMEN && draftData && draftData.draft_year && Number(season) === Number(draftData.draft_year));
    const teamProspectCount = showDraftCol
      ? teamRoster.filter((p) => getPlayerDraftInfo(p, season, draftData, team.team_id)).length
      : 0;
    const rosterHasConf = teamRoster.some((p) => p.cgp > 0);
    const espnStatsUrl = `https://www.espn.com/${ESPN_SPORT_SLUG}/team/stats/_/id/${team.team_id}`;

    app.innerHTML = `
      <div class="toolbar" style="margin-bottom:12px">
        <div class="team-nav-left">
          <a href="#rankings">← Back to ${season - 1}-${String(season).slice(-2)} Rankings</a>
          <div class="team-switcher" id="team-switcher">
            <button type="button" class="team-switcher-btn" id="team-switcher-btn" aria-haspopup="listbox" aria-expanded="false">
              <span>Switch Team</span>
              <span class="ts-caret">▾</span>
            </button>
            <div class="team-switcher-menu" id="team-switcher-menu" role="dialog" aria-label="Switch team">
              <div class="team-switcher-search-wrap">
                <input id="team-switcher-search" class="team-switcher-search" type="search" placeholder="Search team, conference, or #rank..." autocomplete="off" />
              </div>
              <div class="team-switcher-list" id="team-switcher-list" role="listbox"></div>
            </div>
          </div>
        </div>
        <div class="toolbar-group">
          ${teamProspectCount ? `<a class="pill-btn pill-draft-jump" href="javascript:void(0)" id="jump-team-draft" style="text-decoration:none">${teamProspectCount} NBA Draft Prospect${teamProspectCount === 1 ? "" : "s"} ↓</a>` : ""}
          <a class="pill-btn" href="javascript:void(0)" id="jump-team-players" style="text-decoration:none">Player Stats ↓</a>
          <a class="pill-btn" href="#players" onclick="window._filterPlayersForTeam('${esc(team.team).replace(/'/g, "\\'")}')" style="text-decoration:none">Player WPA →</a>
          <a class="pill-btn" href="${espnStatsUrl}" target="_blank" rel="noopener" style="text-decoration:none">ESPN Team Stats ↗</a>
        </div>
      </div>
      <div class="card hero-card" style="margin-bottom:12px">
        <div style="display:flex;align-items:center;gap:16px">
          ${team.logo ? `<img class="team-logo-lg" src="${esc(team.logo)}" alt="">` : ""}
          <div>
            <h1 style="margin:0;font-size:1.75rem">${esc(team.team)}${meta.mascot ? ` <span style="font-weight:500;font-size:1.15rem;color:var(--text-muted)">${mascotLink(meta.mascot)}</span>` : ""} <span style="color:var(--accent)">#${team.rank}</span></h1>
            <div style="color:var(--text-muted);margin-top:3px">
              ${confLink(team.conf, season)} · Overall <strong>${team.w}-${team.l}</strong>${hasProj ? ` <span style="color:var(--accent)">(Proj ${Math.round(team.proj_w)}-${Math.round(team.proj_l)})</span>` : ""} · Conf <strong>${team.cw}-${team.cl}</strong>${hasProj ? ` <span style="color:var(--accent)">(Proj ${Math.round(team.proj_cw)}-${Math.round(team.proj_cl)})</span>` : ""} · Group ${esc(team.group)}
            </div>
          </div>
        </div>
        <div class="toolbar-group">
          <div class="kpi-card" style="padding:6px 14px;border-left:1px solid var(--border)">
            <div class="kpi-label">Rating</div><div class="kpi-value" style="font-size:1.25rem">${fmtDec(team.rating, 4)}</div>
          </div>
          <div class="kpi-card" style="padding:6px 14px;border-left:1px solid var(--border)">
            <div class="kpi-label">Avg Cume WP</div><div class="kpi-value" style="font-size:1.25rem">${fmtPct(team.avg_wp, 1)} <span class="sub-rank">#${team.avg_wp_rank}</span></div>
          </div>
          <div class="kpi-card" style="padding:6px 14px;border-left:1px solid var(--border)">
            <div class="kpi-label">SOS</div><div class="kpi-value" style="font-size:1.25rem">${fmtDec(team.sos, 3)} <span class="sub-rank">#${team.sos_rank}</span></div>
          </div>
          <div class="kpi-card" style="padding:6px 14px;border-left:1px solid var(--border)">
            <div class="kpi-label">Luck</div><div class="kpi-value" style="font-size:1.25rem">${fmtSigned(team.luck, 2)} <span class="sub-rank">#${team.luck_rank}</span></div>
          </div>
        </div>
      </div>

      ${metaPills.length ? `<div class="card school-meta-bar" style="margin-bottom:12px">${metaPills.join("")}</div>` : ""}

      <div class="kpi-grid" style="margin-bottom:14px">
        <div class="card kpi-card">
          <div class="kpi-label">Record &amp; Projection</div>
          <div class="kpi-value">${team.w}-${team.l} <span style="font-size:.95rem;font-weight:700;color:var(--text-muted)">(${team.cw}-${team.cl} Conf)</span></div>
          <div class="kpi-sub">${hasProj ? `Proj: <strong>${projOverallStr}</strong> · Conf <strong>${projConfStr}</strong>` : `${esc(team.conf)} Final`}</div>
        </div>
        <div class="card kpi-card"><div class="kpi-label">Pace / Off-Def Efficiency</div><div class="kpi-value">${team.off_eff ? fmtDec(team.off_eff, 1) : fmtDec(team.pace, 1)}</div><div class="kpi-sub">${team.def_eff ? `Def Eff ${fmtDec(team.def_eff, 1)} · ` : ""}Pace ${fmtDec(team.pace, 1)} (#${team.pace_rank}) · eFG ${team.efg ? fmtPct(team.efg, 1) : "—"}</div></div>
        <a class="card kpi-card kpi-card-link" href="#travel/${season}/${team.team_id}" title="View full D1 travel leaderboard &amp; #1 leader">
          <div class="kpi-label">Distance Traveled</div>
          <div class="kpi-value">${team.travel_miles != null ? Math.round(team.travel_miles).toLocaleString() + " mi" : "—"}</div>
          <div class="kpi-sub">${team.travel_rank ? `Rank #${team.travel_rank}` : "—"} · ${team.travel_trips || 0} trips (avg ${team.travel_avg ? Math.round(team.travel_avg).toLocaleString() : 0} mi) · <strong>Leaderboard →</strong></div>
        </a>
        ${team.locks != null ? `
        <a class="card kpi-card kpi-card-link" href="#locks/${season}/${team.team_id}" title="View full D1 Locks &amp; Crunch Time leaderboard">
          <div class="kpi-label">Defensive Locks &amp; Crunch Time</div>
          <div class="kpi-value">${team.locks} Locks <span style="font-size:.95rem;font-weight:700;color:var(--accent)">(${fmtDec(team.lock_rate, 1)}/100)</span></div>
          <div class="kpi-sub">${team.locks_rank ? `#${team.locks_rank} in D1` : ""}${team.stop_pct != null ? ` · ${fmtPct(team.stop_pct, 1)} stops` : ""} · Crunch: ${team.crunch_games || 0}g (${team.crunch_game_pct != null ? fmtPct(team.crunch_game_pct, 0) : "0%"}${team.crunch_locks ? `, ${team.crunch_locks} Locks` : ""}) · <strong>Leaderboard →</strong></div>
        </a>` : ""}
      </div>

      <div class="card" style="margin-bottom:18px">
        <h3 class="section-title">Record Breakdowns (${season - 1}-${String(season).slice(-2)})</h3>
        <div class="splits-grid">
          <div class="split-box">
            <div class="split-title">Record vs. Team Groupings</div>
            <table class="split-table">
              <thead><tr><th>vs. Top 25</th><th>vs. 26–50</th><th>vs. 51–100</th><th>vs. 101–200</th><th>vs. 201+</th></tr></thead>
              <tbody><tr><td>${fmtWL(recGrp.t25)}</td><td>${fmtWL(recGrp.t50)}</td><td>${fmtWL(recGrp.t100)}</td><td>${fmtWL(recGrp.t200)}</td><td>${fmtWL(recGrp.t201)}</td></tr></tbody>
            </table>
          </div>
          <div class="split-box">
            <div class="split-title">Record by Site</div>
            <table class="split-table">
              <thead><tr><th>Home Games</th><th>Away Games</th><th>Neutral Site</th></tr></thead>
              <tbody><tr><td>${fmtWL(recSite.home)}</td><td>${fmtWL(recSite.away)}</td><td>${fmtWL(recSite.neut)}</td></tr></tbody>
            </table>
          </div>
          <div class="split-box">
            <div class="split-title">Record by Win Prob (CumeWP)</div>
            <table class="split-table">
              <thead><tr><th>80%+</th><th>60–80%</th><th>40–60%</th><th>20–40%</th><th>&lt;20%</th></tr></thead>
              <tbody><tr><td>${fmtWL(recWp.wp80)}</td><td>${fmtWL(recWp.wp60)}</td><td>${fmtWL(recWp.wp40)}</td><td>${fmtWL(recWp.wp20)}</td><td>${fmtWL(recWp.wp0)}</td></tr></tbody>
            </table>
          </div>
          <div class="split-box">
            <div class="split-title">Record by Month</div>
            <table class="split-table">
              <thead><tr><th>Nov</th><th>Dec</th><th>Jan</th><th>Feb</th><th>Mar</th>${hasApr ? "<th>Apr</th>" : ""}</tr></thead>
              <tbody><tr><td>${fmtWL(recMo[11])}</td><td>${fmtWL(recMo[12])}</td><td>${fmtWL(recMo[1])}</td><td>${fmtWL(recMo[2])}</td><td>${fmtWL(recMo[3])}</td>${hasApr ? `<td>${fmtWL(recMo[4])}</td>` : ""}</tr></tbody>
            </table>
          </div>
        </div>
      </div>

      ${
        hist.length >= 2
          ? `<div class="card" style="margin-bottom:18px">
               <h3 class="section-title">Season Ranking Trajectory</h3>
               <div class="chart-box" style="height:240px"><canvas id="team-rank-chart"></canvas></div>
             </div>`
          : ""
      }

      ${
        upcoming.length
          ? `<div class="card" style="margin-bottom:20px">
               <div class="toolbar" style="margin-bottom:10px">
                 <h3 class="section-title" style="margin:0">Remaining Schedule &amp; Predicted Scores (${upcoming.length} Games)</h3>
                 <div style="font-size:.84rem;color:var(--text-muted)">
                   Projected Final: <strong>${projOverallStr}</strong> · Projected Conf: <strong>${projConfStr}</strong>
                 </div>
               </div>
               <div class="table-wrap">
                 <table class="data-table">
                   <thead>
                     <tr>
                       <th>Date</th>
                       <th>Site</th>
                       <th>Opponent</th>
                       <th class="num">Opp Rk</th>
                       <th>Projected Score</th>
                       <th class="num">Spread</th>
                       <th>Win Prob</th>
                       <th>TV / Status</th>
                     </tr>
                   </thead>
                   <tbody>
                     ${upcoming
                       .map((g) => {
                         const isHome = g.home_id === team.team_id;
                         const oppName = isHome ? g.away : g.home;
                         const oppId = isHome ? g.away_id : g.home_id;
                         const oppObj = teamById.get(oppId) || teamByName.get(oppName.toLowerCase());
                         const oppRk = isHome ? g.away_rank : g.home_rank;
                         const myPts = isHome ? g.pred_home : g.pred_away;
                         const oppPts = isHome ? g.pred_away : g.pred_home;
                         const myMargin = isHome ? g.pred_margin : -g.pred_margin;
                         const myWp = isHome ? g.home_wp : 1 - g.home_wp;
                         const fav = myWp >= 0.5;
                         const siteLabel = g.neutral ? "N" : isHome ? "vs" : "@";
                         const statusStr = g.status === "in"
                           ? `<span class="badge badge-live">LIVE ${esc(g.status_detail || "")}</span>`
                           : esc(g.tv || g.status_detail || "—");
                         return `<tr>
                           <td>${fmtDateShort(g.date)}</td>
                           <td>${siteLabel}${g.conf_game ? ' <span class="badge badge-neu">Conf</span>' : ""}</td>
                           <td>${oppObj ? teamLink(oppObj.team, oppObj.team_id, season, oppObj.logo) : esc(oppName)}</td>
                           <td class="num">${oppRk ? "#" + oppRk : "Non-D1"}</td>
                           <td><span class="badge ${fav ? "badge-pos" : "badge-neg"}">${fav ? "W" : "L"}</span> <strong>${myPts}-${oppPts}</strong></td>
                           <td class="num">${fmtSigned(myMargin, 1)}</td>
                           <td>${wpBar(myWp)}</td>
                           <td style="font-size:.8rem;color:var(--text-muted)">${statusStr}</td>
                         </tr>`;
                       })
                       .join("")}
                   </tbody>
                 </table>
               </div>
             </div>`
          : ""
      }

      <div class="card" id="team-players-card" style="margin-bottom:18px">
        <div class="toolbar" style="margin-bottom:10px">
          <h3 class="section-title" style="margin:0">${esc(team.team)} Player Stats (${season - 1}-${String(season).slice(-2)})</h3>
          <div class="toolbar-group">
            ${teamRoster.length ? `<button id="team-roster-conf-btn" class="pill-btn" type="button" title="${rosterHasConf ? "Show stats from conference games only" : "No conference-game player stats recorded yet"}">Conference Games Only</button>` : ""}
            <a class="btn btn-secondary" href="#players" onclick="window._filterPlayersForTeam('${esc(team.team).replace(/'/g, "\\'")}')">Filter in Player WPA →</a>
            <a class="btn btn-secondary" href="${espnStatsUrl}" target="_blank" rel="noopener">Full ESPN Stats ↗</a>
          </div>
        </div>
        ${teamRoster.length
          ? `<div class="table-wrap">
               <table class="data-table" id="team-roster-table">
                 <thead>
                   <tr>
                     <th data-rsort="name">Player</th>
                     ${showDraftCol ? `<th data-rsort="draft_rank">NBA Draft</th>` : ""}
                     <th data-rsort="yr">Class</th>
                     <th data-rsort="pos">Pos</th>
                     <th data-rsort="gp" class="num">GP</th>
                     <th data-rsort="mpg" class="num">MPG</th>
                     <th data-rsort="ppg" class="num">PPG</th>
                     <th data-rsort="rpg" class="num">RPG</th>
                     <th data-rsort="apg" class="num">APG</th>
                     <th data-rsort="spg" class="num">SPG</th>
                     <th data-rsort="bpg" class="num">BPG</th>
                     <th data-rsort="wpa" class="num">WPA</th>
                   </tr>
                 </thead>
                 <tbody id="team-roster-tbody"></tbody>
               </table>
             </div>
             ${showDraftCol && teamProspectCount ? `<div style="font-size:.76rem;color:var(--text-muted);margin-top:8px">${draftData.draft_year} NBA Mock Draft consensus aggregated from ${esc((draftData.sources || []).map((x) => x.name).join(", "))}. Click any player for full profile &amp; site-by-site draft rankings.</div>` : ""}
             ${!(team.roster && team.roster.length) ? `<div style="font-size:.78rem;color:var(--text-muted);margin-top:8px">Showing top national WPA qualifiers for ${esc(team.team)} in this archive season. <a href="${espnStatsUrl}" target="_blank" rel="noopener">View full roster stats on ESPN ↗</a></div>` : ""}`
          : `<div class="empty-state">No per-player stats stored for ${esc(team.team)} in ${season - 1}-${String(season).slice(-2)}. <a href="${espnStatsUrl}" target="_blank" rel="noopener">View full roster &amp; player stats on ESPN ↗</a></div>`}
      </div>

      <div class="card" style="margin-bottom:18px" id="team-resume-card">
        <div class="gamelog-head-row" style="margin-bottom:10px">
          <h3 class="section-title">Tournament Resume (${season - 1}-${String(season).slice(-2)})</h3>
          <span style="font-size:.76rem;color:var(--text-muted)">Click any box to view those games</span>
        </div>
        <div class="resume-pills" id="team-resume-pills">
          <button type="button" class="resume-pill resume-pill-btn" data-resume-filter="q1" aria-pressed="false" title="Home #1–30 · Neutral #1–50 · Road #1–75"><span class="meta-lbl">Quad 1</span><strong>${fmtWL(res.q1)}</strong></button>
          <button type="button" class="resume-pill resume-pill-btn" data-resume-filter="q2" aria-pressed="false" title="Home #31–75 · Neutral #51–100 · Road #76–135"><span class="meta-lbl">Quad 2</span><strong>${fmtWL(res.q2)}</strong></button>
          <button type="button" class="resume-pill resume-pill-btn" data-resume-filter="q3" aria-pressed="false" title="Home #76–160 · Neutral #101–200 · Road #136–240"><span class="meta-lbl">Quad 3</span><strong>${fmtWL(res.q3)}</strong></button>
          <button type="button" class="resume-pill resume-pill-btn" data-resume-filter="q4" aria-pressed="false" title="Home #161+ · Neutral #201+ · Road #241+"><span class="meta-lbl">Quad 4</span><strong>${fmtWL(res.q4)}</strong></button>
          <button type="button" class="resume-pill resume-pill-btn" data-resume-filter="top25" aria-pressed="false" title="Opponents ranked #1–25"><span class="meta-lbl">vs Top 25</span><strong>${fmtWL(res.top25)}</strong></button>
          <button type="button" class="resume-pill resume-pill-btn" data-resume-filter="top50" aria-pressed="false" title="Opponents ranked #1–50"><span class="meta-lbl">vs Top 50</span><strong>${fmtWL(res.top50)}</strong></button>
          <button type="button" class="resume-pill resume-pill-btn" data-resume-filter="home" aria-pressed="false" title="Campus home games"><span class="meta-lbl">Home</span><strong>${fmtWL(res.home)}</strong></button>
          <button type="button" class="resume-pill resume-pill-btn" data-resume-filter="away" aria-pressed="false" title="True road games"><span class="meta-lbl">Road</span><strong>${fmtWL(res.away)}</strong></button>
          <button type="button" class="resume-pill resume-pill-btn" data-resume-filter="neut" aria-pressed="false" title="Neutral-site games"><span class="meta-lbl">Neutral</span><strong>${fmtWL(res.neut)}</strong></button>
        </div>
        <div id="resume-filter-panel" style="display:none"></div>
        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px;margin-top:14px">
          <div>
            <h4 style="margin:0 0 8px;font-size:.9rem;color:var(--green)">Best Wins</h4>
            <div class="table-wrap">
              <table class="data-table">
                <thead><tr><th>Date</th><th>Site</th><th>Opponent</th><th class="num">Rk</th><th>Score</th><th class="num">CumeWP</th></tr></thead>
                <tbody>
                  ${bestWins.map((x) => `<tr>
                    <td>${fmtDateShort(x.g.date)}</td>
                    <td>${x.siteLabel}</td>
                    <td>${x.oppObj ? teamLink(x.oppObj.team, x.oppObj.team_id, season, x.oppObj.logo) : esc(x.oppName)}</td>
                    <td class="num">#${x.oppRank}</td>
                    <td><strong>${x.myScore}-${x.oppScore}</strong></td>
                    <td class="num">${x.myWp != null ? fmtPct(x.myWp, 1) : "—"}</td>
                  </tr>`).join("") || `<tr><td colspan="6" class="empty-state">No D1 wins recorded yet.</td></tr>`}
                </tbody>
              </table>
            </div>
          </div>
          <div>
            <h4 style="margin:0 0 8px;font-size:.9rem;color:var(--red)">Bad Losses (vs. Outside Top 75)</h4>
            <div class="table-wrap">
              <table class="data-table">
                <thead><tr><th>Date</th><th>Site</th><th>Opponent</th><th class="num">Rk</th><th>Score</th><th class="num">CumeWP</th></tr></thead>
                <tbody>
                  ${badLosses.map((x) => `<tr>
                    <td>${fmtDateShort(x.g.date)}</td>
                    <td>${x.siteLabel}</td>
                    <td>${x.oppObj ? teamLink(x.oppObj.team, x.oppObj.team_id, season, x.oppObj.logo) : esc(x.oppName)}</td>
                    <td class="num">${x.oppRank ? "#" + x.oppRank : "Non-D1"}</td>
                    <td><strong>${x.myScore}-${x.oppScore}</strong></td>
                    <td class="num">${x.myWp != null ? fmtPct(x.myWp, 1) : "—"}</td>
                  </tr>`).join("") || `<tr><td colspan="6" class="empty-state">No bad losses — clean sheet!</td></tr>`}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>

      <div class="gamelog-head-row" id="team-gamelog-head">
        <h3 class="section-title">Game-by-Game Cumulative Win Probability Log (${games.length} Games)</h3>
        <div id="team-gamelog-filter-slot"></div>
      </div>
      <div class="table-wrap" style="margin-bottom:20px">
        <table class="data-table">
          <thead>
            <tr>
              <th>Date</th>
              <th>Site</th>
              <th>Opponent</th>
              <th class="num">Opp Rk</th>
              <th>Result</th>
              <th>Cume Win Prob</th>
              <th class="num">Game Luck</th>
              <th class="num">Miles</th>
              <th>Chart</th>
            </tr>
          </thead>
          <tbody id="team-gamelog-tbody"></tbody>
        </table>
      </div>

      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:18px;margin-bottom:20px">
        <div class="card">
          <h3 class="section-title">Distance Traveled (${season - 1}-${String(season).slice(-2)})</h3>
          <div style="font-size:.86rem;color:var(--text-muted);margin-bottom:10px">
            Total round-trip distance (trip-chained): <strong>${team.travel_miles != null ? Math.round(team.travel_miles).toLocaleString() : 0} miles</strong> across <strong>${team.travel_trips || 0} trips</strong>
            ${team.travel_rank ? `(<a href="#travel/${season}/${team.team_id}"><strong>National Rank #${team.travel_rank}</strong> — See #1 &amp; Full Leaderboard →</a>)` : `<a href="#travel/${season}/${team.team_id}">View Travel Leaderboard →</a>`}
            ${team.longest_trip ? `<br>Farthest destination: <strong>${Math.round(team.longest_trip.miles).toLocaleString()} mi</strong> from campus vs. ${esc(team.longest_trip.opp)} (${fmtDateShort(team.longest_trip.date)})` : ""}
          </div>
          <div class="table-wrap" style="max-height:320px;overflow:auto">
            <table class="data-table">
              <thead><tr><th>Date</th><th>Site</th><th>Opponent</th><th>Location</th><th class="num" title="Actual travel leg to reach this game (0 mi if staying at multi-day tournament site)">Travel Leg</th><th class="num" title="One-way great-circle distance from team campus to venue">From Home</th></tr></thead>
              <tbody>
                ${travelTrips.map((x) => {
                  const legHtml = x.tleg === "stay"
                    ? '<span class="badge badge-neu">At site</span>'
                    : x.tleg === "swing"
                      ? `<strong>${Math.round(x.miles).toLocaleString()}</strong> <span class="sub-rank">(swing)</span>`
                      : x.tleg === "local"
                        ? '<span class="sub-rank">&lt;5 mi</span>'
                        : (x.miles > 0 ? `<strong>${Math.round(x.miles).toLocaleString()}</strong>` : "—");
                  const homeHtml = x.fromHome > 0
                    ? `${Math.round(x.fromHome).toLocaleString()} mi`
                    : (x.tleg === "local" ? "&lt;5 mi" : "—");
                  return `<tr>
                    <td>${fmtDateShort(x.g.date)}</td>
                    <td>${x.siteLabel}</td>
                    <td>${x.oppObj ? teamLink(x.oppObj.team, x.oppObj.team_id, season, x.oppObj.logo) : esc(x.oppName)}</td>
                    <td style="font-size:.8rem;color:var(--text-muted)">${x.g.loc ? venueLink(x.g.loc, null, x.g.vid) : "—"}</td>
                    <td class="num">${legHtml}</td>
                    <td class="num" style="color:var(--text-muted)">${homeHtml}</td>
                  </tr>`;
                }).join("") || `<tr><td colspan="6" class="empty-state">No road or neutral trips recorded yet.</td></tr>`}
              </tbody>
            </table>
          </div>
          <div style="font-size:.74rem;color:var(--text-muted);margin-top:8px">
            Multi-day tournament stays (e.g. Maui, Bahamas, NCAA weekends) count the flight once on arrival (<code>At site</code> for Games 2–3). Back-to-back road games assume teams return home between trips unless both venues are far from campus (≥500 mi) and nearby each other (≤250 mi, ≤3 days apart).
          </div>
        </div>

        ${(!IS_WOMEN || Object.keys(allTourney || {}).length > 0) ? `
        <div class="card">
          <h3 class="section-title">NCAA Tournament History</h3>
          ${(tourney.appearances.length || tourney.games.length)
            ? `<div style="font-size:.86rem;color:var(--text-muted);margin-bottom:10px">
                 Appearances tracked: <strong>${tourney.appearances.length}</strong> ·
                 Tournament Record: <strong>${tWins}-${tLosses}</strong>
                 ${bestSeed != null ? `· Highest Seed: <strong>#${bestSeed}</strong>` : ""}
               </div>
               ${tourney.appearances.length ? `
                 <div class="table-wrap" style="max-height:200px;overflow:auto;margin-bottom:12px">
                   <table class="data-table">
                     <thead><tr><th>Season</th><th class="num">Seed</th><th>Region</th><th>Bid Type</th></tr></thead>
                     <tbody>${tourney.appearances.map((a) => `<tr>
                       <td><strong>${a.season}</strong></td>
                       <td class="num">${a.seed != null ? "#" + a.seed : "—"}</td>
                       <td>${esc(a.region || "—")}</td>
                       <td>${esc(a.bid || "—")}</td>
                     </tr>`).join("")}</tbody>
                   </table>
                 </div>` : ""}
               ${tourney.games.length ? `
                 <h4 style="margin:8px 0 6px;font-size:.88rem">Tournament Game Log (${tourney.games.length} Games)</h4>
                 <div class="table-wrap" style="max-height:260px;overflow:auto">
                   <table class="data-table">
                     <thead><tr><th>Yr</th><th>Round</th><th>Matchup</th><th>Score</th><th class="num">CumeWP</th></tr></thead>
                     <tbody>${tourney.games.map((tg) => `<tr>
                       <td>${tg.season}</td>
                       <td style="font-size:.8rem">${esc(tg.round)}</td>
                       <td style="font-size:.82rem">${esc(tg.matchup)}</td>
                       <td>${tg.won === true ? '<span class="badge badge-pos">W</span> ' : tg.won === false ? '<span class="badge badge-neg">L</span> ' : ""}${esc(tg.score)}</td>
                       <td class="num">${tg.wp != null ? fmtPct(tg.wp, 1) : "—"}</td>
                     </tr>`).join("")}</tbody>
                   </table>
                 </div>` : ""}`
            : `<div class="empty-state">No NCAA Tournament appearances recorded in archive for ${esc(team.team)}.</div>`}
        </div>` : ""}
      </div>
    `;

    const jumpPl = $("#jump-team-players");
    if (jumpPl) {
      jumpPl.addEventListener("click", () => {
        const el = $("#team-players-card");
        if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    }
    const jumpDraft = $("#jump-team-draft");
    if (jumpDraft) {
      jumpDraft.addEventListener("click", () => {
        const el = $("#team-players-card");
        if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    }

    // Interactive Tournament Resume filter boxes + synchronized Game-by-Game Log
    const RESUME_FILTERS = {
      q1: { label: "Quad 1", desc: "Home #1–30 · Neutral #1–50 · Road #1–75", test: (x) => x.quad === 1 },
      q2: { label: "Quad 2", desc: "Home #31–75 · Neutral #51–100 · Road #76–135", test: (x) => x.quad === 2 },
      q3: { label: "Quad 3", desc: "Home #76–160 · Neutral #101–200 · Road #136–240", test: (x) => x.quad === 3 },
      q4: { label: "Quad 4", desc: "Home #161+ · Neutral #201+ · Road #241+", test: (x) => x.quad === 4 },
      top25: { label: "vs Top 25", desc: "D1 opponents ranked #1–25", test: (x) => x.isD1 && x.oppRank != null && x.oppRank <= 25 },
      top50: { label: "vs Top 50", desc: "D1 opponents ranked #1–50", test: (x) => x.isD1 && x.oppRank != null && x.oppRank <= 50 },
      home: { label: "Home", desc: "Campus home games", test: (x) => !x.g.neut && x.isHome },
      away: { label: "Road", desc: "True road games", test: (x) => !x.g.neut && !x.isHome },
      neut: { label: "Neutral", desc: "Neutral-site games", test: (x) => Boolean(x.g.neut) },
    };
    let activeResumeKey = null;
    const resumePillsEl = $("#team-resume-pills");
    const resumePanelEl = $("#resume-filter-panel");
    const gamelogTbody = $("#team-gamelog-tbody");
    const gamelogFilterSlot = $("#team-gamelog-filter-slot");

    const renderGameLogRows = (rows) => {
      if (!gamelogTbody) return;
      gamelogTbody.innerHTML = rows
        .map((x) => {
          const { g, oppName, oppObj, oppRank, myScore, oppScore, won, myWp, miles, siteLabel } = x;
          const gameLuck = myWp != null ? (won ? 1 : 0) - myWp : null;
          return `<tr>
            <td>${fmtDateShort(g.date)}</td>
            <td>${siteLabel}${g.conf ? ' <span class="badge badge-neu">Conf</span>' : ""}</td>
            <td>${oppObj ? teamLink(oppObj.team, oppObj.team_id, season, oppObj.logo) : esc(oppName)}</td>
            <td class="num">${oppRank ? "#" + oppRank : "Non-D1"}</td>
            <td><span class="badge ${won ? "badge-pos" : "badge-neg"}">${won ? "W" : "L"}</span> ${myScore}-${oppScore}${g.ot ? ` (${g.ot}OT)` : ""}</td>
            <td>${wpBar(myWp)}</td>
            <td class="num">${gameLuck != null ? fmtSigned(gameLuck, 2) : "—"}</td>
            <td class="num">${x.tleg === "stay" ? '<span class="sub-rank">At site</span>' : (miles > 0 ? Math.round(miles).toLocaleString() : "—")}</td>
            <td>${g.id ? `<a href="#game/${g.id}">${g.chart ? "Chart →" : "Game →"}</a>` : "—"}</td>
          </tr>`;
        })
        .join("") || `<tr><td colspan="9" class="empty-state">No games match this resume filter.</td></tr>`;
    };

    const applyResumeFilter = (key) => {
      activeResumeKey = key && RESUME_FILTERS[key] ? key : null;
      if (resumePillsEl) {
        resumePillsEl.querySelectorAll("[data-resume-filter]").forEach((btn) => {
          const isAct = btn.dataset.resumeFilter === activeResumeKey;
          btn.classList.toggle("active", isAct);
          btn.setAttribute("aria-pressed", String(isAct));
        });
      }
      if (!activeResumeKey) {
        if (resumePanelEl) {
          resumePanelEl.style.display = "none";
          resumePanelEl.innerHTML = "";
        }
        if (gamelogFilterSlot) gamelogFilterSlot.innerHTML = "";
        renderGameLogRows(enrichedGames);
        return;
      }
      const def = RESUME_FILTERS[activeResumeKey];
      const matched = enrichedGames.filter(def.test);
      const wCnt = matched.filter((x) => x.won).length;
      const lCnt = matched.length - wCnt;

      if (resumePanelEl) {
        resumePanelEl.style.display = "block";
        resumePanelEl.innerHTML = `
          <div class="resume-filter-panel">
            <div class="resume-filter-head">
              <div class="resume-filter-title">
                <h4>${esc(def.label)} Games · ${wCnt}-${lCnt}</h4>
                <span class="resume-filter-sub">${esc(def.desc)}</span>
              </div>
              <div class="resume-filter-actions">
                ${matched.length ? `<button type="button" class="pill-btn" id="resume-jump-log">Jump to Schedule ↓</button>` : ""}
                <button type="button" class="pill-btn" id="resume-clear-btn">Clear ×</button>
              </div>
            </div>
            ${matched.length ? `
              <div class="table-wrap">
                <table class="data-table">
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>Site</th>
                      <th>Opponent</th>
                      <th class="num">Opp Rk</th>
                      <th>Quad</th>
                      <th>Result</th>
                      <th>Cume Win Prob</th>
                      <th>Chart</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${matched.map((x) => {
                      const { g, oppName, oppObj, oppRank, quad, myScore, oppScore, won, myWp, siteLabel } = x;
                      return `<tr>
                        <td>${fmtDateShort(g.date)}</td>
                        <td>${siteLabel}${g.conf ? ' <span class="badge badge-neu">Conf</span>' : ""}</td>
                        <td>${oppObj ? teamLink(oppObj.team, oppObj.team_id, season, oppObj.logo) : esc(oppName)}</td>
                        <td class="num">${oppRank ? "#" + oppRank : "Non-D1"}</td>
                        <td>${quad ? `<span class="quad-badge quad-badge-${quad}">Q${quad}</span>` : "—"}</td>
                        <td><span class="badge ${won ? "badge-pos" : "badge-neg"}">${won ? "W" : "L"}</span> ${myScore}-${oppScore}${g.ot ? ` (${g.ot}OT)` : ""}</td>
                        <td>${wpBar(myWp)}</td>
                        <td>${g.id ? `<a href="#game/${g.id}">${g.chart ? "Chart →" : "Game →"}</a>` : "—"}</td>
                      </tr>`;
                    }).join("")}
                  </tbody>
                </table>
              </div>
            ` : `<div class="empty-state" style="padding:14px">No ${esc(def.label)} games played yet in ${season - 1}-${String(season).slice(-2)}.</div>`}
          </div>
        `;
        const clr = $("#resume-clear-btn", resumePanelEl);
        if (clr) clr.addEventListener("click", () => applyResumeFilter(null));
        const jmp = $("#resume-jump-log", resumePanelEl);
        if (jmp) {
          jmp.addEventListener("click", () => {
            const el = $("#team-gamelog-head");
            if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
          });
        }
      }

      if (gamelogFilterSlot) {
        gamelogFilterSlot.innerHTML = `<span class="gamelog-filter-pill">Filtered: ${esc(def.label)} (${matched.length} of ${enrichedGames.length}) <button type="button" id="gamelog-clear-filter" aria-label="Show all games">Show all ×</button></span>`;
        const gClr = $("#gamelog-clear-filter", gamelogFilterSlot);
        if (gClr) gClr.addEventListener("click", () => applyResumeFilter(null));
      }
      renderGameLogRows(matched);
    };

    if (resumePillsEl) {
      resumePillsEl.addEventListener("click", (e) => {
        const btn = e.target.closest("[data-resume-filter]");
        if (!btn) return;
        const k = btn.dataset.resumeFilter;
        applyResumeFilter(activeResumeKey === k ? null : k);
      });
    }
    applyResumeFilter(null);

    // Searchable Team Switcher Dropdown
    if (window._teamSwitcherCleanup) {
      window._teamSwitcherCleanup();
      window._teamSwitcherCleanup = null;
    }
    const tsWrap = $("#team-switcher");
    const tsBtn = $("#team-switcher-btn");
    const tsInput = $("#team-switcher-search");
    const tsList = $("#team-switcher-list");
    if (tsWrap && tsBtn && tsInput && tsList) {
      const sortedTeams = (data.teams || []).slice().sort((a, b) => a.team.localeCompare(b.team));
      let filteredTeams = sortedTeams;
      let activeIdx = -1;

      const drawSwitcher = () => {
        const q = (tsInput.value || "").trim().toLowerCase();
        const qRank = q.startsWith("#") ? q.slice(1) : "";
        filteredTeams = sortedTeams.filter((t) => {
          if (!q) return true;
          if (qRank && String(t.rank) === qRank) return true;
          return (
            t.team.toLowerCase().includes(q) ||
            (t.conf || "").toLowerCase().includes(q) ||
            `#${t.rank}`.includes(q)
          );
        });
        if (!filteredTeams.length) {
          activeIdx = -1;
          tsList.innerHTML = `<div class="team-switcher-empty">No matching teams in ${season - 1}-${String(season).slice(-2)}.</div>`;
          return;
        }
        if (activeIdx >= filteredTeams.length) activeIdx = 0;
        if (activeIdx < 0 && q) activeIdx = 0;
        tsList.innerHTML = filteredTeams
          .map((t, idx) => {
            const isCur = t.team_id === team.team_id;
            const isAct = idx === activeIdx;
            return `<button type="button" class="team-switcher-item${isCur ? " current" : ""}${isAct ? " active" : ""}" data-ts-tid="${t.team_id}" role="option" aria-selected="${isCur}">
              <span class="team-switcher-item-main">
                ${t.logo ? `<img src="${esc(t.logo)}" alt="" loading="lazy">` : ""}
                <span class="team-switcher-item-name">${esc(t.team)}</span>
              </span>
              <span class="team-switcher-item-meta">#${t.rank} · ${esc(t.conf || "")}</span>
            </button>`;
          })
          .join("");
      };

      const closeSwitcher = () => {
        tsWrap.classList.remove("open");
        tsBtn.setAttribute("aria-expanded", "false");
      };
      const openSwitcher = () => {
        tsWrap.classList.add("open");
        tsBtn.setAttribute("aria-expanded", "true");
        activeIdx = -1;
        tsInput.value = "";
        drawSwitcher();
        requestAnimationFrame(() => {
          tsInput.focus();
          const curEl = tsList.querySelector(".team-switcher-item.current");
          if (curEl) curEl.scrollIntoView({ block: "center" });
        });
      };
      const goToTeam = (tid) => {
        closeSwitcher();
        if (String(tid) !== String(team.team_id)) {
          location.hash = `#team/${season}/${tid}`;
        }
      };

      tsBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        if (tsWrap.classList.contains("open")) closeSwitcher();
        else openSwitcher();
      });
      tsInput.addEventListener("input", () => {
        activeIdx = 0;
        drawSwitcher();
      });
      tsInput.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
          closeSwitcher();
          tsBtn.focus();
        } else if (e.key === "ArrowDown") {
          e.preventDefault();
          if (filteredTeams.length) {
            activeIdx = (activeIdx + 1) % filteredTeams.length;
            drawSwitcher();
            const act = tsList.querySelector(".team-switcher-item.active");
            if (act) act.scrollIntoView({ block: "nearest" });
          }
        } else if (e.key === "ArrowUp") {
          e.preventDefault();
          if (filteredTeams.length) {
            activeIdx = activeIdx <= 0 ? filteredTeams.length - 1 : activeIdx - 1;
            drawSwitcher();
            const act = tsList.querySelector(".team-switcher-item.active");
            if (act) act.scrollIntoView({ block: "nearest" });
          }
        } else if (e.key === "Enter") {
          e.preventDefault();
          const pick = filteredTeams[activeIdx >= 0 ? activeIdx : 0];
          if (pick) goToTeam(pick.team_id);
        }
      });
      tsList.addEventListener("click", (e) => {
        const btn = e.target.closest("[data-ts-tid]");
        if (btn) goToTeam(btn.dataset.tsTid);
      });
      const onDocClick = (e) => {
        if (!tsWrap.contains(e.target)) closeSwitcher();
      };
      document.addEventListener("click", onDocClick);
      window._teamSwitcherCleanup = () => document.removeEventListener("click", onDocClick);
    }

    if (teamRoster.length && $("#team-roster-tbody")) {
      let rSortKey = "ppg";
      let rSortDir = "desc";
      let rConfOnly = false;
      const confBtn = $("#team-roster-conf-btn");
      const drawRoster = () => {
        if (confBtn) confBtn.classList.toggle("active", rConfOnly);
        const rows = teamRoster
          .filter((p) => !rConfOnly || (p.cgp != null && p.cgp > 0))
          .map((p) => {
            const dInfo = showDraftCol ? getPlayerDraftInfo(p, season, draftData, team.team_id) : null;
            return {
              ...p,
              _gp: rConfOnly ? p.cgp : p.gp,
              _mpg: rConfOnly ? p.cmpg : p.mpg,
              _ppg: rConfOnly ? p.cppg : p.ppg,
              _rpg: rConfOnly ? p.crpg : p.rpg,
              _apg: rConfOnly ? p.capg : p.apg,
              _spg: rConfOnly ? p.cspg : p.spg,
              _bpg: rConfOnly ? p.cbpg : p.bpg,
              _wpa: rConfOnly ? p.cwpa : p.wpa,
              _draft: dInfo,
              _draft_rank: dInfo ? dInfo.rank : 999,
            };
          });
        const keyMap = { gp: "_gp", mpg: "_mpg", ppg: "_ppg", rpg: "_rpg", apg: "_apg", spg: "_spg", bpg: "_bpg", wpa: "_wpa", draft_rank: "_draft_rank" };
        const list = rows.sort((a, b) => {
          const ak = keyMap[rSortKey] || rSortKey;
          const va = a[ak], vb = b[ak];
          if (typeof va === "string" || typeof vb === "string") {
            return rSortDir === "asc"
              ? String(va || "").localeCompare(String(vb || ""))
              : String(vb || "").localeCompare(String(va || ""));
          }
          const d = (va != null ? Number(va) : -999) - (vb != null ? Number(vb) : -999);
          return rSortDir === "asc" ? d : -d;
        });
        document.querySelectorAll("#team-roster-table thead th[data-rsort]").forEach((th) => {
          th.classList.remove("sort-asc", "sort-desc");
          if (th.dataset.rsort === rSortKey) th.classList.add(rSortDir === "asc" ? "sort-asc" : "sort-desc");
        });
        const colSpan = showDraftCol ? 12 : 11;
        $("#team-roster-tbody").innerHTML = list.length
          ? list.map((p) => {
              const wpaVal = p._wpa != null ? Number(p._wpa) : null;
              const wpaCls = wpaVal == null ? "badge-neu" : wpaVal >= 0 ? "badge-pos" : "badge-neg";
              return `<tr>
                <td>${playerLink(p.name, p.pid, team.team_id, season)}</td>
                ${showDraftCol ? `<td>${p._draft ? nbaDraftBadge(p._draft, draftData, true) : `<span style="color:var(--text-muted)">—</span>`}</td>` : ""}
                <td>${p.yr ? `<span class="badge ${String(p.yr).toUpperCase() === "FR" ? "badge-pos" : "badge-neu"}">${esc(p.yr)}</span>` : "—"}</td>
                <td>${esc(p.pos || "—")}</td>
                <td class="num">${p._gp != null ? p._gp : "—"}</td>
                <td class="num">${p._mpg != null ? fmtDec(p._mpg, 1) : "—"}</td>
                <td class="num"><strong>${p._ppg != null ? fmtDec(p._ppg, 1) : "—"}</strong></td>
                <td class="num">${p._rpg != null ? fmtDec(p._rpg, 1) : "—"}</td>
                <td class="num">${p._apg != null ? fmtDec(p._apg, 1) : "—"}</td>
                <td class="num">${p._spg != null ? fmtDec(p._spg, 1) : "—"}</td>
                <td class="num">${p._bpg != null ? fmtDec(p._bpg, 1) : "—"}</td>
                <td class="num">${wpaVal != null ? `<span class="badge ${wpaCls}">${fmtSigned(wpaVal, 3)}</span>` : "—"}</td>
              </tr>`;
            }).join("")
          : `<tr><td colspan="${colSpan}" class="empty-state">No conference-game player stats recorded yet for ${esc(team.team)} in ${season - 1}-${String(season).slice(-2)}.</td></tr>`;
      };
      if (confBtn) {
        confBtn.addEventListener("click", () => {
          rConfOnly = !rConfOnly;
          drawRoster();
        });
      }
      document.querySelectorAll("#team-roster-table thead th[data-rsort]").forEach((th) => {
        th.addEventListener("click", () => {
          const k = th.dataset.rsort;
          if (rSortKey === k) rSortDir = rSortDir === "asc" ? "desc" : "asc";
          else { rSortKey = k; rSortDir = (k === "name" || k === "yr" || k === "pos" || k === "draft_rank") ? "asc" : "desc"; }
          drawRoster();
        });
      });
      drawRoster();
    }

    if (hist.length >= 2 && window.Chart) {
      const ctx = $("#team-rank-chart").getContext("2d");
      const chart = new Chart(ctx, {
        type: "line",
        data: {
          labels: hist.map((p) => fmtDateShort(p[0])),
          datasets: [{
            label: "SevenOT Rank",
            data: hist.map((p) => p[1]),
            borderColor: "#0f4c81",
            backgroundColor: "rgba(15, 76, 129, 0.12)",
            fill: true,
            tension: 0.25,
            pointRadius: 3,
          }],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          scales: {
            y: { reverse: true, min: 1, title: { display: true, text: "National Rank" } },
          },
          plugins: {
            legend: { display: false },
            tooltip: {
              callbacks: {
                label: (ctx) => `Rank #${ctx.parsed.y} (Rating ${hist[ctx.dataIndex][2]})`,
              },
            },
          },
        },
      });
      state.charts.push(chart);
    }
  }

  async function fetchLiveEspnGameSummary(gameId) {
    const url = `https://site.api.espn.com/apis/site/v2/sports/basketball/${ESPN_SPORT_SLUG}/summary?event=${encodeURIComponent(gameId)}`;
    const data = await fetchJson(url);
    const hc = ((data.header && data.header.competitions) || [])[0];
    if (!hc) throw new Error("No competition header in ESPN summary");
    const comps = hc.competitors || [];
    const homeC = comps.find((c) => c.homeAway === "home") || comps[0];
    const awayC = comps.find((c) => c.homeAway === "away") || comps[1];
    const hid = Number(homeC.id || (homeC.team && homeC.team.id) || 0);
    const aid = Number(awayC.id || (awayC.team && awayC.team.id) || 0);
    const hName = (homeC.team && (homeC.team.location || homeC.team.shortDisplayName)) || "Home";
    const aName = (awayC.team && (awayC.team.location || awayC.team.shortDisplayName)) || "Away";
    const hs = Number(homeC.score || 0);
    const as_ = Number(awayC.score || 0);
    const dateIso = (hc.date || "").slice(0, 10);
    const yrNum = dateIso ? (Number(dateIso.slice(5, 7)) >= 10 ? Number(dateIso.slice(0, 4)) + 1 : Number(dateIso.slice(0, 4))) : state.currentSeason;
    const venueObj = (data.gameInfo && data.gameInfo.venue) || {};
    const addr = venueObj.address || {};
    const cs = [addr.city, addr.state].filter(Boolean).join(", ");
    const loc = venueObj.fullName && cs ? `${venueObj.fullName} (${cs})` : (venueObj.fullName || cs || "");

    const parseMinsLeft = (per, clk) => {
      const parts = String(clk || "0:00").split(":");
      const sec = parts.length === 2 ? Number(parts[0]) * 60 + Number(parts[1]) : Number(parts[0]) || 0;
      const mins = sec / 60;
      if (IS_WOMEN) {
        if (per >= 1 && per <= 4) return (4 - per) * 10 + Math.max(0, Math.min(10, mins));
        return Math.max(0, Math.min(5, mins));
      }
      if (per === 1) return 20 + mins;
      if (per === 2) return mins;
      return Math.max(0, mins);
    };
    const playWp = (minsLeft, margin) => {
      if (minsLeft <= 0) return margin > 0 ? 1 : margin < 0 ? 0 : 0.5;
      const sd = 14.5 * Math.sqrt(Math.max(minsLeft, 0.25) / 40);
      const x = Math.max(-20, Math.min(20, (1.702 * margin) / sd));
      return 1 / (1 + Math.exp(-x));
    };

    const rawPlays = data.plays || [];
    const curve = [];
    const wpaMap = new Map();
    const buckets = [
      [35, 999, 0.1], [30, 35, 0.2], [25, 30, 0.3], [20, 25, 0.4],
      [15, 20, 0.8], [10, 15, 0.9], [5, 10, 1.0], [-999, 5, 1.0],
    ];
    const bSum = new Array(8).fill(0);
    const bWt = new Array(8).fill(0);
    let prevWp = 0.5;
    for (let i = 0; i < rawPlays.length; i++) {
      const p = rawPlays[i];
      const per = Number((p.period && p.period.number) || 1);
      const minsLeft = parseMinsLeft(per, p.clock && p.clock.displayValue);
      const phs = Number(p.homeScore || 0);
      const pas = Number(p.awayScore || 0);
      const margin = phs - pas;
      const curWp = playWp(minsLeft, margin);
      const delta = curWp - prevWp;
      const ptid = Number((p.team && p.team.id) || 0);
      const ppid = Number((p.participants && p.participants[0] && p.participants[0].athlete && p.participants[0].athlete.id) || 0);
      if (ppid && ptid) {
        const signed = ptid === hid ? delta : -delta;
        const k = `${ppid}:${ptid}`;
        wpaMap.set(k, (wpaMap.get(k) || 0) + signed);
      }
      prevWp = curWp;
      const nxtMins = i + 1 < rawPlays.length
        ? parseMinsLeft(Number((rawPlays[i + 1].period && rawPlays[i + 1].period.number) || 1), rawPlays[i + 1].clock && rawPlays[i + 1].clock.displayValue)
        : 0;
      const dt = minsLeft >= nxtMins ? Math.max(0.02, Math.min(2.5, minsLeft - nxtMins)) : 0.05;
      for (let b = 0; b < 8; b++) {
        if (minsLeft >= buckets[b][0] && minsLeft < buckets[b][1]) {
          bSum[b] += curWp * dt; bWt[b] += dt; break;
        }
      }
      if (i === 0 || i === rawPlays.length - 1 || minsLeft <= 2.5 || i % 2 === 0 || Math.abs(delta) >= 0.025) {
        curve.push([per, Number(minsLeft.toFixed(2)), Number(curWp.toFixed(4)), margin, `${pas}-${phs}`, String(p.text || "").slice(0, 80)]);
      }
    }
    let wNum = 0, wDen = 0;
    for (let b = 0; b < 8; b++) {
      if (bWt[b] > 0) { wNum += (bSum[b] / bWt[b]) * buckets[b][2]; wDen += buckets[b][2]; }
    }
    const homeWp = wDen > 0 ? wNum / wDen : (1 / (1 + Math.exp(-(hs - as_) / 9.5)));

    // Parse team boxscore & player stats
    const boxOut = { home: {}, away: {} };
    const parseMadeAtt = (v) => { const p = String(v || "0-0").split("-"); return [Number(p[0]) || 0, Number(p[1]) || 0]; };
    for (const bt of (data.boxscore && data.boxscore.teams) || []) {
      const tid = Number((bt.team && bt.team.id) || 0);
      const sm = {};
      for (const s of bt.statistics || []) sm[s.name] = s.displayValue;
      const [fgm, fga] = parseMadeAtt(sm["fieldGoalsMade-fieldGoalsAttempted"]);
      const [tpm, tpa] = parseMadeAtt(sm["threePointFieldGoalsMade-threePointFieldGoalsAttempted"]);
      const [ftm, fta] = parseMadeAtt(sm["freeThrowsMade-freeThrowsAttempted"]);
      const oreb = Number(sm.offensiveRebounds || 0);
      const dreb = Number(sm.defensiveRebounds || 0);
      const to = Number(sm.totalTurnovers || sm.turnovers || 0);
      const parsed = {
        fgm, fga, tpm, tpa, ftm, fta, oreb, dreb, reb: oreb + dreb,
        ast: Number(sm.assists || 0), to,
        largest_lead: Number(sm.largestLead || 0),
        poss: Number(Math.max(1, fga + 0.475 * fta - oreb + to).toFixed(1)),
      };
      if (tid === hid) boxOut.home = parsed;
      else if (tid === aid) boxOut.away = parsed;
    }

    const pInfo = new Map();
    for (const grp of (data.boxscore && data.boxscore.players) || []) {
      const tid = Number((grp.team && grp.team.id) || 0);
      const tnm = tid === hid ? hName : aName;
      const st0 = (grp.statistics || [])[0] || {};
      const keys = st0.keys || st0.names || [];
      const iPts = keys.indexOf("points") !== -1 ? keys.indexOf("points") : keys.indexOf("PTS");
      const iReb = keys.indexOf("rebounds") !== -1 ? keys.indexOf("rebounds") : keys.indexOf("REB");
      const iAst = keys.indexOf("assists") !== -1 ? keys.indexOf("assists") : keys.indexOf("AST");
      for (const a of st0.athletes || []) {
        const pid = Number((a.athlete && a.athlete.id) || 0);
        const st = a.stats || [];
        if (pid) {
          pInfo.set(`${pid}:${tid}`, {
            name: (a.athlete && a.athlete.displayName) || "Player",
            team: tnm,
            pts: iPts >= 0 ? Number(st[iPts] || 0) : 0,
            reb: iReb >= 0 ? Number(st[iReb] || 0) : 0,
            ast: iAst >= 0 ? Number(st[iAst] || 0) : 0,
          });
        }
      }
    }
    const wpaLeaders = [...wpaMap.entries()]
      .sort((a, b) => b[1] - a[1])
      .slice(0, 8)
      .map(([k, val]) => {
        const pi = pInfo.get(k) || { name: "Player", team: "", pts: 0, reb: 0, ast: 0 };
        return { ...pi, wpa: Number((val * 100).toFixed(2)) };
      });

    return {
      id: String(gameId),
      season: yrNum,
      date: dateIso,
      home: hName, home_id: hid, home_score: hs, home_wp: Number(homeWp.toFixed(4)),
      away: aName, away_id: aid, away_score: as_, away_wp: Number((1 - homeWp).toFixed(4)),
      neutral: hc.neutralSite ? 1 : 0,
      conf_game: hc.conferenceCompetition ? 1 : 0,
      ot: Math.max(0, Number(((hc.status && hc.status.period) || REG_PERIODS) - REG_PERIODS)),
      location: loc,
      curve,
      box: boxOut,
      wpa_leaders: wpaLeaders,
      source: "espn_live_fallback",
    };
  }

  async function renderGameChart(gameId) {
    setActiveNav("game");
    const app = $("#app");
    app.innerHTML = `<div class="loading">Loading game play-by-play &amp; box score...</div>`;
    let g = null;
    try {
      g = await fetchJson(`data/games/${gameId}.json`);
    } catch {
      try {
        g = await fetchLiveEspnGameSummary(gameId);
      } catch {
        // Final fallback: pull basic metadata from current season JSON if available
        const sd = await getSeason(state.currentSeason).catch(() => null);
        const found = sd && (sd.games || []).find((x) => String(x.id) === String(gameId));
        if (found) {
          g = {
            id: String(found.id), season: state.currentSeason, date: found.date,
            home: found.home, home_id: found.home_id, home_score: found.hs, home_wp: found.h_wp != null ? found.h_wp : 0.5,
            away: found.away, away_id: found.away_id, away_score: found.as, away_wp: found.a_wp != null ? found.a_wp : 0.5,
            neutral: found.neut, conf_game: found.conf, ot: found.ot, location: found.loc || "", vid: found.vid || "",
            curve: [], box: { home: {}, away: {} }, wpa_leaders: [],
          };
        }
      }
    }
    if (!g) {
      app.innerHTML = `<div class="card empty-state">Game ${esc(gameId)} could not be loaded. <a href="#today">Back to Games</a></div>`;
      return;
    }
    await getVenuesIndex().catch(() => {});

    const curve = g.curve || [];
    const bh = (g.box && g.box.home) || {};
    const ba = (g.box && g.box.away) || {};
    const homeWon = g.home_score > g.away_score;

    app.innerHTML = `
      <div style="margin-bottom:12px"><a href="javascript:history.back()">← Back</a></div>
      <div class="card hero-card">
        <div>
          <div style="font-size:.82rem;color:var(--text-muted)">${fmtDateShort(g.date)}${g.location ? ` · ${venueLink(g.location, null, g.vid)}` : ""}${g.neutral ? ' · <span class="badge badge-neu">Neutral Site</span>' : ""}${g.conf_game ? " · Conference Game" : ""}</div>
          <h1 style="margin:4px 0;font-size:1.6rem">
            <a href="#team/${g.season}/${g.away_id}">${esc(g.away)}</a> ${g.away_score}
            &nbsp;@&nbsp;
            <a href="#team/${g.season}/${g.home_id}">${esc(g.home)}</a> ${g.home_score}
            ${g.ot ? `<span class="badge badge-neu">${g.ot}OT</span>` : ""}
          </h1>
        </div>
        <div class="toolbar-group">
          <div class="kpi-card" style="padding:6px 14px;border-left:1px solid var(--border)">
            <div class="kpi-label">${esc(g.away)} Cume WP</div>
            <div class="kpi-value" style="font-size:1.3rem">${(g.away_wp * 100).toFixed(1)}%</div>
          </div>
          <div class="kpi-card" style="padding:6px 14px;border-left:1px solid var(--border)">
            <div class="kpi-label">${esc(g.home)} Cume WP</div>
            <div class="kpi-value" style="font-size:1.3rem">${(g.home_wp * 100).toFixed(1)}%</div>
          </div>
        </div>
      </div>

      <div class="card" style="margin-bottom:18px">
        <h3 class="section-title">Play-by-Play Win Probability (${esc(g.home)} Win %)</h3>
        ${curve.length
          ? `<div class="chart-box"><canvas id="game-wp-canvas"></canvas></div>`
          : `<div class="empty-state">Play-by-play timeline was not available from ESPN for this game — Cumulative Win Probability was estimated from the final score margin.</div>`}
        <div style="font-size:.78rem;color:var(--text-muted);margin-top:8px">
          ${g.pregame_spread != null ? `Pre-game spread: <strong>${esc(g.home)} ${fmtSigned(-g.pregame_spread, 1)}</strong> · ` : ""}Final outcome: <strong>${esc(homeWon ? g.home : g.away)}</strong> won by ${Math.abs(g.home_score - g.away_score)} ·
          SevenOvertimes Cumulative Win Probability weights late-game performance while preventing garbage-time points from distorting team evaluation.
        </div>
      </div>

      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px">
        <div class="card">
          <h3 class="section-title">Box Score Comparison</h3>
          <table class="data-table">
            <thead><tr><th>Stat</th><th class="num">${esc(g.away)}</th><th class="num">${esc(g.home)}</th></tr></thead>
            <tbody>
              <tr><td>Field Goals</td><td class="num">${ba.fgm != null ? ba.fgm : "—"}-${ba.fga != null ? ba.fga : "—"}</td><td class="num">${bh.fgm != null ? bh.fgm : "—"}-${bh.fga != null ? bh.fga : "—"}</td></tr>
              <tr><td>3-Pointers</td><td class="num">${ba.tpm != null ? ba.tpm : "—"}-${ba.tpa != null ? ba.tpa : "—"}</td><td class="num">${bh.tpm != null ? bh.tpm : "—"}-${bh.tpa != null ? bh.tpa : "—"}</td></tr>
              <tr><td>Free Throws</td><td class="num">${ba.ftm != null ? ba.ftm : "—"}-${ba.fta != null ? ba.fta : "—"}</td><td class="num">${bh.ftm != null ? bh.ftm : "—"}-${bh.fta != null ? bh.fta : "—"}</td></tr>
              <tr><td>Rebounds (Off)</td><td class="num">${ba.reb != null ? ba.reb : "—"} (${ba.oreb != null ? ba.oreb : "—"})</td><td class="num">${bh.reb != null ? bh.reb : "—"} (${bh.oreb != null ? bh.oreb : "—"})</td></tr>
              <tr><td>Assists</td><td class="num">${ba.ast != null ? ba.ast : "—"}</td><td class="num">${bh.ast != null ? bh.ast : "—"}</td></tr>
              <tr><td>Turnovers</td><td class="num">${ba.to != null ? ba.to : "—"}</td><td class="num">${bh.to != null ? bh.to : "—"}</td></tr>
              <tr><td>Est. Possessions</td><td class="num">${ba.poss != null ? ba.poss : "—"}</td><td class="num">${bh.poss != null ? bh.poss : "—"}</td></tr>
              <tr><td>Largest Lead</td><td class="num">${ba.largest_lead != null ? ba.largest_lead : "—"}</td><td class="num">${bh.largest_lead != null ? bh.largest_lead : "—"}</td></tr>
            </tbody>
          </table>
        </div>

        <div class="card">
          <h3 class="section-title">Top Win Probability Added (WPA)</h3>
          <table class="data-table">
            <thead><tr><th>Player</th><th>Team</th><th class="num">Pts/Reb/Ast</th><th class="num">WPA</th></tr></thead>
            <tbody>
              ${(g.wpa_leaders || [])
                .map(
                  (p) => `<tr>
                    <td><strong>${esc(p.name || "Player")}</strong></td>
                    <td>${esc(p.team)}</td>
                    <td class="num">${p.pts}/${p.reb}/${p.ast}</td>
                    <td class="num"><span class="badge ${p.wpa >= 0 ? "badge-pos" : "badge-neg"}">${fmtSigned(p.wpa, 1)}%</span></td>
                  </tr>`
                )
                .join("") || `<tr><td colspan="4" class="empty-state">No player WPA data available.</td></tr>`}
            </tbody>
          </table>
        </div>
      </div>
    `;

    if (curve.length && window.Chart) {
      const ctx = $("#game-wp-canvas").getContext("2d");
      const labels = curve.map((c) => {
        const per = c[0];
        const m = c[1];
        if (per > REG_PERIODS) return `OT${per - REG_PERIODS} ${m.toFixed(1)}m`;
        const elapsed = Math.max(0, 40 - m);
        return `${elapsed.toFixed(1)}m`;
      });
      const chart = new Chart(ctx, {
        type: "line",
        data: {
          labels,
          datasets: [
            {
              label: `${g.home} Win Prob %`,
              data: curve.map((c) => Number((c[2] * 100).toFixed(1))),
              borderColor: "#0f4c81",
              backgroundColor: "rgba(15, 76, 129, 0.14)",
              fill: { target: { value: 50 }, above: "rgba(21,128,61,0.16)", below: "rgba(185,28,28,0.14)" },
              borderWidth: 2.2,
              pointRadius: 0,
              pointHoverRadius: 5,
              tension: 0.15,
            },
            {
              label: "50% Toss-Up",
              data: curve.map(() => 50),
              borderColor: "rgba(120,130,145,0.5)",
              borderDash: [5, 5],
              borderWidth: 1,
              pointRadius: 0,
              fill: false,
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          interaction: { mode: "index", intersect: false },
          scales: {
            y: { min: 0, max: 100, ticks: { callback: (v) => v + "%" } },
            x: { ticks: { maxTicksLimit: 10 }, title: { display: true, text: "Game Time Elapsed" } },
          },
          plugins: {
            legend: { display: false },
            tooltip: {
              callbacks: {
                title: (items) => {
                  const pt = curve[items[0].dataIndex];
                  return `${pt[1].toFixed(1)} min left · Score ${pt[4]} (${g.home} ${pt[3] >= 0 ? "+" : ""}${pt[3]})`;
                },
                label: (item) => {
                  if (item.datasetIndex !== 0) return null;
                  const pt = curve[item.dataIndex];
                  return [`${g.home} Win Prob: ${item.parsed.y}%`, pt[5] || ""];
                },
              },
            },
          },
        },
      });
      state.charts.push(chart);
    }
  }

  async function renderConferences() {
    setActiveNav("conferences");
    const season = state.currentSeason;
    const data = await getSeason(season);
    const pf = buildProjectedField(data, null);

    // Count projected NCAA tournament bids & bubble teams by conference
    const bidsByConf = new Map();
    const bubbleByConf = new Map();
    for (const t of pf.seeded) {
      bidsByConf.set(t.conf, (bidsByConf.get(t.conf) || 0) + 1);
    }
    for (const t of [...pf.firstFourOut, ...pf.nextFourOut]) {
      bubbleByConf.set(t.conf, (bubbleByConf.get(t.conf) || 0) + 1);
    }

    const enrichedConfs = (data.conferences || []).map((c) => ({
      ...c,
      proj_bids: bidsByConf.get(c.conf) || 0,
      bubble: bubbleByConf.get(c.conf) || 0,
    }));
    const confs = sortItems(enrichedConfs, state.confSort.sortKey, state.confSort.sortDir);
    const multiBid = [...enrichedConfs]
      .filter((c) => c.proj_bids >= 2)
      .sort((a, b) => b.proj_bids - a.proj_bids || a.rank - b.rank);

    $("#app").innerHTML = `
      <h2 class="section-title">${season - 1}-${String(season).slice(-2)} Conference Rankings &amp; Likely NCAA Bids (${confs.length} Conferences)</h2>
      ${multiBid.length ? `
        <div class="card" style="margin-bottom:16px">
          <div style="font-size:.78rem;font-weight:700;text-transform:uppercase;letter-spacing:.04em;color:var(--text-muted);margin-bottom:8px">
            Projected Multi-Bid Conferences (68-Team Field)
          </div>
          <div class="resume-pills">
            ${multiBid.map((c) => `<a class="resume-pill" href="#conference/${season}/${encodeURIComponent(c.conf)}" style="text-decoration:none;color:inherit">
              <span class="meta-lbl">${esc(c.conf)}</span>
              <strong>${c.proj_bids} ${c.proj_bids === 1 ? "bid" : "bids"}</strong>
              ${c.bubble ? `<span style="font-size:.68rem;color:var(--text-muted)">+${c.bubble} bubble</span>` : ""}
            </a>`).join("")}
          </div>
        </div>` : ""}
      <div class="table-wrap">
        <table class="data-table" id="conf-table">
          <thead>
            <tr>
              <th data-sort="rank">Rk</th>
              <th data-sort="conf">Conference</th>
              <th data-sort="teams" class="num">Teams</th>
              <th data-sort="proj_bids" class="num">Likely Bids</th>
              <th data-sort="avg_rating" class="num">Avg Rating</th>
              <th data-sort="top3_rating" class="num">Top-3 Avg</th>
              <th data-sort="avg_wp" class="num">Avg Win Prob</th>
              <th data-sort="avg_sos" class="num">Avg SOS</th>
              <th data-sort="w" class="num">Combined W-L</th>
              <th>Top Team</th>
            </tr>
          </thead>
          <tbody>
            ${confs
              .map(
                (c) => `<tr>
                  <td class="rank-num">${c.rank}</td>
                  <td><strong>${confLink(c.conf, season)}</strong></td>
                  <td class="num">${c.teams}</td>
                  <td class="num">${c.proj_bids >= 2
                    ? `<span class="badge badge-pos">${c.proj_bids}</span>`
                    : `<span class="badge badge-neu">${c.proj_bids}</span>`}${c.bubble ? ` <span class="sub-rank">+${c.bubble} bub</span>` : ""}</td>
                  <td class="num"><strong>${fmtDec(c.avg_rating, 4)}</strong></td>
                  <td class="num">${fmtDec(c.top3_rating, 4)}</td>
                  <td class="num">${fmtPct(c.avg_wp, 1)}</td>
                  <td class="num">${fmtDec(c.avg_sos, 3)}</td>
                  <td class="num">${c.w}-${c.l}</td>
                  <td>#${c.top_team_rank} ${esc(c.top_team)}</td>
                </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    `;

    document.querySelectorAll("#conf-table thead th[data-sort]").forEach((th) => {
      th.addEventListener("click", () => {
        const k = th.dataset.sort;
        if (state.confSort.sortKey === k) state.confSort.sortDir = state.confSort.sortDir === "asc" ? "desc" : "asc";
        else { state.confSort.sortKey = k; state.confSort.sortDir = k === "rank" || k === "conf" ? "asc" : "desc"; }
        renderConferences();
      });
    });
  }

  async function renderConferenceDetail(seasonParam, confParam) {
    setActiveNav("conferences");
    const season = Number(seasonParam) || state.currentSeason;
    const confName = decodeURIComponent(confParam || "");
    const [data, draftData] = await Promise.all([
      getSeason(season),
      getNbaMockDraft(),
    ]);
    const members = (data.teams || []).filter((t) => t.conf === confName);
    const cInfo = (data.conferences || []).find((c) => c.conf === confName);

    const pf = buildProjectedField(data, null);
    const seedByTid = new Map(pf.seeded.map((t) => [t.team_id, t]));
    const ffoIds = new Set(pf.firstFourOut.map((t) => t.team_id));
    const nfoIds = new Set(pf.nextFourOut.map((t) => t.team_id));
    const confBids = pf.seeded.filter((t) => t.conf === confName);
    const confBubble = [...pf.firstFourOut, ...pf.nextFourOut].filter((t) => t.conf === confName);

    // Build conference-wide player pool from member rosters (fallback to season players list for older archives)
    const rosterPool = [];
    for (const t of members) {
      for (const rp of t.roster || []) {
        rosterPool.push({
          ...rp,
          team: t.team,
          team_id: t.team_id,
          conf: confName,
        });
      }
    }
    const confPlayerPool = rosterPool.length
      ? rosterPool
      : (data.players || []).filter((p) => p.conf === confName);
    const showDraftCol = Boolean(!IS_WOMEN && draftData && draftData.draft_year && Number(season) === Number(draftData.draft_year));

    $("#app").innerHTML = `
      <div style="margin-bottom:12px"><a href="#conferences">← All Conferences</a></div>
      <div class="card hero-card">
        <div>
          <h1 style="margin:0">${esc(confName)} <span style="color:var(--accent)">${cInfo ? "#" + cInfo.rank : ""}</span></h1>
          <div style="color:var(--text-muted)">${season - 1}-${String(season).slice(-2)} Season · ${members.length} Teams</div>
        </div>
        ${
          cInfo
            ? `<div class="toolbar-group">
                 <div class="kpi-card" style="padding:6px 14px;border-left:1px solid var(--border)"><div class="kpi-label">Likely NCAA Bids</div><div class="kpi-value" style="font-size:1.25rem;color:var(--accent)">${confBids.length}${confBubble.length ? ` <span class="sub-rank">+${confBubble.length} bubble</span>` : ""}</div></div>
                 <div class="kpi-card" style="padding:6px 14px;border-left:1px solid var(--border)"><div class="kpi-label">Avg Rating</div><div class="kpi-value" style="font-size:1.25rem">${fmtDec(cInfo.avg_rating, 4)}</div></div>
                 <div class="kpi-card" style="padding:6px 14px;border-left:1px solid var(--border)"><div class="kpi-label">Top-3 Rating</div><div class="kpi-value" style="font-size:1.25rem">${fmtDec(cInfo.top3_rating, 4)}</div></div>
                 <div class="kpi-card" style="padding:6px 14px;border-left:1px solid var(--border)"><div class="kpi-label">Avg SOS</div><div class="kpi-value" style="font-size:1.25rem">${fmtDec(cInfo.avg_sos, 3)}</div></div>
               </div>`
            : ""
        }
      </div>
      <div class="table-wrap" style="margin-bottom:20px">
        <table class="data-table">
          <thead>
            <tr>
              <th>Nat Rk</th><th>Team</th><th class="num">W-L</th><th class="num">Conf</th>
              <th class="num">Proj Conf</th><th>Projected Bid</th>
              <th class="num">Rating</th><th class="num">Avg WP</th><th class="num">SOS</th>
              <th class="num">Luck</th>
            </tr>
          </thead>
          <tbody>
            ${members
              .map((t) => {
                const sb = seedByTid.get(t.team_id);
                let bidCell = `<span style="color:var(--text-muted)">—</span>`;
                if (sb) {
                  bidCell = `<span class="badge ${sb.bidType === "Auto-Bid" ? "badge-pos" : "badge-neu"}">#${sb.seed} Seed${sb.bidType === "Auto-Bid" ? " (Auto)" : ""}${sb.isFirstFour ? " FF" : ""}</span>`;
                } else if (ffoIds.has(t.team_id)) {
                  bidCell = `<span class="badge badge-neg">First Four Out</span>`;
                } else if (nfoIds.has(t.team_id)) {
                  bidCell = `<span class="badge badge-neu">Next Four Out</span>`;
                }
                const projConf = t.proj_cw != null ? `${Math.round(t.proj_cw)}-${Math.round(t.proj_cl)}` : "—";
                return `<tr>
                  <td class="rank-num">${t.rank}</td>
                  <td>${teamLink(t.team, t.team_id, season, t.logo)}</td>
                  <td class="num">${t.w}-${t.l}</td>
                  <td class="num">${t.cw}-${t.cl}</td>
                  <td class="num">${projConf}</td>
                  <td>${bidCell}</td>
                  <td class="num"><strong>${fmtDec(t.rating, 4)}</strong></td>
                  <td class="num">${fmtPct(t.avg_wp, 1)}</td>
                  <td class="num">${fmtDec(t.sos, 3)}</td>
                  <td class="num">${luckBadge(t.luck)}</td>
                </tr>`;
              })
              .join("")}
          </tbody>
        </table>
      </div>
      ${
        confPlayerPool.length
          ? `<div class="card" id="conf-players-card">
               <div class="toolbar" style="margin-bottom:10px">
                 <h2 class="section-title" style="margin:0">${esc(confName)} Player WPA Leaderboard (${season - 1}-${String(season).slice(-2)})</h2>
                 <div class="toolbar-group">
                   <button id="cpl-conf-only-btn" class="pill-btn" type="button">Conference Games Only</button>
                   <button id="cpl-fr-btn" class="pill-btn" type="button">Freshmen Only</button>
                   ${showDraftCol ? `<button id="cpl-draft-btn" class="pill-btn" type="button">NBA Draft Prospects</button>` : ""}
                   <select id="cpl-yr" class="select">
                     <option value="">All Classes</option>
                     <option value="FR">Freshmen (FR)</option>
                     <option value="SO">Sophomores (SO)</option>
                     <option value="JR">Juniors (JR)</option>
                     <option value="SR">Seniors / Grad (SR)</option>
                   </select>
                   <input id="cpl-search" class="input" type="search" placeholder="Search player or team..." />
                 </div>
               </div>
               <div class="table-wrap">
                 <table class="data-table" id="conf-players-table">
                   <thead>
                     <tr>
                       <th>Rk</th>
                       <th data-csort="name">Player</th>
                       ${showDraftCol ? `<th data-csort="draft_rank">NBA Draft</th>` : ""}
                       <th data-csort="team">Team</th>
                       <th data-csort="yr">Class</th>
                       <th data-csort="pos">Pos</th>
                       <th data-csort="gp" class="num">GP</th>
                       <th data-csort="ppg" class="num">PPG</th>
                       <th data-csort="rpg" class="num">RPG</th>
                       <th data-csort="apg" class="num">APG</th>
                       <th data-csort="wpa" class="num">Total WPA</th>
                     </tr>
                   </thead>
                   <tbody id="conf-players-tbody"></tbody>
                 </table>
               </div>
               <div id="conf-players-foot" style="margin-top:10px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;font-size:.8rem;color:var(--text-muted)"></div>
             </div>`
          : ""
      }
    `;

    if (confPlayerPool.length && $("#conf-players-tbody")) {
      let cConfOnly = false;
      let cYr = "";
      let cDraftOnly = false;
      let cSearch = "";
      let cSortKey = "wpa";
      let cSortDir = "desc";
      let cShowAll = false;

      const drawConfPlayers = () => {
        $("#cpl-conf-only-btn").classList.toggle("active", cConfOnly);
        $("#cpl-fr-btn").classList.toggle("active", cYr === "FR");
        $("#cpl-yr").value = cYr;
        const draftBtn = $("#cpl-draft-btn");
        if (draftBtn) draftBtn.classList.toggle("active", cDraftOnly);

        const q = cSearch.trim().toLowerCase();
        const rows = [];
        for (const p of confPlayerPool) {
          if (cConfOnly && !(p.cgp > 0)) continue;
          const dInfo = showDraftCol ? getPlayerDraftInfo(p, season, draftData, p.team_id) : null;
          if (cDraftOnly && !dInfo) continue;
          if (cYr && normYrCode(p.yr) !== cYr) continue;
          if (q && !(p.name || "").toLowerCase().includes(q) && !(p.team || "").toLowerCase().includes(q)) continue;
          rows.push({
            ...p,
            _gp: cConfOnly ? p.cgp : p.gp,
            _ppg: cConfOnly ? p.cppg : p.ppg,
            _rpg: cConfOnly ? p.crpg : p.rpg,
            _apg: cConfOnly ? p.capg : p.apg,
            _wpa: cConfOnly ? p.cwpa : p.wpa,
            _draft: dInfo,
            _draft_rank: dInfo ? dInfo.rank : 999,
          });
        }
        const keyMap = { gp: "_gp", ppg: "_ppg", rpg: "_rpg", apg: "_apg", wpa: "_wpa", draft_rank: "_draft_rank" };
        rows.sort((a, b) => {
          const ak = keyMap[cSortKey] || cSortKey;
          const va = a[ak], vb = b[ak];
          if (typeof va === "string" || typeof vb === "string") {
            return cSortDir === "asc"
              ? String(va || "").localeCompare(String(vb || ""))
              : String(vb || "").localeCompare(String(va || ""));
          }
          const diff = (va != null ? Number(va) : -999) - (vb != null ? Number(vb) : -999);
          return cSortDir === "asc" ? diff : -diff;
        });

        document.querySelectorAll("#conf-players-table thead th[data-csort]").forEach((th) => {
          th.classList.remove("sort-asc", "sort-desc");
          if (th.dataset.csort === cSortKey) th.classList.add(cSortDir === "asc" ? "sort-asc" : "sort-desc");
        });

        const limit = cShowAll ? rows.length : 40;
        const shown = rows.slice(0, limit);
        const colSpan = showDraftCol ? 11 : 10;
        $("#conf-players-tbody").innerHTML = shown.length
          ? shown.map((p, idx) => {
              const yrCode = normYrCode(p.yr);
              const wpaVal = p._wpa != null ? Number(p._wpa) : null;
              const wpaCls = wpaVal == null ? "badge-neu" : wpaVal >= 0 ? "badge-pos" : "badge-neg";
              const teamIdParam = p.team_id || encodeURIComponent(p.team);
              return `<tr>
                <td class="rank-num">${idx + 1}</td>
                <td>${playerLink(p.name, p.pid, p.team_id, season)}</td>
                ${showDraftCol ? `<td>${p._draft ? nbaDraftBadge(p._draft, draftData, true) : `<span style="color:var(--text-muted)">—</span>`}</td>` : ""}
                <td><a href="#team/${season}/${teamIdParam}">${esc(p.team)}</a></td>
                <td>${yrCode ? `<span class="badge ${yrCode === "FR" ? "badge-pos" : "badge-neu"}">${esc(yrCode)}</span>` : "—"}</td>
                <td>${esc(p.pos || "—")}</td>
                <td class="num">${p._gp != null ? p._gp : "—"}</td>
                <td class="num">${p._ppg != null ? fmtDec(p._ppg, 1) : "—"}</td>
                <td class="num">${p._rpg != null ? fmtDec(p._rpg, 1) : "—"}</td>
                <td class="num">${p._apg != null ? fmtDec(p._apg, 1) : "—"}</td>
                <td class="num">${wpaVal != null ? `<span class="badge ${wpaCls}">${fmtSigned(wpaVal, 3)}</span>` : "—"}</td>
              </tr>`;
            }).join("")
          : `<tr><td colspan="${colSpan}" class="empty-state">${
              cConfOnly
                ? `No conference-game player WPA stats recorded yet for ${esc(confName)} in ${season - 1}-${String(season).slice(-2)}.`
                : `No players found matching these filters.`
            }</td></tr>`;

        const foot = $("#conf-players-foot");
        foot.innerHTML = `
          <span>Showing ${shown.length} of ${rows.length} ${esc(confName)} player${rows.length === 1 ? "" : "s"}${cConfOnly ? " (Conference Games Only)" : ""}</span>
          ${rows.length > 40 ? `<button class="btn btn-secondary" type="button" id="cpl-toggle-all" style="padding:4px 10px;font-size:.78rem">${cShowAll ? "Show Top 40" : `Show All (${rows.length})`}</button>` : ""}
        `;
        const togBtn = $("#cpl-toggle-all");
        if (togBtn) {
          togBtn.addEventListener("click", () => {
            cShowAll = !cShowAll;
            drawConfPlayers();
          });
        }
      };

      $("#cpl-conf-only-btn").addEventListener("click", () => { cConfOnly = !cConfOnly; drawConfPlayers(); });
      $("#cpl-fr-btn").addEventListener("click", () => { cYr = cYr === "FR" ? "" : "FR"; drawConfPlayers(); });
      $("#cpl-yr").addEventListener("change", (e) => { cYr = e.target.value; drawConfPlayers(); });
      $("#cpl-search").addEventListener("input", (e) => { cSearch = e.target.value; drawConfPlayers(); });
      const draftBtn = $("#cpl-draft-btn");
      if (draftBtn) draftBtn.addEventListener("click", () => { cDraftOnly = !cDraftOnly; drawConfPlayers(); });
      document.querySelectorAll("#conf-players-table thead th[data-csort]").forEach((th) => {
        th.addEventListener("click", () => {
          const k = th.dataset.csort;
          if (cSortKey === k) cSortDir = cSortDir === "asc" ? "desc" : "asc";
          else { cSortKey = k; cSortDir = (k === "name" || k === "team" || k === "yr" || k === "pos" || k === "draft_rank") ? "asc" : "desc"; }
          drawConfPlayers();
        });
      });
      drawConfPlayers();
    }
  }

  async function renderPlayers() {
    setActiveNav("players");
    const season = state.currentSeason;
    const [data, draftData] = await Promise.all([
      getSeason(season),
      getNbaMockDraft(),
    ]);
    const allPlayers = data.players || [];

    if (!allPlayers.length) {
      $("#app").innerHTML = `<div class="card empty-state">Player Win Probability Added (WPA) data begins in the 2015-16 season. Switch to 2016–${state.manifest.current_season} above!</div>`;
      return;
    }

    // Build Conference-Games-Only player pool (prefer precomputed data.conf_players, fallback to team rosters)
    let confPlayers = data.conf_players || [];
    if (!confPlayers.length) {
      const derived = [];
      for (const t of data.teams || []) {
        for (const rp of t.roster || []) {
          if (rp.cgp > 0) {
            derived.push({
              name: rp.name,
              team: t.team,
              team_id: t.team_id,
              conf: t.conf,
              yr: rp.yr,
              pos: rp.pos,
              pid: rp.pid,
              gp: rp.cgp,
              ppg: rp.cppg,
              rpg: rp.crpg,
              apg: rp.capg,
              wpa: rp.cwpa,
            });
          }
        }
      }
      derived.sort((a, b) => (b.wpa || 0) - (a.wpa || 0));
      confPlayers = derived.slice(0, 400).map((p, idx) => ({ ...p, rank: idx + 1 }));
    }

    const confs = [...new Set([...allPlayers, ...confPlayers].map((p) => p.conf).filter(Boolean))].sort();
    const validConfSet = new Set(confs);
    state.playerFilter.confs = (state.playerFilter.confs || []).filter((c) => validConfSet.has(c));
    const showDraftCol = Boolean(!IS_WOMEN && draftData && draftData.draft_year && Number(season) === Number(draftData.draft_year));

    if (window._plConfMsCleanup) {
      window._plConfMsCleanup();
      window._plConfMsCleanup = null;
    }

    $("#app").innerHTML = `
      <div class="toolbar">
        <h2 class="section-title" id="players-heading">${season - 1}-${String(season).slice(-2)} Player Win Probability Added (WPA) Leaders</h2>
        <div class="toolbar-group">
          <button id="pl-conf-only-btn" class="pill-btn ${state.playerFilter.confOnly ? "active" : ""}" type="button">Conference Games Only</button>
          <button id="pl-fr-btn" class="pill-btn ${state.playerFilter.yr === "FR" ? "active" : ""}" type="button">Freshmen Only</button>
          ${showDraftCol ? `<button id="pl-draft-btn" class="pill-btn ${state.playerFilter.draftOnly ? "active" : ""}" type="button">NBA Draft Prospects</button>` : ""}
          <select id="pl-yr" class="select">
            <option value="">All Classes</option>
            <option value="FR" ${state.playerFilter.yr === "FR" ? "selected" : ""}>Freshmen (FR)</option>
            <option value="SO" ${state.playerFilter.yr === "SO" ? "selected" : ""}>Sophomores (SO)</option>
            <option value="JR" ${state.playerFilter.yr === "JR" ? "selected" : ""}>Juniors (JR)</option>
            <option value="SR" ${state.playerFilter.yr === "SR" ? "selected" : ""}>Seniors / Grad (SR)</option>
          </select>
          <div class="conf-ms" id="pl-conf-ms">
            <button type="button" class="conf-ms-btn" id="pl-conf-btn" aria-haspopup="listbox" aria-expanded="false" aria-label="Filter by conferences">
              <span class="conf-ms-btn-label" id="pl-conf-btn-label">All Conferences</span>
              <span class="conf-ms-caret" aria-hidden="true">▾</span>
            </button>
            <div class="conf-ms-menu" id="pl-conf-menu" role="dialog" aria-label="Select conferences">
              <div class="conf-ms-head">
                <input id="pl-conf-search" class="conf-ms-search" type="search" placeholder="Filter conferences..." autocomplete="off" />
                <div class="conf-ms-actions">
                  <button type="button" class="conf-ms-action-btn" id="pl-conf-power">Power Confs</button>
                  <button type="button" class="conf-ms-action-btn" id="pl-conf-clear">Clear</button>
                </div>
              </div>
              <div class="conf-ms-list" id="pl-conf-list" role="listbox" aria-multiselectable="true"></div>
            </div>
          </div>
          <input id="pl-search" class="input" type="search" placeholder="Search player or team..." value="${esc(state.playerFilter.search)}" />
        </div>
      </div>
      <div class="conf-ms-chips" id="pl-conf-chips"></div>
      ${
        showDraftCol
          ? `<div class="draft-legend-bar">
               <span><strong>${draftData.draft_year} NBA Mock Draft Consensus</strong> (${esc((draftData.sources || []).map((x) => x.name).join(" · "))}):</span>
               <span class="badge badge-draft-top5">Top Pick (#1–5)</span>
               <span class="badge badge-draft-lottery">Lottery (#6–14)</span>
               <span class="badge badge-draft-first">1st Rd (#15–30)</span>
               <span class="badge badge-draft-second">2nd Rd (#31–60)</span>
             </div>`
          : ""
      }
      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>Rk</th><th>Player</th>${showDraftCol ? `<th>NBA Draft</th>` : ""}<th>Team</th><th>Conf</th><th>Class</th><th>Pos</th>
              <th class="num">GP</th><th class="num">PPG</th><th class="num">RPG</th><th class="num">APG</th>
              <th class="num" id="pl-wpa-th">Total WPA</th>
            </tr>
          </thead>
          <tbody id="players-tbody"></tbody>
        </table>
      </div>
    `;

    const msWrap = $("#pl-conf-ms");
    const msBtn = $("#pl-conf-btn");
    const msBtnLabel = $("#pl-conf-btn-label");
    const msSearch = $("#pl-conf-search");
    const msList = $("#pl-conf-list");
    const msChips = $("#pl-conf-chips");
    let lastConfCounts = new Map();

    function updateConfButtonAndChips() {
      const sel = state.playerFilter.confs || [];
      msBtn.classList.toggle("has-selection", sel.length > 0);
      if (sel.length === 0) {
        msBtnLabel.textContent = "All Conferences";
        msBtn.title = "All Conferences";
      } else if (sel.length === 1) {
        msBtnLabel.textContent = sel[0];
        msBtn.title = sel[0];
      } else if (sel.length === 2) {
        msBtnLabel.textContent = `${sel[0]}, ${sel[1]}`;
        msBtn.title = sel.join(", ");
      } else {
        msBtnLabel.textContent = `${sel.length} Conferences`;
        msBtn.title = sel.join(", ");
      }
      msChips.innerHTML = sel.length
        ? `${sel
            .map(
              (c) => `<span class="conf-ms-chip">${esc(c)}<button type="button" class="conf-ms-chip-rm" data-rm-conf="${esc(c)}" aria-label="Remove ${esc(c)}">×</button></span>`
            )
            .join("")}<button type="button" class="conf-ms-chips-clear" id="pl-conf-chips-clear">Clear all</button>`
        : "";
    }

    function drawConfList() {
      const cq = (msSearch.value || "").trim().toLowerCase();
      const selSet = new Set(state.playerFilter.confs || []);
      const visible = confs.filter((c) => !cq || c.toLowerCase().includes(cq));
      if (!visible.length) {
        msList.innerHTML = `<div class="conf-ms-empty">No matching conferences.</div>`;
        return;
      }
      const prevScroll = msList.scrollTop;
      msList.innerHTML = visible
        .map((c) => {
          const checked = selSet.has(c);
          const cnt = lastConfCounts.get(c) || 0;
          return `<label class="conf-ms-item${checked ? " selected" : ""}" role="option" aria-selected="${checked}">
            <span class="conf-ms-item-left">
              <input type="checkbox" value="${esc(c)}" ${checked ? "checked" : ""} />
              <span class="conf-ms-item-name">${esc(c)}</span>
            </span>
            <span class="conf-ms-count">${cnt}</span>
          </label>`;
        })
        .join("");
      msList.scrollTop = prevScroll;
    }

    function closeConfMenu() {
      msWrap.classList.remove("open");
      msBtn.setAttribute("aria-expanded", "false");
    }

    function openConfMenu() {
      msWrap.classList.add("open");
      msBtn.setAttribute("aria-expanded", "true");
      msSearch.value = "";
      drawConfList();
      requestAnimationFrame(() => msSearch.focus());
    }

    function draw() {
      const q = state.playerFilter.search.trim().toLowerCase();
      const selConfs = state.playerFilter.confs || [];
      const selConfSet = new Set(selConfs);
      const yf = state.playerFilter.yr;
      const confOnly = Boolean(state.playerFilter.confOnly);
      const draftOnly = showDraftCol && Boolean(state.playerFilter.draftOnly);

      $("#pl-conf-only-btn").classList.toggle("active", confOnly);
      $("#pl-fr-btn").classList.toggle("active", yf === "FR");
      $("#pl-yr").value = yf;
      const draftBtn = $("#pl-draft-btn");
      if (draftBtn) draftBtn.classList.toggle("active", draftOnly);

      $("#players-heading").textContent = `${season - 1}-${String(season).slice(-2)} Player WPA Leaders${confOnly ? " (Conference Games Only)" : ""}`;
      $("#pl-wpa-th").textContent = confOnly ? "Conf WPA" : "Total WPA";

      // If user filters to NBA Draft prospects, search full rosters too so injured/lower-WPA prospects still appear!
      let pool = confOnly ? confPlayers : allPlayers;
      if (draftOnly && !confOnly) {
        const seenPids = new Set(pool.map((p) => String(p.pid || p.name)));
        const extra = [];
        for (const t of data.teams || []) {
          for (const rp of t.roster || []) {
            if (seenPids.has(String(rp.pid || rp.name))) continue;
            if (getPlayerDraftInfo(rp, season, draftData, t.team_id)) {
              extra.push({ ...rp, team: t.team, team_id: t.team_id, conf: t.conf, rank: null });
            }
          }
        }
        if (extra.length) {
          pool = [...pool, ...extra].sort((a, b) => (b.wpa || 0) - (a.wpa || 0));
        }
      }

      // Compute counts per conference respecting all other active filters
      const preConfList = pool.filter((p) => {
        if (q && !p.name.toLowerCase().includes(q) && !p.team.toLowerCase().includes(q)) return false;
        if (yf && normYrCode(p.yr) !== yf) return false;
        if (draftOnly && !getPlayerDraftInfo(p, season, draftData, p.team_id)) return false;
        return true;
      });
      lastConfCounts = new Map();
      for (const p of preConfList) {
        if (p.conf) lastConfCounts.set(p.conf, (lastConfCounts.get(p.conf) || 0) + 1);
      }

      updateConfButtonAndChips();
      if (msWrap.classList.contains("open")) drawConfList();

      const list = selConfSet.size
        ? preConfList.filter((p) => selConfSet.has(p.conf))
        : preConfList;
      const colSpan = showDraftCol ? 12 : 11;
      $("#players-tbody").innerHTML = list
        .map((p, idx) => {
          const yrCode = normYrCode(p.yr);
          const rkDisplay = (yf || selConfSet.size || q || draftOnly)
            ? `${idx + 1}${p.rank ? ` <span class="sub-rank">(#${p.rank})</span>` : ""}`
            : `${p.rank || idx + 1}`;
          const teamIdParam = p.team_id || encodeURIComponent(p.team);
          const dInfo = showDraftCol ? getPlayerDraftInfo(p, season, draftData, p.team_id) : null;
          const wpaVal = p.wpa != null ? Number(p.wpa) : null;
          const wpaCls = wpaVal == null ? "badge-neu" : wpaVal >= 0 ? "badge-pos" : "badge-neg";
          return `<tr>
            <td class="rank-num">${rkDisplay}</td>
            <td>${playerLink(p.name, p.pid, p.team_id, season)}</td>
            ${showDraftCol ? `<td>${dInfo ? nbaDraftBadge(dInfo, draftData, true) : `<span style="color:var(--text-muted)">—</span>`}</td>` : ""}
            <td><a href="#team/${season}/${teamIdParam}">${esc(p.team)}</a></td>
            <td>${confLink(p.conf, season)}</td>
            <td>${yrCode ? `<span class="badge ${yrCode === "FR" ? "badge-pos" : "badge-neu"}">${esc(yrCode)}</span>` : "—"}</td>
            <td>${esc(p.pos || "—")}</td>
            <td class="num">${p.gp != null ? p.gp : "—"}</td>
            <td class="num">${p.ppg != null ? fmtDec(p.ppg, 1) : "—"}</td>
            <td class="num">${p.rpg != null ? fmtDec(p.rpg, 1) : "—"}</td>
            <td class="num">${p.apg != null ? fmtDec(p.apg, 1) : "—"}</td>
            <td class="num">${wpaVal != null ? `<span class="badge ${wpaCls}">${fmtSigned(wpaVal, 3)}</span>` : "—"}</td>
          </tr>`;
        })
        .join("") || `<tr><td colspan="${colSpan}" class="empty-state">${
          confOnly && !confPlayers.length
            ? `No conference-game Player WPA stats recorded yet for ${season - 1}-${String(season).slice(-2)}. Toggle off "Conference Games Only" to view full-season leaders.`
            : `No players found matching these filters.`
        }</td></tr>`;
    }

    msBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      if (msWrap.classList.contains("open")) closeConfMenu();
      else openConfMenu();
    });
    msSearch.addEventListener("input", () => drawConfList());
    msSearch.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        closeConfMenu();
        msBtn.focus();
      }
    });
    msList.addEventListener("change", (e) => {
      const cb = e.target;
      if (!cb || cb.type !== "checkbox") return;
      const val = cb.value;
      const next = new Set(state.playerFilter.confs || []);
      if (cb.checked) next.add(val);
      else next.delete(val);
      state.playerFilter.confs = confs.filter((c) => next.has(c));
      draw();
    });
    $("#pl-conf-power").addEventListener("click", () => {
      const availPower = confs.filter((c) => POWER_CONFS.has(c));
      const cur = state.playerFilter.confs || [];
      const isExactPower = cur.length === availPower.length && availPower.every((c) => cur.includes(c));
      state.playerFilter.confs = isExactPower ? [] : availPower;
      draw();
    });
    $("#pl-conf-clear").addEventListener("click", () => {
      state.playerFilter.confs = [];
      draw();
    });
    msChips.addEventListener("click", (e) => {
      const rmBtn = e.target.closest("[data-rm-conf]");
      if (rmBtn) {
        const target = rmBtn.dataset.rmConf;
        state.playerFilter.confs = (state.playerFilter.confs || []).filter((c) => c !== target);
        draw();
        return;
      }
      if (e.target.closest("#pl-conf-chips-clear")) {
        state.playerFilter.confs = [];
        draw();
      }
    });
    const onDocClick = (e) => {
      if (!document.body.contains(msWrap)) {
        document.removeEventListener("click", onDocClick);
        return;
      }
      if (!msWrap.contains(e.target)) closeConfMenu();
    };
    const onDocKey = (e) => {
      if (!document.body.contains(msWrap)) {
        document.removeEventListener("keydown", onDocKey);
        return;
      }
      if (e.key === "Escape" && msWrap.classList.contains("open")) {
        closeConfMenu();
        msBtn.focus();
      }
    };
    document.addEventListener("click", onDocClick);
    document.addEventListener("keydown", onDocKey);
    window._plConfMsCleanup = () => {
      document.removeEventListener("click", onDocClick);
      document.removeEventListener("keydown", onDocKey);
    };

    $("#pl-search").addEventListener("input", (e) => { state.playerFilter.search = e.target.value; draw(); });
    $("#pl-yr").addEventListener("change", (e) => { state.playerFilter.yr = e.target.value; draw(); });
    $("#pl-conf-only-btn").addEventListener("click", () => {
      state.playerFilter.confOnly = !state.playerFilter.confOnly;
      draw();
    });
    $("#pl-fr-btn").addEventListener("click", () => {
      state.playerFilter.yr = state.playerFilter.yr === "FR" ? "" : "FR";
      draw();
    });
    const draftBtn = $("#pl-draft-btn");
    if (draftBtn) {
      draftBtn.addEventListener("click", () => {
        state.playerFilter.draftOnly = !state.playerFilter.draftOnly;
        draw();
      });
    }
    draw();
  }

  async function renderPlayerDetail(seasonParam, teamParam, playerParam) {
    setActiveNav("players");
    const season = Number(seasonParam) || state.currentSeason;
    const [data, draftData] = await Promise.all([
      getSeason(season),
      getNbaMockDraft(),
    ]);
    const tDecoded = decodeURIComponent(teamParam || "");
    const pDecoded = decodeURIComponent(playerParam || "");

    let team = (data.teams || []).find((t) => String(t.team_id) === tDecoded) || null;
    let player = null;

    if (team && team.roster) {
      player =
        team.roster.find((p) => String(p.pid) === pDecoded) ||
        team.roster.find((p) => (p.name || "").toLowerCase() === pDecoded.toLowerCase());
    }
    if (!player) {
      for (const t of data.teams || []) {
        const hit = (t.roster || []).find(
          (p) => String(p.pid) === pDecoded || (p.name || "").toLowerCase() === pDecoded.toLowerCase()
        );
        if (hit) {
          team = t;
          player = hit;
          break;
        }
      }
    }
    if (!player) {
      const hitP = (data.players || []).find(
        (p) => String(p.pid) === pDecoded || (p.name || "").toLowerCase() === pDecoded.toLowerCase()
      );
      if (hitP) {
        player = hitP;
        team = (data.teams || []).find((t) => t.team_id === hitP.team_id || t.team === hitP.team) || null;
      }
    }

    const app = $("#app");
    if (!player) {
      app.innerHTML = `<div class="card empty-state">Player not found in Season ${season}. <a href="#players">Back to Player WPA Leaders</a></div>`;
      return;
    }

    const teamId = team ? team.team_id : player.team_id;
    const teamName = team ? team.team : (player.team || "");
    const confName = team ? team.conf : (player.conf || "");
    const yrCode = normYrCode(player.yr);
    const natEntry = (data.players || []).find((p) => (player.pid && p.pid === player.pid) || (p.name === player.name && p.team_id === teamId));
    const confEntry = (data.conf_players || []).find((p) => (player.pid && p.pid === player.pid) || (p.name === player.name && p.team_id === teamId));
    const draftInfo = getPlayerDraftInfo(player, season, draftData, teamId);
    const espnPlayerUrl = player.pid ? `https://www.espn.com/${ESPN_SPORT_SLUG}/player/_/id/${player.pid}` : "";

    // Compute conference WPA rank among all conference players
    let confWpaRank = null;
    let confPoolCount = 0;
    if (confName) {
      const confMembers = (data.teams || []).filter((t) => t.conf === confName);
      const allConfPl = [];
      for (const cm of confMembers) {
        for (const rp of cm.roster || []) {
          allConfPl.push({ ...rp, team_id: cm.team_id });
        }
      }
      allConfPl.sort((a, b) => (b.wpa || 0) - (a.wpa || 0));
      confPoolCount = allConfPl.length;
      const idx = allConfPl.findIndex((p) => (player.pid && p.pid === player.pid) || (p.name === player.name && p.team_id === teamId));
      if (idx >= 0) confWpaRank = idx + 1;
    }

    const sources = (draftData && draftData.sources) || [];
    const draftCardHtml = draftInfo
      ? `<div class="card draft-profile-card" style="margin-bottom:18px">
           <div class="toolbar" style="margin-bottom:10px">
             <h3 class="section-title" style="margin:0">${draftData.draft_year} NBA Mock Draft Projection ${nbaDraftBadge(draftInfo, draftData, false)}</h3>
             <span style="font-size:.78rem;color:var(--text-muted)">${draftData.updated_at ? `Updated ${fmtDateShort(draftData.updated_at.slice(0, 10))}` : ""} · Aggregated across ${sources.length} draft sites</span>
           </div>
           <div class="resume-pills" style="margin-bottom:14px">
             <div class="resume-pill"><span class="meta-lbl">Consensus Pick</span><strong style="color:var(--accent)">#${draftInfo.rank}</strong></div>
             <div class="resume-pill"><span class="meta-lbl">Projected Tier</span><strong>${esc(draftInfo.tier_label)}</strong></div>
             <div class="resume-pill"><span class="meta-lbl">Avg Site Rank</span><strong>${fmtDec(draftInfo.avg_rank, 1)}</strong></div>
             <div class="resume-pill"><span class="meta-lbl">High / Low</span><strong>#${draftInfo.high} / #${draftInfo.low}</strong></div>
             <div class="resume-pill"><span class="meta-lbl">Ranked On</span><strong>${draftInfo.num_sources} of ${sources.length} sites</strong></div>
           </div>
           <div class="table-wrap">
             <table class="data-table">
               <thead><tr><th>Mock Draft / Big Board Source</th><th class="num">Projected Pick</th><th>Projected Round</th><th>Link</th></tr></thead>
               <tbody>
                 ${sources.map((src) => {
                   const rk = draftInfo.ranks && draftInfo.ranks[src.id];
                   const rd = rk == null ? "Outside Top 60" : rk <= 5 ? "Top 5" : rk <= 14 ? "Lottery (1st Rd)" : rk <= 30 ? "1st Round" : "2nd Round";
                   return `<tr>
                     <td><strong>${esc(src.name)}</strong></td>
                     <td class="num">${rk != null ? `<strong>#${rk}</strong>` : `<span style="color:var(--text-muted)">Unranked</span>`}</td>
                     <td>${esc(rd)}</td>
                     <td><a href="${esc(src.url)}" target="_blank" rel="noopener">View Board ↗</a></td>
                   </tr>`;
                 }).join("")}
               </tbody>
             </table>
           </div>
         </div>`
      : "";

    const hasConfSplit = player.cgp != null && player.cgp > 0;
    const teammates = (team && team.roster ? team.roster : [])
      .filter((rp) => rp.pid !== player.pid && rp.name !== player.name)
      .slice(0, 10);

    app.innerHTML = `
      <div class="toolbar" style="margin-bottom:12px">
        <div>
          ${team ? `<a href="#team/${season}/${team.team_id}">← ${esc(team.team)}</a> · ` : ""}
          ${confName ? `${confLink(confName, season)} · ` : ""}
          <a href="#players">Player WPA Leaders</a>
        </div>
        ${espnPlayerUrl ? `<a class="pill-btn" href="${espnPlayerUrl}" target="_blank" rel="noopener" style="text-decoration:none">ESPN Player Page ↗</a>` : ""}
      </div>

      <div class="card hero-card">
        <div style="display:flex;align-items:center;gap:14px">
          ${team && team.logo ? `<img class="team-logo-lg" src="${esc(team.logo)}" alt="">` : ""}
          <div>
            <h1 style="margin:0;font-size:1.7rem;display:flex;align-items:center;flex-wrap:wrap;gap:10px">
              ${esc(player.name)}
              ${draftInfo ? nbaDraftBadge(draftInfo, draftData, false) : ""}
            </h1>
            <div style="color:var(--text-muted);margin-top:4px">
              ${team ? `<a href="#team/${season}/${team.team_id}"><strong>${esc(teamName)}</strong></a>` : esc(teamName)}
              ${confName ? ` · ${confLink(confName, season)}` : ""}
              ${yrCode ? ` · <span class="badge ${yrCode === "FR" ? "badge-pos" : "badge-neu"}">${esc(yrCode)}</span>` : ""}
              ${player.pos ? ` · ${esc(player.pos)}` : ""}
              · ${season - 1}-${String(season).slice(-2)} Season
            </div>
          </div>
        </div>
        <div class="toolbar-group">
          <div class="kpi-card" style="padding:6px 14px;border-left:1px solid var(--border)">
            <div class="kpi-label">PPG</div><div class="kpi-value" style="font-size:1.25rem">${player.ppg != null ? fmtDec(player.ppg, 1) : "—"}</div>
          </div>
          <div class="kpi-card" style="padding:6px 14px;border-left:1px solid var(--border)">
            <div class="kpi-label">RPG</div><div class="kpi-value" style="font-size:1.25rem">${player.rpg != null ? fmtDec(player.rpg, 1) : "—"}</div>
          </div>
          <div class="kpi-card" style="padding:6px 14px;border-left:1px solid var(--border)">
            <div class="kpi-label">APG</div><div class="kpi-value" style="font-size:1.25rem">${player.apg != null ? fmtDec(player.apg, 1) : "—"}</div>
          </div>
          <div class="kpi-card" style="padding:6px 14px;border-left:1px solid var(--border)">
            <div class="kpi-label">Total WPA</div>
            <div class="kpi-value" style="font-size:1.25rem;color:${(player.wpa || 0) >= 0 ? "var(--green)" : "var(--red)"}">${fmtSigned(player.wpa, 3)}</div>
            <div class="kpi-sub">${natEntry ? `Nat #${natEntry.rank}` : ""}${natEntry && confWpaRank ? " · " : ""}${confWpaRank ? `${esc(confName)} #${confWpaRank}/${confPoolCount}` : ""}</div>
          </div>
        </div>
      </div>

      ${draftCardHtml}

      <div class="card" style="margin-bottom:18px">
        <h3 class="section-title">Season Stats &amp; Conference Play Split (${season - 1}-${String(season).slice(-2)})</h3>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>Split</th><th class="num">GP</th><th class="num">MPG</th><th class="num">PPG</th>
                <th class="num">RPG</th><th class="num">APG</th><th class="num">SPG</th>
                <th class="num">BPG</th><th class="num">WPA</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td><strong>All Games</strong></td>
                <td class="num">${player.gp != null ? player.gp : "—"}</td>
                <td class="num">${player.mpg != null ? fmtDec(player.mpg, 1) : "—"}</td>
                <td class="num"><strong>${player.ppg != null ? fmtDec(player.ppg, 1) : "—"}</strong></td>
                <td class="num">${player.rpg != null ? fmtDec(player.rpg, 1) : "—"}</td>
                <td class="num">${player.apg != null ? fmtDec(player.apg, 1) : "—"}</td>
                <td class="num">${player.spg != null ? fmtDec(player.spg, 1) : "—"}</td>
                <td class="num">${player.bpg != null ? fmtDec(player.bpg, 1) : "—"}</td>
                <td class="num"><span class="badge ${(player.wpa || 0) >= 0 ? "badge-pos" : "badge-neg"}">${fmtSigned(player.wpa, 3)}</span></td>
              </tr>
              ${
                hasConfSplit
                  ? `<tr>
                       <td><strong>Conference Games</strong>${confEntry ? ` <span class="sub-rank">(Nat #${confEntry.rank})</span>` : ""}</td>
                       <td class="num">${player.cgp}</td>
                       <td class="num">${player.cmpg != null ? fmtDec(player.cmpg, 1) : "—"}</td>
                       <td class="num"><strong>${player.cppg != null ? fmtDec(player.cppg, 1) : "—"}</strong></td>
                       <td class="num">${player.crpg != null ? fmtDec(player.crpg, 1) : "—"}</td>
                       <td class="num">${player.capg != null ? fmtDec(player.capg, 1) : "—"}</td>
                       <td class="num">${player.cspg != null ? fmtDec(player.cspg, 1) : "—"}</td>
                       <td class="num">${player.cbpg != null ? fmtDec(player.cbpg, 1) : "—"}</td>
                       <td class="num"><span class="badge ${(player.cwpa || 0) >= 0 ? "badge-pos" : "badge-neg"}">${fmtSigned(player.cwpa, 3)}</span></td>
                     </tr>`
                  : `<tr><td colspan="9" style="color:var(--text-muted);font-size:.82rem">No conference-game stats recorded yet for ${esc(player.name)} in ${season - 1}-${String(season).slice(-2)}.</td></tr>`
              }
            </tbody>
          </table>
        </div>
      </div>

      ${
        teammates.length
          ? `<div class="card">
               <h3 class="section-title">${esc(teamName)} Teammates</h3>
               <div class="tree-row">
                 ${teammates.map((tm) => {
                   const td = getPlayerDraftInfo(tm, season, draftData, teamId);
                   return `<a class="tree-node" href="#player/${season}/${teamId}/${tm.pid || encodeURIComponent(tm.name)}">
                     <strong>${esc(tm.name)}</strong>
                     <span class="sub-rank">${tm.ppg != null ? fmtDec(tm.ppg, 1) + " ppg" : ""}</span>
                     ${td ? nbaDraftBadge(td, draftData, true) : ""}
                   </a>`;
                 }).join("")}
               </div>
             </div>`
          : ""
      }
    `;
  }

  async function renderStats() {
    setActiveNav("stats");
    const season = state.currentSeason;
    const data = await getSeason(season);
    const teams = data.teams || [];
    const confs = [...new Set(teams.map((t) => t.conf).filter(Boolean))].sort();
    const views = [
      ["all", "All Stats"],
      ["ff", "Four Factors"],
      ["lt", "Locks & Travel"],
    ];

    $("#app").innerHTML = `
      <div class="toolbar stats-toolbar">
        <h2 class="section-title">${season - 1}-${String(season).slice(-2)} Team Efficiency &amp; Four Factors</h2>
        <div class="toolbar-group stats-controls">
          <div class="toolbar-group stats-view-pills" role="group" aria-label="Column view">
            ${views
              .map(([id, lbl]) => `<button type="button" class="pill-btn ${state.statsFilter.view === id ? "active" : ""}" data-stview="${id}">${lbl}</button>`)
              .join("")}
          </div>
          <input id="st-search" class="input" type="search" placeholder="Search team..." value="${esc(state.statsFilter.search)}" />
          <select id="st-conf" class="select">
            <option value="">All Conferences</option>
            ${confs.map((c) => `<option value="${esc(c)}" ${state.statsFilter.conf === c ? "selected" : ""}>${esc(c)}</option>`).join("")}
          </select>
        </div>
      </div>
      <div class="stats-table-shell" id="stats-table-shell">
        <div class="stats-scroll-hint">Scroll horizontally for more columns, or use the column group buttons above.</div>
        <div class="stats-table-frame">
          <div class="table-wrap stats-table-wrap" id="stats-table-wrap">
            <table class="data-table stats-table stats-view-${esc(state.statsFilter.view)}" id="stats-table">
              <thead>
                <tr>
                  <th data-sort="rank" class="st-col-rk">Rk</th>
                  <th data-sort="team" class="st-col-team">Team</th>
                  <th data-sort="conf" class="st-col-conf">Conf</th>
                  <th data-sort="off_eff" class="num st-ff">Off Eff</th>
                  <th data-sort="def_eff" class="num st-ff">Def Eff</th>
                  <th data-sort="kp_pace" class="num st-ff">KP Pace</th>
                  <th data-sort="efg" class="num st-ff">eFG%</th>
                  <th data-sort="tp_pct" class="num st-ff">3P%</th>
                  <th data-sort="fg_pct" class="num st-ff">2P%</th>
                  <th data-sort="ft_pct" class="num st-ff">FT%</th>
                  <th data-sort="to_rate" class="num st-ff">TO%</th>
                  <th data-sort="tpa_rate" class="num st-ff">3PA/FGA</th>
                  <th data-sort="ast_rate" class="num st-ff">AST/FGM</th>
                  <th data-sort="lock_rate" class="num st-lt" title="Locks (3 straight defensive stops) per 100 defensive possessions">Locks/100</th>
                  <th data-sort="locks" class="num st-lt" title="Total Defensive Locks (3 consecutive stops)">Locks</th>
                  <th data-sort="crunch_game_pct" class="num st-lt" title="% of games entering Crunch Time (last 5 min or OT within 5 pts)">Crunch %</th>
                  <th data-sort="travel_miles" class="num st-lt st-col-travel" title="Total round-trip distance traveled in miles (click a team's miles to open Team Travel Leaderboard)">Travel (mi)</th>
                  <th data-sort="travel_trips" class="num st-lt-only" title="Total away &amp; neutral trips">Trips</th>
                  <th data-sort="travel_avg" class="num st-lt-only" title="Average round-trip miles per trip">Avg/Trip</th>
                </tr>
              </thead>
              <tbody id="stats-tbody"></tbody>
            </table>
          </div>
        </div>
      </div>
    `;

    const shell = $("#stats-table-shell");
    const wrap = $("#stats-table-wrap");
    const table = $("#stats-table");

    function updateScrollState() {
      if (!wrap || !shell) return;
      const maxScroll = wrap.scrollWidth - wrap.clientWidth;
      const hasOverflow = maxScroll > 2;
      shell.classList.toggle("has-overflow", hasOverflow);
      shell.classList.toggle("can-scroll-left", hasOverflow && wrap.scrollLeft > 2);
      shell.classList.toggle("can-scroll-right", hasOverflow && wrap.scrollLeft < maxScroll - 2);
    }

    function draw() {
      const f = state.statsFilter;
      table.className = `data-table stats-table stats-view-${f.view}`;
      const q = f.search.trim().toLowerCase();
      let list = teams.filter((t) => {
        if (q && !t.team.toLowerCase().includes(q) && !(t.conf || "").toLowerCase().includes(q)) return false;
        if (f.conf && t.conf !== f.conf) return false;
        return true;
      });
      list = sortItems(list, f.sortKey, f.sortDir);
      document.querySelectorAll("#stats-table thead th").forEach((th) => {
        th.classList.remove("sort-asc", "sort-desc");
        if (th.dataset.sort === f.sortKey) th.classList.add(f.sortDir === "asc" ? "sort-asc" : "sort-desc");
      });
      const tbody = $("#stats-tbody");
      if (!list.length) {
        tbody.innerHTML = `<tr><td colspan="19" class="empty-state">No teams match your current filter.</td></tr>`;
        updateScrollState();
        return;
      }
      tbody.innerHTML = list
        .map((t) => {
          const travelCell =
            t.travel_miles != null
              ? `<a href="#travel/${season}/${t.team_id}" title="${Math.round(t.travel_miles).toLocaleString()} mi${t.travel_trips ? ` across ${t.travel_trips} trips` : ""}${t.travel_avg ? ` (avg ${Math.round(t.travel_avg).toLocaleString()} mi)` : ""} — View in Team Travel Leaderboard">${Math.round(t.travel_miles).toLocaleString()}</a><span class="sub-rank">${t.travel_rank ? "#" + t.travel_rank : ""}</span>`
              : "—";
          return `<tr>
            <td class="rank-num st-col-rk">${t.rank}</td>
            <td class="st-col-team">${teamLink(t.team, t.team_id, season, t.logo)}</td>
            <td class="st-col-conf">${confLink(t.conf, season)}</td>
            <td class="num st-ff"><strong>${t.off_eff ? fmtDec(t.off_eff, 1) : "—"}</strong></td>
            <td class="num st-ff">${t.def_eff ? fmtDec(t.def_eff, 1) : "—"}</td>
            <td class="num st-ff">${t.kp_pace ? fmtDec(t.kp_pace, 1) : fmtDec(t.pace, 1)}</td>
            <td class="num st-ff">${t.efg ? fmtPct(t.efg, 1) : "—"}</td>
            <td class="num st-ff">${t.tp_pct ? fmtPct(t.tp_pct, 1) : "—"}</td>
            <td class="num st-ff">${t.fg_pct ? fmtPct(t.fg_pct, 1) : "—"}</td>
            <td class="num st-ff">${t.ft_pct ? fmtPct(t.ft_pct, 1) : "—"}</td>
            <td class="num st-ff">${t.to_rate ? fmtPct(t.to_rate, 1) : "—"}</td>
            <td class="num st-ff">${t.tpa_rate ? fmtPct(t.tpa_rate, 1) : "—"}</td>
            <td class="num st-ff">${t.ast_rate ? fmtPct(t.ast_rate, 1) : "—"}</td>
            <td class="num st-lt">${t.lock_rate != null ? `<a href="#locks/${season}/${t.team_id}"><strong>${fmtDec(t.lock_rate, 1)}</strong></a><span class="sub-rank">${t.locks_rank ? "#" + t.locks_rank : ""}</span>` : "—"}</td>
            <td class="num st-lt">${t.locks != null ? t.locks : "—"}</td>
            <td class="num st-lt">${t.crunch_game_pct != null ? fmtPct(t.crunch_game_pct, 0) : "—"}</td>
            <td class="num st-lt st-col-travel">${travelCell}</td>
            <td class="num st-lt-only">${t.travel_trips != null ? t.travel_trips : "—"}</td>
            <td class="num st-lt-only">${t.travel_avg != null ? Math.round(t.travel_avg).toLocaleString() + " mi" : "—"}</td>
          </tr>`;
        })
        .join("");
      requestAnimationFrame(updateScrollState);
    }

    document.querySelectorAll("[data-stview]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.statsFilter.view = btn.dataset.stview;
        document.querySelectorAll("[data-stview]").forEach((b) => b.classList.toggle("active", b.dataset.stview === state.statsFilter.view));
        wrap.scrollLeft = 0;
        draw();
      });
    });
    $("#st-search").addEventListener("input", (e) => { state.statsFilter.search = e.target.value; draw(); });
    $("#st-conf").addEventListener("change", (e) => { state.statsFilter.conf = e.target.value; draw(); });
    document.querySelectorAll("#stats-table thead th[data-sort]").forEach((th) => {
      th.addEventListener("click", () => {
        const k = th.dataset.sort;
        if (state.statsFilter.sortKey === k) state.statsFilter.sortDir = state.statsFilter.sortDir === "asc" ? "desc" : "asc";
        else { state.statsFilter.sortKey = k; state.statsFilter.sortDir = (k === "rank" || k === "team" || k === "conf" || k === "def_eff" || k === "to_rate") ? "asc" : "desc"; }
        draw();
      });
    });
    wrap.addEventListener("scroll", updateScrollState, { passive: true });
    if (window.ResizeObserver) {
      const ro = new ResizeObserver(updateScrollState);
      ro.observe(wrap);
    }
    draw();
  }

  async function renderTools() {
    setActiveNav("tools");
    const season = state.currentSeason;
    const data = await getSeason(season);

    const tabs = [
      ["simulator", "Matchup Simulator"],
      ["wpcalc", "Win Prob Calculator"],
      ["h2h", "Head-to-Head History (" + getSeasonSpan() + ")"],
      ["mascots", "Mascot Rankings"],
      ["travel", "Team Travel"],
      ["locks", "Locks & Crunch Time"],
      ["hca", "Home Court & Neutral Adv"],
      ["confmatrix", "Conf vs. Conf Matrix"],
      ["apparel", "Apparel Wars"],
      ["venues", "Venues & NBA Arenas"],
      ["comebacks", "Biggest Comebacks"],
      ["streaks", "Undefeated & Home Streaks"],
      ["doubles", "Double/Triple Doubles"],
    ];

    $("#app").innerHTML = `
      <h2 class="section-title">Seven Overtimes Analytics Tools</h2>
      <div class="tools-tabs">
        ${tabs.map(([id, lbl]) => `<button class="pill-btn ${state.toolTab === id ? "active" : ""}" data-tool="${id}">${lbl}</button>`).join("")}
      </div>
      <div id="tool-panel"></div>
    `;

    document.querySelectorAll("[data-tool]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.toolTab = btn.dataset.tool;
        renderTools();
      });
    });

    const panel = $("#tool-panel");
    const teamsSorted = [...(data.teams || [])].sort((a, b) => a.team.localeCompare(b.team));

    if (state.toolTab === "simulator") {
      const predModel = await getModel("prediction_model");
      const defaultA = (data.teams[0] || {}).team_id;
      const defaultB = (data.teams[1] || {}).team_id;
      panel.innerHTML = `
        <div class="card">
          <h3 class="section-title">Create a Matchup — Score &amp; Win Probability Simulator</h3>
          <div class="sim-grid">
            <div>
              <label class="kpi-label">Away / Team A</label>
              <select id="sim-away" class="select" style="width:100%;margin-top:4px">
                ${teamsSorted.map((t) => `<option value="${t.team_id}" ${t.team_id === defaultB ? "selected" : ""}>${esc(t.team)} (#${t.rank})</option>`).join("")}
              </select>
            </div>
            <div>
              <label class="kpi-label">Home / Team B</label>
              <select id="sim-home" class="select" style="width:100%;margin-top:4px">
                ${teamsSorted.map((t) => `<option value="${t.team_id}" ${t.team_id === defaultA ? "selected" : ""}>${esc(t.team)} (#${t.rank})</option>`).join("")}
              </select>
            </div>
            <div>
              <label class="kpi-label">Site</label>
              <select id="sim-site" class="select" style="width:100%;margin-top:4px">
                <option value="0">Home Court (Team B Home)</option>
                <option value="1">Neutral Court</option>
              </select>
            </div>
            <div>
              <label class="kpi-label">Game Type</label>
              <select id="sim-conf" class="select" style="width:100%;margin-top:4px">
                <option value="0">Non-Conference</option>
                <option value="1">Conference Game</option>
              </select>
            </div>
          </div>
          <div id="sim-output" class="sim-result"></div>
        </div>
      `;

      const byId = new Map(data.teams.map((t) => [String(t.team_id), t]));
      function calcSim() {
        const away = byId.get($("#sim-away").value);
        const home = byId.get($("#sim-home").value);
        const neut = Number($("#sim-site").value);
        const conf = Number($("#sim-conf").value);
        if (!away || !home) return;
        let margin, logit;
        if (home.theta != null && away.theta != null && predModel.v3_margin_slope) {
          const diff = home.theta - away.theta;
          const isHome = neut ? 0 : 1;
          margin = predModel.v3_margin_slope * diff + predModel.v3_margin_hca * isHome;
          logit = predModel.v3_win_slope * diff + predModel.v3_win_hca * isHome;
        } else {
          const feats = [1, home.rating, away.rating, neut, conf];
          margin = predModel.margin_coef.reduce((s, c, i) => s + c * feats[i], 0);
          logit = predModel.win_coef.reduce((s, c, i) => s + c * feats[i], 0);
        }
        const hWp = 1 / (1 + Math.exp(-Math.max(-25, Math.min(25, logit))));
        const avgPace = (home.pace + away.pace) / 2;
        const base = avgPace >= 50 && avgPace <= 95 ? avgPace : 72;
        const hPts = Math.round(base + margin / 2);
        const aPts = Math.round(base - margin / 2);
        const fav = margin >= 0 ? home : away;
        const favWp = margin >= 0 ? hWp : 1 - hWp;

        $("#sim-output").innerHTML = `
          <div style="font-size:.85rem;color:var(--text-muted)">${esc(away.team)} (#${away.rank}) ${neut ? "vs." : "@"} ${esc(home.team)} (#${home.rank})</div>
          <div class="sim-score-big">${esc(away.team)} ${aPts} &nbsp;–&nbsp; ${hPts} ${esc(home.team)}</div>
          <div style="font-size:1rem;margin-bottom:10px">
            Projected Favorite: <strong>${esc(fav.team)} by ${Math.abs(margin).toFixed(1)} pts</strong> (${(favWp * 100).toFixed(1)}% win prob)
          </div>
          <div style="max-width:460px;margin:0 auto">${wpBar(hWp)}</div>
          <div style="font-size:.75rem;color:var(--text-muted);margin-top:6px">
            Model trained on ${predModel.trained_games.toLocaleString()} D1 games (${predModel.train_seasons}) · Historical accuracy ${(predModel.win_accuracy * 100).toFixed(1)}%
          </div>
        `;
      }
      ["#sim-away", "#sim-home", "#sim-site", "#sim-conf"].forEach((s) => $(s).addEventListener("change", calcSim));
      calcSim();
    } else if (state.toolTab === "wpcalc") {
      const [wpNoGrp, wpGrp] = await Promise.all([getModel("wp_no_group"), getModel("wp_matchup_group")]);
      panel.innerHTML = `
        <div class="card">
          <h3 class="section-title">Interactive In-Game Win Probability Calculator</h3>
          <div class="sim-grid">
            <div>
              <label class="kpi-label">Minutes Remaining: <strong id="wp-min-val">10</strong> min</label>
              <input id="wp-min" type="range" min="0" max="40" value="10" style="width:100%;margin-top:8px" />
            </div>
            <div>
              <label class="kpi-label">Home Score Margin: <strong id="wp-mar-val">+5</strong></label>
              <input id="wp-mar" type="range" min="-30" max="30" value="5" style="width:100%;margin-top:8px" />
            </div>
            <div>
              <label class="kpi-label">Matchup Group (Home vs Away)</label>
              <select id="wp-grp" class="select" style="width:100%;margin-top:4px">
                <option value="all">All D1 Games (Unadjusted)</option>
                <option value="1">Group 1: A (Top 50) vs A (Top 50)</option>
                <option value="2">Group 2: A vs B (51–150)</option>
                <option value="3">Group 3: A vs C (151+)</option>
                <option value="4">Group 4: B vs A</option>
                <option value="5">Group 5: B vs B</option>
                <option value="6">Group 6: B vs C</option>
                <option value="7">Group 7: C vs A</option>
                <option value="8">Group 8: C vs B</option>
                <option value="9">Group 9: C vs C</option>
              </select>
            </div>
          </div>
          <div id="wp-calc-out" class="sim-result"></div>
        </div>
      `;
      function updateWpCalc() {
        const mins = $("#wp-min").value;
        const mar = $("#wp-mar").value;
        const grp = $("#wp-grp").value;
        $("#wp-min-val").textContent = mins;
        $("#wp-mar-val").textContent = (Number(mar) > 0 ? "+" : "") + mar;
        const wp = grp === "all" ? (wpNoGrp[mins] || {})[mar] : ((wpGrp[grp] || {})[mins] || {})[mar];
        const v = wp != null ? wp : 0.5;
        $("#wp-calc-out").innerHTML = `
          <div class="kpi-label">Home Team Win Probability</div>
          <div class="sim-score-big" style="color:var(--accent)">${(v * 100).toFixed(1)}%</div>
          <div style="max-width:460px;margin:0 auto">${wpBar(v)}</div>
          <div style="font-size:.8rem;color:var(--text-muted);margin-top:8px">Away Team Win Probability: ${((1 - v) * 100).toFixed(1)}%</div>
        `;
      }
      ["#wp-min", "#wp-mar", "#wp-grp"].forEach((s) => $(s).addEventListener("input", updateWpCalc));
      updateWpCalc();
    } else if (state.toolTab === "h2h") {
      const defTeamA = IS_WOMEN ? "UConn" : "Duke";
      const defTeamB = IS_WOMEN ? "South Carolina" : "North Carolina";
      panel.innerHTML = `
        <div class="card">
          <h3 class="section-title">All-Time Matchup History (${getSeasonSpan()})</h3>
          <div class="sim-grid">
            <div>
              <label class="kpi-label">Team 1</label>
              <select id="h2h-a" class="select" style="width:100%;margin-top:4px">
                ${teamsSorted.map((t) => `<option value="${esc(t.team)}" ${t.team === defTeamA ? "selected" : ""}>${esc(t.team)}</option>`).join("")}
              </select>
            </div>
            <div>
              <label class="kpi-label">Team 2</label>
              <select id="h2h-b" class="select" style="width:100%;margin-top:4px">
                ${teamsSorted.map((t) => `<option value="${esc(t.team)}" ${t.team === defTeamB ? "selected" : ""}>${esc(t.team)}</option>`).join("")}
              </select>
            </div>
            <div>
              <button id="h2h-go" class="btn" style="width:100%;justify-content:center">Search ${getSeasonCountText()}</button>
            </div>
          </div>
          <div id="h2h-out" style="margin-top:16px"></div>
        </div>
      `;
      async function runH2H() {
        const a = $("#h2h-a").value;
        const b = $("#h2h-b").value;
        if (a === b) { $("#h2h-out").innerHTML = `<div class="empty-state">Select two different teams.</div>`; return; }
        $("#h2h-out").innerHTML = `<div class="loading">Scanning ${state.manifest.seasons.length} seasons...</div>`;
        const matches = [];
        for (const s of state.manifest.seasons) {
          const sd = await getSeason(s);
          for (const g of sd.games || []) {
            const hl = g.home.toLowerCase();
            const al = g.away.toLowerCase();
            if ((hl === a.toLowerCase() && al === b.toLowerCase()) || (hl === b.toLowerCase() && al === a.toLowerCase())) {
              matches.push({ ...g, season: s });
            }
          }
        }
        matches.sort((x, y) => y.date.localeCompare(x.date));
        let aWins = 0, bWins = 0, aWpSum = 0, wpCnt = 0;
        for (const g of matches) {
          const aHome = g.home.toLowerCase() === a.toLowerCase();
          const aSc = aHome ? g.hs : g.as;
          const bSc = aHome ? g.as : g.hs;
          if (aSc > bSc) aWins++; else bWins++;
          const awp = aHome ? g.h_wp : g.a_wp;
          if (awp != null) { aWpSum += awp; wpCnt++; }
        }
        $("#h2h-out").innerHTML = matches.length
          ? `<div class="kpi-grid">
               <div class="card kpi-card"><div class="kpi-label">Series Record</div><div class="kpi-value">${esc(a)} ${aWins}–${bWins} ${esc(b)}</div></div>
               <div class="card kpi-card"><div class="kpi-label">Meetings Found</div><div class="kpi-value">${matches.length}</div></div>
               <div class="card kpi-card"><div class="kpi-label">${esc(a)} Avg Cume WP</div><div class="kpi-value">${wpCnt ? fmtPct(aWpSum / wpCnt, 1) : "—"}</div></div>
             </div>
             <div class="table-wrap"><table class="data-table">
               <thead><tr><th>Date</th><th>Season</th><th>Matchup</th><th>Score</th><th>Winner Cume WP</th></tr></thead>
               <tbody>${matches.map((g) => {
                 const hw = g.hs > g.as;
                 const wwp = hw ? g.h_wp : g.a_wp;
                 return `<tr>
                   <td>${fmtDateShort(g.date)}</td><td>${g.season}</td>
                   <td>${esc(g.away)} ${g.neut ? "vs." : "@"} ${esc(g.home)}</td>
                   <td><strong>${g.as}–${g.hs}</strong>${g.ot ? ` (${g.ot}OT)` : ""}</td>
                   <td>${wwp != null ? fmtPct(wwp, 1) : "—"}</td>
                 </tr>`;
               }).join("")}</tbody>
             </table></div>`
          : `<div class="empty-state">No games found between ${esc(a)} and ${esc(b)} in tracked seasons (${getSeasonSpan()}).</div>`;
      }
      $("#h2h-go").addEventListener("click", runH2H);
      runH2H();
    } else if (state.toolTab === "confmatrix") {
      // Compute Conf vs Conf non-conference record matrix for selected season
      const teamConf = new Map(data.teams.map((t) => [t.team_id, t.conf]));
      const teamConfByName = new Map(data.teams.map((t) => [t.team.toLowerCase(), t.conf]));
      const topConfs = (data.conferences || []).slice(0, 10).map((c) => c.conf);
      const grid = {};
      for (const c of topConfs) grid[c] = {};
      for (const g of data.games || []) {
        const hc = teamConf.get(g.home_id) || teamConfByName.get(g.home.toLowerCase());
        const ac = teamConf.get(g.away_id) || teamConfByName.get(g.away.toLowerCase());
        if (!hc || !ac || hc === ac) continue;
        if (!grid[hc] || !grid[ac]) continue;
        grid[hc][ac] = grid[hc][ac] || { w: 0, l: 0 };
        grid[ac][hc] = grid[ac][hc] || { w: 0, l: 0 };
        if (g.hs > g.as) { grid[hc][ac].w++; grid[ac][hc].l++; }
        else { grid[ac][hc].w++; grid[hc][ac].l++; }
      }
      panel.innerHTML = `
        <div class="card">
          <h3 class="section-title">${season - 1}-${String(season).slice(-2)} Conference vs. Conference Matrix (Top 10 Conferences)</h3>
          <div style="font-size:.8rem;color:var(--text-muted);margin-bottom:10px">Read row vs. column (e.g., Row Conference W-L against Column Conference).</div>
          <div class="table-wrap"><table class="data-table">
            <thead><tr><th>Conf</th>${topConfs.map((c) => `<th class="num">${esc(c)}</th>`).join("")}</tr></thead>
            <tbody>
              ${topConfs.map((r) => `<tr><td><strong>${esc(r)}</strong></td>${topConfs.map((c) => {
                if (r === c) return `<td class="num" style="color:var(--text-muted)">—</td>`;
                const cell = grid[r][c];
                if (!cell) return `<td class="num" style="color:var(--text-muted)">0-0</td>`;
                const cls = cell.w > cell.l ? "badge-pos" : cell.w < cell.l ? "badge-neg" : "badge-neu";
                return `<td class="num"><span class="badge ${cls}">${cell.w}-${cell.l}</span></td>`;
              }).join("")}</tr>`).join("")}
            </tbody>
          </table></div>
        </div>
      `;
    } else if (state.toolTab === "mascots") {
      await renderMascotsContent(panel, season, data);
    } else if (state.toolTab === "travel") {
      await renderTravelContent(panel, season, data, null);
    } else if (state.toolTab === "locks") {
      await renderLocksContent(panel, season, data, null);
    } else if (state.toolTab === "hca") {
      await renderHcaContent(panel);
    } else if (state.toolTab === "apparel") {
      await renderApparelContent(panel, season, data, "");
    } else if (state.toolTab === "venues") {
      await renderVenuesBrowser(panel);
    } else if (state.toolTab === "comebacks") {
      const list = (data.tools && data.tools.comebacks) || [];
      panel.innerHTML = list.length
        ? `<div class="card"><h3 class="section-title">Biggest Comeback Wins (${season - 1}-${String(season).slice(-2)})</h3>
           <div class="table-wrap"><table class="data-table">
             <thead><tr><th>Date</th><th>Winner</th><th>Opponent</th><th>Score</th><th class="num">Max Deficit</th><th class="num">Winner Cume WP</th><th>Chart</th></tr></thead>
             <tbody>${list.map((c) => `<tr>
               <td>${fmtDateShort(c.date)}</td><td><strong>${esc(c.winner)}</strong></td><td>${esc(c.loser)}</td>
               <td>${esc(c.score)}</td><td class="num"><span class="badge badge-neg">-${c.deficit}</span></td>
               <td class="num">${c.winner_wp != null ? fmtPct(c.winner_wp, 1) : "—"}</td>
               <td><a href="#game/${c.gid}">Chart →</a></td>
             </tr>`).join("")}</tbody>
           </table></div></div>`
        : `<div class="card empty-state">Comeback play-by-play tracking is available for ESPN JSON seasons (2026 &amp; 2027).</div>`;
    } else if (state.toolTab === "streaks") {
      const undef = (data.tools && data.tools.undefeated) || data.teams.filter((t) => t.w >= 1 && t.l === 0);
      const streaks = (data.tools && data.tools.home_streaks) || [];
      panel.innerHTML = `
        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:16px">
          <div class="card">
            <h3 class="section-title">Undefeated Teams (${undef.length})</h3>
            <table class="data-table">
              <thead><tr><th>Rk</th><th>Team</th><th>Conf</th><th class="num">W-L</th><th class="num">Rating</th></tr></thead>
              <tbody>${undef.map((t) => `<tr><td class="rank-num">${t.rank}</td><td>${teamLink(t.team, t.team_id, season)}</td><td>${esc(t.conf)}</td><td class="num">${t.w}-${t.l}</td><td class="num">${fmtDec(t.rating, 4)}</td></tr>`).join("") || `<tr><td colspan="5" class="empty-state">No undefeated teams remaining.</td></tr>`}</tbody>
            </table>
          </div>
          <div class="card">
            <h3 class="section-title">Active Home Winning Streaks (${season - 1}-${String(season).slice(-2)})</h3>
            <table class="data-table">
              <thead><tr><th>Team</th><th>Conf</th><th class="num">Rank</th><th class="num">Home Streak</th></tr></thead>
              <tbody>${streaks.slice(0, 25).map((s) => `<tr><td>${teamLink(s.team, s.team_id, season)}</td><td>${esc(s.conf)}</td><td class="num">#${s.rank}</td><td class="num"><span class="badge badge-pos">${s.streak} W</span></td></tr>`).join("") || `<tr><td colspan="4" class="empty-state">Switch to 2026 or 2027 for live home streaks.</td></tr>`}</tbody>
            </table>
          </div>
        </div>
      `;
    } else if (state.toolTab === "doubles") {
      const dds = (data.tools && data.tools.double_doubles) || [];
      const tds = (data.tools && data.tools.triple_doubles) || [];
      panel.innerHTML = dds.length
        ? `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:16px">
             <div class="card"><h3 class="section-title">Double-Double Leaders</h3>
               <table class="data-table"><thead><tr><th>Player</th><th>Team</th><th>Conf</th><th class="num">DD</th><th class="num">TD</th></tr></thead>
               <tbody>${dds.slice(0, 40).map((p) => `<tr><td><strong>${esc(p.name)}</strong></td><td>${esc(p.team)}</td><td>${esc(p.conf)}</td><td class="num"><strong>${p.dd}</strong></td><td class="num">${p.td || ""}</td></tr>`).join("")}</tbody></table>
             </div>
             <div class="card"><h3 class="section-title">Triple-Doubles (${tds.length})</h3>
               <table class="data-table"><thead><tr><th>Player</th><th>Team</th><th>Conf</th><th class="num">TD</th></tr></thead>
               <tbody>${tds.map((p) => `<tr><td><strong>${esc(p.name)}</strong></td><td>${esc(p.team)}</td><td>${esc(p.conf)}</td><td class="num"><span class="badge badge-pos">${p.td}</span></td></tr>`).join("") || `<tr><td colspan="4" class="empty-state">None recorded yet this season.</td></tr>`}</tbody></table>
             </div>
           </div>`
        : `<div class="card empty-state">Boxscore Double-Double &amp; Triple-Double tracking is available for 2026 &amp; 2027.</div>`;
    }
  }

  async function renderDataPage() {
    setActiveNav("data");
    const m = state.manifest;
    $("#app").innerHTML = `
      <div class="card" style="margin-bottom:18px">
        <h2 class="section-title">Raw Data Downloads &amp; JSON Endpoints</h2>
        <p style="color:var(--text-muted)">All current-season data refreshes automatically on an hourly schedule during game hours and a full overnight rebuild.</p>
        <div class="toolbar-group" style="margin-top:12px">
          <a class="btn" href="data.csv" download>Download Current Team Metrics (data.csv)</a>
          <a class="btn btn-secondary" href="todays_games.csv" download>Download Today's Predictions (todays_games.csv)</a>
          <a class="btn btn-secondary" href="data/ranking_history.csv" download>Download Ranking History (CSV)</a>
          <a class="btn btn-secondary" href="data/seasons/${m.current_season}.json" target="_blank">Current Season JSON</a>
        </div>
      </div>

      <h3 class="section-title">Complete Historical Archive (${m.seasons.length} ${m.seasons.length === 1 ? "Season" : "Seasons"}: ${getSeasonSpan()})</h3>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>Season</th><th class="num">D1 Teams</th><th class="num">Games</th><th>Top 3 Teams</th><th>Source</th><th>JSON</th></tr></thead>
          <tbody>
            ${(m.season_summaries || [])
              .map(
                (s) => `<tr>
                  <td><a href="#rankings" onclick="window._selectSeason(${s.season})"><strong>${esc(s.label)} (${s.season})</strong></a></td>
                  <td class="num">${s.team_count}</td>
                  <td class="num">${(s.game_count || 0).toLocaleString()}</td>
                  <td>${(s.top3 || []).map((t, i) => `#${i + 1} ${esc(t)}`).join(" · ")}</td>
                  <td><span class="badge badge-neu">${s.source === "espn_json_api" ? "Live ESPN API" : "SQL Archive"}</span></td>
                  <td><a href="data/seasons/${s.season}.json" target="_blank">JSON</a></td>
                </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    `;
  }

  function renderBlog() {
    setActiveNav("blog");
    const wbb = IS_WOMEN ? "" : "women/";
    $("#app").innerHTML = `
      <div class="card prose">
        <h1 style="margin-top:0">SevenOvertimes Analytics Blog</h1>

        <h3>Players Era Women's Showcase Recap: What CumeWP Revealed in Vegas (Plus Session 2 Picks) — 12/20/2026</h3>
        <p>Saturday's opening session of the 2026 Players Era Women's Basketball Showcase at <a href="${wbb}#venue/michelob-ultra-arena">Michelob ULTRA Arena</a> packed six of the nation's top 17 teams into one Las Vegas tripleheader. All three favorites won—<strong><a href="${wbb}#team/2027/251">#3 Texas</a></strong>, <strong><a href="${wbb}#team/2027/2579">#1 South Carolina</a></strong>, and <strong><a href="${wbb}#team/2027/30">#4 USC</a></strong>—and all three beat Seven Overtimes' pre-game expected Cumulative Win Probability (<code>CumeWP</code>). Just as importantly, the slate delivered a textbook example of why play-by-play win probability tells a sharper story than the final margin alone.</p>

        <p><strong>1. How Session 1 Played Out vs. Expectation</strong></p>
        <div class="table-wrap" style="margin:10px 0 14px">
          <table class="data-table">
            <thead>
              <tr>
                <th>Matchup</th>
                <th>Pre-Game (7OT / Vegas)</th>
                <th>Final</th>
                <th class="num">CumeWP (vs. Exp)</th>
                <th>7OT Rating Move</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td><a href="${wbb}#game/401915935"><strong>#3 Texas</strong> vs. #13 Duke</a></td>
                <td><code>TEX −6.5</code> (69.6%) / <code>−8.5</code></td>
                <td><strong>84–80</strong> (+4)</td>
                <td class="num"><strong>82.6%</strong> <span class="badge badge-pos">+13.0%</span></td>
                <td>TEX <code>+0.0017</code> (#3)<br>DUKE <code>−0.0061</code> (#13→#17)</td>
              </tr>
              <tr>
                <td><a href="${wbb}#game/401915936"><strong>#1 S. Carolina</strong> vs. #10 UCLA</a></td>
                <td><code>SC −7.5</code> (72.1%) / <code>−13.5</code></td>
                <td><strong>80–65</strong> (+15)</td>
                <td class="num"><strong>78.4%</strong> <span class="badge badge-pos">+6.3%</span></td>
                <td>SC <code>+0.0006</code> (#1)<br>UCLA <code>−0.0022</code> (#10)</td>
              </tr>
              <tr>
                <td><a href="${wbb}#game/401915937"><strong>#4 USC</strong> vs. #6 Notre Dame</a></td>
                <td><code>USC −0.6</code> (51.9%) / <code>−4.5</code></td>
                <td><strong>86–75</strong> (+11)</td>
                <td class="num"><strong>87.2%</strong> <span class="badge badge-pos">+35.4%</span></td>
                <td>USC <code>+0.0065</code> (#4)<br>ND <code>−0.0098</code> (#6→#7)</td>
              </tr>
            </tbody>
          </table>
        </div>
        <ul>
          <li><strong><a href="${wbb}#game/401915937">USC 86, Notre Dame 75</a> — The Night's Biggest Overperformance (<code>+35.4%</code> CumeWP vs. Exp):</strong> Entering Saturday, Seven Overtimes saw this as a virtual coin flip (<code>USC −0.6</code>, <code>51.9%</code> expected CumeWP). Instead, USC never trailed, raced ahead <code>50–34</code> early in the third quarter, and posted a commanding <code>87.2%</code> CumeWP—handing previously unbeaten Notre Dame its first loss. Even after JuJu Watkins fouled out with 2:38 left and Notre Dame trimmed the deficit to <code>71–68</code>, USC closed on a <code>15–7</code> surge. The win vaulted USC (<code>0.9496</code>, <code>+0.0065</code>) right onto #3 Texas's heels (<code>0.9512</code>) and nudged Notre Dame down a spot (<code>#6 → #7</code>).</li>
          <li><strong><a href="${wbb}#game/401915935">Texas 84, Duke 80</a> — The Scoreboard Illusion (<code>+13.0%</code> CumeWP Despite Missing the Spread):</strong> On the scoreboard, Texas won by just four as an 8.5-point Vegas / 6.5-point 7OT favorite. Under the hood, this was a dominant middle stretch from the Longhorns: after trailing 37–36 at halftime, Texas blitzed Duke <code>31–14</code> in Q3, stretched the lead to <strong>19</strong> in the fourth, forced <strong>28 Duke turnovers</strong> (32 points off TOs), and won Defensive Locks <code>6–4</code>. Duke's furious late <code>19–3</code> charge made it <code>80–79</code> with 29 seconds left before Madison Booker calmly buried four straight free throws—explaining why Texas still posted an <code>82.6%</code> CumeWP and actually <em>gained</em> rating (<code>+0.0017</code>) while Duke dropped four spots (<code>#13 → #17</code>).</li>
          <li><strong><a href="${wbb}#game/401915936">South Carolina 80, UCLA 65</a> — Methodical National Title Rematch (<code>+6.3%</code> CumeWP):</strong> Avenging April's 79–51 championship loss to UCLA, #1 South Carolina cleared both the 7OT spread (<code>−7.5</code>) and Vegas's hefty <code>−13.5</code> line without ever entering Crunch Time. The Gamecocks bullied UCLA <code>50–32</code> in the paint, won Defensive Locks <code>7–3</code>, held leading Bruins scorer Sienna Betts to a single point, and snuffed out UCLA's lone Q3 threat (within two at 3:08) with an <code>8–2</code> quarter-ending run and a <code>23–16</code> fourth.</li>
        </ul>

        <p><strong>2. Who Played the Best in Vegas?</strong></p>
        <ul>
          <li><strong>Best Team Performance — <a href="${wbb}#team/2027/30">USC</a>:</strong> Posting the highest CumeWP of the night (<code>87.2%</code>) against the highest-rated defeated opponent (unbeaten pre-game <code>#6</code> Notre Dame) makes USC the easy pick. The Trojans owned the glass <code>54–43</code> (18 offensive rebounds), swatted 10 shots, held Notre Dame to <code>34.6%</code> FG (<code>4-of-25</code> from three), put all five starters in double figures, and closed <code>15–7</code> with their superstar watching from the bench. <em>(Runner-up: <a href="${wbb}#team/2027/2579">South Carolina</a>, whose wire-to-wire second-half control over #10 UCLA never let the defending champs back within striking distance.)</em></li>
          <li><strong>Best Individual Performance — Madison Booker (<a href="${wbb}#team/2027/251">Texas</a>):</strong> Unquestionably the performance of the day, both by the box score and Seven Overtimes' live <strong>Player WPA</strong>. Booker poured in <strong>37 points</strong> (25 in the second half, outscoring Duke <code>16–14</code> by herself in Q3), <strong>9 rebounds, 4 assists, 3 steals, and 3 blocks</strong>, going <code>14-of-15</code> at the stripe including the four clinching free throws. That added a staggering <strong><code>+83.7%</code> single-game Player WPA</strong>—the highest of anyone in Las Vegas, nearly matching her previous 13-game season total in a single afternoon.</li>
          <li><strong>Other Session 1 Standouts:</strong>
            <ul>
              <li><strong>Hannah Hidalgo (<a href="${wbb}#team/2027/87">Notre Dame</a>):</strong> Even on a gritty <code>11-of-29</code> shooting night against USC's length (and briefly exiting to the tunnel after taking an elbow in Q4), Hidalgo erupted for <strong>32 points</strong> (14 in the fourth), <strong>7 rebounds, and 5 steals</strong> (<code>+69.4%</code> single-game WPA), nearly willing the Irish all the way back from 16 down.</li>
              <li><strong>Joyce Edwards (<a href="${wbb}#team/2027/2579">South Carolina</a>):</strong> Spearheaded the Gamecocks' paint onslaught with <strong>22 points and 8 rebounds</strong> (<code>+49.4%</code> WPA) while surpassing 1,500 career points, supported by <strong>Tessa Johnson</strong> (15 pts), freshman <strong>Jerzy Robinson</strong> (14 pts, <code>+33.3%</code> WPA), and <strong>Chloe Kitts</strong> (11 reb).</li>
              <li><strong>USC's Balanced Core:</strong> <strong>JuJu Watkins</strong> reached 2,000 career points in 80 games (fastest active D1 player) with <strong>17 pts / 12 reb / 7 ast / 3 blk</strong> (<code>+35.7%</code> WPA), freshman <strong>Saniyah Hall</strong> matched her with <strong>17 pts / 8 reb / 5 ast / 2 stl / 2 blk</strong> and a game-high <code>+26</code> plus-minus, freshman <strong>Sara Okeke</strong> pulled down a career-high <strong>14 rebounds (7 offensive) and 11 points</strong> (<code>+31.0%</code> WPA), and <strong>Kennedy Smith</strong> (14 pts, <code>+29.2%</code> WPA) buried the putback, dagger three, and two late steals after Watkins fouled out.</li>
              <li><strong>Duke's Bench Spark:</strong> <strong>Arianna Roberson</strong> (16 pts, <code>+49.6%</code> WPA) and <strong>Emilee Skinner</strong> (14 pts, 8 reb, career-high 9 ast) powered Duke's scorching <code>56.9%</code> shooting and furious fourth-quarter rally despite the Blue Devils' 28 turnovers.</li>
            </ul>
          </li>
        </ul>

        <p><strong>3. Session 2 Outlook &amp; Predictions (Sunday, Dec. 20)</strong></p>
        <p>All three Sunday matchups air on ESPN from Michelob ULTRA Arena. Comparing Seven Overtimes' post-Session 1 projections against Vegas betting lines reveals two spots where the market is dramatically steeper than our model—and one where our model likes the favorite even more than Vegas does:</p>
        <div class="table-wrap" style="margin:10px 0 14px">
          <table class="data-table">
            <thead>
              <tr>
                <th>Matchup (ET / PT)</th>
                <th>7OT Model</th>
                <th class="num">Win%</th>
                <th>Vegas</th>
                <th>Our Call</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td><a href="${wbb}#team/2027/251"><strong>#3 Texas</strong></a> vs. <a href="${wbb}#team/2027/26">#10 UCLA</a> <span class="sub-rank">(5:00p / 2:00p)</span></td>
                <td>TEX 71–66 (<code>−5.3</code>)</td>
                <td class="num"><strong>68.9%</strong></td>
                <td><code>TEX −9.5</code></td>
                <td><strong>Texas ~72–65</strong> (UCLA +9.5)</td>
              </tr>
              <tr>
                <td><a href="${wbb}#team/2027/2579"><strong>#1 S. Carolina</strong></a> vs. <a href="${wbb}#team/2027/87">#7 Notre Dame</a> <span class="sub-rank">(7:30p / 4:30p)</span></td>
                <td>SC 79–73 (<code>−5.7</code>)</td>
                <td class="num"><strong>70.0%</strong></td>
                <td><code>SC −14.5</code></td>
                <td><strong>SC ~82–70</strong> (ND +14.5)</td>
              </tr>
              <tr>
                <td><a href="${wbb}#team/2027/30"><strong>#4 USC</strong></a> vs. <a href="${wbb}#team/2027/150">#17 Duke</a> <span class="sub-rank">(10:00p / 7:00p)</span></td>
                <td>USC 74–67 (<code>−7.0</code>)</td>
                <td class="num"><strong>74.1%</strong></td>
                <td><code>USC −5.5</code></td>
                <td><strong>USC ~76–67</strong> (USC −5.5)</td>
              </tr>
            </tbody>
          </table>
        </div>
        <ul>
          <li><strong>#3 Texas vs. #10 UCLA (<code>7OT: TEX −5.3</code> vs. <code>Vegas: TEX −9.5</code>):</strong> Seven Overtimes thinks the market is slightly overreacting to UCLA's two-game skid (Duke and #1 South Carolina). The Bruins play at a deliberate <code>64.4</code> pace (vs. Texas's <code>72.2</code>) and have already weathered the nation's <code>#7</code> SOS. Still, Texas's relentless ball pressure (28 forced turnovers yesterday) and Booker's current shot-making form are a tough draw if UCLA can't get Sienna Betts going inside. Expect a physical, lower-scoring battle where <strong>Texas grinds out 15–0 (~72–65)</strong>, while UCLA keeps it inside the <code>+9.5</code> number.</li>
          <li><strong>#1 South Carolina vs. #7 Notre Dame (<code>7OT: SC −5.7</code> vs. <code>Vegas: SC −14.5</code>):</strong> The widest model-vs-market gap of the weekend (<code>8.8</code> points). On full-season ratings alone, Notre Dame's top-10 tempo and defensive pressure (<code>77.3</code> pace, <code>9.33</code> Locks/game) keep this around a two-possession game. The back-to-back context, though, favors South Carolina heavily: Notre Dame played last night's late game with effectively a <strong>six-player rotation</strong> (just one bench player logged minutes, going <code>2-of-14</code>) and shot <code>34.6%</code> against USC's length. Now they face an even deeper, longer, better-rested South Carolina squad (9 deep, <code>74.4</code> Def Eff) on short rest. Look for Hidalgo to keep the Irish feisty early before <strong>South Carolina's depth wears them down in the second half (~82–70)</strong>—splitting the difference between 7OT and Vegas.</li>
          <li><strong>#4 USC vs. #17 Duke (<code>7OT: USC −7.0</code> vs. <code>Vegas: USC −5.5</code>):</strong> The one game today where Seven Overtimes is <em>more</em> bullish on the favorite than Vegas. After USC's <code>+0.0065</code> surge last night, our model pegs the Trojans as a seven-point favorite—and as our <a href="#hca">neutral-site proximity research</a> shows, playing 238 miles from campus (vs. Duke's 2,013-mile trip) tends to matter, especially on Day 2 of a back-to-back. Duke's <code>56.9%</code> shooting against Texas proves the Blue Devils can hang if they cut their turnovers in half (and USC's 23 giveaways last night are a real watch-out), but after Duke emptied the tank on a 19-point fourth-quarter chase, <strong>USC's length, rebounding, and balanced scoring should seal a 2–0 Vegas statement (~76–67)</strong>.</li>
        </ul>

        <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:14px">
          <a class="btn" href="${wbb}#today" style="text-decoration:none">Follow Today's Women's Slate &amp; Live Projections →</a>
          <a class="btn btn-secondary" href="${wbb}#yesterday" style="text-decoration:none">Inspect Yesterday's Box Scores &amp; WP Charts →</a>
        </div>

        <hr style="border:none;border-top:1px solid var(--border);margin:28px 0" />

        <h3>Do Teams Have a "Home Away From Home" at Neutral Sites? (Plus: Every D1 Team's True Home Court Advantage) — 12/16/2026</h3>
        <p>Every March, the same debates come up: <em>Is Madison Square Garden basically Cameron Indoor North for Duke? Does Kentucky get a real home-court edge at the SEC Tournament in Nashville? Is "Hilton South" in Kansas City actually real?</em> With our newly unified canonical Venue IDs across 20 seasons of Men's D1 basketball (2008–2027), we can test these questions directly across <strong>87,541 home games</strong> and <strong>14,363 neutral-site games</strong>.</p>
        <p>To keep all 20 seasons on an identical point-spread scale (without blowout clipping or legacy win-probability shifts), we fit an unclipped per-season ridge margin rating (<code>margin = rating<sub>home</sub> − rating<sub>away</sub> + HCA · is_home</code>) and measured how many points above or below neutral-court expectation each team actually performs.</p>

        <p><strong>1. Yes — neutral-site advantages are real, driven by BOTH proximity and repeat familiarity.</strong><br>
        In a deconfounded regression across all 14,363 neutral D1 games (separately controlling for team strength and excluding own-home-arena games):</p>
        <ul>
          <li><strong>Proximity Advantage (<code>t = +3.52</code>):</strong> Playing within 50 miles of campus against an opponent traveling 300+ miles is worth <strong>+2.01 pts</strong> (<code>z = +4.1</code>, <strong>+5.1%</strong> win rate over expectation)—nearly <em>60% of a full campus home-court advantage</em>.</li>
          <li><strong>Repeat-Visit Familiarity (<code>t = +2.54</code>):</strong> Even controlling for travel distance and excluding own-home venues, teams with deep prior neutral-site experience at a venue outperform first-time visitors by roughly <strong>+0.8 pts</strong> (20 prior neutral games vs. 0).</li>
        </ul>

        <p><strong>2. Duke @ MSG is real; Kentucky @ Nashville is a myth.</strong></p>
        <ul>
          <li><strong>Duke at <a href="#venue/madison-square-garden">Madison Square Garden</a> (<code>22–4</code>, 26 games):</strong> Duke was favored by an average of <code>+6.1 pts</code> in those games—and won by an average of <code>+11.2 pts</code>, a massive <strong>+5.09 pts</strong> boost (<code>z = +2.7</code>, +17.4% win rate over expectation). That is actually slightly larger than Duke's own campus HCA at Cameron Indoor (<code>+4.45 pts</code>).</li>
          <li><strong>Kentucky at <a href="#venue/bridgestone-arena">Bridgestone Arena</a> &amp; the SEC Tournament:</strong> Across 33 SEC Tournament games (2008–2026), Kentucky went <code>23–10</code>—right at <strong>+0.02 pts</strong> vs. neutral expectation (<code>z = 0.0</code>). In Nashville specifically (<code>15–7</code>), Kentucky was favored by <code>+6.9 pts</code> on average and won by <code>+3.9 pts</code> (<strong>−3.01 pts</strong>). Kentucky dominates the SEC Tournament because they're usually 7-point favorites, not because Nashville gives them an extra venue lift.</li>
        </ul>

        <p><strong>3. Notable Neutral-Site "Homes Away From Home" (2008–2027, true neutral sites):</strong></p>
        <div class="table-wrap" style="margin:10px 0 14px">
          <table class="data-table">
            <thead><tr><th>Team @ Neutral Venue</th><th>Record (N)</th><th class="num">Margin vs. Exp</th><th class="num">z-stat</th><th class="num">Avg Dist (Team vs. Opp)</th></tr></thead>
            <tbody>
              <tr><td><strong>BYU</strong> @ <a href="#venue/delta-center">Delta Center</a> (Salt Lake City)</td><td>19–1 (20)</td><td class="num"><span class="badge badge-pos">+7.29 pts</span></td><td class="num">+4.2</td><td class="num">16 vs. 601 mi</td></tr>
              <tr><td><strong>Michigan</strong> @ <a href="#venue/madison-square-garden">Madison Square Garden</a></td><td>11–2 (13)</td><td class="num"><span class="badge badge-pos">+5.89 pts</span></td><td class="num">+2.4</td><td class="num">514 vs. 861 mi</td></tr>
              <tr><td><strong>Rutgers</strong> @ <a href="#venue/madison-square-garden">Madison Square Garden</a></td><td>8–7 (15)</td><td class="num"><span class="badge badge-pos">+5.54 pts</span></td><td class="num">+3.2</td><td class="num">28 vs. 435 mi</td></tr>
              <tr><td><strong>Oklahoma</strong> @ <a href="#venue/paycom-center">Paycom Center</a> (OKC)</td><td>10–4 (14)</td><td class="num"><span class="badge badge-pos">+5.54 pts</span></td><td class="num">+2.2</td><td class="num">13 vs. 259 mi</td></tr>
              <tr><td><strong>Florida</strong> @ <a href="#venue/benchmark-international-arena">Benchmark Int'l Arena</a> (Tampa)</td><td>9–4 (13)</td><td class="num"><span class="badge badge-pos">+5.53 pts</span></td><td class="num">+1.7</td><td class="num">93 vs. 842 mi</td></tr>
              <tr><td><strong>Iowa State</strong> @ <a href="#venue/t-mobile-center">T-Mobile Center</a> ("Hilton South")</td><td>17–12 (29)</td><td class="num"><span class="badge badge-pos">+5.26 pts</span></td><td class="num">+2.5</td><td class="num">211 vs. 499 mi</td></tr>
              <tr><td><strong>Duke</strong> @ <a href="#venue/madison-square-garden">Madison Square Garden</a></td><td>22–4 (26)</td><td class="num"><span class="badge badge-pos">+5.09 pts</span></td><td class="num">+2.7</td><td class="num">421 vs. 1,204 mi</td></tr>
              <tr><td><strong>Temple</strong> @ <a href="#venue/jim-whelan-boardwalk-hall">Boardwalk Hall</a> (Atlantic City)</td><td>11–1 (12)</td><td class="num"><span class="badge badge-pos">+4.98 pts</span></td><td class="num">+3.5</td><td class="num">58 vs. 240 mi</td></tr>
              <tr><td><strong>Kentucky</strong> @ <a href="#venue/bridgestone-arena">Bridgestone Arena</a> (Nashville)</td><td>15–7 (22)</td><td class="num"><span class="badge badge-neg">−3.01 pts</span></td><td class="num">−1.3</td><td class="num">181 vs. 387 mi</td></tr>
              <tr><td><strong>Michigan State</strong> @ <a href="#venue/madison-square-garden">Madison Square Garden</a></td><td>4–10 (14)</td><td class="num"><span class="badge badge-neg">−6.36 pts</span></td><td class="num">−3.5</td><td class="num">557 vs. 480 mi</td></tr>
            </tbody>
          </table>
        </div>

        <p><strong>4. True Campus Home Court Advantage (D1 Average: +3.36 pts):</strong><br>
        Across all 87,541 home games, D1 home court advantage averages <strong>+3.36 pts</strong> (dipping to <code>+2.65 pts</code> during the empty-gym 2021 COVID season). Measuring each program's unbiased home/road split reveals a <strong>4+ point gap</strong> between the toughest and softest home courts in college basketball—led by hostile arenas and high altitude: <strong>Arkansas (+5.77)</strong>, <strong>Colorado (+5.58)</strong>, <strong>Utah (+5.38)</strong>, <strong>West Virginia (+5.36)</strong>, <strong>Utah State (+5.03)</strong>, <strong>Missouri (+5.02)</strong>, <strong>Iowa State (+4.92)</strong>, <strong>South Dakota St (+4.92)</strong>, <strong>Kansas (+4.90)</strong>, and <strong>Indiana (+4.84)</strong>, compared to service academies and smaller commuter gyms like <strong>Army (+1.60)</strong>, <strong>FDU (+1.65)</strong>, and <strong>CS Fullerton (+1.69)</strong>.</p>

        <p style="margin-top:14px"><a class="btn" href="#hca" style="text-decoration:none">Explore the Interactive Home Court &amp; Neutral Advantage Tool →</a></p>

        <hr style="border:none;border-top:1px solid var(--border);margin:28px 0" />

        <h3>What's New in the Relaunched SevenOvertimes — 12/16/2026</h3>
        <p>Since bringing SevenOvertimes back with a modern automated pipeline covering nearly two decades of college basketball (2008–Present), we've rolled out a major wave of modeling, data, and usability upgrades across the site. Here's a quick tour of what's new:</p>
        <ul>
          <li><strong>v3 Cumulative Win Probability Rating Engine:</strong> The core ranking engine now uses a smooth, neutral-frame, elapsed-time-weighted play-by-play win probability surface paired with full-graph Logit-Ridge opponent adjustment—eliminating discrete A/B/C tier cliffs and single-step SOS loops. We also added automatic conference-game filtering (so early-season MTE matchups between conference foes don't inflate league records) and automatic play-by-play orientation checks to fix ESPN games where home and away scores are inverted in the raw feed.</li>
          <li><strong>Full Women's College Basketball Coverage:</strong> Switch seamlessly between Men's and <a href="${IS_WOMEN ? "./" : "women/"}">Women's D1 basketball</a> using the top header toggle, complete with quarter-aware win probability models (2022–Present), dedicated rankings, schedules, player WPA, and league-specific arenas, coaches, mascots, and social links.</li>
          <li><strong>Upgraded Team Pages, Player WPA &amp; NBA Draft Consensus:</strong> Every team page now features a searchable <strong>Switch Team</strong> dropdown, full-season interactive win-probability charts for every completed game, Q1–Q4 tournament resume &amp; conference bid projections, roster-level stats with an <strong>Overall vs. Conference-Only</strong> Player WPA toggle, consensus <strong>NBA Mock Draft</strong> prospect badges (Men's), and refreshed school profiles (IPEDS enrollment, endowment, apparel partner, and public-source NIL tiers).</li>
          <li><strong>Defensive Locks, Crunch Time &amp; Distance Traveled:</strong> Play-by-play tracking now measures <strong>Locks</strong> (3 consecutive defensive stops) and <strong>Crunch Time</strong> performance (final 5 minutes or OT within 5 points), alongside realistic round-trip <strong>Distance Traveled</strong> logs that count multi-day tournament stays once on arrival while treating separate back-to-back road games as distinct trips home. Explore both on <a href="#stats">Team Stats</a> (now with All Stats, Four Factors, and Locks &amp; Travel views) and the <a href="#tools">Tools</a> leaderboards.</li>
          <li><strong>Canonical Venue IDs &amp; NCAA Tournament Flags:</strong> Every physical arena now has a stable Venue ID that unifies historical name changes—such as <em>Hofheinz Pavilion → Fertitta Center</em>, <em>RBC Center / PNC Arena → Lenovo Center</em>, and <em>Qwest / CenturyLink → CHI Health Center Omaha</em>—while keeping same-name arenas in different cities cleanly separated. Venue pages now flag <strong>NCAA Tournament</strong> games by round and include <strong>NCAA Tourney only</strong>, <strong>Neutral only</strong>, and <strong>Conference only</strong> filters.</li>
          <li><strong>New Discovery &amp; Archive Tools:</strong> Find nearby matchups on <a href="#today">Today's</a> and <a href="#yesterday">Yesterday's Games</a> with <strong>Games Near Me</strong> (by ZIP code or current location), dig into complete 2008–2026 <strong>NCAA Tournament History</strong>, trace <strong>Coach History &amp; Coaching Trees</strong>, compare <strong>Apparel Wars</strong>, and browse <strong>Mascot Rankings</strong>—all wrapped in a faster, cleaner mobile layout.</li>
        </ul>

        <hr style="border:none;border-top:1px solid var(--border);margin:28px 0" />

        <h3>Updating Game Predictions for the 2017 Season — 11/6/2016</h3>
        <p>As long as I've been doing this site (since 2011), the rankings and game prediction methodology has followed six core steps: (1) creating win probabilities for any margin / time / team strength combination using historical play-by-play data; (2) computing a weighted average cumulative win probability for each game; (3) creating team rankings from average cumulative win probabilities; (4) computing Strength of Schedule (SOS) from opponents' ratings; (5) iterating rankings with SOS; and (6) predicting upcoming games from team ratings, site, and conference context.</p>
        <img src="${ASSET_PREFIX}img/summary-margin-model-2.jpg" alt="Margin model summary" loading="lazy" />
        <img src="${ASSET_PREFIX}img/winprob-vs-margin.jpg" alt="Win probability vs margin logistic curve" loading="lazy" />
        <img src="${ASSET_PREFIX}img/ranking-methodology.jpg" alt="Ranking methodology accuracy comparison" loading="lazy" />
        <img src="${ASSET_PREFIX}img/sample-winprob.JPG" alt="Sample win probability surface" loading="lazy" />

        <hr style="border:none;border-top:1px solid var(--border);margin:28px 0" />

        <h3>Which Players Have Had the Biggest Regression Offensively? — 2/10/2016</h3>
        <p>A look at players averaging over 20 minutes per game across consecutive seasons whose scoring dropped by more than 3.0 PPG and FG% fell by at least 5%, sparked by tracking Vanderbilt's Riley LaChance.</p>
        <img src="${ASSET_PREFIX}img/regression-20160210.JPG" alt="Offensive regression table" loading="lazy" />

        <hr style="border:none;border-top:1px solid var(--border);margin:28px 0" />

        <h3>Projecting the SEC – Big XII Challenge — 1/2016</h3>
        <p>Mid-season non-conference showcase projections across all 10 SEC vs. Big XII matchups using Seven Overtimes cumulative win probability ratings.</p>
        <img src="${ASSET_PREFIX}img/sec-bigxii.JPG" alt="SEC Big XII challenge projections" loading="lazy" />

        <hr style="border:none;border-top:1px solid var(--border);margin:28px 0" />

        <h3>Comparing Conference Luck vs. Non-Conference Luck — 1/23/2016</h3>
        <p>Luck is defined as actual wins minus expected wins from Cumulative Win Probability. Comparing conference luck to non-conference luck confirms there is virtually zero correlation—meaning "luck" truly regresses to the mean over time, helping identify teams whose win-loss record overstates or understates their underlying play.</p>
        <img src="${ASSET_PREFIX}img/luck_20160123.jpg" alt="Conference vs Non-Conference Luck scatter plot" loading="lazy" />

        <hr style="border:none;border-top:1px solid var(--border);margin:28px 0" />

        <h3>Putting Computer Rankings in Context — 3/1/2015</h3>
        <p>Every computer ranking system has built-in clustering and variance, and arbitrary cutoffs like "Top 50 wins" can obscure how tightly clustered teams actually are. In a typical season, the gap between #67 and #91 can be just a handful of basis points in underlying win probability rating.</p>
      </div>
    `;
  }

  function renderAbout(section) {
    setActiveNav("about");
    $("#app").innerHTML = `
      <div class="card prose">
        <h1 style="margin-top:0">About Seven Overtimes</h1>
        <p>The core idea behind Seven Overtimes rests on two key principles:</p>
        <p><strong>1. The final score of a game can be very misleading.</strong> There are lots of ways to win by six—a team might dominate by 18 before bench players give up garbage-time buckets, or a close back-and-forth battle might swing by eight in the final minute on intentional fouls and free throws. By calculating a <em>cumulative win probability</em> across every play of the game, we resolve this problem and measure how well each team actually played throughout all 40 minutes.</p>
        <p><strong>2. We draw too many conclusions from binary wins and losses.</strong> It is unfortunate that the end result of a game has to <a href="https://en.wikipedia.org/wiki/Wave_function_collapse" target="_blank" rel="noopener">"collapse"</a> into one of two values—a win or a loss. While a single-elimination tournament requires one team to advance, the outcome of a single possession shouldn't cloud our judgment of how good a team really is.</p>

        <h3>How the Rating System Works (v3)</h3>
        <ol>
          <li><strong>Neutral Time-Integrated Play-by-Play Win Probabilities:</strong> Every play in every D1 game is mapped to a smooth, symmetric neutral-court win probability from score margin and remaining clock time—weighted by actual elapsed seconds (not play count) so free-throw bursts don't distort game flow, and free of home-court or pre-game tier bias.</li>
          <li><strong>Late-Weighted Cumulative Win Probability:</strong> Elapsed play probabilities are averaged across eight 5-minute windows with progressive weights (<code>0.1, 0.2, 0.3, 0.4, 0.8, 0.9, 1.0, 1.0</code>), emphasizing competitive late-game play while smoothing out final-minute noise.</li>
          <li><strong>Full-Graph Logit-Ridge Opponent Adjustment:</strong> Instead of a single-step SOS blend, we solve <code>logit(CumeWP) = θ<sub>home</sub> − θ<sub>away</sub> + HCA · is_home</code> simultaneously across all D1 games with L2 ridge regularization. Strength of schedule propagates across the entire national schedule graph, home/road/neutral court is explicitly credited, and each team's Rating (<code>sigmoid(θ)</code>) represents its expected neutral-court Cumulative Win Probability against an average D1 opponent.</li>
          <li><strong>Luck:</strong> Defined simply as <code>Actual D1 Wins − Sum(Cumulative Win Probabilities)</code>, measuring how many games a team has won above or below what its play-by-play performance warranted.</li>
        </ol>

        <h3 id="about-nil">Estimated NIL Budget Methodology &amp; Public Sources</h3>
        <p>Because NCAA schools and third-party NIL collectives do not publish audited roster payrolls, the <strong>Est. MBB NIL Budget</strong> ranges displayed on team pages are <strong>tier-based estimates</strong> (Tier 1 National Contenders through Tier 5 Low-Majors) compiled from public media reporting and institutional athletics benchmarks:</p>
        <ul>
          <li><a href="https://knightnewhousedata.org/" target="_blank" rel="noopener"><strong>Knight-Newhouse College Athletics Database ↗</strong></a> — Public NCAA institutional athletics revenue &amp; spending disclosures.</li>
          <li><a href="https://www.on3.com/nil/" target="_blank" rel="noopener"><strong>On3 NIL Collective &amp; Valuation Tracker ↗</strong></a> — Public collective tracking, roster valuations, and transfer-portal market reporting.</li>
          <li><a href="https://www.cbssports.com/college-basketball/" target="_blank" rel="noopener"><strong>CBS Sports College Basketball Reporting ↗</strong></a> — Annual coaches' surveys and reported D1 roster spending tiers.</li>
          <li><a href="https://www.espn.com/mens-college-basketball/" target="_blank" rel="noopener"><strong>ESPN College Basketball &amp; Revenue-Sharing Coverage ↗</strong></a> — Reporting on House v. NCAA revenue-share allocations and collective budgets.</li>
        </ul>
        <p style="font-size:.86rem;color:var(--text-muted)">Individual school collective links (when available) are shown directly alongside each team's NIL Collective entry on its team page. Women's NIL ranges are omitted until dedicated WBB benchmark sources are added.</p>

        <h3>Background</h3>
        <p>The original research behind this system was presented at the <strong>2012 MIT Sloan Sports Analytics Conference</strong>.</p>
        <p>Created by <strong>Mark Bashuk</strong> — born and raised in Atlanta, Georgia, Vanderbilt University alumnus (Mathematics &amp; Physics), former BI/ETL/Data Warehousing analyst at RaceTrac Petroleum and the Oakland Athletics.</p>
        <p>Follow on X/Twitter: <a href="https://x.com/SevenOvertimes" target="_blank" rel="noopener">@SevenOvertimes</a> &middot; Email: <a href="mailto:sevenovertimes@gmail.com">sevenovertimes@gmail.com</a></p>
      </div>
    `;
    if (section === "nil") {
      const el = $("#about-nil");
      if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }

  // ==================== HOME COURT & NEUTRAL-SITE ADVANTAGE ====================

  async function renderHcaPage() {
    setActiveNav("tools");
    $("#app").innerHTML = `
      <div style="margin-bottom:12px"><a href="#tools" onclick="window._openTool('hca')">← All Analytics Tools</a> · <a href="#blog">Read the HCA &amp; Neutral-Site Analysis Post →</a></div>
      <div id="hca-page-host"></div>
    `;
    await renderHcaContent($("#hca-page-host"));
  }

  async function renderHcaContent(container) {
    container.innerHTML = `<div class="loading">Loading Home Court &amp; Neutral-Site Advantage analysis...</div>`;
    const [hca] = await Promise.all([getHcaAnalysis(), getVenuesIndex()]);
    if (!hca || !hca.summary) {
      container.innerHTML = `<div class="card empty-state">Home Court Advantage analysis data is not available yet.</div>`;
      return;
    }

    const sum = hca.summary;
    const bySeason = hca.by_season || [];
    const proxBuckets = hca.proximity_buckets || [];
    const allTeams = hca.teams || [];
    const allNeutral = hca.neutral_pairs || [];
    const seasonForLinks = state.currentSeason || (state.manifest && state.manifest.current_season) || 2027;
    const defaultMinHome = IS_WOMEN ? 40 : 150;
    const defaultMinNeut = IS_WOMEN ? 6 : 12;

    const topTeam = allTeams.find((t) => t.home_n >= defaultMinHome) || allTeams[0];
    const localBucket = proxBuckets[0];
    const confList = [...new Set(allTeams.map((t) => t.conf).filter(Boolean))].sort();

    let subTab = "teams";
    let tSearch = "";
    let tConf = "";
    let tMin = defaultMinHome;
    let tSortKey = "hca_pts";
    let tSortDir = "desc";

    let nSearch = "";
    let nMin = defaultMinNeut;
    let nMode = "all"; // all | pos | neg
    let nSortKey = "pts_res";
    let nSortDir = "desc";

    container.innerHTML = `
      <div class="kpi-grid">
        <div class="card kpi-card">
          <div class="kpi-label">D1 Avg Home Court (${esc(sum.season_span)})</div>
          <div class="kpi-value">+${fmtDec(sum.avg_hca_pts, 2)} pts</div>
          <div class="kpi-sub">${sum.total_home_games.toLocaleString()} home games · +${fmtDec(sum.avg_hca_win_pp, 1)}% win rate</div>
        </div>
        <div class="card kpi-card">
          <div class="kpi-label">Toughest Home Court (${defaultMinHome}+ g)</div>
          <div class="kpi-value" style="font-size:1.2rem">${topTeam ? esc(topTeam.team) : "—"}</div>
          <div class="kpi-sub">${topTeam ? `+${fmtDec(topTeam.hca_pts, 2)} pts (z=${fmtSigned(topTeam.z, 1)}) · ${topTeam.home_w}-${topTeam.home_l}` : "—"}</div>
        </div>
        <div class="card kpi-card">
          <div class="kpi-label">Neutral Proximity Boost</div>
          <div class="kpi-value">${localBucket ? `${localBucket.pts >= 0 ? "+" : ""}${fmtDec(localBucket.pts, 2)} pts` : `${sum.prox_coef >= 0 ? "+" : ""}${fmtDec(sum.prox_coef, 2)}`}</div>
          <div class="kpi-sub">${localBucket ? `<50 mi vs. >300 mi (N=${localBucket.n}, z=${fmtSigned(localBucket.z, 1)})` : `Regression t = ${fmtSigned(sum.prox_t, 2)}`}</div>
        </div>
        <div class="card kpi-card">
          <div class="kpi-label">Neutral Repeat Familiarity</div>
          <div class="kpi-value">${sum.fam_t ? `t = ${fmtSigned(sum.fam_t, 2)}` : "—"}</div>
          <div class="kpi-sub">${sum.total_neutral_games.toLocaleString()} neutral games · ${sum.fam_coef >= 0 ? "+" : ""}${fmtDec(sum.fam_coef * Math.log(21), 2)} pts (20 prev vs 0)</div>
        </div>
      </div>

      <div class="two-col" style="margin-bottom:18px">
        <div class="card">
          <h3 class="section-title">D1 Home Court Advantage by Season (${esc(sum.season_span)})</h3>
          <div class="chart-wrap" style="height:230px"><canvas id="hca-season-chart"></canvas></div>
          <div style="font-size:.76rem;color:var(--text-muted);margin-top:6px">
            Opponent-adjusted margin advantage per home game (unclipped per-season ridge regression).${sum.covid_2021_hca != null ? ` Pre-COVID avg: <strong>+${fmtDec(sum.pre_covid_hca, 2)} pts</strong> · 2021 COVID: <strong>+${fmtDec(sum.covid_2021_hca, 2)} pts</strong> · Post-COVID: <strong>+${fmtDec(sum.post_covid_hca, 2)} pts</strong>.` : ""}
          </div>
        </div>
        <div class="card">
          <h3 class="section-title">Why Neutral Sites Aren't Always Neutral</h3>
          <div style="font-size:.82rem;color:var(--text-muted);margin-bottom:8px">
            Deconfounded regression across <strong>${sum.total_neutral_games.toLocaleString()}</strong> neutral games (controlling for team strength &amp; own-home venues):
            <strong>Proximity</strong> <code>${sum.prox_coef >= 0 ? "+" : ""}${fmtDec(sum.prox_coef, 3)}</code> (<code>t=${fmtSigned(sum.prox_t, 2)}</code>) ·
            <strong>Prior Neutral Visits</strong> <code>${sum.fam_coef >= 0 ? "+" : ""}${fmtDec(sum.fam_coef, 3)}</code> (<code>t=${fmtSigned(sum.fam_t, 2)}</code>).
          </div>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Neutral-Site Scenario</th><th class="num">Games</th><th class="num">Pts vs Exp</th><th class="num">Win% vs Exp</th><th class="num">z</th></tr></thead>
              <tbody>
                ${proxBuckets.map((b) => `<tr>
                  <td style="font-size:.82rem">${esc(b.label)}</td>
                  <td class="num">${b.n.toLocaleString()}</td>
                  <td class="num"><span class="badge ${b.pts > 0.3 ? "badge-pos" : b.pts < -0.3 ? "badge-neg" : "badge-neu"}">${b.pts >= 0 ? "+" : ""}${fmtDec(b.pts, 2)}</span></td>
                  <td class="num">${b.win_res_pp >= 0 ? "+" : ""}${fmtDec(b.win_res_pp, 1)}%</td>
                  <td class="num">${fmtSigned(b.z, 1)}</td>
                </tr>`).join("") || `<tr><td colspan="5" class="empty-state">Not enough neutral games for proximity buckets.</td></tr>`}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="toolbar" style="margin-bottom:12px">
          <div class="toolbar-group">
            <button type="button" class="pill-btn active" data-hcatab="teams">Team &amp; Arena Home Court</button>
            <button type="button" class="pill-btn" data-hcatab="neutral">Neutral-Site "Home Away From Home"</button>
          </div>
          <div class="toolbar-group" id="hca-controls"></div>
        </div>
        <div id="hca-table-host"></div>
      </div>
    `;

    // Draw Season HCA Chart
    const canvas = $("#hca-season-chart", container);
    if (canvas && bySeason.length && window.Chart) {
      const ch = new Chart(canvas.getContext("2d"), {
        type: "line",
        data: {
          labels: bySeason.map((r) => String(r.season)),
          datasets: [{
            label: "D1 Avg Home Court Advantage (pts)",
            data: bySeason.map((r) => r.hca_pts),
            borderColor: "#0f4c81",
            backgroundColor: "rgba(15,76,129,0.10)",
            fill: true,
            tension: 0.25,
            pointRadius: bySeason.map((r) => (r.season === 2021 ? 6 : 3.5)),
            pointBackgroundColor: bySeason.map((r) => (r.season === 2021 ? "#b91c1c" : "#0f4c81")),
          }],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: {
            legend: { display: false },
            tooltip: {
              callbacks: {
                label: (ctx) => {
                  const row = bySeason[ctx.dataIndex];
                  return `+${row.hca_pts.toFixed(2)} pts (${row.games.toLocaleString()} D1 games)`;
                },
              },
            },
          },
          scales: {
            y: {
              suggestedMin: 2.0,
              suggestedMax: 5.5,
              ticks: { callback: (v) => `+${v}` },
            },
          },
        },
      });
      state.charts.push(ch);
    }

    function renderSubView() {
      const ctrls = $("#hca-controls", container);
      const host = $("#hca-table-host", container);
      if (subTab === "teams") {
        const minOpts = IS_WOMEN ? [40, 60, 80] : [150, 100, 50];
        ctrls.innerHTML = `
          <input id="hca-t-search" class="input" type="search" placeholder="Search team or arena..." value="${esc(tSearch)}" />
          <select id="hca-t-conf" class="select">
            <option value="">All Conferences</option>
            ${confList.map((c) => `<option value="${esc(c)}" ${tConf === c ? "selected" : ""}>${esc(c)}</option>`).join("")}
          </select>
          <select id="hca-t-min" class="select" title="Minimum home games">
            ${minOpts.map((m) => `<option value="${m}" ${tMin === m ? "selected" : ""}>Min ${m} home g</option>`).join("")}
          </select>
        `;
        host.innerHTML = `
          <div style="font-size:.78rem;color:var(--text-muted);margin-bottom:8px">
            True HCA = symmetric <code>(Home Margin vs. Exp − Road Margin vs. Exp) / 2</code>. Positive <code>z</code> indicates stronger home court than the D1 average (+${fmtDec(sum.avg_hca_pts, 2)} pts).
          </div>
          <div class="table-wrap" style="max-height:600px;overflow:auto">
            <table class="data-table" id="hca-teams-table">
              <thead><tr>
                <th>Rk</th>
                <th data-tsort="team">Team</th>
                <th data-tsort="conf">Conf</th>
                <th>Home Arena</th>
                <th data-tsort="hca_pts" class="num">True HCA</th>
                <th data-tsort="home_pts" class="num">Home vs Exp</th>
                <th data-tsort="road_pts" class="num">Road vs Exp</th>
                <th data-tsort="home_n" class="num">Home W-L</th>
                <th data-tsort="z" class="num" title="Standard errors vs D1 average HCA">z-stat</th>
              </tr></thead>
              <tbody id="hca-teams-tbody"></tbody>
            </table>
          </div>
        `;
        const drawTeams = () => {
          const q = tSearch.trim().toLowerCase();
          const list = allTeams
            .filter((t) => {
              if (t.home_n < tMin) return false;
              if (tConf && t.conf !== tConf) return false;
              if (q && !t.team.toLowerCase().includes(q) && !(t.arena || "").toLowerCase().includes(q) && !(t.conf || "").toLowerCase().includes(q)) return false;
              return true;
            })
            .sort((a, b) => {
              const av = a[tSortKey];
              const bv = b[tSortKey];
              if (typeof av === "string") return tSortDir === "asc" ? av.localeCompare(bv || "") : (bv || "").localeCompare(av);
              return tSortDir === "asc" ? (av - bv) : (bv - av);
            });
          $("#hca-teams-tbody", container).innerHTML = list.map((t, i) => {
            const cls = t.z >= 2.0 ? "badge-pos" : t.z <= -2.0 ? "badge-neg" : "badge-neu";
            return `<tr>
              <td class="rank-num">${i + 1}</td>
              <td>${teamLink(t.team, t.team_id, seasonForLinks, t.logo)}</td>
              <td>${t.conf ? confLink(t.conf, seasonForLinks) : "—"}</td>
              <td style="font-size:.82rem">${t.arena ? venueLink(t.arena, null, t.arena_vid) : "—"}</td>
              <td class="num"><span class="badge ${cls}">${t.hca_pts >= 0 ? "+" : ""}${fmtDec(t.hca_pts, 2)} pts</span></td>
              <td class="num">${t.home_pts >= 0 ? "+" : ""}${fmtDec(t.home_pts, 2)}</td>
              <td class="num">${t.road_pts >= 0 ? "+" : ""}${fmtDec(t.road_pts, 2)}</td>
              <td class="num">${t.home_w}-${t.home_l} <span class="sub-rank">(${t.home_n})</span></td>
              <td class="num">${fmtSigned(t.z, 1)}</td>
            </tr>`;
          }).join("") || `<tr><td colspan="9" class="empty-state">No teams match your filter.</td></tr>`;
        };
        $("#hca-t-search", container).addEventListener("input", (e) => { tSearch = e.target.value; drawTeams(); });
        $("#hca-t-conf", container).addEventListener("change", (e) => { tConf = e.target.value; drawTeams(); });
        $("#hca-t-min", container).addEventListener("change", (e) => { tMin = Number(e.target.value); drawTeams(); });
        container.querySelectorAll("#hca-teams-table thead th[data-tsort]").forEach((th) => {
          th.addEventListener("click", () => {
            const k = th.dataset.tsort;
            if (tSortKey === k) tSortDir = tSortDir === "asc" ? "desc" : "asc";
            else { tSortKey = k; tSortDir = (k === "team" || k === "conf") ? "asc" : "desc"; }
            drawTeams();
          });
        });
        drawTeams();
      } else {
        const minOpts = IS_WOMEN ? [5, 8, 10] : [12, 8, 6];
        ctrls.innerHTML = `
          <input id="hca-n-search" class="input" type="search" placeholder="Search team or venue (e.g. Duke, MSG, Kentucky)..." value="${esc(nSearch)}" style="min-width:230px" />
          <select id="hca-n-mode" class="select">
            <option value="all" ${nMode === "all" ? "selected" : ""}>All Pairs</option>
            <option value="pos" ${nMode === "pos" ? "selected" : ""}>Overperformers (+)</option>
            <option value="neg" ${nMode === "neg" ? "selected" : ""}>Underperformers (−)</option>
          </select>
          <select id="hca-n-min" class="select" title="Minimum neutral games at venue">
            ${minOpts.map((m) => `<option value="${m}" ${nMin === m ? "selected" : ""}>Min ${m} games</option>`).join("")}
          </select>
        `;
        host.innerHTML = `
          <div style="font-size:.78rem;color:var(--text-muted);margin-bottom:8px">
            True neutral-site pairs only (excludes each team's own home arena). Measures average margin above/below neutral-court expectation across <strong>${esc(sum.season_span)}</strong>.
          </div>
          <div class="table-wrap" style="max-height:600px;overflow:auto">
            <table class="data-table" id="hca-neut-table">
              <thead><tr>
                <th>Rk</th>
                <th data-nsort="team">Team</th>
                <th data-nsort="venue">Neutral Venue</th>
                <th data-nsort="n" class="num">Record (N)</th>
                <th data-nsort="pts_res" class="num">Margin vs Exp</th>
                <th class="num">Act / Exp Margin</th>
                <th data-nsort="win_res_pp" class="num">Win% vs Exp</th>
                <th data-nsort="my_mi" class="num">Avg Dist (Team vs Opp)</th>
                <th data-nsort="z" class="num">z-stat</th>
              </tr></thead>
              <tbody id="hca-neut-tbody"></tbody>
            </table>
          </div>
        `;
        const drawNeutral = () => {
          const q = nSearch.trim().toLowerCase();
          const list = allNeutral
            .filter((r) => {
              if (r.n < nMin) return false;
              if (nMode === "pos" && r.pts_res <= 0) return false;
              if (nMode === "neg" && r.pts_res >= 0) return false;
              if (
                q &&
                !r.team.toLowerCase().includes(q) &&
                !r.venue.toLowerCase().includes(q) &&
                !(r.city || "").toLowerCase().includes(q) &&
                !(r.vid || "").toLowerCase().includes(q) &&
                !(r.conf || "").toLowerCase().includes(q)
              ) return false;
              return true;
            })
            .sort((a, b) => {
              const av = a[nSortKey];
              const bv = b[nSortKey];
              if (typeof av === "string") return nSortDir === "asc" ? av.localeCompare(bv || "") : (bv || "").localeCompare(av);
              const an = av == null ? -9999 : av;
              const bn = bv == null ? -9999 : bv;
              return nSortDir === "asc" ? (an - bn) : (bn - an);
            });
          $("#hca-neut-tbody", container).innerHTML = list.slice(0, 200).map((r, i) => {
            const cls = r.pts_res >= 2.0 && r.z >= 1.5 ? "badge-pos" : r.pts_res <= -2.0 && r.z <= -1.5 ? "badge-neg" : "badge-neu";
            const distStr = (r.my_mi != null && r.opp_mi != null) ? `${r.my_mi.toLocaleString()} vs ${r.opp_mi.toLocaleString()} mi` : "—";
            return `<tr>
              <td class="rank-num">${i + 1}</td>
              <td>${teamLink(r.team, r.team_id, seasonForLinks, r.logo)}</td>
              <td><strong>${venueLink(r.venue, null, r.vid)}</strong>${r.city ? `<div style="font-size:.72rem;color:var(--text-muted)">${esc(r.city)}</div>` : ""}</td>
              <td class="num"><strong>${r.w}-${r.l}</strong> <span class="sub-rank">(${r.n})</span></td>
              <td class="num"><span class="badge ${cls}">${r.pts_res >= 0 ? "+" : ""}${fmtDec(r.pts_res, 2)} pts</span></td>
              <td class="num" style="font-size:.8rem;color:var(--text-muted)">${r.act_pts >= 0 ? "+" : ""}${fmtDec(r.act_pts, 1)} / ${r.exp_pts >= 0 ? "+" : ""}${fmtDec(r.exp_pts, 1)}</td>
              <td class="num">${r.win_res_pp >= 0 ? "+" : ""}${fmtDec(r.win_res_pp, 1)}%</td>
              <td class="num" style="font-size:.8rem;color:var(--text-muted)">${distStr}</td>
              <td class="num">${fmtSigned(r.z, 1)}</td>
            </tr>`;
          }).join("") || `<tr><td colspan="9" class="empty-state">No neutral-site team/venue pairs match your filter.</td></tr>`;
        };
        $("#hca-n-search", container).addEventListener("input", (e) => { nSearch = e.target.value; drawNeutral(); });
        $("#hca-n-mode", container).addEventListener("change", (e) => { nMode = e.target.value; drawNeutral(); });
        $("#hca-n-min", container).addEventListener("change", (e) => { nMin = Number(e.target.value); drawNeutral(); });
        container.querySelectorAll("#hca-neut-table thead th[data-nsort]").forEach((th) => {
          th.addEventListener("click", () => {
            const k = th.dataset.nsort;
            if (nSortKey === k) nSortDir = nSortDir === "asc" ? "desc" : "asc";
            else { nSortKey = k; nSortDir = (k === "team" || k === "venue" || k === "my_mi") ? "asc" : "desc"; }
            drawNeutral();
          });
        });
        drawNeutral();
      }
    }

    container.querySelectorAll("[data-hcatab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        subTab = btn.dataset.hcatab;
        container.querySelectorAll("[data-hcatab]").forEach((b) => b.classList.toggle("active", b.dataset.hcatab === subTab));
        renderSubView();
      });
    });
    renderSubView();
  }

  // ==================== LOCKS (3 CONSECUTIVE STOPS) & CRUNCH TIME ====================

  async function renderLocksPage(seasonParam, teamParam) {
    setActiveNav("tools");
    const season = Number(seasonParam) || state.currentSeason;
    if (season !== state.currentSeason && (state.manifest.seasons || []).includes(season)) {
      state.currentSeason = season;
      const sel = $("#season-select");
      if (sel) sel.value = String(season);
    }
    const data = await getSeason(season);
    const focusTid = teamParam ? decodeURIComponent(teamParam) : null;
    const app = $("#app");
    app.innerHTML = `
      <div class="toolbar" style="margin-bottom:12px">
        <div>
          <a href="#tools" onclick="window._openTool('locks')">← All Analytics Tools</a>
          ${focusTid ? ` · <a href="#team/${season}/${encodeURIComponent(focusTid)}">Back to Team Page</a>` : ""}
        </div>
        <div class="toolbar-group">
          <label class="kpi-label" for="locks-season-jump">Season:</label>
          <select id="locks-season-jump" class="select">
            ${(state.manifest.seasons || []).map((s) => `<option value="${s}" ${s === season ? "selected" : ""}>${s - 1}-${String(s).slice(-2)}</option>`).join("")}
          </select>
        </div>
      </div>
      <div id="locks-page-body"></div>
    `;
    $("#locks-season-jump").addEventListener("change", (e) => {
      const nextS = Number(e.target.value);
      state.currentSeason = nextS;
      const sel = $("#season-select");
      if (sel) sel.value = String(nextS);
      location.hash = focusTid ? `#locks/${nextS}/${encodeURIComponent(focusTid)}` : `#locks/${nextS}`;
    });
    await renderLocksContent($("#locks-page-body"), season, data, focusTid);
  }

  async function renderLocksContent(container, season, data, focusTeamId) {
    const teams = (data.teams || []).filter((t) => t.locks != null);
    if (!teams.length) {
      container.innerHTML = `<div class="card empty-state"><strong>Locks &amp; Crunch Time</strong> play-by-play tracking is available for ESPN play-by-play seasons (e.g. 2026–27). Switch to the current season above!</div>`;
      return;
    }

    const byRate = teams.slice().sort((a, b) => (b.lock_rate || 0) - (a.lock_rate || 0) || (b.locks || 0) - (a.locks || 0));
    byRate.forEach((t, idx) => { if (!t.locks_rank) t.locks_rank = idx + 1; });

    const topRate = byRate[0];
    const topTotal = teams.slice().sort((a, b) => (b.locks || 0) - (a.locks || 0) || (b.lock_rate || 0) - (a.lock_rate || 0))[0];
    const topCrunchLocks = teams.slice().sort((a, b) => (b.crunch_locks || 0) - (a.crunch_locks || 0) || (b.crunch_lock_rate || 0) - (a.crunch_lock_rate || 0))[0];
    const topCrunchExp = teams.slice().sort((a, b) => (b.crunch_poss_pct || 0) - (a.crunch_poss_pct || 0) || (b.crunch_games || 0) - (a.crunch_games || 0))[0];
    const confNames = [...new Set(teams.map((t) => t.conf).filter(Boolean))].sort();

    const focused = focusTeamId
      ? byRate.find((t) => String(t.team_id) === String(focusTeamId) || t.team.toLowerCase() === String(focusTeamId).toLowerCase())
      : null;

    let preset = "all"; // all | crunch_locks | crunch_exp
    let query = "";
    let confFilter = "";
    let sortKey = "lock_rate";
    let sortDir = "desc";

    container.innerHTML = `
      ${focused ? `
        <div class="card" style="margin-bottom:16px;border-left:4px solid var(--accent);background:var(--accent-soft)">
          <div class="toolbar" style="margin-bottom:0">
            <div>
              <div class="kpi-label">Selected Team Defensive Locks &amp; Crunch Time (${season - 1}-${String(season).slice(-2)})</div>
              <div style="font-size:1.12rem;font-weight:800;margin-top:2px">
                ${teamLink(focused.team, focused.team_id, season, focused.logo)} —
                <span style="color:var(--accent)">#${focused.locks_rank} in D1</span>
                (${focused.locks} Locks · ${fmtDec(focused.locks_pg, 1)}/g · ${fmtDec(focused.lock_rate, 1)} per 100 def poss · ${fmtPct(focused.stop_pct, 1)} stop rate)
              </div>
              <div style="font-size:.84rem;color:var(--text-muted);margin-top:2px">
                Crunch Time: <strong>${focused.crunch_games || 0} games</strong> (${fmtPct(focused.crunch_game_pct, 1)}, ${focused.crunch_w || 0}-${focused.crunch_l || 0}) ·
                ${fmtPct(focused.crunch_poss_pct, 1)} of all possessions ·
                <strong>${focused.crunch_locks || 0} Crunch Locks</strong>${focused.crunch_stop_pct != null ? ` (${fmtPct(focused.crunch_stop_pct, 1)} Crunch Stop %)` : ""}
              </div>
            </div>
            <div class="toolbar-group"><a class="btn btn-secondary" href="#team/${season}/${focused.team_id}">Team Page →</a></div>
          </div>
        </div>` : ""}

      <div class="kpi-grid">
        <a class="card kpi-card kpi-card-link" href="#team/${season}/${topRate.team_id}">
          <div class="kpi-label">#1 Locks / 100 Def Poss</div>
          <div class="kpi-value">${esc(topRate.team)}</div>
          <div class="kpi-sub"><strong>${fmtDec(topRate.lock_rate, 1)} / 100</strong> · ${topRate.locks} Locks (${fmtDec(topRate.locks_pg, 1)}/g) · ${fmtPct(topRate.stop_pct, 1)} stops</div>
        </a>
        <a class="card kpi-card kpi-card-link" href="#team/${season}/${topTotal.team_id}">
          <div class="kpi-label">Most Total Locks</div>
          <div class="kpi-value">${esc(topTotal.team)}</div>
          <div class="kpi-sub"><strong>${topTotal.locks} Locks</strong> · ${fmtDec(topTotal.locks_pg, 1)}/g · ${fmtDec(topTotal.lock_rate, 1)}/100 poss</div>
        </a>
        <a class="card kpi-card kpi-card-link" href="#team/${season}/${topCrunchLocks.team_id}">
          <div class="kpi-label">Most Crunch Time Locks</div>
          <div class="kpi-value">${esc(topCrunchLocks.team)}</div>
          <div class="kpi-sub"><strong>${topCrunchLocks.crunch_locks || 0} Crunch Locks</strong> (${topCrunchLocks.crunch_w || 0}-${topCrunchLocks.crunch_l || 0} in Crunch Time)</div>
        </a>
        <a class="card kpi-card kpi-card-link" href="#team/${season}/${topCrunchExp.team_id}">
          <div class="kpi-label">Most Time in Crunch Time</div>
          <div class="kpi-value">${esc(topCrunchExp.team)}</div>
          <div class="kpi-sub"><strong>${fmtPct(topCrunchExp.crunch_poss_pct, 1)}</strong> of possessions · ${topCrunchExp.crunch_games || 0} games (${fmtPct(topCrunchExp.crunch_game_pct, 0)})</div>
        </a>
      </div>

      <div class="card">
        <div class="toolbar" style="margin-bottom:8px">
          <h3 class="section-title" style="margin:0">Defensive Locks &amp; Crunch Time (${season - 1}-${String(season).slice(-2)} ${IS_WOMEN ? "Women's" : "Men's"})</h3>
          <div class="toolbar-group">
            <button class="pill-btn active" data-lpreset="all" type="button">Locks / 100 Poss</button>
            <button class="pill-btn" data-lpreset="crunch_locks" type="button">Crunch Time Locks</button>
            <button class="pill-btn" data-lpreset="crunch_exp" type="button">Most Crunch Time</button>
          </div>
        </div>
        <div style="font-size:.8rem;color:var(--text-muted);margin-bottom:12px">
          <strong>Lock</strong> = 3 consecutive defensive stops (0 points allowed on 3 straight opponent possessions, non-overlapping).
          <strong>Crunch Time</strong> = final 5:00 of regulation or any OT with score margin within 5 points.
        </div>
        <div class="toolbar" style="margin-bottom:10px">
          <div class="toolbar-group">
            <input id="lk-search" class="input" type="search" placeholder="Search team or conference..." />
            <select id="lk-conf" class="select">
              <option value="">All Conferences (${confNames.length})</option>
              ${confNames.map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join("")}
            </select>
          </div>
        </div>
        <div class="table-wrap">
          <table class="data-table" id="locks-table">
            <thead>
              <tr>
                <th data-lsort="locks_rank">Rk</th>
                <th data-lsort="team">Team</th>
                <th data-lsort="conf">Conf</th>
                <th data-lsort="locks" class="num">Locks</th>
                <th data-lsort="locks_pg" class="num">Locks/G</th>
                <th data-lsort="lock_rate" class="num">Locks/100</th>
                <th data-lsort="stop_pct" class="num">Def Stop %</th>
                <th data-lsort="crunch_game_pct" class="num">Crunch Games</th>
                <th data-lsort="crunch_w" class="num">Crunch W-L</th>
                <th data-lsort="crunch_poss_pct" class="num">Crunch Poss %</th>
                <th data-lsort="crunch_stop_pct" class="num">Crunch Stop %</th>
                <th data-lsort="crunch_locks" class="num">Crunch Locks</th>
                <th data-lsort="crunch_lock_rate" class="num">Crunch L/100</th>
              </tr>
            </thead>
            <tbody id="locks-tbody"></tbody>
          </table>
        </div>
      </div>
    `;

    function drawRows() {
      const q = query.trim().toLowerCase();
      let list = byRate.filter((t) => {
        if (q && !t.team.toLowerCase().includes(q) && !t.conf.toLowerCase().includes(q)) return false;
        if (confFilter && t.conf !== confFilter) return false;
        return true;
      });
      list.sort((a, b) => {
        const va = a[sortKey], vb = b[sortKey];
        if (typeof va === "string" || typeof vb === "string") {
          return sortDir === "asc" ? String(va || "").localeCompare(String(vb || "")) : String(vb || "").localeCompare(String(va || ""));
        }
        const na = va != null ? Number(va) : -999;
        const nb = vb != null ? Number(vb) : -999;
        if (na !== nb) return sortDir === "asc" ? na - nb : nb - na;
        return (b.lock_rate || 0) - (a.lock_rate || 0);
      });
      container.querySelectorAll("#locks-table thead th[data-lsort]").forEach((th) => {
        th.classList.remove("sort-asc", "sort-desc");
        if (th.dataset.lsort === sortKey) th.classList.add(sortDir === "asc" ? "sort-asc" : "sort-desc");
      });
      $("#locks-tbody", container).innerHTML = list.map((t, i) => {
        const isFocus = focused && t.team_id === focused.team_id;
        return `<tr ${isFocus ? 'style="background:var(--accent-soft);font-weight:700"' : ""}>
          <td class="rank-num">${sortKey === "lock_rate" && sortDir === "desc" && !q && !confFilter ? "#" + t.locks_rank : i + 1}</td>
          <td>${teamLink(t.team, t.team_id, season, t.logo)}</td>
          <td>${confLink(t.conf, season)}</td>
          <td class="num"><strong>${t.locks}</strong></td>
          <td class="num">${fmtDec(t.locks_pg, 2)}</td>
          <td class="num"><strong>${fmtDec(t.lock_rate, 1)}</strong></td>
          <td class="num">${t.stop_pct != null ? fmtPct(t.stop_pct, 1) : "—"}</td>
          <td class="num">${t.crunch_games || 0} <span class="sub-rank">(${t.crunch_game_pct != null ? fmtPct(t.crunch_game_pct, 0) : "0%"})</span></td>
          <td class="num">${t.crunch_games ? `${t.crunch_w || 0}-${t.crunch_l || 0}` : "—"}</td>
          <td class="num">${t.crunch_poss_pct != null ? fmtPct(t.crunch_poss_pct, 1) : "0.0%"}</td>
          <td class="num">${t.crunch_stop_pct != null ? fmtPct(t.crunch_stop_pct, 1) : "—"}</td>
          <td class="num"><strong>${t.crunch_locks || 0}</strong></td>
          <td class="num">${t.crunch_lock_rate != null ? fmtDec(t.crunch_lock_rate, 1) : "—"}</td>
        </tr>`;
      }).join("") || `<tr><td colspan="13" class="empty-state">No teams match your filter.</td></tr>`;
    }

    container.querySelectorAll("[data-lpreset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        preset = btn.dataset.lpreset;
        container.querySelectorAll("[data-lpreset]").forEach((b) => b.classList.toggle("active", b.dataset.lpreset === preset));
        if (preset === "all") { sortKey = "lock_rate"; sortDir = "desc"; }
        else if (preset === "crunch_locks") { sortKey = "crunch_locks"; sortDir = "desc"; }
        else { sortKey = "crunch_poss_pct"; sortDir = "desc"; }
        drawRows();
      });
    });
    $("#lk-search", container).addEventListener("input", (e) => { query = e.target.value; drawRows(); });
    $("#lk-conf", container).addEventListener("change", (e) => { confFilter = e.target.value; drawRows(); });
    container.querySelectorAll("#locks-table thead th[data-lsort]").forEach((th) => {
      th.addEventListener("click", () => {
        const k = th.dataset.lsort;
        if (sortKey === k) sortDir = sortDir === "asc" ? "desc" : "asc";
        else { sortKey = k; sortDir = k === "locks_rank" || k === "team" || k === "conf" ? "asc" : "desc"; }
        drawRows();
      });
    });
    drawRows();
  }

  // ==================== TEAM TRAVEL LEADERBOARD & ALL-TIME ARCHIVE ====================

  async function renderTravelPage(seasonParam, teamParam) {
    setActiveNav("tools");
    const season = Number(seasonParam) || state.currentSeason;
    if (season !== state.currentSeason && (state.manifest.seasons || []).includes(season)) {
      state.currentSeason = season;
      const sel = $("#season-select");
      if (sel) sel.value = String(season);
    }
    const data = await getSeason(season);
    const focusTid = teamParam ? decodeURIComponent(teamParam) : null;
    const app = $("#app");
    app.innerHTML = `
      <div class="toolbar" style="margin-bottom:12px">
        <div>
          <a href="#tools" onclick="window._openTool('travel')">← All Analytics Tools</a>
          ${focusTid ? ` · <a href="#team/${season}/${encodeURIComponent(focusTid)}">Back to Team Page</a>` : ""}
        </div>
        <div class="toolbar-group">
          <label class="kpi-label" for="travel-season-jump">Season:</label>
          <select id="travel-season-jump" class="select">
            ${(state.manifest.seasons || []).map((s) => `<option value="${s}" ${s === season ? "selected" : ""}>${s - 1}-${String(s).slice(-2)}</option>`).join("")}
          </select>
        </div>
      </div>
      <div id="travel-page-body"></div>
    `;
    $("#travel-season-jump").addEventListener("change", (e) => {
      const nextS = Number(e.target.value);
      state.currentSeason = nextS;
      const sel = $("#season-select");
      if (sel) sel.value = String(nextS);
      location.hash = focusTid ? `#travel/${nextS}/${encodeURIComponent(focusTid)}` : `#travel/${nextS}`;
    });
    await renderTravelContent($("#travel-page-body"), season, data, focusTid);
  }

  async function renderTravelContent(container, season, data, focusTeamId) {
    const teams = (data.teams || []).map((t) => ({
      ...t,
      travel_miles: t.travel_miles != null ? Number(t.travel_miles) : 0,
      travel_trips: t.travel_trips != null ? Number(t.travel_trips) : 0,
      travel_avg: t.travel_avg != null ? Number(t.travel_avg) : 0,
      longest_miles: t.longest_trip && t.longest_trip.miles ? Number(t.longest_trip.miles) : 0,
    }));
    const byMiles = teams.slice().sort((a, b) => b.travel_miles - a.travel_miles || a.team.localeCompare(b.team));
    byMiles.forEach((t, idx) => { if (!t.travel_rank) t.travel_rank = idx + 1; });

    const leader = byMiles[0];
    const longestTeam = teams.slice().sort((a, b) => b.longest_miles - a.longest_miles)[0];
    const confMap = new Map();
    for (const t of teams) {
      if (!t.conf) continue;
      if (!confMap.has(t.conf)) confMap.set(t.conf, { conf: t.conf, teams: 0, totalMiles: 0, totalTrips: 0, topTeam: t });
      const c = confMap.get(t.conf);
      c.teams++;
      c.totalMiles += t.travel_miles;
      c.totalTrips += t.travel_trips;
      if (t.travel_miles > c.topTeam.travel_miles) c.topTeam = t;
    }
    const confList = [...confMap.values()]
      .map((c) => ({ ...c, avgMiles: c.totalMiles / Math.max(1, c.teams), avgTrips: c.totalTrips / Math.max(1, c.teams) }))
      .sort((a, b) => b.avgMiles - a.avgMiles);
    const topConf = confList[0];
    const d1AvgMiles = teams.reduce((s, t) => s + t.travel_miles, 0) / Math.max(1, teams.length);
    const d1AvgTrips = teams.reduce((s, t) => s + t.travel_trips, 0) / Math.max(1, teams.length);
    const confNames = [...confMap.keys()].sort();

    const focused = focusTeamId
      ? byMiles.find((t) => String(t.team_id) === String(focusTeamId) || t.team.toLowerCase() === String(focusTeamId).toLowerCase())
      : null;

    let mode = "season"; // season | conf | alltime
    let query = "";
    let confFilter = "";
    let sortKey = "travel_miles";
    let sortDir = "desc";

    container.innerHTML = `
      ${focused ? `
        <div class="card" style="margin-bottom:16px;border-left:4px solid var(--accent);background:var(--accent-soft)">
          <div class="toolbar" style="margin-bottom:0">
            <div>
              <div class="kpi-label">Selected Team Travel Standing (${season - 1}-${String(season).slice(-2)})</div>
              <div style="font-size:1.15rem;font-weight:800;margin-top:2px">
                ${teamLink(focused.team, focused.team_id, season, focused.logo)} —
                <span style="color:var(--accent)">#${focused.travel_rank} in D1</span>
                (${Math.round(focused.travel_miles).toLocaleString()} mi across ${focused.travel_trips} trips · avg ${Math.round(focused.travel_avg).toLocaleString()} mi)
              </div>
              <div style="font-size:.84rem;color:var(--text-muted);margin-top:2px">
                ${leader && focused.team_id === leader.team_id
                  ? `<strong>#1 Most Traveled Team in D1</strong> this season!`
                  : (leader ? `Trailing #1 <strong>${esc(leader.team)}</strong> (${Math.round(leader.travel_miles).toLocaleString()} mi) by <strong>${Math.round(leader.travel_miles - focused.travel_miles).toLocaleString()} mi</strong>` : "")}
                ${focused.longest_trip ? ` · Longest trip: <strong>${Math.round(focused.longest_trip.miles).toLocaleString()} mi</strong> vs. ${esc(focused.longest_trip.opp)}` : ""}
              </div>
            </div>
            <div class="toolbar-group">
              <a class="btn btn-secondary" href="#team/${season}/${focused.team_id}">Team Page →</a>
            </div>
          </div>
        </div>` : ""}

      <div class="kpi-grid">
        ${leader ? `
          <a class="card kpi-card kpi-card-link" href="#team/${season}/${leader.team_id}">
            <div class="kpi-label">#1 Most Traveled (${season - 1}-${String(season).slice(-2)})</div>
            <div class="kpi-value">${esc(leader.team)}</div>
            <div class="kpi-sub"><strong>${Math.round(leader.travel_miles).toLocaleString()} mi</strong> · ${leader.travel_trips} trips · ${esc(leader.conf)}</div>
          </a>` : ""}
        ${longestTeam && longestTeam.longest_trip ? `
          <a class="card kpi-card kpi-card-link" href="#team/${season}/${longestTeam.team_id}">
            <div class="kpi-label">Longest Single Trip</div>
            <div class="kpi-value">${Math.round(longestTeam.longest_trip.miles).toLocaleString()} mi</div>
            <div class="kpi-sub">${esc(longestTeam.team)} vs. ${esc(longestTeam.longest_trip.opp)} (${fmtDateShort(longestTeam.longest_trip.date)})</div>
          </a>` : ""}
        ${topConf ? `
          <a class="card kpi-card kpi-card-link" href="#conference/${season}/${encodeURIComponent(topConf.conf)}">
            <div class="kpi-label">Most Traveled Conference</div>
            <div class="kpi-value">${esc(topConf.conf)}</div>
            <div class="kpi-sub">Avg ${Math.round(topConf.avgMiles).toLocaleString()} mi/team (${topConf.teams} teams)</div>
          </a>` : ""}
        <div class="card kpi-card">
          <div class="kpi-label">D1 Average Travel</div>
          <div class="kpi-value">${Math.round(d1AvgMiles).toLocaleString()} mi</div>
          <div class="kpi-sub">Avg ${d1AvgTrips.toFixed(1)} road/neutral trips per team</div>
        </div>
      </div>

      <div class="card">
        <div class="toolbar" style="margin-bottom:12px">
          <h3 class="section-title" style="margin:0">Team Travel Distance (${season - 1}-${String(season).slice(-2)} ${IS_WOMEN ? "Women's" : "Men's"})</h3>
          <div class="toolbar-group">
            <button class="pill-btn active" data-tmode="season" type="button">${season - 1}-${String(season).slice(-2)} Leaderboard</button>
            <button class="pill-btn" data-tmode="conf" type="button">By Conference</button>
            <button class="pill-btn" data-tmode="alltime" type="button">Past Years &amp; Records (${getSeasonSpan()})</button>
          </div>
        </div>
        <div id="travel-panel-body"></div>
      </div>
    `;

    function renderSeasonView() {
      const host = $("#travel-panel-body", container);
      host.innerHTML = `
        <div class="toolbar" style="margin-bottom:10px">
          <div class="toolbar-group">
            <input id="tr-search" class="input" type="search" placeholder="Search team or conference..." value="${esc(query)}" />
            <select id="tr-conf" class="select">
              <option value="">All Conferences (${confNames.length})</option>
              ${confNames.map((c) => `<option value="${esc(c)}" ${confFilter === c ? "selected" : ""}>${esc(c)}</option>`).join("")}
            </select>
          </div>
          <div style="font-size:.8rem;color:var(--text-muted)">Round-trip trip-chained road &amp; neutral distance (multi-day MTE stays count the flight once; includes return flights home)</div>
        </div>
        <div class="table-wrap">
          <table class="data-table" id="travel-table">
            <thead>
              <tr>
                <th data-tsort="travel_rank">Travel Rk</th>
                <th data-tsort="team">Team</th>
                <th data-tsort="conf">Conf</th>
                <th data-tsort="w" class="num">W-L</th>
                <th data-tsort="travel_miles" class="num">Total Miles (RT)</th>
                <th data-tsort="travel_trips" class="num">Trips</th>
                <th data-tsort="travel_avg" class="num">Avg / Trip</th>
                <th data-tsort="longest_miles" class="num">Farthest Site</th>
                <th data-tsort="rank" class="num">Overall Rk</th>
              </tr>
            </thead>
            <tbody id="travel-tbody"></tbody>
          </table>
        </div>
      `;

      function drawRows() {
        const q = query.trim().toLowerCase();
        let list = byMiles.filter((t) => {
          if (q && !t.team.toLowerCase().includes(q) && !t.conf.toLowerCase().includes(q)) return false;
          if (confFilter && t.conf !== confFilter) return false;
          return true;
        });
        list.sort((a, b) => {
          let va = a[sortKey], vb = b[sortKey];
          if (typeof va === "string") return sortDir === "asc" ? va.localeCompare(vb) : vb.localeCompare(va);
          const d = (va || 0) - (vb || 0);
          return sortDir === "asc" ? d : -d;
        });
        host.querySelectorAll("#travel-table thead th[data-tsort]").forEach((th) => {
          th.classList.remove("sort-asc", "sort-desc");
          if (th.dataset.tsort === sortKey) th.classList.add(sortDir === "asc" ? "sort-asc" : "sort-desc");
        });
        $("#travel-tbody", host).innerHTML = list.map((t) => {
          const isFocus = focused && t.team_id === focused.team_id;
          const lt = t.longest_trip;
          return `<tr ${isFocus ? 'style="background:var(--accent-soft);font-weight:700"' : ""}>
            <td class="rank-num">#${t.travel_rank}</td>
            <td>${teamLink(t.team, t.team_id, season, t.logo)}</td>
            <td>${confLink(t.conf, season)}</td>
            <td class="num">${t.w}-${t.l}</td>
            <td class="num"><strong>${Math.round(t.travel_miles).toLocaleString()}</strong></td>
            <td class="num">${t.travel_trips}</td>
            <td class="num">${Math.round(t.travel_avg).toLocaleString()} mi</td>
            <td class="num">${lt ? `<strong>${Math.round(lt.miles).toLocaleString()}</strong> <span class="sub-rank">vs ${esc(lt.opp)}</span>` : "—"}</td>
            <td class="num">#${t.rank}</td>
          </tr>`;
        }).join("") || `<tr><td colspan="9" class="empty-state">No teams match your filter.</td></tr>`;
      }

      $("#tr-search", host).addEventListener("input", (e) => { query = e.target.value; drawRows(); });
      $("#tr-conf", host).addEventListener("change", (e) => { confFilter = e.target.value; drawRows(); });
      host.querySelectorAll("#travel-table thead th[data-tsort]").forEach((th) => {
        th.addEventListener("click", () => {
          const k = th.dataset.tsort;
          if (sortKey === k) sortDir = sortDir === "asc" ? "desc" : "asc";
          else { sortKey = k; sortDir = k === "travel_rank" || k === "rank" || k === "team" || k === "conf" ? "asc" : "desc"; }
          drawRows();
        });
      });
      drawRows();
    }

    function renderConfView() {
      const host = $("#travel-panel-body", container);
      host.innerHTML = `
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>#</th><th>Conference</th><th class="num">Teams</th>
                <th class="num">Avg Miles / Team</th><th class="num">Avg Trips</th>
                <th class="num">Combined Miles</th><th>Most Traveled Team</th>
              </tr>
            </thead>
            <tbody>
              ${confList.map((c, i) => `<tr>
                <td class="rank-num">${i + 1}</td>
                <td>${confLink(c.conf, season)}</td>
                <td class="num">${c.teams}</td>
                <td class="num"><strong>${Math.round(c.avgMiles).toLocaleString()} mi</strong></td>
                <td class="num">${c.avgTrips.toFixed(1)}</td>
                <td class="num">${Math.round(c.totalMiles).toLocaleString()}</td>
                <td>${teamLink(c.topTeam.team, c.topTeam.team_id, season, c.topTeam.logo)} <span class="sub-rank">(${Math.round(c.topTeam.travel_miles).toLocaleString()} mi)</span></td>
              </tr>`).join("")}
            </tbody>
          </table>
        </div>
      `;
    }

    async function renderAllTimeView() {
      const host = $("#travel-panel-body", container);
      host.innerHTML = `<div class="loading">Loading travel history across all ${state.manifest.seasons.length} tracked seasons (${getSeasonSpan()})...</div>`;
      const seasonLeaders = [];
      const allSeasonsRows = [];
      const cumByTeam = new Map();
      const allLongest = [];

      for (const s of state.manifest.seasons) {
        const sd = await getSeason(s);
        const ts = (sd.teams || []).filter((t) => (t.travel_miles || 0) > 0);
        if (!ts.length) continue;
        ts.sort((a, b) => (b.travel_miles || 0) - (a.travel_miles || 0));
        const top = ts[0];
        seasonLeaders.push({ season: s, team: top });
        for (const t of ts) {
          allSeasonsRows.push({ season: s, team: t });
          const key = String(t.team_id || t.team);
          if (!cumByTeam.has(key)) cumByTeam.set(key, { tid: t.team_id, team: t.team, conf: t.conf, miles: 0, trips: 0, seasons: 0, bestSeason: s, bestMiles: 0 });
          const acc = cumByTeam.get(key);
          acc.miles += t.travel_miles || 0;
          acc.trips += t.travel_trips || 0;
          acc.seasons++;
          if ((t.travel_miles || 0) > acc.bestMiles) { acc.bestMiles = t.travel_miles; acc.bestSeason = s; }
          if (t.longest_trip && t.longest_trip.miles) {
            allLongest.push({ season: s, team: t.team, team_id: t.team_id, ...t.longest_trip });
          }
        }
      }

      seasonLeaders.sort((a, b) => b.season - a.season);
      allSeasonsRows.sort((a, b) => (b.team.travel_miles || 0) - (a.team.travel_miles || 0));
      const cumRanked = [...cumByTeam.values()].sort((a, b) => b.miles - a.miles);
      allLongest.sort((a, b) => b.miles - a.miles);

      host.innerHTML = `
        <h4 style="margin:0 0 8px">Season-by-Season #1 Travel Champions (${getSeasonSpan()})</h4>
        <div class="table-wrap" style="margin-bottom:20px">
          <table class="data-table">
            <thead><tr><th>Season</th><th>#1 Most Traveled Team</th><th>Conf</th><th class="num">Total Miles</th><th class="num">Trips</th><th>Longest Trip</th><th>Full Season</th></tr></thead>
            <tbody>
              ${seasonLeaders.map(({ season: s, team: t }) => `<tr>
                <td><strong>${s - 1}-${String(s).slice(-2)}</strong></td>
                <td>${teamLink(t.team, t.team_id, s, t.logo)}</td>
                <td>${esc(t.conf)}</td>
                <td class="num"><strong>${Math.round(t.travel_miles).toLocaleString()} mi</strong></td>
                <td class="num">${t.travel_trips || 0}</td>
                <td>${t.longest_trip ? `${Math.round(t.longest_trip.miles).toLocaleString()} mi vs. ${esc(t.longest_trip.opp)}` : "—"}</td>
                <td><a href="#travel/${s}">View ${s - 1}-${String(s).slice(-2)} →</a></td>
              </tr>`).join("")}
            </tbody>
          </table>
        </div>

        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:16px">
          <div>
            <h4 style="margin:0 0 8px">Top 30 Single-Season Travel Totals (${getSeasonSpan()})</h4>
            <div class="table-wrap" style="max-height:420px;overflow:auto">
              <table class="data-table">
                <thead><tr><th>#</th><th>Season</th><th>Team</th><th class="num">Miles</th><th class="num">Trips</th></tr></thead>
                <tbody>
                  ${allSeasonsRows.slice(0, 30).map(({ season: s, team: t }, i) => `<tr>
                    <td class="rank-num">${i + 1}</td>
                    <td>${s - 1}-${String(s).slice(-2)}</td>
                    <td>${teamLink(t.team, t.team_id, s, t.logo)}</td>
                    <td class="num"><strong>${Math.round(t.travel_miles).toLocaleString()}</strong></td>
                    <td class="num">${t.travel_trips || 0}</td>
                  </tr>`).join("")}
                </tbody>
              </table>
            </div>
          </div>
          <div>
            <h4 style="margin:0 0 8px">All-Time Cumulative Program Miles (${getSeasonSpan()})</h4>
            <div class="table-wrap" style="max-height:420px;overflow:auto">
              <table class="data-table">
                <thead><tr><th>#</th><th>Team</th><th class="num">Total Miles</th><th class="num">Avg/Yr</th><th class="num">Yrs</th></tr></thead>
                <tbody>
                  ${cumRanked.slice(0, 40).map((r, i) => `<tr>
                    <td class="rank-num">${i + 1}</td>
                    <td>${teamLink(r.team, r.tid, state.currentSeason)}</td>
                    <td class="num"><strong>${Math.round(r.miles).toLocaleString()}</strong></td>
                    <td class="num">${Math.round(r.miles / Math.max(1, r.seasons)).toLocaleString()}</td>
                    <td class="num">${r.seasons}</td>
                  </tr>`).join("")}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      `;
    }

    container.querySelectorAll("[data-tmode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        mode = btn.dataset.tmode;
        container.querySelectorAll("[data-tmode]").forEach((b) => b.classList.toggle("active", b.dataset.tmode === mode));
        if (mode === "season") renderSeasonView();
        else if (mode === "conf") renderConfView();
        else renderAllTimeView();
      });
    });

    renderSeasonView();
  }

  // ==================== MASCOT RANKINGS & MATCHUP HISTORY ====================

  function buildMascotGroups(teams, allMeta) {
    const groups = new Map(); // famLower -> { family, teams: [] }
    const tidToFamily = new Map();
    const tidToDisplay = new Map();
    const nameToFamily = new Map();

    for (const [tidStr, meta] of Object.entries(allMeta || {})) {
      const disp = (meta && meta.mascot ? String(meta.mascot) : "").trim();
      const fam = normalizeMascotFamily(disp);
      if (fam) {
        tidToFamily.set(String(tidStr), fam);
        tidToDisplay.set(String(tidStr), disp);
        if (meta.school) nameToFamily.set(String(meta.school).toLowerCase(), fam);
      }
    }

    for (const t of teams || []) {
      const tidStr = String(t.team_id);
      const fam = tidToFamily.get(tidStr) || nameToFamily.get(t.team.toLowerCase()) || "";
      const disp = tidToDisplay.get(tidStr) || fam;
      if (!fam) continue;
      nameToFamily.set(t.team.toLowerCase(), fam);
      const key = fam.toLowerCase();
      if (!groups.has(key)) groups.set(key, { family: fam, teams: [] });
      groups.get(key).teams.push({ ...t, displayMascot: disp, mascotFamily: fam });
    }

    const summary = [...groups.values()].map((g) => {
      const sorted = g.teams.slice().sort((a, b) => a.rank - b.rank);
      const w = sorted.reduce((s, x) => s + (x.w || 0), 0);
      const l = sorted.reduce((s, x) => s + (x.l || 0), 0);
      const avgRat = sorted.reduce((s, x) => s + (x.rating || 0.5), 0) / sorted.length;
      const top3 = sorted.slice(0, Math.min(3, sorted.length));
      const top3Rat = top3.reduce((s, x) => s + (x.rating || 0.5), 0) / top3.length;
      const top25 = sorted.filter((x) => x.rank <= 25).length;
      return {
        family: g.family,
        teams: sorted,
        count: sorted.length,
        best: sorted[0],
        w,
        l,
        winPct: w + l > 0 ? w / (w + l) : 0,
        avgRat,
        top3Rat,
        top25,
      };
    });

    return { groups, summary, tidToFamily, tidToDisplay, nameToFamily };
  }

  async function scanMascotMatchups(famA, famB, tidToFamily, nameToFamily) {
    const aLow = famA.toLowerCase();
    const bLow = famB.toLowerCase();
    const sameMascot = aLow === bLow;
    const getFam = (tid, name) => {
      const f = tidToFamily.get(String(tid)) || nameToFamily.get(String(name || "").toLowerCase()) || "";
      return f.toLowerCase();
    };
    const matches = [];
    for (const s of state.manifest.seasons) {
      const sd = await getSeason(s);
      for (const g of sd.games || []) {
        const hf = getFam(g.home_id, g.home);
        const af = getFam(g.away_id, g.away);
        if (!hf || !af) continue;
        if (sameMascot) {
          if (hf === aLow && af === aLow) matches.push({ ...g, season: s, aIsHome: true });
        } else {
          if (hf === aLow && af === bLow) matches.push({ ...g, season: s, aIsHome: true });
          else if (hf === bLow && af === aLow) matches.push({ ...g, season: s, aIsHome: false });
        }
      }
    }
    matches.sort((x, y) => y.date.localeCompare(x.date) || y.season - x.season);
    return matches;
  }

  function renderMascotBattleHtml(famA, famB, matches) {
    const sameMascot = famA.toLowerCase() === famB.toLowerCase();
    if (!matches.length) {
      return `<div class="empty-state">No matchups found between ${esc(famA)} and ${esc(famB)} across tracked seasons (${getSeasonSpan()}).</div>`;
    }

    if (sameMascot) {
      const rec = new Map();
      const bump = (tid, name, won, wp) => {
        const key = String(tid || name);
        if (!rec.has(key)) rec.set(key, { tid, name, w: 0, l: 0, wpSum: 0, wpCnt: 0 });
        const r = rec.get(key);
        if (won) r.w++; else r.l++;
        if (wp != null) { r.wpSum += wp; r.wpCnt++; }
      };
      for (const g of matches) {
        const hw = g.hs > g.as;
        bump(g.home_id, g.home, hw, g.h_wp);
        bump(g.away_id, g.away, !hw, g.a_wp);
      }
      const standings = [...rec.values()].sort((x, y) => {
        const px = x.w + x.l > 0 ? x.w / (x.w + x.l) : 0;
        const py = y.w + y.l > 0 ? y.w / (y.w + y.l) : 0;
        return y.w - x.w || py - px || x.name.localeCompare(y.name);
      });
      const leader = standings[0];
      return `
        <div class="kpi-grid" style="margin-bottom:14px">
          <div class="card kpi-card"><div class="kpi-label">All-Time ${esc(famA)} vs. ${esc(famA)}</div><div class="kpi-value">${matches.length.toLocaleString()}</div><div class="kpi-sub">Games tracked (${getSeasonSpan()})</div></div>
          ${leader ? `<div class="card kpi-card"><div class="kpi-label">Most Intra-Mascot Wins</div><div class="kpi-value">${esc(leader.name)}</div><div class="kpi-sub">${leader.w}–${leader.l} (${((leader.w / Math.max(1, leader.w + leader.l)) * 100).toFixed(1)}%) vs. fellow ${esc(famA)}</div></div>` : ""}
          <div class="card kpi-card"><div class="kpi-label">Programs Involved</div><div class="kpi-value">${standings.length}</div><div class="kpi-sub">Distinct ${esc(famA)} teams</div></div>
        </div>
        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:16px">
          <div>
            <h4 style="margin:0 0 8px">Who Owns the ${esc(famA)}? (${getSeasonSpan()})</h4>
            <div class="table-wrap" style="max-height:420px;overflow:auto">
              <table class="data-table">
                <thead><tr><th>#</th><th>Team</th><th class="num">W-L</th><th class="num">Win %</th><th class="num">Avg Cume WP</th></tr></thead>
                <tbody>
                  ${standings.map((r, i) => `<tr>
                    <td class="rank-num">${i + 1}</td>
                    <td>${teamLink(r.name, r.tid, state.currentSeason)}</td>
                    <td class="num"><strong>${r.w}-${r.l}</strong></td>
                    <td class="num">${((r.w / Math.max(1, r.w + r.l)) * 100).toFixed(1)}%</td>
                    <td class="num">${r.wpCnt ? fmtPct(r.wpSum / r.wpCnt, 1) : "—"}</td>
                  </tr>`).join("")}
                </tbody>
              </table>
            </div>
          </div>
          <div>
            <h4 style="margin:0 0 8px">All ${esc(famA)} vs. ${esc(famA)} Games (${matches.length})</h4>
            <div class="table-wrap" style="max-height:420px;overflow:auto">
              <table class="data-table">
                <thead><tr><th>Date</th><th>Matchup</th><th>Score</th><th class="num">Winner WP</th></tr></thead>
                <tbody>
                  ${matches.slice(0, 200).map((g) => {
                    const hw = g.hs > g.as;
                    const wwp = hw ? g.h_wp : g.a_wp;
                    const scoreHtml = `<strong>${g.as}–${g.hs}</strong>${g.ot ? ` (${g.ot}OT)` : ""}`;
                    return `<tr>
                      <td>${fmtDateShort(g.date)}</td>
                      <td>${esc(g.away)} ${g.neut ? "vs." : "@"} ${esc(g.home)}</td>
                      <td>${g.chart ? `<a href="#game/${g.id}">${scoreHtml}</a>` : scoreHtml}</td>
                      <td class="num">${wwp != null ? fmtPct(wwp, 1) : "—"}</td>
                    </tr>`;
                  }).join("")}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      `;
    }

    let aW = 0, bW = 0, aWpSum = 0, wpCnt = 0;
    for (const g of matches) {
      const hw = g.hs > g.as;
      const aWon = g.aIsHome ? hw : !hw;
      if (aWon) aW++; else bW++;
      const awp = g.aIsHome ? g.h_wp : g.a_wp;
      if (awp != null) { aWpSum += awp; wpCnt++; }
    }
    return `
      <div class="kpi-grid" style="margin-bottom:14px">
        <div class="card kpi-card"><div class="kpi-label">All-Time Series (${getSeasonSpan()})</div><div class="kpi-value">${esc(famA)} ${aW}–${bW} ${esc(famB)}</div><div class="kpi-sub">${esc(famA)} Win Rate: ${((aW / Math.max(1, aW + bW)) * 100).toFixed(1)}%</div></div>
        <div class="card kpi-card"><div class="kpi-label">Total Meetings</div><div class="kpi-value">${matches.length.toLocaleString()}</div></div>
        <div class="card kpi-card"><div class="kpi-label">${esc(famA)} Avg Cume WP</div><div class="kpi-value">${wpCnt ? fmtPct(aWpSum / wpCnt, 1) : "—"}</div></div>
      </div>
      <div class="table-wrap" style="max-height:420px;overflow:auto">
        <table class="data-table">
          <thead><tr><th>Date</th><th>Season</th><th>Matchup</th><th>Score</th><th class="num">${esc(famA)} Cume WP</th></tr></thead>
          <tbody>
            ${matches.slice(0, 200).map((g) => {
              const awp = g.aIsHome ? g.h_wp : g.a_wp;
              const hw = g.hs > g.as;
              const aWon = g.aIsHome ? hw : !hw;
              const scoreHtml = `<strong>${g.as}–${g.hs}</strong>${g.ot ? ` (${g.ot}OT)` : ""}`;
              return `<tr>
                <td>${fmtDateShort(g.date)}</td>
                <td>${g.season}</td>
                <td>${esc(g.away)} ${g.neut ? "vs." : "@"} ${esc(g.home)}</td>
                <td><span class="badge ${aWon ? "badge-pos" : "badge-neg"}">${aWon ? esc(famA) : esc(famB)}</span> ${g.chart ? `<a href="#game/${g.id}">${scoreHtml}</a>` : scoreHtml}</td>
                <td class="num">${awp != null ? fmtPct(awp, 1) : "—"}</td>
              </tr>`;
            }).join("")}
          </tbody>
        </table>
      </div>
    `;
  }

  async function renderMascotsContent(container, season, data) {
    const allMeta = await getSchoolMeta();
    const { summary, tidToFamily, nameToFamily } = buildMascotGroups(data.teams || [], allMeta);
    const popular = summary.filter((m) => m.count >= 4).sort((a, b) => b.count - a.count || b.avgRat - a.avgRat);
    const allNames = summary.map((m) => m.family).sort((a, b) => a.localeCompare(b));

    let filterMode = "multi";
    let query = "";
    let sortKey = "count";
    let sortDir = "desc";

    container.innerHTML = `
      <div class="card" style="margin-bottom:18px">
        <div class="toolbar" style="margin-bottom:10px">
          <h3 class="section-title" style="margin:0">Mascot Power Rankings (${season - 1}-${String(season).slice(-2)} ${IS_WOMEN ? "Women's" : "Men's"})</h3>
          <div class="toolbar-group">
            <input id="mascot-search" class="input" type="search" placeholder="Search mascot or team (e.g. Tigers, Bulldogs)..." />
            <button class="pill-btn active" data-mmode="multi" type="button">Shared Mascots (2+)</button>
            <button class="pill-btn" data-mmode="big" type="button">Big Families (4+)</button>
            <button class="pill-btn" data-mmode="all" type="button">All Mascots (${summary.length})</button>
          </div>
        </div>
        <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px">
          ${popular.slice(0, 14).map((m) => `<a class="pill-btn" href="#mascot/${encodeURIComponent(m.family)}" style="text-decoration:none">${esc(m.family)} (${m.count})</a>`).join("")}
        </div>
        <div class="table-wrap">
          <table class="data-table" id="mascots-table">
            <thead>
              <tr>
                <th data-msort="family">Mascot</th>
                <th data-msort="count" class="num">Teams</th>
                <th>Top Team</th>
                <th data-msort="avgRat" class="num">Avg Rating</th>
                <th data-msort="top3Rat" class="num">Top-3 Avg</th>
                <th data-msort="winPct" class="num">Combined W-L</th>
                <th data-msort="top25" class="num">Top 25</th>
              </tr>
            </thead>
            <tbody id="mascots-tbody"></tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <h3 class="section-title">Mascot vs. Mascot Matchup History (${getSeasonSpan()})</h3>
        <div class="sim-grid">
          <div>
            <label class="kpi-label">Mascot 1</label>
            <select id="mb-a" class="select" style="width:100%;margin-top:4px">
              ${allNames.map((n) => `<option value="${esc(n)}" ${n === "Tigers" ? "selected" : ""}>${esc(n)}</option>`).join("")}
            </select>
          </div>
          <div>
            <label class="kpi-label">Mascot 2 (pick same mascot for intra-mascot battles!)</label>
            <select id="mb-b" class="select" style="width:100%;margin-top:4px">
              ${allNames.map((n) => `<option value="${esc(n)}" ${n === "Bulldogs" ? "selected" : ""}>${esc(n)}</option>`).join("")}
            </select>
          </div>
          <div>
            <button id="mb-go" class="btn" style="width:100%;justify-content:center">Search ${getSeasonCountText()}</button>
          </div>
        </div>
        <div id="mb-out" style="margin-top:16px"></div>
      </div>
    `;

    function drawMascots() {
      const q = query.trim().toLowerCase();
      let list = summary.filter((m) => {
        if (filterMode === "multi" && m.count < 2) return false;
        if (filterMode === "big" && m.count < 4) return false;
        if (q) {
          const hitFam = m.family.toLowerCase().includes(q);
          const hitTeam = m.teams.some((t) => t.team.toLowerCase().includes(q) || (t.displayMascot || "").toLowerCase().includes(q));
          if (!hitFam && !hitTeam) return false;
        }
        return true;
      });
      list.sort((a, b) => {
        let va = a[sortKey], vb = b[sortKey];
        if (typeof va === "string") return sortDir === "asc" ? va.localeCompare(vb) : vb.localeCompare(va);
        const d = (va || 0) - (vb || 0);
        if (d !== 0) return sortDir === "asc" ? d : -d;
        return b.avgRat - a.avgRat;
      });

      container.querySelectorAll("#mascots-table thead th[data-msort]").forEach((th) => {
        th.classList.remove("sort-asc", "sort-desc");
        if (th.dataset.msort === sortKey) th.classList.add(sortDir === "asc" ? "sort-asc" : "sort-desc");
      });

      $("#mascots-tbody", container).innerHTML = list.map((m) => `<tr>
        <td><strong>${mascotLink(m.family)}</strong></td>
        <td class="num"><strong>${m.count}</strong></td>
        <td>${teamLink(m.best.team, m.best.team_id, season, m.best.logo)} <span class="sub-rank">#${m.best.rank}</span></td>
        <td class="num"><strong>${fmtDec(m.avgRat, 4)}</strong></td>
        <td class="num">${fmtDec(m.top3Rat, 4)}</td>
        <td class="num">${m.w}-${m.l} <span class="sub-rank">(${(m.winPct * 100).toFixed(1)}%)</span></td>
        <td class="num">${m.top25 || "—"}</td>
      </tr>`).join("") || `<tr><td colspan="7" class="empty-state">No mascots match your search.</td></tr>`;
    }

    container.querySelectorAll("[data-mmode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        filterMode = btn.dataset.mmode;
        container.querySelectorAll("[data-mmode]").forEach((b) => b.classList.toggle("active", b.dataset.mmode === filterMode));
        drawMascots();
      });
    });
    $("#mascot-search", container).addEventListener("input", (e) => { query = e.target.value; drawMascots(); });
    container.querySelectorAll("#mascots-table thead th[data-msort]").forEach((th) => {
      th.addEventListener("click", () => {
        const k = th.dataset.msort;
        if (sortKey === k) sortDir = sortDir === "asc" ? "desc" : "asc";
        else { sortKey = k; sortDir = k === "family" ? "asc" : "desc"; }
        drawMascots();
      });
    });
    drawMascots();

    async function runMascotBattle() {
      const a = $("#mb-a", container).value;
      const b = $("#mb-b", container).value;
      $("#mb-out", container).innerHTML = `<div class="loading">Scanning ${state.manifest.seasons.length} ${state.manifest.seasons.length === 1 ? "season" : "seasons"} for ${esc(a)} vs. ${esc(b)}...</div>`;
      const matches = await scanMascotMatchups(a, b, tidToFamily, nameToFamily);
      $("#mb-out", container).innerHTML = renderMascotBattleHtml(a, b, matches);
    }
    $("#mb-go", container).addEventListener("click", runMascotBattle);
    runMascotBattle();
  }

  async function renderMascotDetail(mascotParam) {
    setActiveNav("tools");
    const season = state.currentSeason;
    const [data, allMeta] = await Promise.all([getSeason(season), getSchoolMeta()]);
    const target = normalizeMascotFamily(decodeURIComponent(mascotParam || ""));
    const { groups, summary, tidToFamily, nameToFamily } = buildMascotGroups(data.teams || [], allMeta);
    const grp = groups.get(target.toLowerCase());
    const allNames = summary.map((m) => m.family).sort((a, b) => a.localeCompare(b));
    const multiRanked = summary.filter((m) => m.count >= 2).sort((a, b) => b.avgRat - a.avgRat);
    const powerRankIdx = multiRanked.findIndex((m) => m.family.toLowerCase() === target.toLowerCase());

    const app = $("#app");
    if (!grp) {
      app.innerHTML = `<div class="card empty-state">Mascot "${esc(target)}" not found in Season ${season}. <a href="#tools" onclick="window._openTool('mascots')">Back to Mascot Rankings</a></div>`;
      return;
    }

    const fam = grp.family;
    const members = grp.teams.slice().sort((a, b) => a.rank - b.rank);
    const best = members[0];
    const totW = members.reduce((s, x) => s + (x.w || 0), 0);
    const totL = members.reduce((s, x) => s + (x.l || 0), 0);
    const avgRat = members.reduce((s, x) => s + (x.rating || 0.5), 0) / members.length;
    const defaultOpp = fam.toLowerCase() === "bulldogs" ? "Tigers" : "Bulldogs";

    app.innerHTML = `
      <div class="toolbar" style="margin-bottom:12px">
        <div><a href="#tools" onclick="window._openTool('mascots')">← Back to Mascot Rankings</a></div>
        <div class="toolbar-group">
          <label class="kpi-label" for="mascot-jump">Switch Mascot:</label>
          <select id="mascot-jump" class="select">
            ${allNames.map((n) => `<option value="${esc(n)}" ${n.toLowerCase() === fam.toLowerCase() ? "selected" : ""}>${esc(n)}</option>`).join("")}
          </select>
        </div>
      </div>

      <div class="card hero-card">
        <div>
          <h1 style="margin:0;font-size:1.7rem">${esc(fam)} Rankings <span style="font-size:1rem;font-weight:600;color:var(--text-muted)">(${season - 1}-${String(season).slice(-2)} ${IS_WOMEN ? "Women's" : "Men's"})</span></h1>
          <div style="color:var(--text-muted);margin-top:4px">${members.length} D1 ${members.length === 1 ? "program" : "programs"} · Combined Record <strong>${totW}-${totL}</strong> (${((totW / Math.max(1, totW + totL)) * 100).toFixed(1)}%)</div>
        </div>
      </div>

      <div class="kpi-grid">
        <a class="card kpi-card kpi-card-link" href="#team/${season}/${best.team_id}">
          <div class="kpi-label">#1 ${esc(fam)}</div>
          <div class="kpi-value">${esc(best.team)}</div>
          <div class="kpi-sub">Overall #${best.rank} · Rating ${fmtDec(best.rating, 4)} (${best.w}-${best.l})</div>
        </a>
        <div class="card kpi-card">
          <div class="kpi-label">D1 ${esc(fam)} Teams</div>
          <div class="kpi-value">${members.length}</div>
          <div class="kpi-sub">${members.filter((m) => m.rank <= 25).length} in Top 25 · ${members.filter((m) => m.rank <= 50).length} in Top 50</div>
        </div>
        <div class="card kpi-card">
          <div class="kpi-label">Average Rating</div>
          <div class="kpi-value">${fmtDec(avgRat, 4)}</div>
          <div class="kpi-sub">${powerRankIdx >= 0 ? `#${powerRankIdx + 1} of ${multiRanked.length} shared mascots` : "Unique D1 mascot"}</div>
        </div>
        <div class="card kpi-card">
          <div class="kpi-label">Combined Record</div>
          <div class="kpi-value">${totW}-${totL}</div>
          <div class="kpi-sub">${((totW / Math.max(1, totW + totL)) * 100).toFixed(1)}% Win Rate</div>
        </div>
      </div>

      <div class="card" style="margin-bottom:18px">
        <h3 class="section-title">All ${esc(fam)} Teams — ${season - 1}-${String(season).slice(-2)} Rankings</h3>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>Mascot Rk</th><th>Overall Rk</th><th>Team</th><th>Conf</th>
                <th class="num">W-L</th><th class="num">Conf W-L</th>
                <th class="num">Rating</th><th class="num">Avg Win Prob</th>
                <th class="num">SOS Rk</th><th class="num">Luck</th>
              </tr>
            </thead>
            <tbody>
              ${members.map((t, i) => `<tr>
                <td class="rank-num">#${i + 1}</td>
                <td class="rank-num">#${t.rank}</td>
                <td>${teamLink(t.team, t.team_id, season, t.logo)}${t.displayMascot && t.displayMascot.toLowerCase() !== fam.toLowerCase() ? ` <span class="sub-rank">(${esc(t.displayMascot)})</span>` : ""}</td>
                <td>${confLink(t.conf, season)}</td>
                <td class="num"><strong>${t.w}-${t.l}</strong></td>
                <td class="num">${t.cw}-${t.cl}</td>
                <td class="num"><strong>${fmtDec(t.rating, 4)}</strong></td>
                <td class="num">${fmtPct(t.avg_wp, 1)} <span class="sub-rank">#${t.avg_wp_rank || ""}</span></td>
                <td class="num">#${t.sos_rank || "—"}</td>
                <td class="num">${luckBadge(t.luck)}</td>
              </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>

      ${members.length >= 2 ? `
        <div class="card" style="margin-bottom:18px">
          <h3 class="section-title">Battle of the ${esc(fam)} — Intra-Mascot Matchup History (${getSeasonSpan()})</h3>
          <div id="mascot-intra-out"><div class="loading">Scanning ${state.manifest.seasons.length} ${state.manifest.seasons.length === 1 ? "season" : "seasons"} for ${esc(fam)} vs. ${esc(fam)} games...</div></div>
        </div>` : ""}

      <div class="card">
        <h3 class="section-title">${esc(fam)} vs. Other Mascots (${getSeasonSpan()})</h3>
        <div class="sim-grid">
          <div>
            <label class="kpi-label">Opponent Mascot</label>
            <select id="md-opp" class="select" style="width:100%;margin-top:4px">
              ${allNames.filter((n) => n.toLowerCase() !== fam.toLowerCase()).map((n) => `<option value="${esc(n)}" ${n.toLowerCase() === defaultOpp.toLowerCase() ? "selected" : ""}>${esc(n)}</option>`).join("")}
            </select>
          </div>
          <div>
            <button id="md-opp-go" class="btn" style="width:100%;justify-content:center">Load Series History</button>
          </div>
        </div>
        <div id="mascot-vs-out" style="margin-top:16px"></div>
      </div>
    `;

    $("#mascot-jump").addEventListener("change", (e) => {
      location.hash = `#mascot/${encodeURIComponent(e.target.value)}`;
    });

    if (members.length >= 2) {
      const intra = await scanMascotMatchups(fam, fam, tidToFamily, nameToFamily);
      const intraEl = $("#mascot-intra-out");
      if (intraEl) intraEl.innerHTML = renderMascotBattleHtml(fam, fam, intra);
    }

    async function loadVsMascot() {
      const oppSel = $("#md-opp");
      const outEl = $("#mascot-vs-out");
      if (!oppSel || !outEl) return;
      const opp = oppSel.value;
      outEl.innerHTML = `<div class="loading">Scanning ${state.manifest.seasons.length} ${state.manifest.seasons.length === 1 ? "season" : "seasons"} for ${esc(fam)} vs. ${esc(opp)}...</div>`;
      const vsMatches = await scanMascotMatchups(fam, opp, tidToFamily, nameToFamily);
      if ($("#mascot-vs-out")) $("#mascot-vs-out").innerHTML = renderMascotBattleHtml(fam, opp, vsMatches);
    }
    $("#md-opp-go").addEventListener("click", loadVsMascot);
    $("#md-opp").addEventListener("change", loadVsMascot);
    loadVsMascot();
  }

  // ==================== COACHES, APPAREL WARS & VENUE HISTORY ====================

  async function renderCoach(coachParam) {
    setActiveNav("rankings");
    const coachNameRaw = decodeURIComponent(coachParam || "").trim();
    const [chAll, trees, curData] = await Promise.all([
      getCoachHistory(),
      getCoachingTrees(),
      getSeason(state.currentSeason),
    ]);

    // Case-insensitive match in coach_history
    const matchedKey =
      Object.keys(chAll).find((k) => k.toLowerCase() === coachNameRaw.toLowerCase()) || coachNameRaw;
    const rows = (chAll[matchedKey] || []).slice().sort((a, b) => b.season - a.season);

    // Build Coaching Tree links (mentors above + proteges below)
    const mentors = [];
    let proteges = [];
    for (const [m, kids] of Object.entries(trees || {})) {
      if (m.toLowerCase() === matchedKey.toLowerCase()) {
        proteges = kids;
      }
      if ((kids || []).some((k) => k.toLowerCase() === matchedKey.toLowerCase())) {
        mentors.push(m);
      }
    }

    // Active team lookup for badges on tree nodes
    const activeTeamByCoach = new Map();
    for (const t of curData.teams || []) {
      if (t.coach) activeTeamByCoach.set(t.coach.toLowerCase(), t);
    }
    const curTeam = activeTeamByCoach.get(matchedKey.toLowerCase());

    const totW = rows.reduce((s, r) => s + (r.w || 0), 0);
    const totL = rows.reduce((s, r) => s + (r.l || 0), 0);
    const winPct = totW + totL > 0 ? totW / (totW + totL) : null;
    const ranks = rows.map((r) => r.rank).filter((v) => v != null);
    const bestRk = ranks.length ? Math.min(...ranks) : null;
    const avgRk = ranks.length ? ranks.reduce((a, b) => a + b, 0) / ranks.length : null;
    const tourneyApps = rows.filter((r) => r.seed != null).length;

    const treeNodeHtml = (nm) => {
      const at = activeTeamByCoach.get(nm.toLowerCase());
      const hasHist = Object.keys(chAll).some((k) => k.toLowerCase() === nm.toLowerCase()) ||
        Object.keys(trees || {}).some((k) => k.toLowerCase() === nm.toLowerCase());
      const sub = at ? `<span class="sub-rank">${esc(at.team)} (#${at.rank})</span>` : "";
      return hasHist
        ? `<a class="tree-node" href="#coach/${encodeURIComponent(nm)}"><strong>${esc(nm)}</strong>${sub}</a>`
        : `<span class="tree-node"><strong>${esc(nm)}</strong>${sub}</span>`;
    };

    $("#app").innerHTML = `
      <div style="margin-bottom:12px"><a href="javascript:history.back()">← Back</a></div>
      <div class="card hero-card">
        <div>
          <h1 style="margin:0;font-size:1.7rem">${esc(matchedKey)}</h1>
          <div style="color:var(--text-muted);margin-top:4px">
            ${curTeam ? `Current Head Coach: ${teamLink(curTeam.team, curTeam.team_id, state.currentSeason, curTeam.logo)} (#${curTeam.rank}) · ` : ""}
            Seven Overtimes Career Archive (${rows.length} ${rows.length === 1 ? "Season" : "Seasons"} Tracked)
          </div>
        </div>
        <div class="toolbar-group">
          <div class="kpi-card" style="padding:6px 14px;border-left:1px solid var(--border)">
            <div class="kpi-label">Career Record</div><div class="kpi-value" style="font-size:1.25rem">${totW}-${totL} ${winPct != null ? `<span class="sub-rank">(${(winPct * 100).toFixed(1)}%)</span>` : ""}</div>
          </div>
          <div class="kpi-card" style="padding:6px 14px;border-left:1px solid var(--border)">
            <div class="kpi-label">Best / Avg Rank</div><div class="kpi-value" style="font-size:1.25rem">${bestRk ? "#" + bestRk : "—"} <span class="sub-rank">avg ${avgRk ? "#" + Math.round(avgRk) : "—"}</span></div>
          </div>
          <div class="kpi-card" style="padding:6px 14px;border-left:1px solid var(--border)">
            <div class="kpi-label">NCAA Bids</div><div class="kpi-value" style="font-size:1.25rem">${tourneyApps}</div>
          </div>
        </div>
      </div>

      ${(mentors.length || proteges.length) ? `
        <div class="card" style="margin-bottom:18px">
          <h3 class="section-title">Coaching Tree</h3>
          ${mentors.length ? `
            <div style="margin-bottom:12px">
              <div class="meta-lbl" style="margin-bottom:6px">Coached Under / Mentors</div>
              <div class="tree-row">${mentors.map(treeNodeHtml).join("")}</div>
            </div>` : ""}
          ${proteges.length ? `
            <div>
              <div class="meta-lbl" style="margin-bottom:6px">Coaching Tree / Former Assistants (${proteges.length})</div>
              <div class="tree-row">${proteges.map(treeNodeHtml).join("")}</div>
            </div>` : ""}
        </div>` : ""}

      <h3 class="section-title">Season-by-Season Coaching History (${getSeasonSpan()})</h3>
      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>Season</th><th>School</th><th>Conf</th>
              <th class="num">W-L</th><th class="num">Conf W-L</th>
              <th class="num">SevenOT Rk</th><th class="num">Rating</th>
              <th class="num">SOS Rk</th><th class="num">NCAA Seed</th>
            </tr>
          </thead>
          <tbody>
            ${rows.map((r) => `<tr>
              <td><strong>${r.season - 1}-${String(r.season).slice(-2)}</strong></td>
              <td>${teamLink(r.team, r.team_id, r.season)}</td>
              <td>${confLink(r.conf, r.season)}</td>
              <td class="num"><strong>${r.w}-${r.l}</strong></td>
              <td class="num">${r.cw != null && r.cl != null ? `${r.cw}-${r.cl}` : "—"}</td>
              <td class="num">${r.rank != null ? "#" + r.rank : "—"}</td>
              <td class="num">${r.rating != null ? fmtDec(r.rating, 4) : "—"}</td>
              <td class="num">${r.sos_rank != null ? "#" + r.sos_rank : "—"}</td>
              <td class="num">${r.seed != null ? `<span class="badge badge-pos">#${r.seed} Seed</span>` : "—"}</td>
            </tr>`).join("") || `<tr><td colspan="9" class="empty-state">No historical head coaching seasons recorded in ${getSeasonSpan()} archive for ${esc(matchedKey)}.</td></tr>`}
          </tbody>
        </table>
      </div>
    `;
  }

  async function renderApparelContent(container, season, data, initialBrand) {
    const allMeta = await getSchoolMeta();
    const brandByTid = new Map();
    for (const [tidS, m] of Object.entries(allMeta || {})) {
      if (m && m.uniform) brandByTid.set(Number(tidS), m.uniform);
    }

    const brands = {};
    const h2h = {};
    for (const t of data.teams || []) {
      const b = brandByTid.get(t.team_id);
      if (!b) continue;
      if (!brands[b]) brands[b] = { brand: b, teams: [], w: 0, l: 0, h2hW: 0, h2hL: 0, top25: 0, ratSum: 0 };
      brands[b].teams.push(t);
      brands[b].w += t.w || 0;
      brands[b].l += t.l || 0;
      brands[b].ratSum += t.rating || 0.5;
      if (t.rank <= 25) brands[b].top25++;
    }

    for (const g of data.games || []) {
      const hb = brandByTid.get(g.home_id);
      const ab = brandByTid.get(g.away_id);
      if (!hb || !ab || hb === ab) continue;
      h2h[hb] = h2h[hb] || {};
      h2h[ab] = h2h[ab] || {};
      h2h[hb][ab] = h2h[hb][ab] || { w: 0, l: 0 };
      h2h[ab][hb] = h2h[ab][hb] || { w: 0, l: 0 };
      if (g.hs > g.as) {
        h2h[hb][ab].w++; h2h[ab][hb].l++;
        if (brands[hb]) brands[hb].h2hW++;
        if (brands[ab]) brands[ab].h2hL++;
      } else {
        h2h[ab][hb].w++; h2h[hb][ab].l++;
        if (brands[ab]) brands[ab].h2hW++;
        if (brands[hb]) brands[hb].h2hL++;
      }
    }

    const brandList = Object.values(brands).sort((a, b) => b.teams.length - a.teams.length);
    const majorBrands = brandList.filter((b) => b.teams.length >= 3).map((b) => b.brand);
    let selectedBrand = initialBrand || (brandList[0] ? brandList[0].brand : "");

    container.innerHTML = `
      <div class="card" style="margin-bottom:18px">
        <h3 class="section-title">${season - 1}-${String(season).slice(-2)} Apparel Brand Standings (Nike vs. Jordan vs. Adidas vs. Under Armour)</h3>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>Apparel Brand</th><th class="num">D1 Schools</th><th class="num">Top 25</th>
                <th class="num">Avg Rating</th><th class="num">Overall W-L</th>
                <th class="num">Brand-vs-Brand W-L</th><th class="num">B-vs-B Win %</th>
              </tr>
            </thead>
            <tbody>
              ${brandList.map((b) => {
                const hw = b.h2hW, hl = b.h2hL;
                const bpct = hw + hl > 0 ? (hw / (hw + hl)) * 100 : null;
                return `<tr>
                  <td><a href="#apparel/${encodeURIComponent(b.brand)}"><strong>${esc(b.brand)}</strong></a></td>
                  <td class="num">${b.teams.length}</td>
                  <td class="num"><strong>${b.top25}</strong></td>
                  <td class="num">${fmtDec(b.ratSum / b.teams.length, 4)}</td>
                  <td class="num">${b.w}-${b.l}</td>
                  <td class="num"><strong>${hw}-${hl}</strong></td>
                  <td class="num">${bpct != null ? `<span class="badge ${bpct >= 50 ? "badge-pos" : "badge-neg"}">${bpct.toFixed(1)}%</span>` : "—"}</td>
                </tr>`;
              }).join("")}
            </tbody>
          </table>
        </div>
      </div>

      <div class="card" style="margin-bottom:18px">
        <h3 class="section-title">Head-to-Head Apparel Matrix (${season - 1}-${String(season).slice(-2)})</h3>
        <div style="font-size:.8rem;color:var(--text-muted);margin-bottom:10px">Read row brand W–L against column brand across all games played this season.</div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Brand</th>${majorBrands.map((b) => `<th class="num">${esc(b)}</th>`).join("")}</tr></thead>
            <tbody>
              ${majorBrands.map((r) => `<tr>
                <td><strong>${esc(r)}</strong></td>
                ${majorBrands.map((c) => {
                  if (r === c) return `<td class="num" style="color:var(--text-muted)">—</td>`;
                  const cell = h2h[r] && h2h[r][c];
                  if (!cell) return `<td class="num" style="color:var(--text-muted)">0-0</td>`;
                  const cls = cell.w > cell.l ? "badge-pos" : cell.w < cell.l ? "badge-neg" : "badge-neu";
                  return `<td class="num"><span class="badge ${cls}">${cell.w}-${cell.l}</span></td>`;
                }).join("")}
              </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="toolbar" style="margin-bottom:10px">
          <h3 class="section-title" style="margin:0">Schools by Apparel Deal</h3>
          <div class="toolbar-group" id="apparel-pills">
            ${brandList.map((b) => `<button class="pill-btn ${b.brand === selectedBrand ? "active" : ""}" data-brand="${esc(b.brand)}" type="button">${esc(b.brand)} (${b.teams.length})</button>`).join("")}
          </div>
        </div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Rk</th><th>School</th><th>Conf</th><th class="num">W-L</th><th class="num">Rating</th><th class="num">SOS</th><th>Est. NIL Budget</th></tr></thead>
            <tbody id="apparel-teams-tbody"></tbody>
          </table>
        </div>
      </div>
    `;

    function drawBrand(bName) {
      selectedBrand = bName;
      container.querySelectorAll("[data-brand]").forEach((el) => el.classList.toggle("active", el.dataset.brand === bName));
      const list = ((brands[bName] && brands[bName].teams) || []).slice().sort((a, b) => a.rank - b.rank);
      $("#apparel-teams-tbody", container).innerHTML = list.map((t) => {
        const m = allMeta[String(t.team_id)] || {};
        return `<tr>
          <td class="rank-num">${t.rank}</td>
          <td>${teamLink(t.team, t.team_id, season, t.logo)}</td>
          <td>${confLink(t.conf, season)}</td>
          <td class="num">${t.w}-${t.l}</td>
          <td class="num"><strong>${fmtDec(t.rating, 4)}</strong></td>
          <td class="num">#${t.sos_rank}</td>
          <td>${esc(m.nil_budget || "—")}</td>
        </tr>`;
      }).join("");
    }
    container.querySelectorAll("[data-brand]").forEach((el) => el.addEventListener("click", () => drawBrand(el.dataset.brand)));
    if (selectedBrand) drawBrand(selectedBrand);
  }

  async function renderApparelPage(brandParam) {
    setActiveNav("tools");
    const season = state.currentSeason;
    const data = await getSeason(season);
    const decoded = decodeURIComponent(brandParam || "");
    $("#app").innerHTML = `<div style="margin-bottom:12px"><a href="#tools">← Back to Tools</a></div><div id="apparel-host"></div>`;
    await renderApparelContent($("#apparel-host"), season, data, decoded);
  }

  const NCAA_ROUND_CANON = {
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
  };

  function normalizeNcaaRound(raw) {
    const s = String(raw || "").trim();
    if (!s) return "";
    return NCAA_ROUND_CANON[s.toLowerCase()] || s;
  }

  function formatNcaaBadge(rawRound) {
    const canon = normalizeNcaaRound(rawRound);
    if (!canon) return "";
    const isMarquee = canon === "Final Four" || canon === "National Championship";
    const shortLbl =
      canon === "National Championship"
        ? "NCAA · Championship"
        : canon === "NCAA Tournament"
          ? "NCAA Tourney"
          : `NCAA · ${canon}`;
    const cls = isMarquee ? "badge badge-ncaa-marquee" : "badge badge-ncaa";
    return `<span class="${cls}" title="NCAA Tournament — ${esc(canon)}">${esc(shortLbl)}</span>`;
  }

  function buildNcaaGameLookup(allTourney) {
    const map = new Map();
    if (!allTourney) return map;
    for (const [tid, tobj] of Object.entries(allTourney)) {
      for (const g of (tobj && tobj.games) || []) {
        if (!g.season || !g.date) continue;
        map.set(`${g.season}|${tid}|${g.date}`, normalizeNcaaRound(g.round) || "NCAA Tournament");
      }
    }
    return map;
  }

  async function renderVenuesBrowser(container) {
    const venues = await getVenuesIndex();
    let mode = "nba";
    let query = "";
    container.innerHTML = `
      <div class="card">
        <div class="toolbar" style="margin-bottom:12px">
          <h3 class="section-title" style="margin:0">NBA Arenas &amp; Neutral-Site Venue Archive (${getSeasonSpan()})</h3>
          <div class="toolbar-group">
            <button class="pill-btn active" data-vmode="nba" type="button">NBA Arenas</button>
            <button class="pill-btn" data-vmode="neutral" type="button">Top Neutral Sites</button>
            <button class="pill-btn" data-vmode="ncaa" type="button">NCAA Tourney Sites</button>
            <button class="pill-btn" data-vmode="all" type="button">All Indexed Venues</button>
            <input id="venue-search" class="input" type="search" placeholder="Search arena, former name, or city..." />
          </div>
        </div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Venue</th><th>City / State</th><th>NBA / Type</th><th class="num">Total Games</th><th class="num">Neutral Games</th><th class="num">NCAA Games</th><th>Years</th></tr></thead>
            <tbody id="venues-tbody"></tbody>
          </table>
        </div>
      </div>
    `;

    function drawVenues() {
      const q = query.trim().toLowerCase();
      let list = venues.filter((v) => {
        if (mode === "nba" && !v.nba) return false;
        if (mode === "neutral" && v.neutral < 10) return false;
        if (mode === "ncaa" && !(v.ncaa > 0)) return false;
        if (
          q &&
          !v.venue.toLowerCase().includes(q) &&
          !(v.id || "").toLowerCase().includes(q) &&
          !(v.city || "").toLowerCase().includes(q) &&
          !(v.nba || "").toLowerCase().includes(q) &&
          !(v.aliases || []).some((a) => a.toLowerCase().includes(q))
        ) return false;
        return true;
      });
      if (mode === "neutral") list = list.slice().sort((a, b) => b.neutral - a.neutral || b.games - a.games);
      if (mode === "ncaa") list = list.slice().sort((a, b) => (b.ncaa || 0) - (a.ncaa || 0) || b.games - a.games);
      $("#venues-tbody", container).innerHTML = list.slice(0, 150).map((v) => {
        const fka = (v.aliases && v.aliases.length)
          ? `<div style="font-size:.73rem;color:var(--text-muted)">fka ${esc(v.aliases.slice(0, 3).join(", "))}</div>`
          : "";
        return `<tr>
        <td><strong>${venueLink(v.venue, null, v.id)}</strong>${fka}</td>
        <td>${esc(v.city || "—")}</td>
        <td>${v.nba ? `<span class="badge badge-pos">${esc(v.nba)}</span>` : (v.neutral >= 10 ? `<span class="badge badge-neu">Neutral Hotspot</span>` : (v.ncaa > 0 ? `<span class="badge badge-ncaa">NCAA Host</span>` : "Campus / Arena"))}</td>
        <td class="num"><strong>${v.games.toLocaleString()}</strong></td>
        <td class="num">${v.neutral.toLocaleString()}</td>
        <td class="num">${v.ncaa > 0 ? `<span class="badge badge-ncaa">${v.ncaa.toLocaleString()}</span>` : "—"}</td>
        <td>${v.first_season}–${v.last_season}</td>
      </tr>`;
      }).join("") || `<tr><td colspan="7" class="empty-state">No venues found.</td></tr>`;
    }
    container.querySelectorAll("[data-vmode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        mode = btn.dataset.vmode;
        container.querySelectorAll("[data-vmode]").forEach((b) => b.classList.toggle("active", b.dataset.vmode === mode));
        drawVenues();
      });
    });
    $("#venue-search", container).addEventListener("input", (e) => { query = e.target.value; drawVenues(); });
    drawVenues();
  }

  async function renderVenueDetail(venueParam) {
    setActiveNav("tools");
    const rawParam = decodeURIComponent(venueParam || "").trim();
    const rawLow = rawParam.toLowerCase();
    const [venues, allTourney] = await Promise.all([getVenuesIndex(), getTourneyHistory()]);
    // Resolve by canonical ID first, then exact name or historical alias (backwards-compatible with legacy URLs)
    let vInfo = (state.venuesById && state.venuesById.get(rawLow)) || null;
    if (!vInfo) {
      const normParam = normalizeVenueName(rawParam).toLowerCase();
      vInfo =
        (state.venuesByName && (state.venuesByName.get(rawLow) || state.venuesByName.get(normParam))) ||
        venues.find(
          (v) =>
            (v.id && v.id.toLowerCase() === rawLow) ||
            v.venue.toLowerCase() === rawLow ||
            v.venue.toLowerCase() === normParam ||
            (v.aliases || []).some((a) => a.toLowerCase() === rawLow || a.toLowerCase() === normParam)
        ) ||
        null;
    }
    const targetId = vInfo && vInfo.id ? String(vInfo.id) : "";
    const displayName = (vInfo && vInfo.venue) || normalizeVenueName(rawParam) || rawParam;
    const aliasList = (vInfo && vInfo.aliases && vInfo.aliases.length) ? vInfo.aliases : [];
    const ncaaLookup = buildNcaaGameLookup(allTourney);

    $("#app").innerHTML = `
      <div style="margin-bottom:12px"><a href="javascript:history.back()">← Back</a> · <a href="#tools" onclick="window._openTool('venues')">Browse All NBA &amp; Neutral Venues</a></div>
      <div class="card hero-card">
        <div>
          <h1 style="margin:0;font-size:1.65rem">${esc(displayName)}</h1>
          <div style="color:var(--text-muted);margin-top:4px">
            ${vInfo && vInfo.city ? esc(vInfo.city) + " · " : ""}
            ${vInfo && vInfo.nba ? `<span class="badge badge-pos">${esc(vInfo.nba)}</span> · ` : ""}
            ${vInfo && vInfo.ncaa > 0 ? `<span class="badge badge-ncaa">${vInfo.ncaa} NCAA Tourney</span> · ` : ""}
            Scanning ${state.manifest.seasons.length} ${state.manifest.seasons.length === 1 ? "season" : "seasons"} (${getSeasonSpan()})...
          </div>
          ${aliasList.length ? `<div style="font-size:.8rem;color:var(--text-muted);margin-top:4px">Formerly / also listed as: <strong>${esc(aliasList.join(" · "))}</strong></div>` : ""}
        </div>
      </div>
      <div id="venue-detail-body"><div class="loading">Loading game archive for ${esc(displayName)}...</div></div>
    `;

    const matches = [];
    const displayLow = displayName.toLowerCase();
    const aliasSet = new Set([displayLow, ...aliasList.map((a) => a.toLowerCase())]);
    for (const s of state.manifest.seasons) {
      const sd = await getSeason(s);
      for (const g of sd.games || []) {
        const isMatch = targetId
          ? (g.vid ? g.vid === targetId : (g.loc && aliasSet.has(normalizeVenueName(g.loc).toLowerCase())))
          : (g.loc && aliasSet.has(normalizeVenueName(g.loc).toLowerCase()));
        if (isMatch) {
          const ncaaRound = g.ncaa
            ? normalizeNcaaRound(g.ncaa)
            : (ncaaLookup.get(`${s}|${g.home_id}|${g.date}`) || ncaaLookup.get(`${s}|${g.away_id}|${g.date}`) || "");
          matches.push({ ...g, season: s, ncaaRound });
        }
      }
    }
    matches.sort((a, b) => b.date.localeCompare(a.date));

    const neutCnt = matches.filter((g) => g.neut).length;
    const ncaaGames = matches.filter((g) => g.ncaaRound);
    const ncaaCnt = ncaaGames.length;
    const ncaaSeasons = [...new Set(ncaaGames.map((g) => g.season))].sort((a, b) => a - b);
    const ffSeasons = [...new Set(ncaaGames.filter((g) => g.ncaaRound === "Final Four" || g.ncaaRound === "National Championship").map((g) => g.season))];
    const ncaaSub = ncaaCnt
      ? (ffSeasons.length
          ? `${ncaaSeasons.length} ${ncaaSeasons.length === 1 ? "tourney" : "tourneys"} · ${ffSeasons.length} Final ${ffSeasons.length === 1 ? "Four" : "Fours"}`
          : `${ncaaSeasons.length} ${ncaaSeasons.length === 1 ? "tournament" : "tournaments"} (${ncaaSeasons.length > 1 ? `${ncaaSeasons[0]}–${ncaaSeasons[ncaaSeasons.length - 1]}` : ncaaSeasons[0]})`)
      : "";
    const homeWins = matches.filter((g) => g.hs > g.as).length;
    const avgTot = matches.length ? matches.reduce((s, g) => s + (g.hs || 0) + (g.as || 0), 0) / matches.length : 0;

    // Team leaderboard at this venue
    const tRec = new Map();
    for (const g of matches) {
      const hWon = g.hs > g.as;
      const hr = tRec.get(g.home) || { team: g.home, tid: g.home_id, w: 0, l: 0 };
      const ar = tRec.get(g.away) || { team: g.away, tid: g.away_id, w: 0, l: 0 };
      if (hWon) { hr.w++; ar.l++; } else { ar.w++; hr.l++; }
      tRec.set(g.home, hr);
      tRec.set(g.away, ar);
    }
    const topTeams = [...tRec.values()].sort((a, b) => (b.w + b.l) - (a.w + a.l) || b.w - a.w).slice(0, 12);

    const body = $("#venue-detail-body");
    if (!body) return;
    body.innerHTML = `
      <div class="kpi-grid">
        <div class="card kpi-card"><div class="kpi-label">D1 Games Tracked</div><div class="kpi-value">${matches.length.toLocaleString()}</div><div class="kpi-sub">${matches.length ? `${matches[matches.length - 1].season}–${matches[0].season}` : "—"}</div></div>
        <div class="card kpi-card"><div class="kpi-label">Neutral-Site Games</div><div class="kpi-value">${neutCnt.toLocaleString()}</div><div class="kpi-sub">${matches.length ? ((neutCnt / matches.length) * 100).toFixed(0) + "% of games" : "—"}</div></div>
        ${ncaaCnt ? `<div class="card kpi-card"><div class="kpi-label">NCAA Tournament</div><div class="kpi-value">${ncaaCnt.toLocaleString()}</div><div class="kpi-sub">${esc(ncaaSub)}</div></div>` : ""}
        <div class="card kpi-card"><div class="kpi-label">Avg Combined Score</div><div class="kpi-value">${avgTot ? avgTot.toFixed(1) : "—"}</div><div class="kpi-sub">Listed-home win%: ${matches.length ? ((homeWins / matches.length) * 100).toFixed(1) + "%" : "—"}</div></div>
        <div class="card kpi-card"><div class="kpi-label">Most Frequent Team</div><div class="kpi-value" style="font-size:1.15rem">${topTeams[0] ? esc(topTeams[0].team) : "—"}</div><div class="kpi-sub">${topTeams[0] ? `${topTeams[0].w}-${topTeams[0].l} (${topTeams[0].w + topTeams[0].l} games)` : "—"}</div></div>
      </div>

      ${topTeams.length ? `
        <div class="card" style="margin-bottom:18px">
          <h3 class="section-title">Most Frequent Teams at ${esc(displayName)}</h3>
          <div class="resume-pills">
            ${topTeams.map((t) => `<div class="resume-pill"><span class="meta-lbl">${esc(t.team)}</span><strong>${t.w}-${t.l}</strong></div>`).join("")}
          </div>
        </div>` : ""}

      <div class="card">
        <div class="toolbar" style="margin-bottom:10px">
          <h3 class="section-title" style="margin:0">Complete Game History (${matches.length.toLocaleString()} Games${ncaaCnt ? ` · ${ncaaCnt.toLocaleString()} NCAA` : ""})</h3>
          <div class="toolbar-group">
            ${ncaaCnt ? `<label style="font-size:.82rem;display:flex;align-items:center;gap:5px;cursor:pointer"><input id="v-ncaa-only" type="checkbox" /> NCAA Tourney only (${ncaaCnt})</label>` : ""}
            <label style="font-size:.82rem;display:flex;align-items:center;gap:5px;cursor:pointer"><input id="v-neut-only" type="checkbox" /> Neutral only</label>
            <label style="font-size:.82rem;display:flex;align-items:center;gap:5px;cursor:pointer"><input id="v-conf-only" type="checkbox" /> Conference only</label>
            <input id="v-filter" class="input" type="search" placeholder="Filter by team, year, or round..." />
          </div>
        </div>
        <div class="table-wrap" style="max-height:620px;overflow:auto">
          <table class="data-table">
            <thead><tr><th>Date</th><th>Season</th><th>Matchup</th><th>Score</th><th>Type</th><th class="num">Winner CumeWP</th><th>Chart</th></tr></thead>
            <tbody id="venue-games-tbody"></tbody>
          </table>
        </div>
      </div>
    `;

    const displayNorm = displayName.toLowerCase().replace(/[^a-z0-9]/g, "");
    function drawGames() {
      const q = ($("#v-filter").value || "").trim().toLowerCase();
      const neutOnly = $("#v-neut-only").checked;
      const confOnly = $("#v-conf-only").checked;
      const ncaaOnly = $("#v-ncaa-only") ? $("#v-ncaa-only").checked : false;
      const filtered = matches.filter((g) => {
        if (ncaaOnly && !g.ncaaRound) return false;
        if (neutOnly && !g.neut) return false;
        if (confOnly && !g.conf) return false;
        if (
          q &&
          !g.home.toLowerCase().includes(q) &&
          !g.away.toLowerCase().includes(q) &&
          !String(g.season).includes(q) &&
          !(g.loc && g.loc.toLowerCase().includes(q)) &&
          !(g.ncaaRound && (`ncaa tournament ${g.ncaaRound}`).toLowerCase().includes(q))
        ) return false;
        return true;
      });
      $("#venue-games-tbody").innerHTML = filtered.slice(0, 300).map((g) => {
        const hw = g.hs > g.as;
        const wwp = hw ? g.h_wp : g.a_wp;
        const typeBits = [];
        if (g.ncaaRound) typeBits.push(formatNcaaBadge(g.ncaaRound));
        typeBits.push(g.neut ? '<span class="badge badge-neu">Neutral</span>' : "Home");
        if (g.conf) typeBits.push('<span class="badge badge-neu">Conf</span>');
        const rawV = g.loc ? String(g.loc).replace(/\s*\([^()]*,\s*[A-Za-z ]+\)\s*$/, "").split(",")[0].trim() : "";
        const rawNorm = rawV.toLowerCase().replace(/[^a-z0-9]/g, "");
        const histNote = (rawV && rawNorm && rawNorm !== displayNorm && aliasList.length)
          ? `<div style="font-size:.71rem;color:var(--text-muted)" title="Historical venue name at game time">${esc(rawV)}</div>`
          : "";
        return `<tr${g.ncaaRound ? ' class="ncaa-game-row"' : ""}>
          <td>${fmtDateShort(g.date)}${histNote}</td>
          <td>${g.season}</td>
          <td>${teamLink(g.away, g.away_id, g.season)} ${g.neut ? "vs." : "@"} ${teamLink(g.home, g.home_id, g.season)}</td>
          <td><strong>${g.as}–${g.hs}</strong>${g.ot ? ` (${g.ot}OT)` : ""}</td>
          <td><div class="venue-type-cell">${typeBits.join("")}</div></td>
          <td class="num">${wwp != null ? fmtPct(wwp, 1) : "—"}</td>
          <td>${g.id ? `<a href="#game/${g.id}">${g.chart ? "Chart →" : "Game →"}</a>` : "—"}</td>
        </tr>`;
      }).join("") || `<tr><td colspan="7" class="empty-state">No games match filter.</td></tr>`;
    }
    $("#v-filter").addEventListener("input", drawGames);
    $("#v-neut-only").addEventListener("change", drawGames);
    $("#v-conf-only").addEventListener("change", drawGames);
    if ($("#v-ncaa-only")) $("#v-ncaa-only").addEventListener("change", drawGames);
    drawGames();
  }

  // ==================== TOURNEY CENTRAL & BRACKETOLOGY ====================
  // Controlled by FEATURES.tourneyCentral / FEATURES.bracketology in top nav.

  function buildProjectedField(data, predModel) {
    const teams = [...(data.teams || [])];
    const byConf = new Map();
    for (const t of teams) {
      if (!t.conf || t.conf === "Independent") continue;
      if (!byConf.has(t.conf)) byConf.set(t.conf, []);
      byConf.get(t.conf).push(t);
    }

    // Auto-bids: #1 projected team in each conference (prefer projected conf wins, tiebreak Rating)
    const autoIds = new Set();
    const autoBids = [];
    for (const [conf, members] of byConf.entries()) {
      members.sort((a, b) => {
        const aw = a.proj_cw != null ? a.proj_cw : a.cw;
        const bw = b.proj_cw != null ? b.proj_cw : b.cw;
        if (Math.abs(bw - aw) >= 1.2) return bw - aw;
        const br = b.theta != null ? b.theta : b.rating;
        const ar = a.theta != null ? a.theta : a.rating;
        return br - ar;
      });
      const champ = members[0];
      if (champ) {
        autoIds.add(champ.team_id);
        autoBids.push({ ...champ, bidType: "Auto-Bid" });
      }
    }

    const totalSlots = 68;
    const atLargeCount = Math.max(0, totalSlots - autoBids.length);
    const nonAuto = teams
      .filter((t) => !autoIds.has(t.team_id))
      .sort((a, b) => a.rank - b.rank);
    const atLarge = nonAuto.slice(0, atLargeCount).map((t) => ({ ...t, bidType: "At-Large" }));
    const firstFourOut = nonAuto.slice(atLargeCount, atLargeCount + 4);
    const nextFourOut = nonAuto.slice(atLargeCount + 4, atLargeCount + 8);

    // Combine and sort overall seed list 1..68
    const field = [...autoBids, ...atLarge].sort((a, b) => a.rank - b.rank);
    // Assign NCAA seed lines 1..16 (4 per line; last 4 at-large = 11-seed First Four, last 4 auto = 16-seed First Four)
    const last4AtLarge = new Set(atLarge.slice(-4).map((t) => t.team_id));
    const last4Auto = new Set(autoBids.sort((a, b) => a.rank - b.rank).slice(-4).map((t) => t.team_id));

    const mainField = field.filter((t) => !last4AtLarge.has(t.team_id) && !last4Auto.has(t.team_id));
    const ffAtLarge = field.filter((t) => last4AtLarge.has(t.team_id));
    const ffAuto = field.filter((t) => last4Auto.has(t.team_id));

    // Assign seeds 1..16 cleanly
    const seeded = field.map((t, idx) => {
      let seed = Math.min(16, Math.floor(idx / 4) + 1);
      if (last4Auto.has(t.team_id)) seed = 16;
      return { ...t, overallSeed: idx + 1, seed, isFirstFour: last4AtLarge.has(t.team_id) || last4Auto.has(t.team_id) };
    });

    // Helper for neutral-court win prob & projected score between any two teams
    const predictNeutral = (tA, tB) => {
      let margin, logit;
      if (tA.theta != null && tB.theta != null && predModel && predModel.v3_margin_slope) {
        const diff = tA.theta - tB.theta;
        margin = predModel.v3_margin_slope * diff;
        logit = predModel.v3_win_slope * diff;
      } else {
        const diff = (tA.rating || 0.5) - (tB.rating || 0.5);
        margin = 70.0 * diff;
        logit = 12.0 * diff;
      }
      const wpA = 1 / (1 + Math.exp(-Math.max(-20, Math.min(20, logit))));
      const base = ((tA.pace || 70) + (tB.pace || 70)) / 2;
      const pA = Math.round(base + margin / 2);
      const pB = Math.round(base - margin / 2);
      return { wpA, margin, pA: pA === pB ? (wpA >= 0.5 ? pA + 1 : pA) : pA, pB: pA === pB ? (wpA >= 0.5 ? pB : pB + 1) : pB };
    };

    return { seeded, autoBids, atLarge, firstFourOut, nextFourOut, ffAtLarge, ffAuto, mainField, predictNeutral };
  }

  async function renderTourneyCentral() {
    setActiveNav("tourney");
    const season = state.currentSeason;
    const [data, predModel] = await Promise.all([getSeason(season), getModel("prediction_model")]);
    const pf = buildProjectedField(data, predModel);
    const fmtWL = (pair) => (pair ? `${pair[0]}-${pair[1]}` : "0-0");

    // Conference bid counts
    const confBids = new Map();
    for (const t of pf.seeded) {
      confBids.set(t.conf, (confBids.get(t.conf) || 0) + 1);
    }
    const confBidRows = [...confBids.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));

    $("#app").innerHTML = `
      <div class="card hero-card">
        <div>
          <h1 style="margin:0;font-size:1.6rem">${season - 1}-${String(season).slice(-2)} Tourney Central</h1>
          <div style="color:var(--text-muted);margin-top:4px">Projected 68-team NCAA Tournament field (${pf.autoBids.length} Auto-Bids + ${pf.atLarge.length} At-Large) driven by Seven Overtimes v3 Ratings &amp; Resume.</div>
        </div>
        <div><a class="btn" href="#bracketology">Open Interactive Bracketology →</a></div>
      </div>

      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px;margin-bottom:20px">
        <div class="card">
          <h3 class="section-title" style="color:var(--green)">Last Four In (Play-In)</h3>
          <table class="data-table">
            <thead><tr><th>Team</th><th>Conf</th><th class="num">Rk</th><th class="num">W-L</th><th class="num">Q1</th></tr></thead>
            <tbody>${pf.ffAtLarge.map((t) => `<tr>
              <td>${teamLink(t.team, t.team_id, season, t.logo)}</td><td>${esc(t.conf)}</td>
              <td class="num">#${t.rank}</td><td class="num">${t.w}-${t.l}</td><td class="num">${fmtWL(t.resume && t.resume.q1)}</td>
            </tr>`).join("")}</tbody>
          </table>
        </div>
        <div class="card">
          <h3 class="section-title" style="color:var(--red)">First Four Out</h3>
          <table class="data-table">
            <thead><tr><th>Team</th><th>Conf</th><th class="num">Rk</th><th class="num">W-L</th><th class="num">Q1</th></tr></thead>
            <tbody>${pf.firstFourOut.map((t) => `<tr>
              <td>${teamLink(t.team, t.team_id, season, t.logo)}</td><td>${esc(t.conf)}</td>
              <td class="num">#${t.rank}</td><td class="num">${t.w}-${t.l}</td><td class="num">${fmtWL(t.resume && t.resume.q1)}</td>
            </tr>`).join("")}</tbody>
          </table>
        </div>
        <div class="card">
          <h3 class="section-title">Next Four Out</h3>
          <table class="data-table">
            <thead><tr><th>Team</th><th>Conf</th><th class="num">Rk</th><th class="num">W-L</th><th class="num">Q1</th></tr></thead>
            <tbody>${pf.nextFourOut.map((t) => `<tr>
              <td>${teamLink(t.team, t.team_id, season, t.logo)}</td><td>${esc(t.conf)}</td>
              <td class="num">#${t.rank}</td><td class="num">${t.w}-${t.l}</td><td class="num">${fmtWL(t.resume && t.resume.q1)}</td>
            </tr>`).join("")}</tbody>
          </table>
        </div>
      </div>

      <div class="card" style="margin-bottom:20px">
        <h3 class="section-title">Projected Bids by Conference (Multi-Bid Leagues)</h3>
        <div class="resume-pills">
          ${confBidRows.filter(([, cnt]) => cnt >= 2).map(([c, cnt]) => `<div class="resume-pill"><span class="meta-lbl">${esc(c)}</span><strong>${cnt}</strong></div>`).join("")}
        </div>
      </div>

      <h3 class="section-title">Complete Projected 68-Team S-Curve Seed List</h3>
      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th class="num">Seed</th><th class="num">S-Curve</th><th>Team</th><th>Conf</th><th>Bid</th>
              <th class="num">W-L</th><th class="num">Proj W-L</th><th class="num">Rating</th>
              <th class="num">Q1</th><th class="num">Q2</th><th class="num">SOS</th>
            </tr>
          </thead>
          <tbody>
            ${pf.seeded.map((t) => `<tr>
              <td class="num"><strong>#${t.seed}</strong></td>
              <td class="num">${t.overallSeed}</td>
              <td>${teamLink(t.team, t.team_id, season, t.logo)}${t.isFirstFour ? ' <span class="badge badge-neu">FF</span>' : ""}</td>
              <td>${confLink(t.conf, season)}</td>
              <td><span class="badge ${t.bidType === "Auto-Bid" ? "badge-pos" : "badge-neu"}">${t.bidType}</span></td>
              <td class="num">${t.w}-${t.l}</td>
              <td class="num">${t.proj_w != null ? `${Math.round(t.proj_w)}-${Math.round(t.proj_l)}` : "—"}</td>
              <td class="num"><strong>${fmtDec(t.rating, 4)}</strong></td>
              <td class="num">${fmtWL(t.resume && t.resume.q1)}</td>
              <td class="num">${fmtWL(t.resume && t.resume.q2)}</td>
              <td class="num">#${t.sos_rank}</td>
            </tr>`).join("")}
          </tbody>
        </table>
      </div>
    `;
  }

  async function renderBracketology() {
    setActiveNav("bracketology");
    const season = state.currentSeason;
    const [data, predModel] = await Promise.all([getSeason(season), getModel("prediction_model")]);
    const pf = buildProjectedField(data, predModel);

    // S-curve snake into 4 regions (64 main slots; First Four winners take last two 11-seeds and last two 16-seeds)
    const regions = ["East", "South", "West", "Midwest"];
    const regionSeeds = { East: {}, South: {}, West: {}, Midwest: {} };
    const top64 = pf.seeded.slice(0, 64);
    for (let s = 1; s <= 16; s++) {
      const line = top64.slice((s - 1) * 4, s * 4);
      const order = s % 2 === 1 ? [0, 1, 2, 3] : [3, 2, 1, 0];
      order.forEach((rIdx, i) => {
        if (line[i]) regionSeeds[regions[rIdx]][s] = line[i];
      });
    }

    const r64Pairs = [[1, 16], [8, 9], [5, 12], [4, 13], [6, 11], [3, 14], [7, 10], [2, 15]];

    function renderRegionCard(regName) {
      const seeds = regionSeeds[regName];
      return `
        <div class="card">
          <h3 class="section-title">${regName} Region — Projected Round of 64</h3>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Matchup</th><th>Proj Score</th><th>Favorite WP</th></tr></thead>
              <tbody>
                ${r64Pairs.map(([sA, sB]) => {
                  const tA = seeds[sA], tB = seeds[sB];
                  if (!tA || !tB) return "";
                  const pr = pf.predictNeutral(tA, tB);
                  const favA = pr.wpA >= 0.5;
                  return `<tr>
                    <td>
                      <div><strong>(${sA})</strong> ${teamLink(tA.team, tA.team_id, season, tA.logo)}</div>
                      <div style="margin-top:2px"><strong>(${sB})</strong> ${teamLink(tB.team, tB.team_id, season, tB.logo)}</div>
                    </td>
                    <td>
                      <div style="${favA ? "font-weight:800;color:var(--accent)" : ""}">${pr.pA}</div>
                      <div style="${!favA ? "font-weight:800;color:var(--accent)" : ""}">${pr.pB}</div>
                    </td>
                    <td>${wpBar(favA ? pr.wpA : 1 - pr.wpA)}<div style="font-size:.72rem;color:var(--text-muted)">${esc(favA ? tA.team : tB.team)}</div></td>
                  </tr>`;
                }).join("")}
              </tbody>
            </table>
          </div>
        </div>
      `;
    }

    $("#app").innerHTML = `
      <div class="card hero-card">
        <div>
          <h1 style="margin:0;font-size:1.6rem">${season - 1}-${String(season).slice(-2)} Bracketology &amp; Tournament Simulator</h1>
          <div style="color:var(--text-muted);margin-top:4px">S-curve 4-region NCAA Tournament bracket with neutral-court Seven Overtimes predictions and live Monte Carlo odds.</div>
        </div>
        <div class="toolbar-group">
          <button id="run-bracket-sim" class="btn" type="button">Run 1,000 Tournament Simulations</button>
          <a class="btn btn-secondary" href="#tourney">Tourney Central</a>
        </div>
      </div>

      <div id="sim-odds-panel" style="margin-bottom:20px"></div>

      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(420px,1fr));gap:18px">
        ${regions.map(renderRegionCard).join("")}
      </div>
    `;

    function runSimulations() {
      const N = 1000;
      const counts = new Map();
      for (const t of top64) counts.set(t.team_id, { team: t, r32: 0, s16: 0, e8: 0, f4: 0, cg: 0, ch: 0 });
      const play = (a, b) => (Math.random() < pf.predictNeutral(a, b).wpA ? a : b);

      for (let sim = 0; sim < N; sim++) {
        const regChamps = [];
        for (const rName of regions) {
          const sd = regionSeeds[rName];
          const r32 = r64Pairs.map(([sa, sb]) => {
            const w = play(sd[sa], sd[sb]);
            counts.get(w.team_id).r32++;
            return w;
          });
          const s16 = [0, 2, 4, 6].map((i) => {
            const w = play(r32[i], r32[i + 1]);
            counts.get(w.team_id).s16++;
            return w;
          });
          const e8 = [0, 2].map((i) => {
            const w = play(s16[i], s16[i + 1]);
            counts.get(w.team_id).e8++;
            return w;
          });
          const f4 = play(e8[0], e8[1]);
          counts.get(f4.team_id).f4++;
          regChamps.push(f4);
        }
        const f1 = play(regChamps[0], regChamps[1]);
        const f2 = play(regChamps[2], regChamps[3]);
        counts.get(f1.team_id).cg++;
        counts.get(f2.team_id).cg++;
        const champ = play(f1, f2);
        counts.get(champ.team_id).ch++;
      }

      const rows = [...counts.values()]
        .sort((a, b) => b.ch - a.ch || b.f4 - a.f4 || b.s16 - a.s16)
        .slice(0, 25);

      $("#sim-odds-panel").innerHTML = `
        <div class="card">
          <h3 class="section-title">Tournament Advancement Odds (1,000 Simulations — Top 25 Title Contenders)</h3>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Seed</th><th>Team</th><th>Conf</th><th class="num">R32</th><th class="num">Sweet 16</th><th class="num">Elite 8</th><th class="num">Final Four</th><th class="num">Title Game</th><th class="num">Champion</th></tr></thead>
              <tbody>
                ${rows.map((r) => `<tr>
                  <td>#${r.team.seed}</td>
                  <td>${teamLink(r.team.team, r.team.team_id, season, r.team.logo)}</td>
                  <td>${esc(r.team.conf)}</td>
                  <td class="num">${(r.r32 / 10).toFixed(1)}%</td>
                  <td class="num">${(r.s16 / 10).toFixed(1)}%</td>
                  <td class="num">${(r.e8 / 10).toFixed(1)}%</td>
                  <td class="num"><strong>${(r.f4 / 10).toFixed(1)}%</strong></td>
                  <td class="num">${(r.cg / 10).toFixed(1)}%</td>
                  <td class="num"><span class="badge badge-pos">${(r.ch / 10).toFixed(1)}%</span></td>
                </tr>`).join("")}
              </tbody>
            </table>
          </div>
        </div>
      `;
    }

    $("#run-bracket-sim").addEventListener("click", runSimulations);
    runSimulations();
  }

  // ==================== ROUTER & INIT ====================

  async function route() {
    destroyCharts();
    const raw = (location.hash || "#rankings").replace(/^#/, "");
    const parts = raw.split("/");
    const page = parts[0] || "rankings";

    try {
      if (page === "rankings") await renderRankings();
      else if (page === "today") await renderToday();
      else if (page === "yesterday") await renderYesterday();
      else if (page === "team") await renderTeam(parts[1], parts[2]);
      else if (page === "coach") await renderCoach(parts.slice(1).join("/"));
      else if (page === "apparel") await renderApparelPage(parts.slice(1).join("/"));
      else if (page === "venue") await renderVenueDetail(parts.slice(1).join("/"));
      else if (page === "mascot") await renderMascotDetail(parts.slice(1).join("/"));
      else if (page === "travel") await renderTravelPage(parts[1], parts[2]);
      else if (page === "locks") await renderLocksPage(parts[1], parts[2]);
      else if (page === "hca") await renderHcaPage();
      else if (page === "game") await renderGameChart(parts[1]);
      else if (page === "conferences") await renderConferences();
      else if (page === "conference") await renderConferenceDetail(parts[1], parts[2]);
      else if (page === "player") await renderPlayerDetail(parts[1], parts[2], parts.slice(3).join("/"));
      else if (page === "players") await renderPlayers();
      else if (page === "stats") await renderStats();
      else if (page === "tourney") await renderTourneyCentral();
      else if (page === "bracketology") await renderBracketology();
      else if (page === "tools") await renderTools();
      else if (page === "data") await renderDataPage();
      else if (page === "blog") renderBlog();
      else if (page === "about") renderAbout(parts[1]);
      else await renderRankings();
    } catch (err) {
      console.error(err);
      $("#app").innerHTML = `<div class="card empty-state">Error rendering view: ${esc(err.message)}</div>`;
    }
  }

  window._selectSeason = (s) => {
    state.currentSeason = Number(s);
    $("#season-select").value = String(s);
    route();
  };
  window._openTool = (tab) => {
    state.toolTab = tab;
  };
  window._filterPlayersForTeam = (teamName) => {
    state.playerFilter.search = teamName || "";
    state.playerFilter.confs = [];
    state.playerFilter.yr = "";
    state.playerFilter.confOnly = false;
    state.playerFilter.draftOnly = false;
  };

  async function init() {
    document.documentElement.removeAttribute("data-theme");
    document.querySelectorAll("[data-feature]").forEach((el) => {
      const f = el.dataset.feature;
      el.style.display = FEATURES[f] ? "" : "none";
    });
    document.querySelectorAll("[data-league-switch]").forEach((el) => {
      el.addEventListener("click", (e) => {
        const target = el.dataset.leagueSwitch;
        if (target === LEAGUE) {
          e.preventDefault();
          return;
        }
        const raw = (location.hash || "#rankings").replace(/^#/, "");
        const page = raw.split("/")[0] || "rankings";
        const sharedPages = new Set([
          "rankings", "today", "yesterday", "conferences", "players",
          "stats", "tourney", "bracketology", "tools", "data", "blog", "about", "travel", "locks", "hca",
        ]);
        const nextHash = page === "mascot" ? `#${raw}` : (sharedPages.has(page) ? `#${page}` : "#rankings");
        const baseHref = (el.getAttribute("href") || "./").split("#")[0];
        el.setAttribute("href", baseHref + nextHash);
      });
    });
    try {
      const [manifest, daily] = await Promise.all([
        fetchJson("data/manifest.json"),
        fetchJson("data/daily.json").catch(() => null),
      ]);
      state.manifest = manifest;
      state.daily = daily;
      state.currentSeason = manifest.current_season;

      $("#updated-text").textContent = fmtUpdated(manifest.updated_at);
      const sel = $("#season-select");
      sel.innerHTML = (manifest.seasons || [])
        .map((s) => `<option value="${s}" ${s === state.currentSeason ? "selected" : ""}>${s - 1}-${String(s).slice(-2)} Season</option>`)
        .join("");
      sel.addEventListener("change", (e) => {
        state.currentSeason = Number(e.target.value);
        // If on team/conf detail, return to list for new season
        const h = location.hash;
        if (h.startsWith("#team/") || h.startsWith("#conference/")) {
          location.hash = h.startsWith("#team/") ? "#rankings" : "#conferences";
        } else {
          route();
        }
      });

      window.addEventListener("hashchange", route);
      await route();
    } catch (err) {
      $("#app").innerHTML = `<div class="card empty-state">Could not load site manifest: ${esc(err.message)}</div>`;
    }
  }

  init();
})();
