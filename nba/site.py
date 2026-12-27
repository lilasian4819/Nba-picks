"""Everything the website shows: picks, late news, locks, results and past predictions.

GitHub runs this every 15 minutes (see .github/workflows/update.yml). Its memory is
the store folder:

  picks.json      picks made before tip-off. They freeze when the game starts.
  replays.json    games with no pick from before tip-off, worked out afterwards
  late_news.json  names typed into the Run button
  report.json     the last injury report that loaded
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from . import data, injuries, latenews
from .data import ABBR, ET, TEAMS
from .model import Ensemble

ROOT = Path(__file__).resolve().parent.parent
STORE, SITE = ROOT / "store", ROOT / "site"
OFF = ["STATUS_POSTPONED", "STATUS_CANCELED"]
GAME_LENGTH = timedelta(hours=3)
REPORT_AGE = timedelta(hours=18)                   # how long an old injury report may stand in


# ---------------------------------------------------------------- small helpers

def stamp(t) -> str:
    return pd.Timestamp(t).tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")


def load(name, default):
    f = STORE / name
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else default


def save(name, obj):
    """One item per line, so each change is easy to see in the repository's history."""
    STORE.mkdir(exist_ok=True)

    def row(x):
        return json.dumps(x, ensure_ascii=False, separators=(",", ":"))
    if isinstance(obj, dict):
        text = "{\n" + ",\n".join(f"{json.dumps(str(k))}:{row(v)}" for k, v in obj.items()) + "\n}\n"
    else:
        text = "[\n" + ",\n".join(row(v) for v in obj) + "\n]\n"
    (STORE / name).write_text(text, encoding="utf-8")


def whole_score(r) -> tuple[int, int]:
    """Predicted score in whole points, never a tie and never against the pick."""
    h, a = round(r["pts_home"]), round(r["pts_away"])
    if h == a or (h > a) != (r["p_home"] >= 0.5):
        mid = round(r["total"] / 2)
        h, a = (mid + 1, mid) if r["p_home"] >= 0.5 else (mid, mid + 1)
    return h, a


# ---------------------------------------------------------------- injury report

def pack(rep) -> dict:
    return {"stamp": stamp(rep.stamp) if rep.stamp else None, "url": rep.url,
            "filed": sorted([d, t] for d, t in rep.filed), "pending": sorted([d, t] for d, t in rep.pending),
            "entries": [[e.date, e.team, e.name, e.status, e.reason] for e in rep.entries]}


def unpack(d) -> injuries.Report:
    return injuries.Report("official NBA report", [injuries.Entry(t, n, s, r, day) for day, t, n, s, r in d["entries"]],
                           {tuple(x) for x in d["pending"]}, {tuple(x) for x in d["filed"]},
                           stamp=pd.Timestamp(d["stamp"]).to_pydatetime() if d["stamp"] else None, url=d["url"])


def newest_report(now):
    """The NBA's report, or the last one that loaded, or nothing. Also says if something went wrong."""
    try:
        rep = injuries.official(now.astimezone(ET))
        why = "could not be downloaded"
    except Exception as e:                          # a new layout or a damaged file must not stop the site
        rep, why = None, f"could not be read ({type(e).__name__}: {e})"
    if rep:
        save("report.json", pack(rep))
        return rep, None
    old = load("report.json", None)
    print(f"  The NBA's injury report {why}.")
    if old and old["stamp"] and now - pd.Timestamp(old["stamp"]) < REPORT_AGE:
        return unpack(old), "old"
    return None, "none"


# ---------------------------------------------------------------- the picks

def days_to_show(sched, now) -> list:
    """The day being played, or the next one, plus the day after it."""
    left = sched[~sched.status_type_name.isin(OFF) & (sched.start > pd.Timestamp(now - GAME_LENGTH))]
    days = sorted(left.game_date.unique())
    return [d for d in days[:2] if d - days[0] <= pd.Timedelta(days=1)]


def make_pick(P, g, rep, news, now) -> dict:
    P.date = g.game_date
    typed = {n["id"]: n for n in news if n["game"] == g.game_id and not n["over"]}
    r = P.game(g.home_id, g.away_id, rep, {i for i, n in typed.items() if n["says"] == "in"},
               {i for i, n in typed.items() if n["says"] == "out"}, g.neutral_site, g.season_type == 3)
    h, a = whole_score(r)

    def side(s):
        return {"out": s.out, "unsure": [t.rsplit(" (", 1)[0] for _, t in s.unsure],
                "status": [t.rsplit(" (", 1)[1][:-1] for _, t in s.unsure],
                "back": s.back, "filed": s.source == "official"}
    return {"season": int(g.season), "date": f"{g.game_date:%Y-%m-%d}", "start": stamp(g.start),
            "home": int(g.home_id), "away": int(g.away_id), "p": round(r["p_home"], 4),
            "hs": h, "as": a, "lo": round(r["total_lo"]), "hi": round(r["total_hi"]),
            "worst": round(r["worst"], 3), "best": round(r["best"], 3), "h": side(r["h"]), "a": side(r["a"]),
            "typed": {n["name"]: n["says"] for n in typed.values()}, "made": stamp(now), "fh": None, "fa": None}


def replays(P, sched, season, have) -> dict:
    """Games without a pick from before tip-off, predicted by a model that never saw this season."""
    k = P.known
    new = k[(k.season == season) & ~k.game_id.isin(have)]
    if new.empty:
        return {}
    guess = Ensemble().fit(k[k.season < season]).predict(new)
    start = sched.set_index("game_id").start
    out = {}
    for g, r in zip(new.itertuples(), guess.to_dict("records")):
        h, a = whole_score(r)
        out[str(g.game_id)] = {"season": season, "start": stamp(start[g.game_id]), "home": int(g.home),
                               "away": int(g.away), "p": round(r["p_home"], 4), "hs": h, "as": a,
                               "fh": int(g.pts_h), "fa": int(g.pts_a)}
    return out


# ---------------------------------------------------------------- one full update

def build(now: datetime, out=None, back=None, clear=False, report=None) -> tuple[list[str], list[str]]:
    """Refresh the store and write the page's data. Returns what changed and any problems."""
    from .predict import Predictor
    sched = data.load_schedule()
    picks, old = load("picks.json", {}), load("replays.json", {})
    news = [] if clear else [n for n in load("late_news.json", [])
                             if pd.Timestamp(n["start"]) > now - timedelta(days=3)]
    rep, trouble = (report, None) if report else newest_report(now)

    days = days_to_show(sched, now)
    slate = sched[sched.game_date.isin(days) & ~sched.status_type_name.isin(OFF)] if days else sched.head(0)
    last = days[-1] if days else pd.Timestamp(now.astimezone(ET).date())
    P = Predictor(f"{last:%Y-%m-%d}")
    season = int(slate.season.max()) if len(slate) else int(P.games.season.max())

    # Late news. A player on a team's injury list belongs to that team, even if he was just traded.
    listed = P._everyone(rep, season)
    official = {i: e.status for i, e in listed.items()}
    pool = {i: (p.name, p.team) for i, p in P.eng.players.items() if p.season == season and p.team}
    pool.update({i: (P.eng.players[i].name, e.team) for i, e in listed.items()})
    ahead = slate[slate.start > pd.Timestamp(now)].sort_values("start", ascending=False)
    upcoming = {t: {"id": int(g.game_id), "start": stamp(g.start)}
                for g in ahead.itertuples() for t in (int(g.home_id), int(g.away_id))}
    started = {n["game"] for n in news if pd.Timestamp(n["start"]) <= now}
    news = latenews.catch_up(news, official, started)
    news, changes, problems = latenews.add(news, out, back, pool, upcoming, official, stamp(now))

    # Picks for games that have not started. Everything else in the store stays exactly as it was.
    fresh = 0
    for g in slate.itertuples():
        if g.start <= pd.Timestamp(now):
            continue
        new, was = make_pick(P, g, rep, news, now), picks.get(str(g.game_id))
        if was and f"{new['p']:.0%}" != f"{was['p']:.0%}":
            changes.append(f"{TEAMS[new['away']][1]} at {TEAMS[new['home']][1]}: home win "
                           f"{was['p']:.0%} to {new['p']:.0%}")
        if was and {**new, "made": 0} == {**was, "made": 0}:
            new = was                                   # nothing moved, so keep the original time
        fresh += was is None
        picks[str(g.game_id)] = new
    if fresh:
        changes.append(f"First picks for {fresh} game{'s' * (fresh > 1)}")
    called_off = set(sched[sched.status_type_name.isin(OFF)].game_id.astype(str))
    picks = {k: v for k, v in picks.items() if v["fh"] is not None or k not in called_off}

    # Final scores, then anything the site missed.
    final = P.games.set_index("game_id")
    for k, v in picks.items():
        if v["fh"] is None and int(k) in final.index:
            v["fh"], v["fa"] = int(final.pts_h[int(k)]), int(final.pts_a[int(k)])
    old = {k: v for k, v in old.items() if v["season"] == season and k not in picks}
    old.update(replays(P, sched, season, {int(k) for k in (*picks, *old)}))

    save("picks.json", dict(sorted(picks.items(), key=lambda x: (x[1]["start"], x[0]))))
    save("replays.json", dict(sorted(old.items(), key=lambda x: (x[1]["start"], x[0]))))
    save("late_news.json", news)
    publish(now, season, slate, picks, old, news, rep, trouble, P)
    return changes, problems


def publish(now, season, slate, picks, old, news, rep, trouble, P):
    """Write the one file the page reads."""
    showing = {str(i) for i in slate.game_id}
    coming = [{"id": k, **picks[k]} if k in picks else
              {"id": k, "date": f"{g.game_date:%Y-%m-%d}", "start": stamp(g.start), "home": int(g.home_id),
               "away": int(g.away_id), "p": None}
              for g in slate.itertuples() for k in [str(g.game_id)]]
    keep = ("start", "home", "away", "p", "hs", "as", "fh", "fa")
    past = [{"id": k, "live": 1, **{c: v[c] for c in keep}} for k, v in picks.items()
            if v["season"] == season and (v["fh"] is not None or k not in showing)]
    past += [{"id": k, "live": 0, **{c: v[c] for c in keep}} for k, v in old.items()]
    done = {x["id"] for x in past if x["fh"] is not None}

    g = P.games[P.games.season == season]
    line = P.spread.reindex(g.game_id).to_numpy()
    real = pd.notna(line) & (line != 0)
    books = {"games": int(real.sum()), "right": int((((line > 0) == (g.pts_h > g.pts_a).to_numpy()) & real).sum())}

    out = {
        "checked": stamp(now), "season": f"{season - 1}-{season % 100:02d}",
        "repo": os.environ.get("GITHUB_REPOSITORY"),
        "report": {"time": stamp(rep.stamp) if rep and rep.stamp else None, "url": rep.url if rep else None,
                   "trouble": trouble},
        "news": [{k: n[k] for k in ("name", "team", "says", "added", "over")} for n in news if str(n["game"]) in showing],
        "teams": {k: [ABBR[k], v[1]] for k, v in TEAMS.items()},
        "next": [x for x in coming if x["id"] not in done],
        "past": sorted(past, key=lambda x: (x["start"], x["id"]), reverse=True), "books": books,
    }
    SITE.mkdir(exist_ok=True)
    (SITE / "data.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def run(out=None, back=None, clear=False) -> None:
    changes, problems = build(datetime.now(timezone.utc), out, back, clear)
    lines = ["### What changed", *(f"- {c}" for c in changes or ["Nothing this time"])]
    if problems:
        lines += ["", "### Needs another look", *(f"- {p}" for p in problems)]
    print("\n".join(lines))
    # On GitHub, show the same notes on the run's page and pass problems to the last step.
    for var, text in (("GITHUB_STEP_SUMMARY", "\n".join(lines) + "\n"),
                      ("GITHUB_OUTPUT", f"problems={' '.join(' '.join(problems).split())}\n")):
        if os.environ.get(var):
            with open(os.environ[var], "a", encoding="utf-8") as f:
                f.write(text)
