"""Download and load NBA data.

Source: the public sportsdataverse archive on GitHub, which republishes ESPN
box scores and schedules. Seasons are named by the year they end in, so the
2026-27 season is 2027.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

DATA = Path(__file__).resolve().parent.parent / "data"
BASE = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download"
FILES = {
    "team": "espn_nba_team_boxscores/team_box_{y}.parquet",
    "player": "espn_nba_player_boxscores/player_box_{y}.parquet",
    "sched": "espn_nba_schedules/nba_schedule_{y}.parquet",
    "pbp": "espn_nba_pbp/play_by_play_{y}.parquet",
}
FIRST_SEASON = 2015
ET = ZoneInfo("America/New_York")
USER_AGENT = "nba-predictor/1.0 (personal hobby project)"


def now_et() -> datetime:
    return datetime.now(ET)


def current_season() -> int:
    n = now_et()
    return n.year + 1 if n.month >= 9 else n.year


def update(full: bool = False) -> None:
    """Fetch any missing season, and refresh the current one if it has changed."""
    from . import pbp
    DATA.mkdir(exist_ok=True)
    tags_file = DATA / "versions.json"
    tags = json.loads(tags_file.read_text()) if tags_file.exists() else {}
    this = current_season()
    web = requests.Session()
    web.headers["User-Agent"] = USER_AGENT
    for y in range(FIRST_SEASON, this + 1):
        for kind, pattern in FILES.items():
            if kind == "pbp" and y <= pbp.packed_until():
                continue                                  # already in the history folder
            dest, url = DATA / f"{kind}_{y}.parquet", f"{BASE}/{pattern.format(y=y)}"
            if dest.exists() and y != this and not full:
                continue
            tag = None
            if dest.exists():                             # skip the download if nothing is new
                head = web.head(url, timeout=30, allow_redirects=True)
                tag = head.headers.get("ETag")
                if head.ok and tag and tags.get(dest.name) == tag:
                    continue
            r = web.get(url, timeout=180)
            if r.status_code == 404:
                print(f"  not published yet: {kind} {y}")
                continue
            r.raise_for_status()
            tmp = dest.with_suffix(".part")
            tmp.write_bytes(r.content)
            tmp.replace(dest)
            tags[dest.name] = r.headers.get("ETag") or tag
            print(f"  downloaded {kind} {y}")
    tags_file.write_text(json.dumps(tags, indent=1))


def _read(kind: str, cols: list[str]) -> pd.DataFrame:
    files = sorted(DATA.glob(f"{kind}_*.parquet"))
    if not files:
        raise SystemExit("No data yet. Run:  python -m nba update")
    return pd.concat([pd.read_parquet(f, columns=cols) for f in files], ignore_index=True)


BOX = ["team_score", "field_goals_made", "field_goals_attempted",
       "three_point_field_goals_made", "free_throws_attempted",
       "offensive_rebounds", "defensive_rebounds", "turnovers"]
SHORT = ["pts", "fgm", "fga", "fg3m", "fta", "orb", "drb", "tov"]


def load_schedule() -> pd.DataFrame:
    s = _read("sched", ["game_id", "season", "season_type", "date", "game_date", "neutral_site",
                        "home_id", "away_id", "status_type_name"])
    s = s[s.home_id.astype(int).between(1, 30) & s.away_id.astype(int).between(1, 30)].copy()
    s["start"] = pd.to_datetime(s["date"], utc=True)
    s["game_date"] = pd.to_datetime(s["game_date"].astype(str))
    s[["home_id", "away_id", "game_id"]] = s[["home_id", "away_id", "game_id"]].astype(int)
    s["neutral_site"] = s["neutral_site"].fillna(False).astype(bool)
    return s.drop_duplicates("game_id").sort_values(["start", "game_id"]).reset_index(drop=True)


def load_games() -> pd.DataFrame:
    """One row per finished game, with both teams' box scores."""
    t = _read("team", ["game_id", "season", "season_type", "game_date", "game_date_time",
                       "team_id", "team_home_away", *BOX])
    t = t[t.team_id.between(1, 30)].drop_duplicates(["game_id", "team_id"])   # drops All-Star teams
    t = t.rename(columns=dict(zip(BOX, SHORT)))
    keep = ["game_id", "team_id", *SHORT]
    h = t[t.team_home_away == "home"]
    a = t[t.team_home_away == "away"][keep]
    g = h.drop(columns="team_home_away").merge(a, on="game_id", suffixes=("_h", "_a"))
    g = g.rename(columns={"team_id_h": "home", "team_id_a": "away"})
    g = g.merge(load_schedule()[["game_id", "neutral_site"]], on="game_id", how="left")
    g["neutral"] = g.pop("neutral_site").fillna(False).astype(bool)
    g["game_date"] = pd.to_datetime(g["game_date"].astype(str))
    # The 2020 playoffs (and the games just before them) were all in the Orlando bubble.
    g.loc[g.game_date.between("2020-07-22", "2020-10-31"), "neutral"] = True
    return g.sort_values(["game_date_time", "game_id"]).reset_index(drop=True)


def load_players() -> pd.DataFrame:
    """One row per player per game played, with Hollinger's game score."""
    raw = ["field_goals_made", "field_goals_attempted", "free_throws_made", "free_throws_attempted",
           "offensive_rebounds", "defensive_rebounds", "assists", "steals", "blocks",
           "turnovers", "fouls", "points", "minutes"]
    p = _read("player", ["game_id", "team_id", "athlete_id", "athlete_display_name", *raw])
    p = p[p.minutes.fillna(0) > 0].drop_duplicates(["game_id", "athlete_id"]).copy()
    p[raw] = p[raw].fillna(0)
    p["gmsc"] = (p.points + 0.4 * p.field_goals_made - 0.7 * p.field_goals_attempted
                 - 0.4 * (p.free_throws_attempted - p.free_throws_made)
                 + 0.7 * p.offensive_rebounds + 0.3 * p.defensive_rebounds + p.steals
                 + 0.7 * p.assists + 0.7 * p.blocks - 0.4 * p.fouls - p.turnovers)
    return p[["game_id", "team_id", "athlete_id", "athlete_display_name", "minutes", "gmsc"]]


# ---------------------------------------------------------------- names

TEAMS = {
    1: ("ATL", "Atlanta Hawks"), 2: ("BOS", "Boston Celtics"), 3: ("NOP", "New Orleans Pelicans"),
    4: ("CHI", "Chicago Bulls"), 5: ("CLE", "Cleveland Cavaliers"), 6: ("DAL", "Dallas Mavericks"),
    7: ("DEN", "Denver Nuggets"), 8: ("DET", "Detroit Pistons"), 9: ("GSW", "Golden State Warriors"),
    10: ("HOU", "Houston Rockets"), 11: ("IND", "Indiana Pacers"), 12: ("LAC", "LA Clippers"),
    13: ("LAL", "Los Angeles Lakers"), 14: ("MIA", "Miami Heat"), 15: ("MIL", "Milwaukee Bucks"),
    16: ("MIN", "Minnesota Timberwolves"), 17: ("BKN", "Brooklyn Nets"), 18: ("NYK", "New York Knicks"),
    19: ("ORL", "Orlando Magic"), 20: ("PHI", "Philadelphia 76ers"), 21: ("PHX", "Phoenix Suns"),
    22: ("POR", "Portland Trail Blazers"), 23: ("SAC", "Sacramento Kings"), 24: ("SAS", "San Antonio Spurs"),
    25: ("OKC", "Oklahoma City Thunder"), 26: ("UTA", "Utah Jazz"), 27: ("WAS", "Washington Wizards"),
    28: ("TOR", "Toronto Raptors"), 29: ("MEM", "Memphis Grizzlies"), 30: ("CHA", "Charlotte Hornets"),
}
ABBR = {k: v[0] for k, v in TEAMS.items()}
_ALIASES = {"NO": 3, "GS": 9, "NY": 18, "SA": 24, "UTAH": 26, "WSH": 27, "PHO": 21, "BRK": 17}
_NICK = {v[1].split()[-1].lower(): k for k, v in TEAMS.items()}


def team_id(text: str) -> int | None:
    """Accepts TOR, Raptors or Toronto Raptors."""
    t = text.strip()
    for k, v in ABBR.items():
        if t.upper() == v:
            return k
    if t.upper() in _ALIASES:
        return _ALIASES[t.upper()]
    return _NICK.get(t.split()[-1].lower()) if t else None


def norm_name(name: str) -> str:
    """'Dončić, Luka' and 'Luka Doncic' both become 'luka doncic'."""
    if "," in name:
        last, first = name.split(",", 1)
        name = f"{first} {last}"
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    name = re.sub(r"[.'’`]", "", name).replace("-", " ")
    words = [w for w in name.split() if w not in {"jr", "sr", "ii", "iii", "iv", "v"}]
    return " ".join(words)
