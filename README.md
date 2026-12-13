# Seven Overtimes — NCAA Basketball Analytics (v2)

Modern, zero-maintenance rewrite of **SevenOvertimes.com** powered by **Cumulative Win Probabilities** across **20 full NCAA Division I seasons (2008–2027)**.

## What Changed vs. Legacy Setup
| Area | Legacy (2011–2025) | New v2 (Cloud + Static) |
|---|---|---|
| **Data Ingestion** | Brittle ESPN HTML scraping via SQL Server `xp_cmdshell` + `BULK INSERT` | Clean ESPN public JSON API (`site.api.espn.com`) with SQLite incremental caching |
| **Season Maintenance** | Hardcoded years (`2025`, `'11/03/2025'`) in SPs, SQL Agent jobs, R, and PHP | 100% auto-detected season, dynamic SOS date math, automatic D1 conference alignment |
| **Runtime** | 60-step SQL Server Agent job (~27 min/night) + external R 3.5.1 | Pure Python + NumPy (~15–20s hourly, ~50s full season rebuild) |
| **Website & Hosting** | Local Windows PC running XAMPP/PHP + SQL Server 24/7 | Static SPA + GitHub Pages ($0/mo, automatic HTTPS) + GitHub Actions auto-updater |
| **Security** | Exposed PHP files (legacy `about.php` contained an injected `@eval` backdoor) | Pure static HTML/CSS/JS — zero server-side attack surface, zero DB credentials |

---

## Local Preview & Commands

Preview the full site right now on your machine:
```powershell
cd C:\Basketball\sevenovertimes-site
C:\Python38_amd64\python.exe serve_local.py
```
Then open **http://localhost:8080** in your browser.

Manual pipeline runs:
```powershell
# Incremental hourly refresh (yesterday / today / tomorrow + live games)
C:\Python38_amd64\python.exe -m pipeline.update --mode hourly

# Full 7-day lookback + 7-day lookahead + conference/team roster refresh
C:\Python38_amd64\python.exe -m pipeline.update --mode daily

# Backfill any full season
C:\Python38_amd64\python.exe -m pipeline.update --mode backfill --season 2027
```

---

## Deploy to GitHub Pages (Free, Always-On, Zero Maintenance)

1. **Create a GitHub repository** (e.g. `sevenovertimes` — public repo gets free unlimited GitHub Actions + GitHub Pages!).
2. **Push this folder to GitHub**:
   ```powershell
   cd C:\Basketball\sevenovertimes-site
   git init
   git branch -M main
   git add .
   git commit -m "Initial SevenOvertimes v2 launch (2008-2027)"
   git remote add origin https://github.com/<YOUR_USERNAME>/sevenovertimes.git
   git push -u origin main
   ```
3. **Enable GitHub Pages**:
   - In GitHub: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
   - Under **Settings → Actions → General → Workflow permissions**, select **Read and write permissions** so the bot can commit updated `data/seasons/` snapshots.
4. **Trigger your first cloud deploy**:
   - Go to **Actions → Daily Overnight Full Rebuild & Deploy → Run workflow**.
   - From that point on, GitHub Actions will automatically refresh games **every hour during game hours (9 AM – 1 AM ET)** and run a **full overnight rebuild at 4 AM ET** throughout basketball season (Nov–Apr)!

---

## Pointing GoDaddy DNS (`sevenovertimes.com`) Back from `kenpom.com`

Once your GitHub Pages site is live:
1. In GitHub: **Settings → Pages → Custom domain**, verify `sevenovertimes.com` (already pre-configured in `site/CNAME`) and check **Enforce HTTPS** once DNS propagates.
2. In **GoDaddy DNS Management** for `sevenovertimes.com`:
   - Remove the forwarding / redirect to `kenpom.com` (and any old `@` A records).
   - Add the four standard GitHub Pages **A** records for Host `@`:
     - `185.199.108.153`
     - `185.199.109.153`
     - `185.199.110.153`
     - `185.199.111.153`
   - Add a **CNAME** record: Host `www` → Value `<YOUR_USERNAME>.github.io`.
3. Within ~15–60 minutes, `https://sevenovertimes.com` will serve the new automated site directly from GitHub's global CDN with SSL!

---

## Phase 2: Modeling Audit & Upgrade Ideas (Ready When You Are)

During the migration, we preserved your proven Cumulative Win Probability methodology cleanly and noted several high-leverage upgrades for Phase 2:
1. **15–20 Min Time Bucket Bug (Already Fixed in v2!)**: Legacy `spCalculateRankings` and `spCalculateWinProbabilities` had `MinutesLeftInGame >= 15 and MinutesLeftInGame < 30` instead of `< 20`, overlapping with the 20–30 min buckets. v2 uses the clean disjoint `[15, 20)` bucket.
2. **Modernize the 2016 Win Probability Surface**: `wp_matchup_group.json` was fit in Nov 2016. With 2017–2026 play-by-play data (shot-clock changes, higher 3PT volume, modern scoring pace), refitting a smooth monotonic logistic/GAM win-prob surface (with continuous opponent-strength spread instead of discrete A/B/C tiers) will sharpen both play-by-play curves and team ratings.
3. **Multi-Iteration / Ridge-Regularized SOS Convergence**: Upgrading from 1-step `AvgCumeWinProb * (1-w) + SOS_1 * w` to an iterative Bradley-Terry / ridge-regressed opponent adjustment (still using Cumulative Win Probability as the target instead of final score!) handles early-season schedule disparities and mid-major clustering even better.
4. **Home-Court Adjustment in Cumulative Win Prob**: Distinguishing Home vs. Road vs. Neutral in the play-by-play win probability lookup (rather than treating all home-listed games identically).
5. **Upgraded Game Prediction Model**: Replacing the 4-feature linear/logistic model with a calibrated gradient-boosted or regularized model incorporating Four Factors (`eFG%`, `TO%`, `ORB%`, `OffEff`/`DefEff`), recency weighting, and rest/travel.
