# pipelines/analysis/backtest_totals.py
"""
Backtest a rolling-average totals predictor: each team's last 20 home and last 20 away games before the game date,
with no look-ahead. Reports MAE, RMSE, bias, correlation and a calibration table against a
constant baseline.
 """
import logging
from math import sqrt, floor
from statistics import correlation

import psycopg

from pipelines.common.logging_setup import setup as setup_logging
from pipelines.config import DATABASE_URL


setup_logging("INFO")
log = logging.getLogger(__name__)


def get_historical_games(cur, start_date, end_date):
    """
    Get all completed games in date range with actual totals.
    
    Returns: (game_id, home_team, away_team, game_date, actual_total)
    """
    cur.execute("""
        SELECT game_id, home_team, away_team, game_date, (home_goals + away_goals) as actual_total
        FROM game_results
        WHERE game_date >= %s
          AND game_date <= %s
          AND home_goals IS NOT NULL
          AND away_goals IS NOT NULL
        ORDER BY game_date
    """, (start_date, end_date))
    games = cur.fetchall()
            
    return games

VENUE_COLS = {
    "home": ("home_team", "home_goals", "away_goals"),
    "away": ("away_team", "away_goals", "home_goals"),
}

def _recent_avg(cur, team, venue, game_date, n=20):
    """Avg (scored, allowed) over the team's last n games at this venue, before game_date.
    Returns (None, None) if there are no games."""
    team_col, scored, allowed = VENUE_COLS[venue]
    cur.execute(f"""
        SELECT AVG(goals_scored), AVG(goals_allowed)
        FROM (
            SELECT {scored} AS goals_scored, {allowed} AS goals_allowed
            FROM game_results
            WHERE {team_col} = %s AND game_date < %s
            ORDER BY game_date DESC
            LIMIT %s
        ) recent_games
    """, (team, game_date, n))
    return cur.fetchone()

def _team_strength(cur, team, game_date):
    """Returns (off, def) averaged over home and away samples.
    Use whichever samples exist; fall back to 3.0 only if both are missing."""
    rows = []
    for venue in ("home", "away"):
        row = _recent_avg(cur, team, venue, game_date)
        if row[0] is not None:
            rows.append(row)

    if not rows:
        return 3.0, 3.0

    off = sum(float(r[0]) for r in rows) / len(rows)
    defense = sum(float(r[1]) for r in rows) / len(rows)
    return off, defense


def predict_historical_game(cur, home_team, away_team, game_date):
    home_off, home_def = _team_strength(cur, home_team, game_date)
    away_off, away_def = _team_strength(cur, away_team, game_date)

    # Home team scores against away defense
    home_expected = (home_off + away_def) / 2 + 0.1  # +0.1 for home ice advantage
    # Away team scores against home defense
    away_expected = (away_off + home_def) / 2
    
    # Total predicted goals
    return home_expected + away_expected

def calculate_mae(predictions, actuals):
    """Mean Absolute Error"""
    return sum(abs(p - a) for p, a in zip(predictions, actuals)) / len(predictions)

def calculate_rmse(predictions, actuals):
    """Root Mean Squared Error"""
    return sqrt(sum((p - a) ** 2 for p, a in zip(predictions, actuals)) / len(predictions))


def analyze_calibration(predictions, actuals):
    """
    Group by prediction bins, check if actual matches.
    
    Output example:
        Predicted 5.5-6.0: Actual avg 5.82 (n=45 games)
        Predicted 6.0-6.5: Actual avg 6.21 (n=123 games)
        Predicted 6.5-7.0: Actual avg 6.68 (n=87 games)
    """
    bins = {}                                       # lower edge -> list of (pred, actual)
    for p, a in zip(predictions, actuals):
        edge = floor(p * 2) / 2
        bins.setdefault(edge, []).append((p, a))

    for edge in sorted(bins):
        pairs = bins[edge]
        n = len(pairs)
        avg_pred = sum(p for p, a in pairs) / n
        avg_act = sum(a for p, a in pairs) / n

        log.info(f"Predicted {edge:.1f}-{edge + 0.5:.1f}: "
                 f"avg pred {avg_pred:.2f}, actual avg {avg_act:.2f} (n={n})")




def main():
    """
    1. Get all 2025-26 completed games (Oct 2025 - Apr 2026)
    2. For each game:
       - Predict total (using data before game date)
       - Compare to actual
    3. Print summary statistics
    """
    start, end = "2025-10-07", "2026-04-30"

    predictions, actuals = [], []

    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        games = get_historical_games(cur, start, end)
        log.info(f"Backtesting {len(games)} games, {start} to {end}")

        for game_id, home, away, game_date, actual_total in games:
            pred = predict_historical_game(cur, home, away, game_date)
            predictions.append(pred)
            actuals.append(float(actual_total))     # AVG/sums can come back as Decimal

    if not predictions:
        log.warning("No games in window")
        return

    n = len(predictions)
    mae = calculate_mae(predictions, actuals)
    rmse = calculate_rmse(predictions, actuals)
    bias = sum(p - a for p, a in zip(predictions, actuals)) / n

    baseline = calculate_mae([6.4] * n, actuals)

    log.info(f"n={n}   MAE={mae:.3f}   RMSE={rmse:.3f}   bias={bias:+.3f}")
    log.info(f"Baseline (always 6.4)   MAE={baseline:.3f}")
    log.info(f"Mean actual total={sum(actuals) / n:.3f}")
    log.info(f"corr(pred, actual)={correlation(predictions, actuals):.3f}")

    analyze_calibration(predictions, actuals)


if __name__ == "__main__":
    main()


