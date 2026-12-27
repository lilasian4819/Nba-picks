"""Who is playing tonight?

First choice is the NBA's official injury report, a PDF that is republished
every 15 minutes. ESPN's injury feed fills in for teams that have not filed
yet, and takes over completely if the NBA's site cannot be reached.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import pdfplumber
import requests

from .data import ET, TEAMS, USER_AGENT, norm_name, now_et, team_id

PAGE = "https://www.nba.com/players/injury-report"
PDF = "https://ak-static.cms.nba.com/referee/injury/Injury-Report_{}.pdf"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"

# Rough chance that a player with each status takes the floor. Change these if you like.
CHANCE = {"out": 0.0, "doubtful": 0.25, "questionable": 0.5, "probable": 0.75, "available": 1.0}


@dataclass
class Entry:
    team: int
    name: str
    status: str
    reason: str = ""
    date: str | None = None        # US game date, or None when it applies to any game
    player_id: int | None = None


@dataclass
class Report:
    label: str
    entries: list[Entry] = field(default_factory=list)
    pending: set = field(default_factory=set)      # (US date, team) still to file
    filed: set = field(default_factory=set)        # (US date, team) already filed
    backup: list[Entry] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    stamp: datetime | None = None                  # when the NBA put it out
    url: str | None = None

    def for_team(self, team: int, date: str) -> tuple[list[Entry], str]:
        """This team's list for this game, and where it came from."""
        if (date, team) in self.filed:
            return [e for e in self.entries if e.team == team and e.date == date], "official"
        if self.backup:
            return [e for e in self.backup if e.team == team], "ESPN"
        return [], "none"


# ---------------------------------------------------------------- official PDF

COLUMNS = ["date", "time", "matchup", "team", "player", "status", "reason"]


def _lines(words):
    """Group words that sit on the same printed line."""
    out = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if out and abs(out[-1][0]["top"] - w["top"]) < 3:
            out[-1].append(w)
        else:
            out.append([w])
    return [sorted(line, key=lambda w: w["x0"]) for line in out]


def parse_pdf(source) -> Report:
    """Read the report by position on the page, so wrapped lines and page breaks are handled."""
    stamp, edges = None, None
    entries, pending, filed = [], set(), set()
    date = team = None
    with pdfplumber.open(source) as pdf:
        for page in pdf.pages:
            body = []
            for line in _lines(page.extract_words(x_tolerance=1.5)):
                text = " ".join(w["text"] for w in line)
                m = re.match(r"Injury Report: (\d\d/\d\d/\d\d \d\d:\d\d [AP]M)", text)
                if m:
                    stamp = datetime.strptime(m[1], "%m/%d/%y %I:%M %p").replace(tzinfo=ET)
                elif "Player Name" in text and "Current Status" in text:
                    x = [w["x0"] for w in line if w["text"] in
                         ("Game", "Matchup", "Team", "Player", "Current", "Reason")]
                    if len(x) != len(COLUMNS):
                        raise ValueError("the report's columns have changed")
                    edges = x
                elif not re.match(r"Page \d+ of \d+$", text):
                    body += line
            if edges is None:
                raise ValueError("no table header found")

            cells = []
            for w in body:
                col = max((i for i, x in enumerate(edges) if x - 4 <= w["x0"]), default=0)
                cells.append((COLUMNS[col], w))
            # Every table row has either a status or the words NOT YET SUBMITTED.
            anchors = sorted({round(w["top"], 1) for c, w in cells
                              if (c == "status" and w["text"].lower() in CHANCE)
                              or (w["text"] == "NOT" and c in ("player", "status", "reason"))})
            # A team that filed an empty list would have a row of its own with neither.
            for c, w in cells:
                if c == "team" and all(abs(w["top"] - a) > 5 for a in anchors):
                    anchors.append(round(w["top"], 1))
            anchors.sort()
            rows = {a: {c: [] for c in COLUMNS} for a in anchors}
            for c, w in cells:
                if anchors:
                    near = min(anchors, key=lambda a: abs(a - w["top"]))
                    rows[near][c].append(w)
            for a in anchors:
                r = {c: " ".join(w["text"] for w in sorted(ws, key=lambda w: (round(w["top"]), w["x0"])))
                     for c, ws in rows[a].items()}
                if r["date"]:
                    date = datetime.strptime(r["date"], "%m/%d/%Y").strftime("%Y-%m-%d")
                if r["team"]:
                    team = team_id(r["team"])
                    if team is None:
                        raise ValueError(f"unknown team {r['team']!r}")
                if "NOT YET SUBMITTED" in f"{r['player']} {r['status']} {r['reason']}":
                    pending.add((date, team))
                else:
                    filed.add((date, team))
                if team and date and r["player"] and r["status"]:
                    entries.append(Entry(team, r["player"], r["status"].split()[0].lower(), r["reason"], date))
    if not entries and not pending:
        raise ValueError("no players found in the report")
    when = f"{stamp:%d %b %I:%M %p} ET" if stamp else "time unknown"
    return Report(f"official NBA report, {when}", entries, pending, filed, stamp=stamp)


def official(now: datetime | None = None, tries: int = 6) -> Report | None:
    """Download the newest official report, stepping back 15 minutes at a time."""
    now = now or now_et()
    slot = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0)
    for _ in range(tries):
        url = PDF.format(slot.strftime("%Y-%m-%d_%I_%M%p"))
        try:
            r = requests.get(url, timeout=15, headers={"User-Agent": USER_AGENT})
        except requests.RequestException:
            return None
        if r.ok and r.content[:4] == b"%PDF":
            rep = parse_pdf(io.BytesIO(r.content))
            rep.url = url
            return rep
        slot -= timedelta(minutes=15)
    return None


def from_downloads(now: datetime | None = None) -> Report | None:
    """Use a report you saved yourself, if it is less than 12 hours old."""
    now = now or now_et()
    best = None
    for f in (Path.home() / "Downloads").glob("Injury-Report_*.pdf"):
        m = re.match(r"Injury-Report_(\d{4}-\d\d-\d\d_\d\d_\d\d[AP]M)", f.name)
        if m:
            when = datetime.strptime(m[1], "%Y-%m-%d_%I_%M%p").replace(tzinfo=ET)
            if timedelta(0) <= now - when < timedelta(hours=12) and (best is None or when > best[0]):
                best = (when, f)
    if best is None:
        return None
    rep = parse_pdf(best[1])
    rep.label += " (from your Downloads folder)"
    return rep


# ---------------------------------------------------------------- ESPN

def espn() -> Report | None:
    try:
        r = requests.get(ESPN, timeout=20, headers={"User-Agent": USER_AGENT})
        r.raise_for_status()
        return parse_espn(r.json())
    except (requests.RequestException, ValueError, KeyError):
        return None


def parse_espn(js: dict) -> Report:
    entries = []
    for block in js["injuries"]:
        tid = int(block["id"])
        if tid not in TEAMS:
            continue
        for i in block["injuries"]:
            s = i.get("status", "").lower()
            status = ("out" if "out" in s or "susp" in s else "doubtful" if "doubt" in s
                      else "probable" if "prob" in s else "questionable")
            who = i["athlete"]
            pid = next((int(m[1]) for ln in who.get("links", [])
                        if (m := re.search(r"/id/(\d+)", ln.get("href", "")))), None)
            d = i.get("details") or {}
            reason = " ".join(x for x in (d.get("side"), d.get("type"), d.get("detail"))
                              if x and x != "Not Specified")
            entries.append(Entry(tid, who["displayName"], status, reason, None, pid))
    if not entries:
        raise ValueError("empty feed")
    return Report("ESPN injury feed", backup=entries)


# ---------------------------------------------------------------- putting it together

def get_report(path: str | None = None) -> Report | None:
    """Best report available right now, or None if nothing could be reached."""
    notes, main = [], None
    if path:
        main = parse_pdf(path)
    else:
        try:
            main = official()
            if main is None:
                notes.append("Could not download the NBA's report automatically.")
        except Exception as e:                      # layout change, damaged file
            notes.append(f"Could not read the NBA's report ({e}).")
        if main is None:
            try:
                main = from_downloads()
            except Exception as e:
                notes.append(f"Could not read the report in Downloads ({e}).")
    backup = espn()
    if main is None:
        if backup:
            notes.append(f"Using ESPN instead. For the official one, save the latest PDF from {PAGE} "
                         "to your Downloads folder and run this again.")
            backup.notes = notes
        return backup
    if backup:
        main.backup = backup.backup
    elif main.pending:
        notes.append("Some teams have not filed yet and ESPN could not be reached for them.")
    main.notes = notes
    return main


def match_players(entries: list[Entry], players: dict, season: int) -> tuple[dict[int, Entry], list[Entry]]:
    """Link report names to players in the data. Returns matches and leftovers."""
    by_name = {}
    for pid, p in players.items():
        by_name.setdefault(norm_name(p.name), []).append(pid)
    found, missed = {}, []
    for e in entries:
        if e.player_id in players:
            found[e.player_id] = e
            continue
        n = norm_name(e.name)
        # A newcomer can share a name with someone long retired, so check team and season too.
        ids = [i for i in by_name.get(n, []) if players[i].team == e.team or players[i].season == season]
        ids = sorted(ids, key=lambda i: (players[i].team == e.team, players[i].last), reverse=True)[:1]
        if not ids and " " in n:                    # Herbert Jones / Herb Jones, Nicolas / Nic
            first, last = n.split(" ", 1)
            ids = [i for i, p in players.items() if p.team == e.team
                   and norm_name(p.name).split(" ", 1)[-1] == last
                   and norm_name(p.name)[:1] == first[:1]]
            ids = ids if len(ids) == 1 else []
        if ids:
            found[ids[0]] = e
        else:
            missed.append(e)
    return found, missed
