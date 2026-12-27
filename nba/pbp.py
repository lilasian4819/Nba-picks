"""Boil play-by-play down to what the model needs.

For every game this works out:
  * stints: who was on court, for how long, and the score while they were there
  * shot luck: points scored above or below what those shots usually bring
  * the margin with garbage time left out
  * the bookmakers' spread, kept only as a yardstick for testing

Past seasons are already boiled down in the history folder, so only the current
season's play-by-play has to be downloaded.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from . import data

HISTORY = Path(__file__).resolve().parent / "history"
FIRST = 2016                      # first season with usable play-by-play
COLS = ["game_id", "order_index", "period_number", "clock_minutes", "clock_seconds", "home_score",
        "away_score", "home_team_id", "away_team_id", "team_id", "is_substitution", "sub_in_player_id",
        "sub_out_player_id", "is_field_goal", "is_made_shot", "shot_distance", "shot_family", "text",
        "score_value", "is_garbage_time", "home_team_spread", "game_spread_available"]
FIVE = [f"{side}{i}" for side in "ha" for i in range(1, 6)]


def packed_until() -> int:
    """Newest season already boiled down in the history folder."""
    return int(pd.read_parquet(HISTORY / "makes.parquet", columns=["season"]).season.max())


def _shots(d: pd.DataFrame) -> pd.DataFrame:
    f = d[d.is_field_goal.eq(True)]
    text = f.text.fillna("").str.lower()
    three = text.str.contains("three point") | (f.shot_distance >= 24) | (f.score_value == 3)
    return pd.DataFrame({
        "game_id": f.game_id, "home": f.team_id == f.home_team_id, "three": three.astype(int),
        "dist": f.shot_distance.clip(0, 32).round().fillna(15).astype(int),
        "family": f.shot_family.fillna("other").astype(str), "made": f.is_made_shot.eq(True).astype(int),
        "garbage": f.is_garbage_time.eq(True),
    })


def _luck(shots: pd.DataFrame, makes: pd.DataFrame) -> pd.Series:
    """Home minus away points from shots falling more or less often than usual."""
    by_kind = makes.groupby(["three", "dist", "family"])[["made", "tries"]].sum()
    by_dist = makes.groupby(["three", "dist"])[["made", "tries"]].sum()
    s = shots[~shots.garbage]
    k = by_kind.reindex(pd.MultiIndex.from_frame(s[["three", "dist", "family"]])).fillna(0).to_numpy()
    b = by_dist.reindex(pd.MultiIndex.from_frame(s[["three", "dist"]])).to_numpy()
    base = np.divide(b[:, 0], b[:, 1], out=np.full(len(b), 0.36), where=b[:, 1] > 0)
    usual = (k[:, 0] + 50 * base) / (k[:, 1] + 50)            # rare shot types lean on the distance average
    extra = (s.made.to_numpy() - usual) * np.where(s.three == 1, 3, 2) * np.where(s.home, 1, -1)
    return pd.Series(extra).groupby(s.game_id.to_numpy()).sum()


def _stints(d: pd.DataFrame, starters: dict) -> pd.DataFrame:
    rows = []
    for gid, x in d.groupby("game_id", sort=False):
        h, a = int(x.home_team_id.iat[0]), int(x.away_team_id.iat[0])
        on = {h: set(starters.get((gid, h), ())), a: set(starters.get((gid, a), ()))}
        if len(on[h]) != 5 or len(on[a]) != 5:
            continue
        el, hs, as_ = x.elapsed.to_numpy(), x.home_score.to_numpy(), x.away_score.to_numpy()
        ins, outs, tm = x.sub_in_player_id.to_numpy(), x.sub_out_player_id.to_numpy(), x.team_id.to_numpy()
        t0, h0, a0 = 0.0, 0, 0

        def close(t1, h1, a1):
            if t1 > t0 and len(on[h]) == 5 and len(on[a]) == 5:
                rows.append((gid, t1 - t0, h1 - h0, a1 - a0, *sorted(on[h]), *sorted(on[a])))

        for k in np.flatnonzero(x.is_substitution.eq(True).to_numpy()):
            if ins[k] != ins[k] or outs[k] != outs[k]:        # missing name
                continue
            come, go = int(ins[k]), int(outs[k])
            side = h if go in on[h] else a if go in on[a] else int(tm[k]) if tm[k] in (h, a) else None
            if side is None:
                continue
            t1 = max(el[k], t0)
            if t1 > t0:
                h1, a1 = max(hs[k - 1], h0), max(as_[k - 1], a0)
                close(t1, h1, a1)
                t0, h0, a0 = t1, h1, a1
            on[side].discard(go)
            on[side].add(come)
        close(max(el.max(), t0), hs.max(), as_.max())
    out = pd.DataFrame(rows, columns=["game_id", "sec", "ph", "pa", *FIVE])
    return out.astype({"game_id": "int32", "sec": "float32", "ph": "int16", "pa": "int16",
                       **{c: "int32" for c in FIVE}})


def boil_down(path: Path, season: int, earlier_makes: pd.DataFrame):
    """Returns (stints, games, makes) for one season of play-by-play."""
    d = pq.read_table(path, columns=COLS).to_pandas()
    d = d[d.home_team_id.between(1, 30) & d.away_team_id.between(1, 30)]
    d = d.sort_values(["game_id", "order_index"], kind="stable")
    p = d.period_number.to_numpy()
    clock = d.clock_minutes.fillna(0).to_numpy() * 60 + d.clock_seconds.fillna(0).to_numpy()
    d["elapsed"] = np.where(p <= 4, (p - 1) * 720 + 720 - clock, 2880 + (p - 5) * 300 + 300 - clock)

    shots = _shots(d)
    makes = shots.groupby(["three", "dist", "family"]).made.agg(made="sum", tries="count").reset_index()
    makes["season"] = season
    past = earlier_makes[earlier_makes.season.between(season - 3, season - 1)]
    luck = _luck(shots, past if len(past) else makes)

    gid = d.game_id.to_numpy()
    first = np.r_[True, gid[1:] != gid[:-1]]
    diff = d.home_score.to_numpy() - d.away_score.to_numpy()
    step = np.where(first, diff, diff - np.r_[0, diff[:-1]])
    real = pd.Series(np.where(d.is_garbage_time.eq(True), 0, step)).groupby(gid).sum()

    line = d.drop_duplicates("game_id").set_index("game_id")
    games = pd.DataFrame({"real_margin": real, "luck": luck.reindex(real.index).fillna(0)})
    games["spread"] = line.home_team_spread.where(line.game_spread_available.eq(True)).reindex(games.index)
    games = games.rename_axis("game_id").reset_index()

    box = data._read("player", ["game_id", "team_id", "athlete_id", "starter"])
    box = box[box.starter.eq(True) & box.game_id.isin(games.game_id)]
    starters: dict = {}
    for g, t, a in zip(box.game_id, box.team_id, box.athlete_id):
        starters.setdefault((g, t), set()).add(int(a))
    return _stints(d, starters), games, makes


def load():
    """All seasons: the packed history plus whatever has been downloaded since."""
    parts = {k: [pd.read_parquet(HISTORY / f"{k}.parquet")] for k in ("stints", "games", "makes")}
    newest = int(parts["makes"][0].season.max())
    for raw in sorted(data.DATA.glob("pbp_*.parquet")):
        y = int(raw.stem.split("_")[1])
        if y <= newest:
            continue
        saved = {k: data.DATA / f"{k}_{y}.parquet" for k in parts}
        if not all(f.exists() and f.stat().st_mtime >= raw.stat().st_mtime for f in saved.values()):
            for k, df in zip(parts, boil_down(raw, y, pd.concat(parts["makes"]))):
                df.to_parquet(saved[k])
        for k in parts:
            parts[k].append(pd.read_parquet(saved[k]))
    return tuple(pd.concat(parts[k], ignore_index=True) for k in ("stints", "games", "makes"))
