"""Commands:  python -m nba today | show | injuries | backtest | update | site"""
from __future__ import annotations

import argparse
import sys
from datetime import timedelta

import pandas as pd
import requests

from . import data, injuries, market
from .data import ABBR, now_et, team_id

DISCLAIMER = "Estimates from past results, not betting advice."


def clock(ts) -> str:
    """Tip-off in the time zone of the computer you are using."""
    t = ts.to_pydatetime().astimezone()
    return f"{t:%a} {t:%I:%M %p}".replace(" 0", " ").lower().capitalize()


def pretty_date(d) -> str:
    d = pd.Timestamp(d)
    return f"{d:%a} {d.day} {d:%b %Y}"


def refresh():
    try:
        data.update()
    except requests.RequestException as e:
        print(f"  Could not refresh the data ({type(e).__name__}). Using what is already saved.")


def check_fresh(sched, games):
    gone = sched[(sched.start < pd.Timestamp.now("UTC") - timedelta(hours=8))
                 & (sched.season == sched.season.max())
                 & ~sched.status_type_name.isin(["STATUS_POSTPONED", "STATUS_CANCELED"])]
    n = (~gone.game_id.isin(games.game_id)).sum()
    if n:
        print(f"  Note: {n} recent game(s) are not in the data yet. Try again in a few hours.")


def market_text(r, line):
    """One market's view, written from the side it favours."""
    H, A = ABBR[r["home"]], ABBR[r["away"]]
    home_fav = line.p_home >= 0.5 if line.p_home is not None else line.margin > 0
    bits = [f"{H if home_fav else A}"]
    if line.p_home is not None:
        bits[0] += f" {max(line.p_home, 1 - line.p_home):.0%}"
    if line.margin:
        bits.append(f"by {abs(line.margin):g}")
    if line.total:
        bits.append(f"total {line.total:g}")
    differs = home_fav != (r["p_home"] >= 0.5)
    return f"{line.source}: {', '.join(bits)}" + ("  <- disagrees" if differs else "")


def print_game(r, when="", result=None, lines=()):
    H, A = ABBR[r["home"]], ABBR[r["away"]]
    p = r["p_home"]
    fav, other, pf = (H, A, p) if p >= 0.5 else (A, H, 1 - p)
    hi, lo = round(r["pts_home"]), round(r["pts_away"])
    if hi == lo or (hi > lo) != (p >= 0.5):         # keep near-ties in line with the pick
        mid = round(r["total"] / 2)
        hi, lo = (mid + 1, mid) if p >= 0.5 else (mid, mid + 1)
    print(f"\n{A} at {H}" + (f"  |  {when}" if when else ""))
    print(f"  Pick    {fav} {pf:.0%}   ({other} {1 - pf:.0%})")
    print(f"  Score   {H} {hi}, {A} {lo}   (total {hi + lo}, likely {r['total_lo']:.0f} to {r['total_hi']:.0f})")
    for i, line in enumerate(x for x in lines if x):
        print(f"  {'Market' if i == 0 else '':<7} {market_text(r, line)}")
    for label, get in (("Out", lambda s: s.out), ("Unsure", lambda s: [t for _, t in s.unsure]),
                       ("Back?", lambda s: s.back)):
        parts = [f"{ABBR[s.team]}: {', '.join(get(s))}" for s in (r["a"], r["h"]) if get(s)]
        if parts:
            print(f"  {label:<7} {'  |  '.join(parts)}")
    if r["best"] - r["worst"] >= 0.03:
        print(f"  Swing   {H} {r['worst']:.0%} to {r['best']:.0%}, depending on who plays")
    src = {s.source for s in (r["a"], r["h"])}
    if "ESPN" in src and "official" in src:
        print("  Note    one team has not filed with the NBA yet, so ESPN was used for it")
    if result:
        print(f"  Result  {result}")


def pick_date(sched, wanted):
    if wanted:
        return pd.Timestamp(wanted)
    soon = sched[sched.start > pd.Timestamp.now("UTC") - timedelta(hours=1)]
    if soon.empty:
        raise SystemExit("No upcoming games in the schedule.")
    return soon.game_date.min()


def fetch_report(args, date):
    today = pd.Timestamp(now_et().date())
    if args.no_injuries or (date < today and not args.report):
        return None
    rep = injuries.get_report(args.report)
    if rep is None:
        print("  No injury source could be reached. Assuming each team's last line-up.")
        return None
    for n in rep.notes:
        print(f"  {n}")
    return rep


def fetch_lines(args, date):
    if args.no_odds or date < pd.Timestamp(now_et().date()):
        return {}, {}
    books, prices, notes = market.get_lines(date)
    for n in notes:
        print(f"  {n}")
    return books, prices


def cmd_today(args):
    from .predict import Predictor
    refresh()
    sched = data.load_schedule()
    date = pick_date(sched, args.date)
    rep = fetch_report(args, date)
    books, prices = fetch_lines(args, date)
    print("  Working out ratings, about 15 seconds...")
    P = Predictor(f"{date:%Y-%m-%d}")
    check_fresh(P.sched, P.games)
    print(f"\nNBA PREDICTOR  |  {pretty_date(date)} (US date)")
    print(f"Line-ups: {rep.label if rep else 'same as each team’s last game'}")
    slate = sched[(sched.game_date == date) & (sched.status_type_name != "STATUS_POSTPONED")]
    if slate.empty:
        print("No games that day.")
    fi, fo = P.find_players(args.in_), P.find_players(args.out)
    for g in slate.itertuples():
        r = P.game(g.home_id, g.away_id, rep, fi, fo, g.neutral_site, g.season_type == 3)
        done = P.games[P.games.game_id == g.game_id]
        res = None
        if len(done):
            d = done.iloc[0]
            right = (d.pts_h > d.pts_a) == (r["p_home"] >= 0.5)
            res = f"{ABBR[g.home_id]} {d.pts_h}, {ABBR[g.away_id]} {d.pts_a}   ({'right' if right else 'wrong'})"
        print_game(r, clock(g.start), res, (books.get(g.game_id), prices.get((g.home_id, g.away_id))))
    print(f"\n{DISCLAIMER}")


def cmd_show(args):
    from .predict import Predictor
    refresh()
    home, away = team_id(args.home), team_id(args.away)
    for t, raw in ((home, args.home), (away, args.away)):
        if t is None:
            raise SystemExit(f"Unknown team {raw!r}. Try a code like TOR or a name like Raptors.")
    sched = data.load_schedule()
    pair = sched[(sched.home_id == home) & (sched.away_id == away)]
    if args.date:
        date = pd.Timestamp(args.date)
    else:
        nxt = pair[pair.start > pd.Timestamp.now("UTC") - timedelta(hours=1)]
        date = nxt.game_date.min() if len(nxt) else pd.Timestamp(now_et().date())
    g = pair[pair.game_date == date]
    rep = fetch_report(args, date)
    books, prices = fetch_lines(args, date) if len(g) else ({}, {})
    print("  Working out ratings, about 15 seconds...")
    P = Predictor(f"{date:%Y-%m-%d}")
    print(f"\nNBA PREDICTOR  |  {pretty_date(date)} (US date)" + ("" if len(g) else "  |  made-up match-up"))
    print(f"Line-ups: {rep.label if rep else 'same as each team’s last game'}")
    neutral = bool(g.neutral_site.iloc[0]) if len(g) else False
    r = P.game(home, away, rep, P.find_players(args.in_), P.find_players(args.out), neutral)
    lines = (books.get(int(g.game_id.iloc[0])), prices.get((home, away))) if len(g) else ()
    print_game(r, clock(g.start.iloc[0]) if len(g) else "", lines=lines)
    print(f"\n{DISCLAIMER}")


def cmd_injuries(args):
    rep = injuries.get_report(args.report)
    if rep is None:
        raise SystemExit("No injury source could be reached.")
    for n in rep.notes:
        print(n)
    print(f"Source: {rep.label}")
    last = None
    for e in rep.entries or rep.backup:
        if (e.date, e.team) != last:
            last = (e.date, e.team)
            print(f"\n{data.TEAMS[e.team][1]}" + (f"  ({pretty_date(e.date)})" if e.date else ""))
        print(f"  {e.status:<13}{e.name:<26}{e.reason}")
    if rep.pending:
        print("\nNot filed yet: " + ", ".join(sorted({ABBR[t] for _, t in rep.pending})))


def cmd_backtest(args):
    from . import pbp
    from .features import replay
    from .model import backtest
    extra = pbp.load()
    _, known, assumed = replay(data.load_games(), data.load_players(), None, extra)
    spread = known.game_id.map(extra[1].set_index("game_id").spread)
    newest = int(known.season.max())
    table, preds = backtest(known, assumed, range(newest - args.seasons + 1, newest + 1), spread)
    print("Each season is predicted by a model trained only on earlier seasons.\n")
    print(f"{'Season':<9}{'Line-ups used':<23}{'Games':>6}{'Winners':>9}{'Brier':>8}{'Margin':>8}{'Total':>7}{'Score':>7}")
    for r in table.itertuples():
        cells = "".join(" " * w if pd.isna(v) else f"{v:>{w}.{d}f}" for v, w, d in
                        ((r.brier, 8, 3), (r.margin_miss, 8, 1), (r.total_miss, 7, 1), (r.team_miss, 7, 1)))
        print(f"{r.season - 1}-{r.season % 100:<4}{r.lineups:<23}{r.games:>6}{r.accuracy:>9.1%}{cells}")
    print("\nBrier: 0 is perfect, 0.25 is a coin flip. The last three columns are average misses in points:"
          "\nthe winning margin, the total, and each team's own score.")
    preds.to_csv("backtest_predictions.csv", index=False)
    print("Every prediction saved to backtest_predictions.csv")


def cmd_site(args):
    from . import site
    refresh()
    site.run(args.out, args.in_, args.clear)


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(prog="nba", description="Predict NBA games.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--date", help="US date, like 2026-12-26")
        p.add_argument("--out", help='players to rule out, like "LeBron James, Luka Doncic"')
        p.add_argument("--in", dest="in_", help="players to count as playing")
        p.add_argument("--report", help="an NBA injury report PDF you saved")
        p.add_argument("--no-odds", action="store_true", help="do not load market prices")
        p.add_argument("--no-injuries", action="store_true", help="ignore injury reports")
    p = sub.add_parser("today", help="predict the next day of games")
    common(p)
    p.set_defaults(fn=cmd_today)
    p = sub.add_parser("show", help="predict one game: home team first, then away")
    p.add_argument("home")
    p.add_argument("away")
    common(p)
    p.set_defaults(fn=cmd_show)
    p = sub.add_parser("injuries", help="print the current injury list")
    p.add_argument("--report")
    p.set_defaults(fn=cmd_injuries)
    p = sub.add_parser("backtest", help="test the model on past seasons")
    p.add_argument("--seasons", type=int, default=3)
    p.set_defaults(fn=cmd_backtest)
    sub.add_parser("update", help="refresh the data").set_defaults(fn=lambda a: refresh())
    p = sub.add_parser("site", help="rebuild the website's data (GitHub runs this)")
    p.add_argument("--out", help="players just ruled out")
    p.add_argument("--in", dest="in_", help="players just cleared to play")
    p.add_argument("--clear", action="store_true", help="forget late news added earlier")
    p.set_defaults(fn=cmd_site)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
