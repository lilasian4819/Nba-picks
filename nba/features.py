"""Turn past games into pre-game features.

The Engine walks through every game in date order. For each one it first writes
down what was known BEFORE tip-off, and only then learns from the result, so
nothing from a game can leak into its own prediction.
"""
from __future__ import annotations

from collections import deque

import pandas as pd

from .impact import Impact

# How fast ratings react. Chosen on seasons up to 2024-25, never on the test seasons.
K_RATING = 0.055      # offence / defence update per game
K_PACE = 0.06
CARRY = 0.72          # share of a team's rating kept over the summer
KAL_R = 180.0         # game-to-game noise in the final margin (variance)
QUAL_R = 140.0        # the same for the shot-quality margin, which is less noisy
KAL_Q = 0.25          # how much a team's true strength can drift per game
KAL_NEW = 10.0        # extra uncertainty at the start of a season
REPLACEMENT = 0.23    # game score per minute from an easily replaced player
SLOTS = 8.0           # rotation size used to add up player strength
STR_K = 0.10          # how fast "usual strength" follows recent line-ups

FEATURES = ["net_diff", "exp_margin", "kalman_diff", "quality_diff", "impact_diff", "strength_diff", "avail_diff",
            "efg_diff", "tov_diff", "orb_diff", "rest_diff", "home_b2b", "away_b2b",
            "load_diff", "neutral", "playoffs", "early"]
TOTAL_FEATURES = ["exp_total", "pace", "off_sum", "def_sum", "strength_sum", "avail_sum",
                  "home_b2b", "away_b2b", "playoffs", "early", "neutral", "league_ppp"]


class Team:
    def __init__(self):
        self.off = self.dfn = self.pace = 0.0      # per 100 possessions, relative to league
        self.kal, self.kal_var = 0.0, 40.0
        self.qual, self.qual_var = 0.0, 40.0       # same idea, but judged on shot quality
        self.efg = self.tov = self.orb = 0.0       # own minus allowed, smoothed
        self.strength = None                       # player strength usually on the floor
        self.season, self.games = None, 0
        self.dates = deque(maxlen=8)
        self.recent = deque(maxlen=3)              # who played in the last three games


class Player:
    __slots__ = ("name", "team", "season", "last", "mins", "w_min", "w_gs", "games")

    def __init__(self, name):
        self.name, self.team, self.season, self.last = name, None, None, None
        self.mins = 8.0                # expected minutes when he plays
        self.w_min, self.w_gs = 0.0, 0.0
        self.games = 0

    def rate(self) -> float:
        """Game score per minute, pulled towards average for small samples."""
        return (self.w_gs + 0.33 * 250) / (self.w_min + 250)

    def value(self) -> float:
        """Expected contribution above replacement, in game-score points."""
        return (self.rate() - REPLACEMENT) * self.mins


class Engine:
    def __init__(self, impact=None):
        self.impact = impact                       # on-court ratings, see impact.py
        self.teams: dict[int, Team] = {i: Team() for i in range(1, 31)}
        self.players: dict[int, Player] = {}
        self.ppp, self.lg_pace, self.hca = 104.0, 94.0, 2.6

    # ------------------------------------------------------------ helpers
    def _start_season(self, t: Team, season: int):
        if t.season == season:
            return
        if t.season is not None:
            for k in ("off", "dfn", "pace", "efg", "tov", "orb", "kal", "qual"):
                setattr(t, k, getattr(t, k) * CARRY)
            t.kal_var += KAL_NEW
            t.qual_var += KAL_NEW
        t.season, t.games = season, 0
        t.dates.clear()

    def strength(self, lineup: dict[int, float]) -> float:
        """Add up player value over a rotation of eight.

        lineup maps player id to the chance he plays (1 = in, 0 = out). If a
        regular is out, the next man up takes his slot.
        """
        room, total = SLOTS, 0.0
        ranked = sorted(((self.players[i], p) for i, p in lineup.items() if i in self.players and p > 0),
                        key=lambda x: -x[0].mins)
        for pl, p in ranked:
            use = min(p, room)
            total += use * pl.value()
            room -= use
            if room <= 0:
                break
        return total

    def last_lineup(self, team: int) -> dict[int, float]:
        r = self.teams[team].recent
        return {i: 1.0 for i in r[-1]} if r else {}

    # ------------------------------------------------------------ before the game
    def pregame(self, home, away, date, season, neutral, playoffs, line_h, line_a) -> dict:
        h, a = self.teams[home], self.teams[away]
        self._start_season(h, season)
        self._start_season(a, season)

        def rest(t):
            return min((date - t.dates[-1]).days, 5) if t.dates else 5

        def load(t):                       # games in the previous six days
            return sum(1 for d in t.dates if 0 < (date - d).days <= 6)

        rh, ra = rest(h), rest(a)
        sh, sa = self.strength(line_h), self.strength(line_a)
        bh = h.strength if h.strength is not None else sh
        ba = a.strength if a.strength is not None else sa
        pace = self.lg_pace + h.pace + a.pace
        net = (h.off + h.dfn) - (a.off + a.dfn)
        return {
            "net_diff": net, "exp_margin": net * pace / 100, "kalman_diff": h.kal - a.kal,
            "quality_diff": h.qual - a.qual,
            "impact_diff": (self.impact.strength(line_h, self.players) - self.impact.strength(line_a, self.players)
                            if self.impact else 0.0),
            "strength_diff": sh - sa, "avail_diff": (sh - bh) - (sa - ba),
            "efg_diff": h.efg - a.efg, "tov_diff": h.tov - a.tov, "orb_diff": h.orb - a.orb,
            "rest_diff": rh - ra, "home_b2b": int(rh == 1), "away_b2b": int(ra == 1),
            "load_diff": load(h) - load(a), "neutral": int(neutral), "playoffs": int(playoffs),
            "early": 1 / (1 + min(h.games, a.games)),
            "exp_total": pace * (2 * self.ppp + h.off + a.off - h.dfn - a.dfn) / 100,
            "pace": pace, "off_sum": h.off + a.off, "def_sum": h.dfn + a.dfn,
            "strength_sum": sh + sa, "avail_sum": (sh - bh) + (sa - ba), "league_ppp": self.ppp,
        }

    # ------------------------------------------------------------ after the game
    def learn(self, g, box_h, box_a, quality=None):
        h, a = self.teams[g.home], self.teams[g.away]
        hca = 0.0 if g.neutral else self.hca
        mins = sum(b[1] for b in box_h) / 5
        mins = mins if mins > 40 else 48.0
        poss = max(60.0, 0.5 * ((g.fga_h + 0.44 * g.fta_h - g.orb_h + g.tov_h)
                                + (g.fga_a + 0.44 * g.fta_a - g.orb_a + g.tov_a)))
        eff_h, eff_a = 100 * g.pts_h / poss, 100 * g.pts_a / poss

        def clip(x, m=30.0):
            return max(-m, min(m, x))

        k = max(K_RATING, 0.5 / (h.games + 5))
        k2 = max(K_RATING, 0.5 / (a.games + 5))
        err_h = clip(eff_h - (self.ppp + h.off - a.dfn + hca / 2))
        err_a = clip(eff_a - (self.ppp + a.off - h.dfn - hca / 2))
        h.off += k * err_h
        a.dfn -= k2 * err_h
        a.off += k2 * err_a
        h.dfn -= k * err_a

        pace48 = poss * 48 / mins
        e = clip(pace48 - (self.lg_pace + h.pace + a.pace), 15)
        h.pace += K_PACE * e
        a.pace += K_PACE * e
        self.ppp += 0.004 * ((eff_h + eff_a) / 2 - self.ppp)
        self.lg_pace += 0.004 * (pace48 - self.lg_pace)

        # Kalman filter on the final margin: big surprises move uncertain teams more.
        surprise = (g.pts_h - g.pts_a) - (h.kal - a.kal + hca)
        s = h.kal_var + a.kal_var + KAL_R
        gh, ga = h.kal_var / s, a.kal_var / s
        h.kal += gh * surprise
        a.kal -= ga * surprise
        h.kal_var = h.kal_var * (1 - gh) + KAL_Q
        a.kal_var = a.kal_var * (1 - ga) + KAL_Q
        if not g.neutral:
            self.hca += 0.0015 * surprise

        # The same filter on the margin the teams' shots deserved, with garbage time left out.
        q = quality if quality is not None else g.pts_h - g.pts_a
        gap = q - (h.qual - a.qual + hca)
        s = h.qual_var + a.qual_var + QUAL_R
        gh, ga = h.qual_var / s, a.qual_var / s
        h.qual += gh * gap
        a.qual -= ga * gap
        h.qual_var = h.qual_var * (1 - gh) + KAL_Q
        a.qual_var = a.qual_var * (1 - ga) + KAL_Q

        def efg(m, m3, att):
            return 100 * (m + 0.5 * m3) / max(att, 1)
        d_efg = efg(g.fgm_h, g.fg3m_h, g.fga_h) - efg(g.fgm_a, g.fg3m_a, g.fga_a)
        d_tov = 100 * (g.tov_a - g.tov_h) / poss
        d_orb = 100 * (g.orb_h / max(g.orb_h + g.drb_a, 1) - g.orb_a / max(g.orb_a + g.drb_h, 1))
        for t, sign in ((h, 1), (a, -1)):
            t.efg += 0.06 * (sign * d_efg - t.efg)
            t.tov += 0.06 * (sign * d_tov - t.tov)
            t.orb += 0.06 * (sign * d_orb - t.orb)

        for tid, t, box in ((g.home, h, box_h), (g.away, a, box_a)):
            now = self.strength({b[0]: 1.0 for b in box})
            t.strength = now if t.strength is None else t.strength + STR_K * (now - t.strength)
            t.games += 1
            t.dates.append(g.game_date)
            t.recent.append([b[0] for b in box])
            for pid, m, gs, _ in box:
                p = self.players[pid]
                if p.season != g.season:
                    p.w_min *= 0.6
                    p.w_gs *= 0.6
                    p.games = 0
                p.mins += (0.15 if p.games >= 4 else 0.30) * (m - p.mins)
                p.w_min = 0.985 * p.w_min + m
                p.w_gs = 0.985 * p.w_gs + gs
                p.team, p.season, p.last = tid, g.season, g.game_date
                p.games += 1


def replay(games: pd.DataFrame, players: pd.DataFrame, before=None, extra=None):
    """Run history through the engine.

    Returns the engine plus two feature tables: one that knows who actually
    played, and one that only assumes each team's previous line-up. extra is
    what pbp.load() returns.
    """
    if before is not None:
        games = games[games.game_date < pd.Timestamp(before)]
    box: dict[tuple[int, int], list] = {}
    for gid, tid, pid, name, m, gs in players[
            ["game_id", "team_id", "athlete_id", "athlete_display_name", "minutes", "gmsc"]
            ].itertuples(index=False, name=None):
        box.setdefault((gid, tid), []).append((pid, m, gs, name))

    impact, quality = None, {}
    if extra is not None:
        stints, summary, _ = extra
        impact = Impact(stints, games)
        quality = dict(zip(summary.game_id, summary.real_margin - summary.luck))
    eng, known, assumed = Engine(impact), [], []
    for g in games.itertuples(index=False):
        if impact:
            impact.refresh(g.game_date, eng.players)
        bh, ba = box.get((g.game_id, g.home), []), box.get((g.game_id, g.away), [])
        for b in (*bh, *ba):
            if b[0] not in eng.players:
                eng.players[b[0]] = Player(b[3])
        common = (g.home, g.away, g.game_date, g.season, g.neutral, g.season_type == 3)
        prev_h, prev_a = eng.last_lineup(g.home), eng.last_lineup(g.away)
        assumed.append(eng.pregame(*common, prev_h, prev_a))
        known.append(eng.pregame(*common, {b[0]: 1.0 for b in bh} or prev_h,
                                 {b[0]: 1.0 for b in ba} or prev_a))
        eng.learn(g, bh, ba, quality.get(g.game_id))
    if impact and before is not None:
        impact.next = None                          # make sure the newest games are in
        impact.refresh(pd.Timestamp(before), eng.players)

    meta = games[["game_id", "season", "season_type", "game_date", "home", "away",
                  "pts_h", "pts_a", "neutral"]].reset_index(drop=True)
    meta["margin"] = meta.pts_h - meta.pts_a
    meta["total"] = meta.pts_h + meta.pts_a
    return eng, pd.concat([meta, pd.DataFrame(known).drop(columns="neutral")], axis=1), \
        pd.concat([meta, pd.DataFrame(assumed).drop(columns="neutral")], axis=1)
