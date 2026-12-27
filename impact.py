"""Rate players by how their team does while they are on court.

This is regularised adjusted plus-minus (RAPM). Every stint is one equation:
the five home players minus the five away players should explain the score in
that stint. Solving them all together gives credit to a player for who he plays
with and against. Ratings start from his box-score value and move away from it
as evidence builds up.

Ratings are refreshed weekly and only ever use games already played.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.linalg import cho_factor, cho_solve

from .pbp import FIVE

RIDGE = 2500.0            # possessions of evidence needed to outweigh the starting point
FADE = 0.5 ** (1 / 50)    # older games count half as much after about 50 weeks
STRETCH = 1.6             # box-score starting points are pulled in too tightly, so widen them
UNKNOWN = -2.0            # a player with no stints yet
LIVE = 25.0               # ignore players whose old games have faded to almost nothing


class Impact:
    def __init__(self, stints: pd.DataFrame, games: pd.DataFrame):
        g = games.set_index("game_id")
        s = stints[stints.game_id.isin(g.index)].copy()
        s["date"] = s.game_id.map(g.game_date)
        s = s.sort_values("date", kind="stable")
        ids = s[FIVE].to_numpy()
        self.players = np.unique(ids)
        self.index = {int(p): i for i, p in enumerate(self.players)}
        self.who = np.searchsorted(self.players, ids)
        self.dates = s.date.to_numpy()
        self.poss = s.sec.to_numpy(float) * 100 / 2880
        home_edge = np.where(s.game_id.map(g.neutral), 0.0, 2.3)
        self.points = (s.ph - s.pa).to_numpy(float) * 100 - home_edge * self.poss
        n = len(self.players)
        self.A, self.b = np.zeros((n, n)), np.zeros(n)
        self.rating = np.zeros(n)
        self.used, self.next = 0, None
        self.sign = np.r_[np.ones(5), -np.ones(5)]
        self.pair = np.outer(self.sign, self.sign)

    def refresh(self, date: pd.Timestamp, box: dict):
        """Bring ratings up to date with everything before this date, at most once a week."""
        if self.next is not None and date < self.next:
            return
        end = int(np.searchsorted(self.dates, np.datetime64(date)))
        weeks = 1 if self.next is None else 1 + min((date - self.next).days // 7, 7)
        self.next = date + pd.Timedelta(days=7)
        if end <= self.used:
            return
        w, p, y = self.who[self.used:end], self.poss[self.used:end], self.points[self.used:end]
        self.used = end
        self.A *= FADE ** weeks
        self.b *= FADE ** weeks
        rows = np.repeat(w, 10, axis=1).ravel()
        cols = np.tile(w, (1, 10)).ravel()
        np.add.at(self.A, (rows, cols), (p[:, None] * self.pair.ravel()).ravel())
        np.add.at(self.b, w.ravel(), (y[:, None] * self.sign).ravel())

        seen = np.diag(self.A)
        live = np.flatnonzero(seen > LIVE)
        if len(live) < 60:
            return
        # Solve once for three things: the plain ratings, and how they shift with a box-score head start.
        rate = np.array([box[int(self.players[i])].rate() if int(self.players[i]) in box else 0.33 for i in live])
        left = (self.A[np.ix_(live, live)] + RIDGE * np.eye(len(live))).astype("float32")
        right = np.column_stack([self.b[live], np.full(len(live), RIDGE), RIDGE * rate]).astype("float32")
        plain, flat, slope = cho_solve(cho_factor(left, overwrite_a=True, check_finite=False), right,
                                       overwrite_b=True, check_finite=False).T.astype(float)
        solid = seen[live] > 1500
        self.rating[:] = 0
        self.rating[live] = plain
        if solid.sum() > 50:
            c1, c0 = np.polyfit(rate[solid], plain[solid], 1, w=np.sqrt(seen[live][solid]))
            self.rating[live] += STRETCH * (c0 * flat + c1 * slope)

    def strength(self, lineup: dict[int, float], players: dict) -> float:
        """Expected margin per 100 possessions against an average team."""
        ranked = sorted(((players[i].mins, i, p) for i, p in lineup.items() if p > 0 and i in players), reverse=True)
        left, total = 240.0, 0.0
        for mins, i, p in ranked:
            use = min(mins * p, left)
            total += use * (self.rating[self.index[i]] if i in self.index else UNKNOWN)
            left -= use
            if left <= 0:
                break
        return total / 48 * (240 / (240 - left) if left < 240 else 0)

    def of(self, player: int) -> float:
        return float(self.rating[self.index[player]]) if player in self.index else UNKNOWN
