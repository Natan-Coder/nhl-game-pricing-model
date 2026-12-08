# Phase 2: Infrastructure & Market Expansion

**Status:** In progress
**Current feature:** Spread (puck line, +/-1.5) pricing
**Last updated:** 2026-11-30
**Verification:** Claims below were checked against code, migrations, the running Docker containers, and read-only DB queries on 2026-11-30. Items marked **(proposal)** are suggestions, not facts from the repo.

---

## 0. Two different "Phase 2"s

- **Archived Phase 2 (June 2026):** rest-days + goalie GAA feature experiment. Built, then rejected (calibration error 9.13% vs 4.03% for Elo-only). See `OFFSEASON_2026_ROADMAP.md`, `PHASE_2_RECOMMENDATIONS.md`. Not this document.
- **This Phase 2:** the five workstreams below (spread pricing, pipeline runner, MV refreshes, dashboard, stabilization), as listed by the project owner.

---

## 1. Goals

Move from a moneyline-only proof of concept to a reliable multi-market pipeline (moneyline, spread, totals) that runs unattended and can be inspected.

Success criteria (numeric targets are **proposals**):
1. Each market priced with a model that has been backtested and calibrated.
2. Pipeline runs daily without manual intervention and fails visibly.
3. Materialized views refreshed as part of the run.
4. A dashboard shows model prices, market odds, and edges.
5. Automated tests and data validation exist, and runs are repeatable.

---

## 2. Verified findings that shape the plan

| # | Finding | Evidence |
|---|---------|----------|
| F1 | **FIXED 2026-11-30, VERIFIED 2026-12-01 (cron fires and runs steps; see F18 for the step that failed): the Docker cron job did not run the pipeline.** Root causes: (a) `pipelines/crontab` had CRLF line endings (`sh` failed with `Bad fd number` on `2>&1^M`), caused by `core.autocrlf=true` and no `.gitattributes`; (b) cron does not inherit `PYTHONPATH`/`working_dir`; (c) the crontab was installed twice (user crontab plus an invalid `/etc/cron.d` copy that lacked a user field). Fix: `.gitattributes` forces LF for `pipelines/crontab` and `pipelines/Dockerfile`; the crontab sets `PYTHONPATH=/project` and runs `cd /project && /usr/local/bin/python -m pipelines.run_all >> /proc/1/fd/1 2>&1`; the Dockerfile installs it with `crontab` only. Verified in the rebuilt container: valid `crontab -l`, `/etc/cron.d` empty, bare-env (`env -i`) `run_all --help` exits 0, zero CRs in all three files. **First real run 2026-12-01 15:00 UTC (10:00 ET):** fired on schedule, steps 1-4 succeeded (schedule 304 rows, results 559, record_bets 0 pending, odds 162 quote rows), step 5 (injuries) crashed (F18) and fail-fast skipped steps 6-12. The container runs the code mounted at `/project` (the live working tree), not the copy baked into `/app`. | `docker exec` tests; `crontab -l`; `docker logs nhl_betting_automation` |
| F2 | **Data was stale; backfilled 2026-11-30.** Before the backfill: last odds capture 2026-10-15 22:44 UTC, last `edges` write 2026-10-16, last `bet_log` row 2026-04-21, `game_results` ending 2026-10-14. `game_results` and Elo are now current through 2026-11-30 (see section 2a). Schedule, results and odds were refreshed by the first cron run (2026-12-01); pricing, edges and bets stayed stale because of F18. | read-only SELECTs |
| F3 | **Spread edges exist in code but have performed badly.** `bet_log` has 117 settled spread bets, all `home` at line -150 (or NULL line), 40 won / 77 lost, ROI -16.3% (moneyline -10.8%, totals -8.3%). `edges` currently holds 0 spread rows. | `bet_log`, `edges` queries |
| F4 | **Active calibration is not what earlier notes said.** The only active row is `param_id=8`, `param_name='platt_scaling_moneyline'`, a=-0.2067, b=-0.3363, trained on 174 bets (error 23.72% -> 2.60%). The a=0.1977/b=0.0353 set (id 2/3) is inactive. A negative `a` reverses the ordering of model probabilities; it was fit on a small, selected sample. **Owner confirmed the negative slope is intentional**, based on earlier testing. Treat it as a deliberate choice, but do not reuse it as a template for other markets without re-fitting. | `calibration_params` rows |
| F5 | **Calibration loading is not market-aware.** `calibration_params` has `param_name` (not `market`), with a unique index on active rows per `param_name`. But `compute_edges.py:load_active_platt_parameters` selects any active row with no `param_name` filter, and `activate_calibration.py` deactivates all rows and hardcodes `param_id=8`. Activating a spread or totals set today would change moneyline behavior or be picked at random. | `compute_edges.py:85-104`, `activate_calibration.py`, V30 |
| F6 | **No vig removal (nice-to-have, not a defect).** `edge = p_model - implied_prob_from_american(odds)` uses raw implied probability. That is a valid +EV test (a bet is +EV when the model probability beats the raw implied probability), but the edge is not comparable to a no-vig fair price and cannot measure closing-line value. Adding a `fair_prob` column (new Flyway file, needs approval) is the cleanest approach: a pure function plus pairing opposite sides per book/market/line. | `utils.py:13-19`, `compute_edges.py:135-143` |
| F7 | **Totals have two separate code paths, and one is not in the pipeline.** `compute_edges_lines.py` (in `run_all`) prices totals and spreads via `naive_lambdas`. `compute_totals_pricing.py` + `compute_totals_edges.py` (team ratings + Normal distribution) are NOT in `run_all`; `predicted_total` is populated for only 61 of 1,332 `game_pricing` rows; `edges` has 24 `total` rows. | `run_all.py` steps; DB counts |
| F8 | **Backend API is Java, not Kotlin, and partly broken.** Two controllers serve three endpoints (`/health`, `/edges`, `/slates`). `SlatesController.java:21` has a SQL typo (`game_date. home_team`), so `/slates` will fail. `backend-api` container is not currently running. | `backend-api/src/...`, `docker ps` |
| F9 | **DB / migration drift.** `flyway_schema_history` ends at V40; the repo has V41 and V42 files, but `game_pricing.predicted_total` exists (applied outside Flyway, or history not recorded). V9 is applied but its file is not in the repo (V33-V38 never existed). `mv_best_edges` exists in the DB but in no repo migration. **Context:** `DATABASE_URL` points to Supabase, but the compose `flyway` and `backend-api` services use `shared/config/.env` and the local compose `postgres` (9 tables, 3 migrations, no `game_results`). Flyway has therefore not been migrating the real database, which explains the drift. Options (undecided): A) point Flyway/API at Supabase (needs a direct/session connection, not the pooler, and `flyway info` first); B) keep local Postgres as dev only; C) drop local Postgres/pgAdmin/Flyway from compose. Leaning toward deferring and later making Flyway opt-in via a compose profile. | history query; `pg_matviews`; migration listing; `docker-compose.yml` |
| F10 | **No tests.** No `tests/` dir, no pytest in `requirements.txt`. One file, `analysis/test_individual_adjustments.py`, is an analysis script. `analysis/backtest_totals.py` (uncommitted edit) does not compile (`SyntaxError`, line 163). | glob; `py_compile` |
| F11 | **Odds data conventions.** `odds_quotes.market` is `moneyline` / `spread` / `total` (the V1 comment saying `puckline` is outdated); outcomes `home|away|over|under`. `line_number` is numeric x100 and is the handicap of the *outcome's own team* (home -150 pairs with away +150). Alternate lines are present (spread -5.5 to +6.5, total 1.5 to 15.5). | ingest code; DB min/max |
| F12 | **Results data for modeling.** Measured before the backfill: 4,331 games, 2023-10-10 to 2026-10-14, 22.1% decided in OT/SO (`decided_in_ot_so`), mean total 6.18. After the backfill: 4,661 games through 2026-11-30 (figures not re-measured). | DB query |
| F13 | **Timestamps are mixed.** DB timezone is UTC and most columns are `timestamptz`, but `edges.computed_minute_utc` is `timestamp` (naive), several scripts use naive `datetime.now()`, `ingest_schedule.py` localizes to America/New_York, and `/var/log/cron.log` timestamps are printed in UTC (15:00 UTC = 10:00 ET) even though the container sets `TZ=America/New_York`. | schema query; grep |
| F14 | **Model accuracy figures conflict.** `compute_game_pricing_elos.py` docstring: raw Elo 55.81% accuracy / 0.2470 Brier / 7.12% calibration error. Roadmap docs: 54.98% / 0.2473 / 4.03%. Likely different evaluation sets; unresolved. | docstring vs `OFFSEASON_2026_ROADMAP.md` |
| F15 | **Non-NHL games are in `game_results` and Elo.** The loaders have no game-type filter. 41 non-regular/non-playoff games are in the Elo ledger (4 Nations Face-Off 2025, 2026 Olympics, 2024 All-Star games). `team_ratings` has 51 rows (32 NHL plus 19 international/exhibition abbreviations). NHL pricing is not directly affected, but those games trained Elo. Not fixed. Candidate fix: filter on `gameType` (2, 3) in `extract_result_row`. | `game_results` grouped by game_id chars 5-6; `team_ratings` count |
| F16 | **`ingest_historical.fetch_season` fetched every game ~7 times.** `/schedule/{date}` returns a whole week and each day's response was appended in full (2,887 rows for 430 unique games). Harmless for the idempotent upsert but misleading in logs. **Fixed 2026-11-30** by keying results on `game_id`. | dry-run output |
| F17 | **Elo is order-sensitive and `ingest_results` only looks back 14 days** (`ingest_results.py:70`, with a commented-out `start = date(2024, 10, 8)`). Any gap longer than 14 days must be backfilled in date order before the next Elo run, or those games train out of order. | `compute_team_elos.py` ordering; `ingest_results.py` |
| F18 | **FIXED 2026-12-01, VERIFIED by the 2026-12-02/03/04 cron runs (12/12 steps each): injuries were identified by player name, which is not unique.** Two different players named Elias Pettersson are on the Canucks injury list (`petteel01`, injured 2026-11-21; `petteel02`, injured 2026-11-29). The scraper keyed its comparison sets and its two UPDATEs on `player_name`, and the unique index `idx_injuries_unique_active` was on `(player_name, is_current)`. The second insert raised `UniqueViolation`, rolled back the whole run (one commit at the end), and with `run_all` fail-fast it blocked steps 6-12 (views, injury_features, elos, pricing, edges, lines, select_bets). Fix: **V43** adds `player_ref` (the Hockey-Reference id from the player link, e.g. `petteel01`), replaces the index with a partial unique index on `player_ref WHERE is_current`, and retires the 108 rows that were current (`is_current=FALSE`, `returned_at` left NULL: reset, not returned). `ingest_player_injuries.py` now parses, inserts, compares and updates by `player_ref`. V43 was applied to Supabase by hand (see F9) on 2026-12-01; the next scrape rebuilds about 128 current rows. Tested inside a rolled-back transaction against the live page: 128 inserted with both Petterssons, second run 0 new / 128 still, a run missing one player marked exactly that one returned. The only reader (`update_game_features_injuries.py`) counts by team, so it was unaffected. | cron log; `player_injuries`; rolled-back test |
| F20 | **No quote freshness check anywhere.** `v_latest_quotes` (V7) takes the newest row per game/book/market/outcome/line by `captured_at` with no age limit, and no grep hit for any age/staleness filter in `select_bets.py`, `compute_edges.py`, `compute_edges_lines.py` or `run_all.py`. If the `odds` step fails and later steps still run, edges and bets are computed against old prices. Matters for the `--no-fail-fast` decision. | `V7__views_latest_and_best.sql`; grep |
| F21 | **Desktop alerts probably go nowhere in the container (unverified).** Every `alerts` step logs `Error connecting: Cannot autolaunch D-Bus without X11 $DISPLAY` and then "Notification sent: N chars". The container has no display, so a desktop notification cannot appear. Alerts fired for 1, 5 and 3 edges on 2026-12-02/03/04. `alerts/edge_alerts.py` has not been read yet. | cron log |
| F22 | **Data gaps and what can be recovered (measured 2026-12-04).** Results: no missing dates Oct 1 to Dec 4 (4,690 rows, Elo ledger matches). **Not recoverable (point-in-time data):** odds were captured only on 2026-10-15 and from 2026-12-01 on (nothing Oct 16 to Nov 30); `edges` has nothing between 2026-10-17 and 2026-12-01; injury snapshots before 2026-12-02 do not exist (`first_seen_at` is 2026-12-02 for all 128 rows, the real dates are in `date_injured`). **Recoverable but unneeded so far:** 250 games in `game_results` since Oct 15 have no `game_features` row (the schedule step only fetches yesterday to +4 days). Only a model-only backtest would use them, since no odds exist for those games. Odds captures per day vary (162, 18, 216, 54 rows on Dec 1-4); not investigated. | gap queries |
| F23 | **The rolling-average totals predictor has no measurable skill (backtested 2026-12-07).** `analysis/backtest_totals.py` predicts a game's total from each team's last 20 home and last 20 away games before the game date (no look-ahead). Over 1,382 games (2025-10-07 to 2026-04-30): MAE 1.851 vs 1.851 for "always 6.4", RMSE 2.304, bias +0.095, correlation(pred, actual) 0.013 (standard error about 0.027, so indistinguishable from 0). Calibration bins with n>100: pred 5.86 / actual 6.08, pred 6.27 / actual 6.21, pred 6.65 / actual 6.32 (actuals move about 0.3 per 1.0 of prediction). An earlier 381-game window (2026-10-07 to 2026-11-30) looked better (MAE 1.838 vs 1.855, bin slope near 1), which was sample noise. Season means: 2024-25 6.09, 2025-26 6.23, 2026-27 6.36, so the 6.4 baseline is itself high. **Scope:** this tests only the simple rolling-average predictor, not the production totals pricing (`naive_lambdas` in `compute_edges_lines.py`, F7), which has not been backtested. Hypothesis (untested): 20-game averages are dominated by sampling noise and need shrinkage toward the league mean and/or longer windows. | `backtest_totals.py` runs; season-mean query |
| F19 | **9 injured players are tagged team `UNK`: `TEAM_TO_ABBR` has `Utah Hockey Club` but Hockey-Reference now says `Utah Mammoth`.** Affected on 2026-12-01: But, Carcone, Cooley, Duda, Lamoureux, Marino, Schmaltz, Schmidt, Sergachev. They count toward no team in `game_features` injury features. The check against the live page found `Utah Mammoth` to be the only unmapped name. Not fixed; one-line addition in `common/team_mappings.py` (check whether other modules use the same map and whether the NHL API abbreviation for Utah is `UTA`). | `team_mappings.py:36`; scrape of `/friv/injuries.cgi` |

---

## 2a. Backfill log (2026-11-30)

Before: `game_results` ended 2026-10-14 (4,331 rows, all in the Elo ledger); the Elo ledger and results table matched.

1. Added `2026: (2026-09-29, 2027-06-30)` to `SEASON_DATES` in `etl/ingest_historical.py` and fixed F16. Changed the 2024 start to 2024-10-04 (Prague games; **do not run the loader for 2024**, those games would train out of order).
2. Ran `python -m pipelines.etl.ingest_historical --start-year 2026 --end-year 2026`: 430 upserts, 330 new rows, 0 changed existing rows, no date gaps Oct 1 to Nov 29.
3. Ran `run_all --only elos`: trained 330 games. After: results 4,661, ledger 4,661, 0 untrained, 0 orphans.
4. **Accepted deviation:** 6 new games were older than the ledger frontier and trained last: 2026020001-05 (season openers, Sep 29-30) and 2026020106 (WSH-MTL, Oct 14). K=10 so the effect is small; Elo was not rebuilt from scratch because that would change every rating the Platt calibration was fit on.
5. **Not done:** schedule (`game_features` still ends 2026-10-24; the first cron run pulls yesterday to today+4), odds, edges, bets. `game_pricing` will be repriced with the new Elo on the first run.

---

## 2b. First cron run log (2026-12-01, 15:00 UTC)

- Steps 1-4 succeeded: schedule 304 rows (Nov 30 to Dec 5), results 559, record_bets 0 pending, odds 162 quote rows (TheOddsAPI: 3 used, 497 remaining).
- Step 5 (injuries) failed with `UniqueViolation` (F18). Steps 6-12 did not run, so `game_pricing`, `edges`, `bets` and the injury features stayed stale.
- Recovery: V43 applied to Supabase; `player_injuries` has 0 current rows until the next scrape. The 2026-12-02 run is the first to exercise the fixed script and steps 6-12 since the backfill.
- Not changed: the crontab still runs fail-fast. Adding `--no-fail-fast` needs a container rebuild and is a separate decision (a future scrape break would otherwise block every later step again).

---

## 2c. Cron runs 2026-12-02 to 2026-12-04 (15:00 UTC)

All three: 12/12 steps succeeded, about 95-109 s each, alerts step ran.

| Run | Injuries | Bets placed | Alerts |
|---|---|---|---|
| Dec 2 | 128 new (rebuild after V43) | 1 | 1 |
| Dec 3 | 11 new, 117 ongoing, 11 returned | 5 | 5 |
| Dec 4 | 8 new, 120 ongoing, 8 returned | 3 | 3 |

- `player_injuries`: 128 current rows, both Petterssons present, 8 still tagged `UNK` (F19). The returned path ran for real on Dec 3 and 4 with no errors.
- `game_results` 4,690 through 2026-12-04; Elo ledger 4,690; spread, total and moneyline edges written on each run.
- `bet_log` since Dec 2: 9 rows (6 moneyline, 3 spread). All 3 spread bets are at line -150 (2 home, 1 away) and all 3 lost; sample too small to conclude anything, but spread bets are still being placed (F3).
- Open from these runs: F19, F20, F21, F22.

---

## 3. Workstreams

### 3.1 Spread (puck line) pricing: IN PROGRESS (current feature)

**State:** Crude implementation exists and is wired into `run_all` step `lines`; it has not demonstrated value (F3).

**Exists:**
- `pipelines/model/poisson.py`: `pmf_row`, `prob_total_over`, `prob_spread_cover` (double Poisson sum), `naive_lambdas(p_home_win, league_total=6.2)` (comment: intentionally simple, to be replaced).
- `pipelines/pricing/compute_edges_lines.py`: reads `v_latest_quotes` joined to `game_pricing` for `spread` and `total`, POINT_SCALE=100, upserts into `edges` (conflict key includes `line_number`, `computed_minute_utc`). No calibration applied, no vig removal.
- Spread odds are being ingested (about 21K quotes per side).

**Missing:**
1. Team-specific goal rates replacing `naive_lambdas` (template: `compute_totals_pricing.py`, last-20 home/away games).
2. A margin model that accounts for OT/SO (22% of games) and, ideally, empty-net goals. Needs a design decision.
3. Backtest of spread probabilities against historical covers (data: `game_results`; historical spread quotes in `odds_quotes`).
4. Calibration for the spread market, which requires fixing F5 first.
5. Vig handling (F6) decision shared across all markets.

### 3.2 Pipeline runner: IMPLEMENTED, CRON VERIFIED (3 consecutive full runs)

**Exists:** `pipelines/run_all.py` with 12 steps (confirmed via `--help`): schedule, results, record_bets, odds, injuries, views, injury_features, elos, pricing, edges, lines, select_bets; plus an alerts step. Flags `--only`, `--skip`, `--fail-fast` / `--no-fail-fast`, `--no-alerts`. Each step runs as a subprocess. Container sets `PYTHONPATH=/project`, `TZ=America/New_York`, `working_dir=/project/pipelines`.

**Cron:** fires on schedule and runs all 12 steps (F1; runs of 2026-12-02/03/04, section 2c). The 2026-12-01 run failed at step 5 (F18). Fail-fast is still on; see F20 before switching to `--no-fail-fast`. Check `docker logs nhl_betting_automation` after 10:00 ET (the container runs the live working tree, so keep every file the pipeline imports compilable).

**Missing:** totals pricing/edge steps (F7); a pre-flight check; per-step retry (none observed in `run_all`); run-state tracking. Parallelism, metrics export, etc. are **(proposal)** and low priority.

### 3.3 Materialized view refreshes: PARTIAL

**Exists in DB:** `mv_best_moneyline` (V7/V18), `strategy_performance` (V23), `mv_best_edges` (not in repo migrations, F9). `refresh_views.py` only runs `REFRESH MATERIALIZED VIEW mv_best_moneyline`; step `views` is in `run_all`.

**Missing:** refresh of `strategy_performance` and `mv_best_edges`; MVs for spread/total best odds; a unique index per MV if `CONCURRENTLY` is wanted (`mv_best_moneyline` has a non-unique index only); put `mv_best_edges` under version control.

### 3.4 Dashboard: NOT STARTED

**Exists:** Spring Boot (Java) API with `/health`, `/edges?market=&minEdge=`, `/slates?date=` (broken, F8); `game_slate` view (moneyline only); CLI viewers (`betting/preview_edges.py`, `betting/show_bets.py`, `analysis/show_edges.py`). No frontend.

**Conflict to resolve:** README roadmap names FastAPI + React for Phase 4, but the repo already contains a Spring Boot API. Decide which one the dashboard uses before building (open question).

### 3.5 Stabilization: MINIMAL

**Exists:** Docker reproducibility, `common/logging_setup.py`, ad-hoc `analysis/diagnose_*.py` scripts.

**Missing:** unit tests (first candidates: `model/poisson.py`, `pricing/utils.py` odds math, edge calculations), integration test on a small dataset, data validation checks, CI, one migration source of truth (F9), fixing or removing `backtest_totals.py` (F10).

---

## 4. Dependencies and order

1. **F1 fix first** (done; verify the first scheduled run): nothing else is useful while the pipeline does not run unattended.
2. Calibration loader made market-aware (F5) before any new calibration set is activated.
3. Spread model (3.1) can proceed in parallel with 1-2 for research/backtest, but must not be activated in production before 2.
4. Totals unification (F7) shares the Poisson/ratings work with spread, so design them together.
5. MV expansion follows once spread/total edges are stable; dashboard consumes MVs.
6. Tests start with the pure functions touched by 3.1 and grow from there.

---

## 5. Design constraints (verified from code unless marked)

- **Tables:** `game_pricing` (one row per game: `p_home_win`, `p_away_win`, `total_lambda`, `predicted_total`), `odds_quotes` (append-only, `captured_at`), `edges` (upsert key includes `line_number` and `computed_minute_utc`; partial unique index when `line_number IS NOT NULL`), `bet_log`, `calibration_params`.
- **Latest quotes:** read through `v_latest_quotes` (V7) which partitions by game/book/market/outcome/line. Note `compute_edges.py` (moneyline) reads `odds_quotes` directly rather than the view.
- **Line numbers:** integer-like x100, signed for the outcome's team (F11).
- **Pipeline modules:** `def main() -> None`, run as `python -m pipelines.<pkg>.<module>` from the repo root, DB via `pipelines.config.DATABASE_URL`, logging via `pipelines.common.logging_setup.setup`.
- **Migrations:** new schema changes go in a new Flyway file numbered after V42; flag for approval first. Check history drift (F9) before assuming a file was applied.
- **Calibration (proposal, because F5 shows the current schema can't express it safely):** filter by `param_name` (e.g. `platt_scaling_spread`), one active row per name, no code may select "any active row".
- **Odds math (proposal):** decide vig handling once (F6) and apply it to all markets.

---

## 6. Definition of done (proposal, owner to confirm)

- Pipeline runs daily from Docker unattended and a failed step is visible in logs/alerts.
- Spread and totals use team-specific models, are backtested, and have documented calibration or a documented reason for none.
- MVs used by the dashboard are version-controlled and refreshed in `run_all`.
- Dashboard (or API) shows model price, market odds, and edge for all three markets.
- Core pure functions and edge math have tests; one command runs them; CI optional.
- README states the true Phase status.

---

## 7. Discrepancies against the owner's list

| Owner's item | Repo reality |
|---|---|
| Spread pricing | Exists but crude (`naive_lambdas`), uncalibrated, 40-77 in paper results (F3). |
| Pipeline runner | `run_all.py` exists and works when invoked directly; the Docker cron was fixed 2026-11-30, first unattended run pending (F1). |
| MV refreshes | One of three MVs refreshed (3.3). |
| Dashboard | Not started; API is Java and partly broken; README names a different stack (3.4). |
| Stabilize v2 | No tests; migration drift; stub that does not compile (F9, F10). |
| README says "Phase 2: Complete" (lines ~229-234) | Was incorrect. README Phase 2 section updated to match this document (in the docs commit). |

---

## 8. Open questions

Answered:
- Docker cron is the production scheduler (fixed, F1).
- Negative-slope Platt set is intentional (F4).
- `DATABASE_URL` points to Supabase (F9).
- Vig removal: optional, not a defect (F6). Leaning toward a `fair_prob` column later.
- Dashboard backend: FastAPI recommended (undecided).
- Alternate lines: open to covering them if the value is real and the work modest (see Q5).

Still open:
1. Which calibration/accuracy numbers are canonical (F14)?
2. Compose DB target: options A/B/C in F9.
3. Are V41/V42 and `mv_best_edges` applied to Supabase by hand? Should the DB or the repo be the source of truth?
4. Filter non-NHL games out of results and Elo (F15), and rebuild Elo afterward?
5. Spread target: price only +/-1.5 first, or all alternate lines? Check ladder completeness per game before deciding.
6. Cron time (10:00 ET) versus when odds and lineups are most useful.

---

## 9. Next steps

1. Done: cron verified over 3 runs (section 2c).
2. Fix the Utah team mapping (F19); decide fail-fast policy (F20: a blanket `--no-fail-fast` would let bets be placed on stale odds if `odds` fails); check whether desktop alerts reach anyone (F21).
3. Finish `backtest_totals.py` (F10), then complete the Part 2 spread audit and implementation plan (no code before approval).
4. Commits in order: Docker fix (and `ingest_historical.py`), docs, the injuries fix (V43 plus `ingest_player_injuries.py`), then `backtest_totals.py`.
