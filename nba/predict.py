"""Combine ratings, line-ups and the ensemble into predictions."""
from __future__ import annotations

import copy
from dataclasses import dataclass, field

import pandas as pd

from . import data, injuries, pbp
from .features import replay
from .model import Ensemble

ROTATION = 15          # minutes a night that make someone a regular


@dataclass
class Side:
    team: int
    lineup: dict[int, float]
    source: str
    out: list[str] = field(default_factory=list)
    unsure: list[tuple[int, str]] = field(default_factory=list)
    back: list[str] = field(default_factory=list)


class Predictor:
    """Everything known before a given US date."""

    def __init__(self, date: str):
        self.date = pd.Timestamp(date)
        self.sched = data.load_schedule()
        self.games = data.load_games()
        extra = pbp.load()
        self.spread = extra[1].set_index("game_id").spread      # bookmakers' lines for past games
        self.eng, self.known, _ = replay(self.games, data.load_players(), self.date, extra)
        self.model = Ensemble().fit(self.known)

    # -------------------------------------------------------- line-ups
    def side(self, team: int, season: int, report, force_in=(), force_out=()) -> Side:
        P, recent = self.eng.players, self.eng.teams[team].recent
        last = set(recent[-1]) if recent else set()
        entries, source = report.for_team(team, f"{self.date:%Y-%m-%d}") if report else ([], "none")
        listed, _ = injuries.match_players(entries, P, season)
        # Someone on another team's list has been traded, even if the box scores do not show it yet.
        moved = {pid for pid, e in self._everyone(report, season).items() if e.team != team}
        s = Side(team, {}, source)
        for pid, p in P.items():
            if pid not in listed and (pid in moved or p.team != team or p.season != season):
                continue
            regular = p.mins >= ROTATION
            days = (self.date - p.last).days if p.last is not None else 999
            if pid in force_out:
                chance = 0.0
            elif pid in force_in:
                chance = 1.0
            elif pid in listed:
                chance = injuries.CHANCE[listed[pid].status]
            elif pid in last:
                chance = 1.0
            elif source != "none" and regular and days <= 30:
                chance = 1.0                       # missed the last game, but is not on the list now
                s.back.append(p.name)
            else:
                chance = 0.0
            s.lineup[pid] = chance
            if chance == 0 and regular and (pid in listed or pid in force_out or pid in last):
                s.out.append(p.name)
            elif 0 < chance < 1 and regular:
                s.unsure.append((pid, f"{p.name} ({listed[pid].status})"))
        value = {p.name: p.value() for p in P.values()}
        s.out.sort(key=lambda n: -value.get(n, 0))
        return s

    def _everyone(self, report, season) -> dict:
        if report is None:
            return {}
        if getattr(self, "_seen", None) is not report:
            self._seen = report
            self._all = injuries.match_players(report.backup + report.entries, self.eng.players, season)[0]
        return self._all

    # -------------------------------------------------------- one game
    def _row(self, home, away, season, neutral, playoffs, lh, la):
        # Count scheduled games not in the data yet, so tired legs are not missed.
        saved = {}
        for t in (home, away):
            team = self.eng.teams[t]
            saved[t] = copy.copy(team.dates)
            s = self.sched
            due = s[((s.home_id == t) | (s.away_id == t)) & (s.game_date < self.date)
                    & (s.season == season) & ~s.status_type_name.isin(["STATUS_POSTPONED", "STATUS_CANCELED"])]
            newest = team.dates[-1] if team.dates and team.season == season else pd.Timestamp(0)
            team.dates.extend(d for d in due.game_date if d > newest)
        f = self.eng.pregame(home, away, self.date, season, neutral, playoffs, lh, la)
        for t, d in saved.items():
            self.eng.teams[t].dates = d
        return f

    def game(self, home: int, away: int, report=None, force_in=(), force_out=(),
             neutral=False, playoffs=False) -> dict:
        season = self.date.year + (self.date.month >= 9)
        h = self.side(home, season, report, force_in, force_out)
        a = self.side(away, season, report, force_in, force_out)

        def tweak(side, chance):                   # all of this team's doubts in, or all out
            return {**side.lineup, **{pid: chance for pid, _ in side.unsure}}
        cases = [(h.lineup, a.lineup)]
        if h.unsure or a.unsure:
            cases += [(tweak(h, 1.0), tweak(a, 0.0)), (tweak(h, 0.0), tweak(a, 1.0))]
        rows = pd.DataFrame([self._row(home, away, season, neutral, playoffs, *c) for c in cases])
        p = self.model.predict(rows)
        out = p.iloc[0].to_dict()
        out.update(home=home, away=away, h=h, a=a,
                   best=float(p.p_home.max()), worst=float(p.p_home.min()))
        return out

    def find_players(self, names: str | None) -> set[int]:
        """Turn 'LeBron James, Luka Doncic' into player ids."""
        ids = set()
        for n in filter(None, (x.strip() for x in (names or "").split(","))):
            key = data.norm_name(n)
            hits = [i for i, p in self.eng.players.items() if data.norm_name(p.name) == key]
            if not hits:                           # allow a surname on its own if it is unambiguous
                newest = max(p.season or 0 for p in self.eng.players.values())
                hits = [i for i, p in self.eng.players.items()
                        if p.season == newest and data.norm_name(p.name).split(" ", 1)[-1] == key]
            if not hits:
                raise SystemExit(f"Could not find a player called {n!r}.")
            if len(hits) > 1:
                hits.sort(key=lambda i: self.eng.players[i].last, reverse=True)
                if data.norm_name(self.eng.players[hits[0]].name) != key:
                    raise SystemExit(f"More than one player matches {n!r}. Use the full name.")
            ids.add(hits[0])
        return ids
