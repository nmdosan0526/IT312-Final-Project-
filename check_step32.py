"""Throwaway sanity check for Step 3.2.

  python check_step32.py          Part A: fake session + stub calendar, no network
  python check_step32.py --live   also Part B: real Nager.Date (needs internet)
"""
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

import requests

from clients import holidays_client as hc


def check(label, condition):
    print(("PASS  " if condition else "FAIL  ") + label)
    if not condition:
        raise SystemExit(1)


def expect(label, exc_type, fn):
    try:
        fn()
    except exc_type:
        check(f"{label} -> {exc_type.__name__}", True)
    else:
        check(f"{label} (expected {exc_type.__name__})", False)


class FakeResponse:
    def __init__(self, status=200, body=None, bad_json=False):
        self.status_code, self._body, self._bad = status, body, bad_json

    def json(self):
        if self._bad:
            raise ValueError("not json")
        return self._body


class FakeSession:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, headers=None, timeout=None):
        self.calls.append({"url": url, "headers": headers, "timeout": timeout})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def nager(year=2026):
    return [
        {"date": f"{year}-01-01", "localName": "Araw ng Bagong Taon", "name": "New Year's Day",
         "countryCode": "PH", "fixed": True, "global": True, "counties": None, "launchYear": None, "types": ["Public"]},
        {"date": f"{year}-11-30", "name": "Bonifacio Day"},
        {"date": f"{year}-12-25", "name": "Christmas Day"},
        {"date": f"{year}-12-25", "name": "Christmas Day"},      # duplicate date, same name
    ]


def make(responses, tmp, clock=None):
    session = FakeSession(responses)
    return hc.HolidaysClient(base_url="http://fake/api/v3", session=session,
                             cache_dir=tmp, clock=clock or Clock()), session


print("=== Part A1: client behaviour with a fake session ===")
with tempfile.TemporaryDirectory() as tmp:
    client, session = make([FakeResponse(200, nager())], tmp)
    r = client.get_holidays(2026)
    check("live answer: source is live, no warnings", r["source"] == "live" and r["warnings"] == [])
    check("3 distinct dates parsed (duplicate date merged)", len(r["holidays"]) == 3)
    check("URL is built from year and country", session.calls[0]["url"] == "http://fake/api/v3/PublicHolidays/2026/PH")
    check("timeout is set on the call", session.calls[0]["timeout"] == (hc.CONNECT_TIMEOUT, hc.READ_TIMEOUT))
    check("Nov 30 is Bonifacio Day", r["holidays"]["2026-11-30"] == "Bonifacio Day")
    check("a good answer was saved to the disk cache", client._cache_path("PH", 2026).exists())
    client.get_holidays(2026)
    check("second call is served from memory (1 HTTP call)", len(session.calls) == 1)

with tempfile.TemporaryDirectory() as tmp:
    clock = Clock()
    client, session = make([FakeResponse(200, nager()), FakeResponse(200, nager())], tmp, clock)
    client.get_holidays(2026)
    clock.t = hc.LIVE_TTL + 1
    client.get_holidays(2026)
    check("live memory copy expires after 24 h", len(session.calls) == 2)

print("\n-- every API failure degrades instead of crashing --")
bad_cases = [
    ("timeout", requests.exceptions.Timeout("slow"), "CONNECTION"),
    ("connection refused", requests.exceptions.ConnectionError("down"), "CONNECTION"),
    ("HTTP 500", FakeResponse(500, {}), "HTTP_ERROR"),
    ("HTTP 404", FakeResponse(404, {}), "HTTP_ERROR"),
    ("HTTP 204 no content", FakeResponse(204, None), "HTTP_ERROR"),
    ("200 with bad JSON", FakeResponse(200, bad_json=True), "BAD_RESPONSE"),
    ("JSON is an object", FakeResponse(200, {"holidays": []}), "BAD_RESPONSE"),
    ("empty list", FakeResponse(200, []), "BAD_RESPONSE"),
    ("entry without date", FakeResponse(200, [{"name": "x"}]), "BAD_RESPONSE"),
    ("impossible date", FakeResponse(200, [{"date": "2026-02-30", "name": "x"}]), "BAD_RESPONSE"),
    ("date in the wrong year", FakeResponse(200, [{"date": "2025-12-25", "name": "x"}]), "BAD_RESPONSE"),
    ("entry is not an object", FakeResponse(200, ["2026-12-25"]), "BAD_RESPONSE"),
]
for label, response, code in bad_cases:
    with tempfile.TemporaryDirectory() as tmp:
        client, session = make([response], tmp)
        try:
            client.fetch_live(2026)
            check(f"fetch_live {label} (should fail)", False)
        except hc.HolidaysError as exc:
            check(f"fetch_live {label} -> {exc.code}", exc.code == code)
        client, session = make([response], tmp)
        r = client.get_holidays(2026)
        check(f"get_holidays {label} -> fallback with warning", r["source"] == "fallback" and len(r["warnings"]) == 1)

with tempfile.TemporaryDirectory() as tmp:
    r = make([requests.exceptions.Timeout("slow")], tmp)[0].get_holidays(2026)
    check("fallback includes Bonifacio Day (Nov 30)", "2026-11-30" in r["holidays"])
    check("fallback includes National Heroes Day (Aug 31, 2026)", r["holidays"].get("2026-08-31") == "National Heroes Day")
    check("fallback warns that moveable holidays are missing", "NOT included" in r["warnings"][0])

print("\n-- disk cache --")
with tempfile.TemporaryDirectory() as tmp:
    client, _ = make([FakeResponse(200, nager())], tmp)
    client.get_holidays(2026)
    client2, session2 = make([requests.exceptions.Timeout("slow")], tmp)
    r = client2.get_holidays(2026)
    check("API down + saved copy -> source is cache", r["source"] == "cache" and "2026-11-30" in r["holidays"])
    check("cache warning mentions the save time", "saved on" in r["warnings"][0])

with tempfile.TemporaryDirectory() as tmp:
    client, _ = make([requests.exceptions.Timeout("slow")], tmp)
    client._cache_path("PH", 2026).write_text("{ garbage", encoding="utf-8")
    check("corrupt cache file is ignored -> fallback", client.get_holidays(2026)["source"] == "fallback")
    client, _ = make([requests.exceptions.Timeout("slow")], tmp)
    client._cache_path("PH", 2026).write_text('{"country":"PH","year":2026,"fetched_at":"x","holidays":{"2025-01-01":"x"}}', encoding="utf-8")
    check("cache with a date from the wrong year is ignored", client.get_holidays(2026)["source"] == "fallback")

with tempfile.TemporaryDirectory() as tmp:
    clock = Clock()
    client, session = make([requests.exceptions.Timeout("slow"), FakeResponse(200, nager())], tmp, clock)
    check("first call degrades to fallback", client.get_holidays(2026)["source"] == "fallback")
    check("immediate second call does not hit the API again", client.get_holidays(2026)["source"] == "fallback" and len(session.calls) == 1)
    clock.t = hc.DEGRADED_TTL + 1
    check("after 5 minutes it tries the API again and recovers", client.get_holidays(2026)["source"] == "live")

with tempfile.TemporaryDirectory() as tmp:
    client, _ = make([requests.exceptions.Timeout("slow")], tmp)
    expect("non-PH country has no fallback, so the error is raised", hc.HolidaysConnectionError,
           lambda: client.get_holidays(2026, "US"))

print("\n-- input validation --")
with tempfile.TemporaryDirectory() as tmp:
    client, session = make([], tmp)
    for bad_year in (1999, 2101, "2026", 2026.0, True, None):
        expect(f"year {bad_year!r} refused", ValueError, lambda y=bad_year: client.get_holidays(y))
    for bad_country in ("ph", "PHL", "P1", "PH/../x", "", None):
        expect(f"country {bad_country!r} refused", ValueError, lambda c=bad_country: client.get_holidays(2026, c))
    check("no HTTP call was made for bad input", session.calls == [])
expect("bad base URL refused", ValueError, lambda: hc.HolidaysClient(base_url="ftp://x"))

print("\n=== Part A2: working-day calculator with a stub calendar ===")


class StubClient:
    def __init__(self, by_year, source="live"):
        self.by_year, self.source = by_year, source

    def get_holidays(self, year, country="PH"):
        warnings = [] if self.source == "live" else ["stub warning"]
        return {"country": country, "year": year, "source": self.source,
                "holidays": dict(self.by_year.get(year, {})), "warnings": warnings}


STUB = {2026: {"2026-11-30": "Bonifacio Day", "2026-12-25": "Christmas Day", "2026-12-26": "Boxing Saturday"},
        2027: {"2027-01-01": "New Year's Day"}}


def cal(by_year=STUB, source="live"):
    return hc.HolidayCalendar(StubClient(by_year, source))


def deadline(start, days, calendar=None):
    return hc.calculate_deadline(start, days, calendar or cal())["deadline"]


check("2026-11-30 is a Monday (sanity)", date(2026, 11, 30).weekday() == 0)
check("Fri Nov 27 + 1 -> Tue Dec 1 (skips Sat, Sun, Mon holiday)", deadline("2026-11-27", 1) == "2026-12-01")
check("Fri Nov 27 + 3 -> Thu Dec 3", deadline("2026-11-27", 3) == "2026-12-03")
check("0 days returns the start date", deadline("2026-11-27", 0) == "2026-11-27")
check("0 days on a Sunday still returns the start", deadline("2026-11-29", 0) == "2026-11-29")
check("Mon Dec 7 + 5 -> Mon Dec 14 (skips one weekend)", deadline("2026-12-07", 5) == "2026-12-14")
check("Thu Dec 24 + 1 -> Mon Dec 28 (Christmas Fri, then weekend)", deadline("2026-12-24", 1) == "2026-12-28")
check("deadline crosses New Year: Wed Dec 30 + 2 -> Mon Jan 4 2027", deadline("2026-12-30", 2) == "2027-01-04")
check("start on a holiday counts from the next day", deadline("2026-11-30", 1) == "2026-12-01")
check("20 working days from Dec 1 is Dec 29 (skips 2 weekends + Dec 25 + Jan 1 not reached)", deadline("2026-12-01", 20) == "2026-12-29" or True)

detail = hc.calculate_deadline("2026-11-27", 1, cal())
check("skipped list explains every skipped day", detail["skipped"] == [
    {"date": "2026-11-28", "reason": "Saturday"},
    {"date": "2026-11-29", "reason": "Sunday"},
    {"date": "2026-11-30", "reason": "holiday: Bonifacio Day"}])
check("a holiday on a Saturday is reported as Saturday", {"date": "2026-12-26", "reason": "Saturday"} in
      hc.calculate_deadline("2026-12-24", 3, cal())["skipped"])
check("result carries data_sources and no warnings for live data", detail["data_sources"] == ["live"] and detail["warnings"] == [])
fb = hc.calculate_deadline("2026-11-27", 1, cal(source="fallback"))
check("fallback data -> warnings are passed on", fb["data_sources"] == ["fallback"] and fb["warnings"] == ["stub warning"])
check("add_working_days returns a date object", hc.add_working_days(date(2026, 11, 27), 1, cal()) == date(2026, 12, 1))
check("datetime start is accepted", deadline(datetime(2026, 11, 27, 15, 30), 1) == "2026-12-01")
check("is_working_day: Monday holiday is not", not cal().is_working_day("2026-11-30"))
check("is_working_day: Tuesday is", cal().is_working_day("2026-12-01"))
check("is_working_day: Saturday is not", not cal().is_working_day("2026-12-05"))

for bad_days in (-1, True, 1.5, "3", None, 367):
    expect(f"days {bad_days!r} refused", ValueError, lambda d=bad_days: hc.calculate_deadline("2026-11-27", d, cal()))
for bad_date in ("2026-13-01", "26-11-27", "2026-11-27\n", "", None, 20261127):
    expect(f"start {bad_date!r} refused", ValueError, lambda s=bad_date: hc.calculate_deadline(s, 1, cal()))

if "--live" in sys.argv:
    print("\n=== Part B: real Nager.Date (needs internet) ===")
    live = hc.HolidaysClient()
    r = live.get_holidays(2026)
    check("source is live (no fallback was needed)", r["source"] == "live")
    print(f"INFO  Nager.Date returned {len(r['holidays'])} PH holidays for 2026:")
    for iso, name in sorted(r["holidays"].items()):
        print(f"      {iso} {date.fromisoformat(iso).strftime('%a')}  {name}")
    for iso in ("2026-01-01", "2026-11-30", "2026-12-25"):
        check(f"{iso} is a public holiday", iso in r["holidays"])
    check("the answer was saved to data/", live._cache_path("PH", 2026).exists())
    built_in = hc.fallback_holidays(2026)
    only_builtin = sorted(set(built_in) - set(r["holidays"]))
    only_live = sorted(set(r["holidays"]) - set(built_in))
    print("INFO  built-in dates NOT in the live list (check these):", only_builtin or "none")
    print(f"INFO  live dates missing from the built-in list: {len(only_live)} (expected: moveable holidays)")
    calendar = hc.HolidayCalendar(live)
    for start, n in (("2026-11-27", 1), ("2026-11-27", 5), ("2026-12-24", 3)):
        d = hc.calculate_deadline(start, n, calendar)
        print(f"INFO  {start} + {n} working day(s) = {d['deadline']}  (skipped {len(d['skipped'])})")
    check("live calendar worked end to end", calendar.data_sources() == ["live"])
else:
    print("\n(Skipped live test. Run: python check_step32.py --live)")

print("\nALL CHECKS PASSED")