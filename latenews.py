"""Late news typed into the Run button on GitHub.

You can type names ("Cooper Flagg, Klay Thompson") or paste a whole tweet
("Cooper Flagg (foot) ruled out Tuesday."). A name you type beats the NBA's
report until the report itself says something new and definite about him.
"""
from __future__ import annotations

import difflib
import re

from .data import TEAMS, norm_name

SAYS_OUT = re.compile(r"\bout\b|won.?t play|will not play|will miss|sidelined", re.I)
SAYS_IN = re.compile(r"\bavailable\b|\bcleared\b|will play|\bplaying\b|\breturned\b", re.I)
SAYS_MAYBE = re.compile(r"questionable|doubtful|probable|game.time", re.I)
# Everything from the first of these words on is about the player, not his name.
TAIL = re.compile(r"(?<=[\w.])\s+(?:is|was|has|have|are|will|won.?t|not|now|ruled|listed|out|in|available|cleared|"
                  r"playing|returned|upgraded|downgraded|doubtful|questionable|probable|expected|to)\b.*$", re.I)
HEAD = re.compile(r"^\s*(?:status alert|lineup alert|update|breaking|news)\s*:\s*", re.I)


def names_in(text: str | None, box: str) -> tuple[list[str], list[str]]:
    """Split one box into names. Returns the names and anything that does not belong in that box."""
    names, problems = [], []
    for line in re.split(r"[\n;]", text or ""):
        line = HEAD.sub("", line).strip()
        if not line:
            continue
        sure = SAYS_OUT if box == "out" else SAYS_IN
        other = SAYS_IN if box == "out" else SAYS_OUT
        if (other.search(line) or SAYS_MAYBE.search(line)) and not sure.search(line):
            want = "ruled out" if box == "out" else "cleared to play"
            problems.append(f"“{line}” does not say anyone is {want}, so nothing was changed for it.")
            continue
        line = re.sub(r"\([^)]*\)", " ", line)                    # drop the injury: (foot)
        for part in re.split(r",|&|\band\b", line):
            part = TAIL.sub("", part).strip(" .:-–")
            if part:
                names.append(part)
    return names, problems


def find(name: str, pool: dict[int, tuple[str, int]], playing: set[int]) -> tuple[int | None, str | None]:
    """Match a typed name to one player. Returns his id, or None and the reason."""
    key = norm_name(name)
    words = key.split()
    if not words:
        return None, f"“{name}” is not a name."
    norm = {i: norm_name(n) for i, (n, _) in pool.items()}
    tests = (
        lambda n: n == key,
        lambda n: all(w in n.split() for w in words),                           # Doncic
        lambda n: all(any(x.startswith(w) for x in n.split()) for w in words),  # Giannis Ante
    )
    for test in tests:
        hits = [i for i, n in norm.items() if test(n)]
        hits = [i for i in hits if pool[i][1] in playing] or hits
        if len(hits) == 1:
            return hits[0], None
        if hits:
            who = ", ".join(f"{pool[i][0]} ({TEAMS[pool[i][1]][0]})" for i in hits[:5])
            return None, f"“{name}” could be {who}. Type the full name."
    def alike(n):                                  # against the whole name, or as many words as were typed
        w = n.split()
        parts = {n, *(" ".join(w[i:i + len(words)]) for i in range(len(w) - len(words) + 1))}
        return max(difflib.SequenceMatcher(None, key, x).ratio() for x in parts)
    close = sorted(((alike(n), i) for i, n in norm.items()), reverse=True)[:3]
    if close and close[0][0] >= 0.88 and close[0][0] - close[1][0] >= 0.05:     # one or two letters off
        return close[0][1], None
    near = " or ".join(pool[i][0] for r, i in close if r >= 0.7)
    return None, f"Could not find a player called “{name}”." + (f" Did you mean {near}?" if near else "")


def add(news: list[dict], out: str | None, back: str | None, pool, upcoming: dict[int, dict],
        official: dict[int, str], when: str) -> tuple[list[dict], list[str], list[str]]:
    """Add what was typed. upcoming maps a team to its next game that has not started.

    Returns the new list, a line for each change, and a line for each problem.
    """
    done, problems = [], []
    for box, text in (("out", out), ("in", back)):
        names, bad = names_in(text, box)
        problems += bad
        for typed in names:
            pid, why = find(typed, pool, set(upcoming))
            if pid is None:
                problems.append(why)
                continue
            name, team = pool[pid]
            game = upcoming.get(team)
            if game is None:
                problems.append(f"{name}'s team ({TEAMS[team][1]}) has no game coming up in the next two days, "
                                "or it has already started.")
                continue
            news = [n for n in news if (n["id"], n["game"]) != (pid, game["id"])]   # newest word wins
            news.append({"id": pid, "name": name, "team": team, "says": box, "game": game["id"],
                         "start": game["start"], "added": when, "seen": official.get(pid), "over": None})
            done.append(f"{name} ({TEAMS[team][0]}) counted as {'out' if box == 'out' else 'playing'}")
    return news, done, problems


def catch_up(news: list[dict], official: dict[int, str], started: set[int]) -> list[dict]:
    """Hand a player back to the NBA's report once it says something new and definite."""
    for n in news:
        now = official.get(n["id"])
        if not n["over"] and n["game"] not in started and now in ("out", "available") and now != n["seen"]:
            n["over"] = now
    return news
