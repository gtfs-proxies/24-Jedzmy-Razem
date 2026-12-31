#!/usr/bin/env python3
"""
Build a GTFS feed for Jedźmy Razem (Myszków) from jedzmyrazem.trasownik.net.

The stops and times of a trip come from its own page. The stop timetable pages
add the days on which it runs, its footnotes and the pole at each stop. Both are
joined on the trip number, and every departure of a stop page must also be on
the page of its trip.

Anything the parser does not recognise (day types, footnotes, missing pages) is
an error: no feed is written, so a bad scrape cannot replace a good one.
"""

import argparse
import csv
import html
import json
import math
import re
import sys
import time
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from urllib.request import Request, urlopen

BASE_URL = "http://jedzmyrazem.trasownik.net"
USER_AGENT = "gtfs-scraper"
CRAWL_DELAY = 10  # Seconds, as requested by robots.txt
MIN_DAYS_LEFT = 14  # Fail when the school calendar below is about to run out

# School year in the Śląskie voivodeship. Extend this every year.
SCHOOL_CALENDAR_START = date(2026, 9, 1)
SCHOOL_CALENDAR_END = date(2027, 8, 31)
SUMMER_BREAK = (date(2027, 6, 26), date(2027, 8, 31))
SCHOOL_BREAKS = [
    (date(2026, 12, 23), date(2026, 12, 31)),  # Christmas
    (date(2027, 1, 18), date(2027, 1, 31)),  # Winter holidays
    (date(2027, 3, 25), date(2027, 3, 30)),  # Easter
    SUMMER_BREAK,
]

# Kinds of days, optionally limited to a season: "KIND" or "KIND.SEASON"
DAY_TYPES = {
    "Od poniedziałku do piątku (oprócz świąt)": "WEEKDAY",
    "Od poniedziałku do piątku - poza okresem wakacji letnich (oprócz świąt)": "WEEKDAY.TERM",
    "Od poniedziałku do piątku - w okresie wakacji letnich (oprócz świąt)": "WEEKDAY.VACATION",
    "Od poniedziałku do piątku - w dni nauki szkolnej (oprócz świąt)": "SCHOOL",
    "Od poniedziałku do piątku - w dni nauki szkolnej": "SCHOOL",
    "Od poniedziałku do piątku - w dni wolne od nauki szkolnej (oprócz świąt)": "NONSCHOOL",
    # Assumed not to run on public holidays either, as these lines do not even exclude 25 December
    "Od poniedziałku do piątku - w dni wolne od nauki szkolnej": "NONSCHOOL",
    "Soboty (oprócz świąt)": "SATURDAY",
    "Soboty - w okresie października do kwietnia (oprócz świąt)": "SATURDAY.OCTAPR",
    "Soboty - w maju i we wrześniu (oprócz świąt)": "SATURDAY.MAYSEP",
    "Soboty - w czerwcu, lipcu i sierpniu (oprócz świąt)": "SATURDAY.JUNAUG",
    "Niedziele i święta": "SUNDAY",
    "Niedziele i święta - w okresie od października do kwietnia": "SUNDAY.OCTAPR",
    "Niedziele i święta - w maju i we wrześniu": "SUNDAY.MAYSEP",
    "Niedziele i święta - w czerwcu, lipcu i sierpniu": "SUNDAY.JUNAUG",
    "Soboty, niedziele i święta": "WEEKEND",
}
COMBINED_TYPES = {"WEEKDAY": {"SCHOOL", "NONSCHOOL"}, "WEEKEND": {"SATURDAY", "SUNDAY"}}
SEASONS = {
    "TERM": lambda day: not SUMMER_BREAK[0] <= day <= SUMMER_BREAK[1],
    "VACATION": lambda day: SUMMER_BREAK[0] <= day <= SUMMER_BREAK[1],
    "OCTAPR": lambda day: day.month >= 10 or day.month <= 4,
    "MAYSEP": lambda day: day.month in (5, 9),
    "JUNAUG": lambda day: day.month in (6, 7, 8),
}

MONTHS = ["stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca",
          "sierpnia", "września", "października", "listopada", "grudnia"]
WEEKDAYS = ["poniedziałki", "wtorki", "środy", "czwartki", "piątki", "soboty", "niedziele"]

# Movable holidays named in footnotes, as days after Easter Sunday
EASTER_DAYS = {
    "Święta Wielkanocne": (0, 1),
    "Niedzielę i Poniedziałek Wielkanocny": (0, 1),
}

# Footnotes that do not change when a trip runs: its route, which the stop times
# already reflect, connections to other lines or trips and transfer hints. "On
# Fridays to ..." (line 222) is a connection: the Friday part is a trip of its own.
INFO_NOTE = re.compile(r"kurs (do|przez|z pominięciem|od|z)\b|od .+ kursuje (dalej )?do\b"
                       r"|[Nn]a przystanku .+ możliwość przesiadki |Uwaga! Odjazdy ze stanowiska "
                       r"|w piątki kurs do: |możliwość dojazdu do ")

# Corrections of the site, by stop_id. Remove them when they are no longer needed, see README.md.
# Stops that the map shows in the wrong place, with the position where buses were seen
POSITIONS = {
    "268": (50.6226, 19.4709),  # Łutowiec: between its two poles on the road that line 11 takes, 1.4 km away
    "327": (50.6792, 19.3533),  # Suliszowice Podlesie: where line 15 waits before it leaves, 440 m away
}
# Stops that are closed until further notice, although the timetables still have them. Buses use
# another stop: the first one where a trip starts, otherwise the second. None means no other stop.
CLOSED_STOPS = {
    "2": ("3", "4"),  # Plac Dworcowy I in Myszków, since 2026-04-14: 3 Maja MDK
    "255": ("3", "4"),  # Plac Dworcowy II
    "791": None,  # Zawiercie, 11 Listopada I, since 2026-07-20: detour by Andersa and Szeroka
    "792": None,  # Zawiercie, 11 Listopada II
    "793": None,  # Zawiercie, 11 Listopada II
}
# Not certain where this line stops in Myszków: its buses were hardly seen at 3 Maja MDK
LINES_WITHOUT_CLOSURES = {"281"}


class ScrapeError(Exception):
    """The site returned something this script cannot safely interpret."""


class FetchError(Exception):
    """Pages cannot be downloaded right now. Those already cached are kept."""


def text_of(fragment):
    """Strip tags and normalise whitespace."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


class Site:
    """Fetches pages politely and caches them on disk."""

    def __init__(self, cache_dir, offline=False, max_minutes=None):
        self.cache_dir = cache_dir
        self.offline = offline
        self.deadline = time.monotonic() + max_minutes * 60 if max_minutes else math.inf
        self.last_request = None
        self.fetched = 0
        cache_dir.mkdir(parents=True, exist_ok=True)

    def get(self, name, versioned=True, url=None):
        """Return a page, cached as name. Versioned pages belong to a dated
        timetable, so they are only downloaded once."""
        path = self.cache_dir / name
        if path.exists() and (versioned or self.offline):
            return path.read_text(encoding="utf-8")
        if self.offline:
            raise ScrapeError(f"{name} is not in the cache")

        if time.monotonic() > self.deadline:
            raise FetchError(f"time limit reached after {self.fetched} pages, run again to continue")
        for attempt in range(3):
            if self.last_request is not None:
                wait = CRAWL_DELAY - (time.monotonic() - self.last_request)
                time.sleep(max(0, wait))
            self.last_request = time.monotonic()
            try:
                request = Request(f"{BASE_URL}/{name if url is None else url}", headers={"User-Agent": USER_AGENT})
                with urlopen(request, timeout=30) as response:
                    page = response.read().decode("utf-8")
                break
            except OSError as e:
                print(f"  Attempt {attempt + 1}/3 failed for {name}: {e}")
        else:
            raise FetchError(f"could not download {name}")

        self.fetched += 1
        partial = path.with_name(path.name + ".part")
        partial.write_text(page, encoding="utf-8")
        partial.replace(path)
        return page


# --- Calendar ---------------------------------------------------------------

def easter(year):
    """Easter Sunday (anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def is_public_holiday(day):
    fixed = {(1, 1), (1, 6), (5, 1), (5, 3), (8, 15), (11, 1), (11, 11), (12, 24), (12, 25), (12, 26)}
    movable = {easter(day.year) + timedelta(days=n) for n in (0, 1, 49, 60)}
    return (day.month, day.day) in fixed or day in movable


def day_type(day):
    if day.weekday() == 6 or is_public_holiday(day):
        return "SUNDAY"
    if day.weekday() == 5:
        return "SATURDAY"
    if any(start <= day <= end for start, end in SCHOOL_BREAKS):
        return "NONSCHOOL"
    return "SCHOOL"


def is_trading_sunday(day):
    """Sundays on which shops may open, by the act of 10 January 2018 as amended."""
    last_in_month = (day + timedelta(days=7)).month != day.month
    return day.weekday() == 6 and (
        day.month in (1, 4, 6, 8) and last_in_month
        or day == easter(day.year) - timedelta(days=7)
        or 0 < (date(day.year, 12, 24) - day).days <= 21)


def runs_on(service, day):
    kind, _, season = service.partition(".")
    return day_type(day) in COMBINED_TYPES.get(kind, {kind}) and (not season or SEASONS[season](day))


def date_keys(day):
    """Keys that footnotes use for a day, such as '1224', 'easter0' or 'weekday4'."""
    keys = {f"{day:%m%d}", f"easter{(day - easter(day.year)).days}", f"weekday{day.weekday()}"}
    if is_public_holiday(day) or day.weekday() == 6 and not is_trading_sunday(day):
        keys.add("nontrading")
    return keys


def parse_note(note, stop):
    """Read a footnote on the page of a stop. Return (keys of the days without this trip, changes of the trip on other days).

    A change is (keys of its days, 'end' or 'skip', stop name)."""
    if INFO_NOTE.match(note):
        return set(), []

    match = re.fullmatch(r"(nie kursuje|kursuje tylko) we? (.+)", note)
    if match:
        names = re.split(r", | i | oraz ", match.group(2))
        if set(names) <= set(WEEKDAYS):
            listed = {f"weekday{WEEKDAYS.index(name)}" for name in names}
            every = {f"weekday{n}" for n in range(7)}
            return (listed if match.group(1) == "nie kursuje" else every - listed), []

    match = re.fullmatch(r"(w dni(?:u|ach) .+) kurs skrócony do: (.+)", note)
    if match:
        return set(), [(frozenset(parse_excluded_dates(f"nie kursuje {match.group(1)}")), "end", match.group(2))]

    match = re.fullmatch(r"(?:Uwaga! )?W niedziele niehandlowe i w święta kursuje z pominięciem przystanku (.+?)\.?", note)
    if match:
        return set(), [(frozenset({"nontrading"}), "skip", match.group(1))]
    if re.fullmatch(r"(?:Uwaga! )?W niedziele niehandlowe i w święta ten przystanek nie jest obsługiwany\.?", note):
        return set(), [(frozenset({"nontrading"}), "skip", stop)]

    return parse_excluded_dates(note), []


def parse_excluded_dates(note):
    """Parse 'nie kursuje w dniu 24 grudnia (Wigilia)' into {'1224'}."""
    match = re.fullmatch(r"nie kursuje w dni(?:u|ach):? (.+?)\.?", note)
    if not match:
        raise ScrapeError(f"unknown footnote: {note!r}")
    rest = re.sub(r"\([^)]*\)", " ", match.group(1))
    dates = set()

    def take(m):
        month = MONTHS.index(m.group(2)) + 1
        dates.update(f"{month:02d}{int(d):02d}" for d in re.findall(r"\d+", m.group(1)))
        return " "

    rest = re.sub(rf"(\d{{1,2}}(?:\s*(?:,|i|oraz)\s*\d{{1,2}})*)\s+({'|'.join(MONTHS)})", take, rest)
    for name, days in EASTER_DAYS.items():
        if name in rest:
            rest = rest.replace(name, " ")
            dates.update(f"easter{n}" for n in days)
    if not dates or re.sub(r"\b(?:i|oraz|w dniu|w)\b|[,\s]", "", rest):
        raise ScrapeError(f"unknown dates in footnote: {note!r}")
    return dates


def parse_remarks(remarks):
    """Parse line-wide remarks such as 'W dniu 25 grudnia (...) - linia nie kursuje.'"""
    dates = set()
    for remark in filter(None, (r.strip() for r in re.split(r"(?<=nie kursuje)\.", remarks))):
        match = re.fullmatch(r"W (dniu|dniach) (.+?) - linia nie kursuje", remark)
        if not match:
            raise ScrapeError(f"unknown remark: {remark!r}")
        dates |= parse_excluded_dates(f"nie kursuje w {match.group(1)} {match.group(2)}")
    return dates


# --- Pages ------------------------------------------------------------------

def parse_legend(section):
    """Return {code: explanation}. Bullets are told apart only by their colour."""
    legend = {}
    for code, note in re.findall(r'<div class="desc"><div class="codes">(.*?)</div>(.*?)</div>', section, re.S):
        legend[code_key(code)] = text_of(note).lstrip("−- ")
    return legend


def code_key(markup):
    return text_of(re.sub(r"<font color=[\"']?([#\w]+)[\"']?>\s*(.*?)\s*</font>", r"\2\1", markup))


def split_codes(markup, legend):
    """Split 'P<font color=red>●</font>' into the codes listed in the legend.

    Notes without a code apply to every departure."""
    rest = code_key(markup).replace(" ", "")
    codes = [code for code in legend if not code]
    while rest:
        code = max((c for c in legend if c and rest.startswith(c)), key=len, default=None)
        if code is None:
            raise ScrapeError(f"footnote {rest!r} is not in the legend {sorted(legend)}")
        codes.append(code)
        rest = rest[len(code):]
    return codes


def parse_overview(page, version):
    """Return {direction: {stop number: (name, has a stop page)}} of a line page.

    Stops where no trip departs, only arrives, are listed without a link but
    still take up a number."""
    directions = {}
    for table in re.findall(r'<table class="route".*?</table>', page, re.S):
        if "Przystanki:" not in table:  # Route description
            continue
        stops, direction, number = {}, None, 0
        for cell in re.findall(r"<tr>(.*?)</tr>", table.split("Przystanki:</th></tr>")[1], re.S):
            if 'class="route-city"' in cell:
                continue
            if 'class="sprite' not in cell:
                raise ScrapeError(f"{version}: unexpected row {text_of(cell)!r}")
            number += 1
            link = re.search(rf"rozklad-{version}-(\d+)-(\d+)\.html", cell)
            if link:
                if int(link.group(1)) < number or direction not in (None, int(link.group(2))):
                    raise ScrapeError(f"{version}: unexpected stop order at {link.group(0)}")
                number, direction = int(link.group(1)), int(link.group(2))
            stops[number] = (text_of(cell), bool(link))
        if direction is None or direction in directions:
            raise ScrapeError(f"{version}: unexpected list of stops")
        directions[direction] = stops
    linked = sum(has_page for stops in directions.values() for _, has_page in stops.values())
    if not linked or linked != len(set(re.findall(rf"rozklad-{version}-\d+-\d+\.html", page))):
        raise ScrapeError(f"{version}: read {linked} stop timetable links, but the page has a different number")
    return directions


def parse_stop_page(page, name):
    start, end = page.find('<div class="current-stop">'), page.find('<div id="back">')
    if start < 0 or end < 0:
        raise ScrapeError(f"{name}: no timetable found")
    body = page[start:end]

    stop = re.search(r'Przystanek:</div><a href="przystanek-(\d+)\.html">(.*?)</a>(.*?)</div>', body, re.S)
    if not stop:
        raise ScrapeError(f"{name}: no stop found")
    pole = re.search(r"<i>(.*?)</i>", stop.group(3))

    legend = parse_legend(body)
    remarks = re.search(r'<div id="timetable_remarks">(.*?)</div>', body, re.S)

    departures = []
    for block in body.split('<div class="day_type"')[1:]:
        label = text_of(block[block.index(">") + 1:block.index("</div>")])
        if label not in DAY_TYPES:
            raise ScrapeError(f"{name}: unknown day type {label!r}")
        for trip, clock, codes in re.findall(
                r"kurs\('[^']+', \d+, \d+, (\d+)\); return false;\">\s*(\d\d:\d\d)"
                r'(?:<span class="codes">(.*?)</span>)?\s*</a>', block, re.S):
            excluded, changes = set(), set()
            for code in split_codes(codes, legend):
                note_excluded, note_changes = parse_note(legend[code], text_of(stop.group(2)))
                excluded |= note_excluded
                changes.update(note_changes)
            departures.append((int(trip), DAY_TYPES[label], clock, excluded, changes))
    listed = body.count('<div class="one">')
    if len(departures) != listed:
        raise ScrapeError(f"{name}: read {len(departures)} of {listed} departures")

    return {
        "place": stop.group(1),
        "name": text_of(stop.group(2)),
        "pole": text_of(pole.group(1)) if pole else "",
        "departures": departures,
        "excluded": parse_remarks(text_of(remarks.group(1))) if remarks else set(),
    }


def parse_trip_page(page, name):
    """Return [(place, name, clock)] for every stop of a trip, including the last one."""
    rows = [(place, text_of(stop), clock) for place, stop, clock in
            re.findall(r'przystanek-(\d+)\.html">(.*?)</a>.*?(\d\d:\d\d)</font>', page, re.S)]
    if len(rows) != page.count("przystanek-") or len(rows) < 2:
        raise ScrapeError(f"{name}: read {len(rows)} of {page.count('przystanek-')} stops")
    return rows


def load_poles(page):
    """Return {(place, pole number): marker} and {place: [markers]} from the stop map."""
    match = re.search(r"var markers_json = (\{.*?\});", page, re.S)
    if not match:
        raise ScrapeError("no stops found on the map page")
    by_pole, by_place = defaultdict(list), defaultdict(list)
    for marker in json.loads(match.group(1)).values():
        if marker["id_s"] in POSITIONS:
            lat, lng = map(str, POSITIONS[marker["id_s"]])
            moved = distance(marker, {"lat": lat, "lng": lng})
            print(f"  Moving {marker['name']} by {moved:.0f} m"
                  + (", the map may be right now: check POSITIONS" if moved < 200 else ""))
            marker |= {"lat": lat, "lng": lng}
        by_pole[marker["id_p"], marker["nr"]].append(marker)
        by_place[marker["id_p"]].append(marker)
    return by_pole, by_place


def stop_row(marker, name):
    return {"stop_id": marker["id_s"], "stop_code": marker["nr"], "stop_name": name,
            "stop_lat": marker["lat"], "stop_lon": marker["lng"]}


def distance(a, b):
    """Approximate distance in metres."""
    lat = math.radians(float(a["lat"]))
    dy = (float(a["lat"]) - float(b["lat"])) * 111320
    dx = (float(a["lng"]) - float(b["lng"])) * 111320 * math.cos(lat)
    return math.hypot(dx, dy)


def locate(stop, by_pole, by_place):
    """Find the marker of a stop page, using the lowest ID if several match."""
    candidates = by_pole.get((stop["place"], stop["pole"])) or by_place.get(stop["place"])
    if not candidates:
        raise ScrapeError(f"no coordinates for {stop['name']} ({stop['place']})")
    candidates = sorted(candidates, key=lambda m: int(m["id_s"]))
    spread = max(distance(candidates[0], c) for c in candidates)
    if len(candidates) > 1:
        print(f"  Ambiguous pole {stop['name']} {stop['pole'] or '(no number)'}: "
              f"{len(candidates)} candidates up to {spread:.0f} m apart")
    return candidates[0]


# --- Trips ------------------------------------------------------------------

def scrape_line(site, version, by_pole, by_place):
    """Return the stops and trips of one timetable version, e.g. '004_20261027'."""
    overview = parse_overview(site.get(f"start-{version}-1.html"), version)

    stops, trips, line_excluded = {}, {}, set()
    poles = {}  # (direction, place) and place: stop_id, the first one this line uses there
    for direction, numbers in sorted(overview.items()):
        for number, (_, has_page) in sorted(numbers.items()):
            if not has_page:
                continue
            name = f"rozklad-{version}-{number}-{direction}.html"
            stop = parse_stop_page(site.get(name), name)
            marker = locate(stop, by_pole, by_place)
            stop_id = marker["id_s"]
            stops[stop_id] = stop_row(marker, stop["name"])
            poles.setdefault((direction, stop["place"]), stop_id)
            poles.setdefault(stop["place"], stop_id)
            line_excluded |= stop["excluded"]
            for trip, service, clock, excluded, changes in stop["departures"]:
                entry = trips.setdefault((direction, trip), {"service": service, "excluded": [], "changes": set(),
                                                             "first": number, "departures": defaultdict(list)})
                if entry["service"] != service:
                    raise ScrapeError(f"{name}: trip {trip} is both {entry['service']} and {service}")
                entry["excluded"].append(excluded)
                entry["changes"] |= changes
                entry["departures"][stop["place"], clock].append(stop_id)

    names = {row["stop_name"]: stop_id for stop_id, row in stops.items()}
    for (direction, trip), entry in sorted(trips.items()):
        entry["excluded"] = whole_trip_excluded(entry, f"{version} direction {direction} trip {trip}") | line_excluded
        page = f"kurs-{version}-{direction}-{trip}.html"
        url = f"kurs.php?kat={version}&kier={direction}&nr={entry['first']}&kurs={trip}&a=1"
        listed = {name for name, _ in overview[direction].values()}
        times = []
        for place, name, clock in parse_trip_page(site.get(page, url=url), page):
            departures = entry["departures"][place, clock]
            if departures:
                stop_id = departures.pop(0)
            elif name not in listed:
                raise ScrapeError(f"{page}: stop {name} is not on the line")
            else:  # The bus only arrives here, so no stop page tells the pole
                stop_id = (poles.get((direction, place)) or poles.get(place)
                           or names.get(name.removesuffix(" (p.)")))  # Arrival before a longer stay
                if stop_id is None:
                    marker = locate({"place": place, "pole": "", "name": name}, by_pole, by_place)
                    stop_id = poles[place] = marker["id_s"]
                    stops[stop_id] = stop_row(marker, name)
            times.append((stop_id, clock))
        if any(entry["departures"].values()):
            raise ScrapeError(f"{page}: trip page does not match the stop pages")
        entry["times"] = to_seconds(times, f"{version} direction {direction} trip {trip}")
        for _, _, stop in entry["changes"]:
            if stop not in {row["stop_name"] for row in stops.values()}:
                raise ScrapeError(f"{version}: footnote names an unknown stop {stop!r}")
    return stops, trips


def whole_trip_excluded(entry, label):
    """Combine the excluded days found at the stops of a trip.

    A trip that ends early on some days is marked as not running at later stops."""
    everywhere = set.intersection(*entry["excluded"])
    partly = set.union(*entry["excluded"]) - everywhere
    ends_early = {key for keys, action, _ in entry["changes"] if action == "end" for key in keys}
    if partly - ends_early:
        raise ScrapeError(f"{label}: stops disagree about {sorted(partly - ends_early)}")
    return everywhere


def variants(trip, stops):
    """Yield (excluded, only, times) for a trip and for the days on which it changes.

    The trip runs on the days of its service that match no key in excluded and,
    unless only is None, some key in only."""
    changed = []
    for keys, action, stop in sorted(trip["changes"], key=lambda c: (sorted(c[0]), *c[1:])):
        at = [i for i, (_, stop_id, _) in enumerate(trip["times"]) if stops[stop_id]["stop_name"] == stop]
        if action == "end":
            if not at or at[0] == 0:
                raise ScrapeError(f"a trip cannot be shortened to {stop}")
            changed.append((keys, trip["times"][:at[0] + 1]))
        elif at:
            changed.append((keys, [t for i, t in enumerate(trip["times"]) if i not in at]))
    if any(a[0] & b[0] for i, a in enumerate(changed) for b in changed[:i]):
        raise ScrapeError("a trip has two changes on the same day")
    yield trip["excluded"].union(*(keys for keys, _ in changed)), None, trip["times"]
    for keys, times in changed:
        yield trip["excluded"], keys, times


def avoid_closed_stops(times, line):
    """Move calls at closed stops to the stop that buses use instead, or leave them out if there is
    none or if the trip calls there right before or after anyway."""
    if line in LINES_WITHOUT_CLOSURES:
        return times
    result = []
    for i, (number, stop_id, seconds) in enumerate(times):
        if stop_id in CLOSED_STOPS:
            others = CLOSED_STOPS[stop_id]
            if not others or any(neighbour in others for _, neighbour, _ in times[max(i - 1, 0):i + 2]):
                continue
            stop_id = others[0 if i == 0 else 1]
        result.append((number, stop_id, seconds))
    return result


def to_seconds(times, label):
    """Convert [(stop_id, clock)] to [(sequence, stop_id, seconds)], continuing past midnight."""
    result, previous = [], None
    for number, (stop_id, clock) in enumerate(times, 1):
        hours, minutes = map(int, clock.split(":"))
        seconds = hours * 3600 + minutes * 60
        if previous is not None and seconds < previous:
            seconds += 24 * 3600
            if seconds - previous > 6 * 3600:
                raise ScrapeError(f"{label}: times go backwards at stop {number} ({clock})")
        result.append((number, stop_id, seconds))
        previous = seconds
    if len(result) < 2:
        raise ScrapeError(f"{label}: only {len(result)} stop")
    return result


def clock(seconds):
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:00"


def service_dates(service, first_day, excluded, only):
    days = (first_day + timedelta(days=n) for n in range((SCHOOL_CALENDAR_END - first_day).days + 1))
    return [day for day in days if runs_on(service, day) and not date_keys(day) & excluded
            and (only is None or date_keys(day) & only)]


# --- Output -----------------------------------------------------------------

def write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"  {path.name}: {len(rows)} rows")


def build_feed(site, wanted, gtfs_dir):
    versions = sorted(set(re.findall(r"start-(\d+_\d{8})-\d+\.html", site.get("index.html", versioned=False, url=""))))
    if wanted:
        versions = [v for v in versions if v.split("_")[0].lstrip("0") in wanted]
        missing = wanted - {v.split("_")[0].lstrip("0") for v in versions}
        if missing:
            raise ScrapeError(f"lines not found: {sorted(missing)}")
    if not versions:
        raise ScrapeError("no lines found")
    by_pole, by_place = load_poles(site.get("mapa.html", versioned=False))
    markers = {marker["id_s"]: marker for place in by_place.values() for marker in place}

    stops, routes, trip_rows, time_rows, services = {}, {}, [], [], {}
    problems = []
    for version in versions:
        code, valid_from = version.split("_")
        line = code.lstrip("0")
        first_day = date(int(valid_from[:4]), int(valid_from[4:6]), int(valid_from[6:]))
        first_day = max(first_day, SCHOOL_CALENDAR_START)
        try:
            line_stops, trips = scrape_line(site, version, by_pole, by_place)
            if not trips:
                raise ScrapeError(f"{version}: no trips")
        except ScrapeError as e:  # Check the other lines too, to report every problem at once
            print(f"Line {line} ({version}): {e}")
            problems.append(line)
            continue
        print(f"Line {line} ({version}): {len(trips)} trips, {len(line_stops)} stops")
        stops.update(line_stops)
        routes[line] = {"route_id": line, "agency_id": "JR", "route_short_name": line,
                        "route_long_name": f"Linia {line}", "route_type": "3"}
        for (direction, number), trip in sorted(trips.items()):
            for excluded, only, times in variants(trip, stops):
                times = avoid_closed_stops(times, line)
                for _, stop_id, _ in times:
                    if stop_id not in stops:
                        stops[stop_id] = stop_row(markers[stop_id], markers[stop_id]["name"])
                keys = [f"x{key}" for key in sorted(excluded)] + [f"only{key}" for key in sorted(only or ())]
                service_id = "-".join([trip["service"], f"{first_day:%Y%m%d}", *keys])
                if service_id not in services:
                    services[service_id] = service_dates(trip["service"], first_day, excluded, only)
                trip_id = "-".join([version, str(direction), str(number), *sorted(only or ())])
                if not services[service_id]:
                    if only is None:
                        print(f"  Trip {trip_id} never runs ({service_id})")
                    continue
                trip_rows.append({"route_id": line, "service_id": service_id, "trip_id": trip_id,
                                  "trip_headsign": stops[times[-1][1]]["stop_name"],
                                  "direction_id": str(direction - 1)})
                time_rows += [{"trip_id": trip_id, "arrival_time": clock(s), "departure_time": clock(s),
                               "stop_id": stop_id, "stop_sequence": str(n)} for n, stop_id, s in times]

    if problems:
        raise ScrapeError(f"no feed written, problems with lines: {', '.join(problems)}")

    for stop_id in CLOSED_STOPS.keys() - {row["stop_id"] for row in time_rows}:
        stops.pop(stop_id, None)
    date_rows = [{"service_id": service_id, "date": f"{day:%Y%m%d}", "exception_type": "1"}
                 for service_id, days in sorted(services.items()) for day in days]

    print(f"Writing GTFS files to {gtfs_dir}")
    gtfs_dir.mkdir(parents=True, exist_ok=True)
    write_csv(gtfs_dir / "agency.txt", [{
        "agency_id": "JR", "agency_name": "Jedźmy Razem", "agency_url": BASE_URL,
        "agency_timezone": "Europe/Warsaw", "agency_lang": "pl"}])
    write_csv(gtfs_dir / "stops.txt", [stops[k] for k in sorted(stops, key=int)])
    write_csv(gtfs_dir / "routes.txt", [routes[k] for k in sorted(routes, key=int)])
    write_csv(gtfs_dir / "trips.txt", trip_rows)
    write_csv(gtfs_dir / "stop_times.txt", time_rows)
    write_csv(gtfs_dir / "calendar_dates.txt", date_rows)
    write_csv(gtfs_dir / "feed_info.txt", [{
        "feed_publisher_name": "GTFS Proxies (unofficial)",
        "feed_publisher_url": "https://github.com/gtfs-proxies/24-Jedzmy-Razem",
        "feed_lang": "pl",
        "feed_start_date": min(r["date"] for r in date_rows),
        "feed_end_date": f"{SCHOOL_CALENDAR_END:%Y%m%d}",
        "feed_version": max(v.split("_")[1] for v in versions)}])


def main():
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("work_dir", type=Path, help="directory for cache/ and gtfs/")
    parser.add_argument("--lines", help="comma-separated line numbers (default: all)")
    parser.add_argument("--offline", action="store_true", help="use cached pages only")
    parser.add_argument("--max-minutes", type=float, help="stop downloading after this time")
    args = parser.parse_args()

    days_left = (SCHOOL_CALENDAR_END - date.today()).days
    if days_left < MIN_DAYS_LEFT:
        sys.exit(f"ERROR: school calendar ends in {days_left} days, add the next school year")

    site = Site(args.work_dir / "cache", offline=args.offline, max_minutes=args.max_minutes)
    try:
        build_feed(site, set(args.lines.split(",")) if args.lines else set(), args.work_dir / "gtfs")
    except (ScrapeError, FetchError) as e:
        sys.exit(f"ERROR: {e}")
    print(f"Done, {site.fetched} pages downloaded")


if __name__ == "__main__":
    main()
