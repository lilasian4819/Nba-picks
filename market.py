"""What the betting market thinks, shown next to each pick as a yardstick.

Two free sources that need no account: the bookmaker line on ESPN's scoreboard,
and Kalshi, a prediction market. Neither is used to make the picks.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import requests

from .data import TEAMS, USER_AGENT, team_id

SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
KALSHI = "https://external-api.kalshi.com/trade-api/v2/markets"
# Anything a changed or broken reply could raise. Prices are optional, so never stop for them.
OOPS = (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, IndexError)
TICKER = re.compile(r"^KXNBAGAME-(\d\d)([A-Z]{3})(\d\d)([A-Z]{3})([A-Z]{3})-([A-Z]{2,3})$")


@dataclass
class Line:
    source: str
    p_home: float | None = None        # chance the home team wins, with the bookmaker's cut removed
    margin: float | None = None        # home team expected to win by this much
    total: float | None = None


def _chance(odds) -> float | None:
    """American odds to a chance: -224 is 69%, +186 is 35%."""
    try:
        n = 100.0 if str(odds).strip().upper() in ("EVEN", "EV") else float(odds)
    except (TypeError, ValueError):
        return None
    return None if abs(n) < 100 else -n / (100 - n) if n < 0 else 100 / (100 + n)


def _dig(d, *keys):
    for k in keys:
        d = d.get(k) if isinstance(d, dict) else None
    return d


def parse_scoreboard(js: dict) -> dict[int, Line]:
    out = {}
    for ev in js.get("events", []):
        for odds in (ev.get("competitions") or [{}])[0].get("odds") or []:
            if not odds:
                continue
            h = _chance(_dig(odds, "moneyline", "home", "close", "odds") or _dig(odds, "homeTeamOdds", "moneyLine"))
            a = _chance(_dig(odds, "moneyline", "away", "close", "odds") or _dig(odds, "awayTeamOdds", "moneyLine"))
            spread = odds.get("spread")
            if h is None and spread is None:
                continue
            out[int(ev["id"])] = Line(_dig(odds, "provider", "name") or "Bookmaker",
                                      h / (h + a) if h and a else None,
                                      -float(spread) if spread is not None else None, odds.get("overUnder"))
            break
    return out


def bookmaker(date) -> dict[int, Line]:
    """Lines for one US date, keyed by game id."""
    r = requests.get(SCOREBOARD, params={"dates": f"{date:%Y%m%d}"}, timeout=20, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    return parse_scoreboard(r.json())


def parse_kalshi(markets: list[dict], date) -> dict[tuple[int, int], Line]:
    """Prices for one US date, keyed by (home, away)."""
    want, sides = f"{date:%y%b%d}".upper(), {}
    for m in markets:
        t = TICKER.match(m.get("ticker", ""))
        if not t or t[1] + t[2] + t[3] != want:
            continue
        away, home, side = team_id(t[4]), team_id(t[5]), team_id(t[6])
        if None in (away, home) or side not in (away, home):
            continue
        bid, ask, last = (float(m.get(k) or 0) for k in ("yes_bid_dollars", "yes_ask_dollars", "last_price_dollars"))
        price = (bid + ask) / 2 if 0 < bid <= ask < 1 and ask - bid <= 0.10 else last
        if 0 < price < 1:
            sides.setdefault((home, away), {})[side] = price
    out = {}
    for (home, away), p in sides.items():
        h = p.get(home, 1 - p[away] if away in p else None)
        a = p.get(away, 1 - h)
        out[(home, away)] = Line("Kalshi", h / (h + a))
    return out


def kalshi(date) -> dict[tuple[int, int], Line]:
    found, cursor = [], ""
    for _ in range(5):
        r = requests.get(KALSHI, timeout=20, headers={"User-Agent": USER_AGENT},
                         params={"series_ticker": "KXNBAGAME", "status": "open", "limit": 1000, "cursor": cursor})
        r.raise_for_status()
        js = r.json()
        found += js.get("markets", [])
        cursor = js.get("cursor") or ""
        if not cursor:
            break
    return parse_kalshi(found, date)


def get_lines(date) -> tuple[dict, dict, list[str]]:
    """Both sources. If one fails, says so and carries on with the other."""
    notes, books, prices = [], {}, {}
    try:
        books = bookmaker(date)
    except OOPS:
        notes.append("Bookmaker lines could not be loaded.")
    try:
        prices = kalshi(date)
    except OOPS:
        notes.append("Kalshi prices could not be loaded.")
    return books, prices, notes
