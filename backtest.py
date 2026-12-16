"""
Walk-forward backtest for lottery_pdf_mailer.py

For every past draw, it hides that draw and everything after it, asks your
real scoring code for a prediction, and counts the matches. The comparison is
a "dumb" ticket: a randomly chosen earlier result from the same game.

Run from the repo root (needs lottery_history/):   python backtest.py
"""
import glob
import math
import os
import random

import pandas as pd

import lottery_pdf_mailer as lp

WARMUP = 60          # draws of history needed before the first prediction
RANDOM_TICKETS = 200  # dumb tickets averaged per draw


def load_games(data_dir=lp.DATA_DIR):
    names = {f"nlb_{slug}.csv": n for n, slug in lp.NLB_GAMES.items()}
    names.update({f"dlb_{n.lower().replace(' ', '-')}.csv": n for n in lp.DLB_GAMES})
    games = {}
    for path in sorted(glob.glob(os.path.join(data_dir, "*.csv"))):
        name = names.get(os.path.basename(path))
        if name:
            df = pd.read_csv(path, dtype=str, keep_default_na=False)
            games[name] = df.sort_values("date").reset_index(drop=True)
    return games


def split_numbers(text):
    return [n.strip() for n in str(text).split(",") if n.strip()]


def count_matches(name, pick, actual, positional):
    """pick and actual are in stored order; the super number only matches the super number."""
    if name in lp.SUPER_NUMBER:
        pos = lp.SUPER_NUMBER[name][0]
        main_hits = set(pick[:pos] + pick[pos + 1:]) & set(actual[:pos] + actual[pos + 1:])
        return len(main_hits) + (pick[pos] == actual[pos])
    if positional:
        return sum(a == b for a, b in zip(pick, actual))
    return len(set(pick) & set(actual))


def backtest_game(name, df, rng):
    count, positional, _ = lp.GAME_SCHEMAS[name]
    width = 1 if positional else 2
    days = pd.to_datetime(df["date"]).dt.day_name()
    results = [[n.zfill(width) for n in split_numbers(x)] for x in df["numbers"]]
    model, dumb, full_hits = [], [], 0

    for i in range(WARMUP, len(df)):
        past = df.iloc[:i]
        same_day = past[days.iloc[:i] == days.iloc[i]]
        stats = lp.compute_stats_for_subset(same_day, past, name, False)
        pick = list(stats["picks"])
        if name in lp.SUPER_NUMBER:
            pick.insert(lp.SUPER_NUMBER[name][0], stats["super_pick"])
        hits = count_matches(name, pick, results[i], positional)
        model.append(hits)
        full_hits += hits == count
        dumb.append(sum(count_matches(name, results[rng.randrange(i)], results[i], positional)
                        for _ in range(RANDOM_TICKETS)) / RANDOM_TICKETS)

    n = len(model)
    if n < 2:
        return None
    diffs = [m - d for m, d in zip(model, dumb)]
    mean = sum(diffs) / n
    sd = math.sqrt(sum((d - mean) ** 2 for d in diffs) / (n - 1))
    z = mean / (sd / math.sqrt(n)) if sd else 0.0
    return n, sum(model) / n, sum(dumb) / n, z, full_hits


def data_checks(games):
    print("\nDATA CHECKS")
    for name in lp.GAME_SCHEMAS:
        if name not in games or games[name].empty:
            print(f"  MISSING: no data at all for {name}")
    for small, big in [("Jaya Sampatha", "Supiri Dhana Sampatha"),
                       ("Ada Sampatha", "Mahajana Sampatha")]:
        if small not in games or big not in games:
            continue
        both = games[small].merge(games[big], on="date", suffixes=("_s", "_b"))
        if both.empty:
            continue
        same = sum(split_numbers(s)[-4:] == split_numbers(b)[-4:]
                   for s, b in zip(both["numbers_s"], both["numbers_b"]))
        print(f"  {small} ends in the same 4 digits as {big}: {same} of {len(both)} days")


def main(games=None, seed=1):
    games = games if games is not None else load_games()
    if not games:
        raise SystemExit(f"No CSVs found in {lp.DATA_DIR}/ - run this from the repo root.")
    rng = random.Random(seed)
    print(f"{'Game':<23}{'Draws':>6}{'Model':>8}{'Random':>8}{'z':>7}{'Full wins':>11}")
    zs = []
    for name, df in games.items():
        res = backtest_game(name, df, rng)
        if res is None:
            print(f"{name:<23}  not enough history")
            continue
        n, m, d, z, full = res
        zs.append(z)
        print(f"{name:<23}{n:>6}{m:>8.3f}{d:>8.3f}{z:>7.2f}{full:>11}")
    print("\nModel / Random = average numbers matched per draw.")
    print("z between -2 and +2 means no real difference. With this many games, "
          "one landing just outside that range is normal luck.")
    data_checks(games)
    return zs


if __name__ == "__main__":
    main()
