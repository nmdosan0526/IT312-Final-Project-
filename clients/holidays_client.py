"""Nager.Date public-holiday client and working-day deadline calculator (R6).

Holiday source order (decision D47):
  1. in-memory copy (24 h for live data, 5 min for degraded data)
  2. live API: GET <base>/PublicHolidays/<year>/<country>   (no key needed)
  3. last good copy saved on disk (data/holidays_<country>_<year>.json)
  4. built-in FIXED-DATE list (PH only). It is incomplete on purpose: Holy Week, Eid and
     other moveable holidays are missing, so every result then carries a warning.

Working-day rule (decision D49): the start day is not counted; counting begins the next
calendar day; Saturdays, Sundays and public holidays are skipped; days=0 returns the start.
"""
import copy
import json
import os
import re
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DEFAULT_BASE_URL = "https://date.nager.at/api/v3"
DEFAULT_COUNTRY = "PH"
CONNECT_TIMEOUT = 3.0
READ_TIMEOUT = 10.0
LIVE_TTL = 24 * 3600      # seconds a live answer stays in memory
DEGRADED_TTL = 300        # seconds a cache/fallback answer stays in memory
MIN_YEAR, MAX_YEAR = 2000, 2100
MAX_WORKING_DAYS = 366

_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_COUNTRY_RE = re.compile(r"[A-Z]{2}")
_DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


class HolidaysError(Exception):
    code = "HOLIDAYS_ERROR"

    def __init__(self, message, status=None):
        super().__init__(message)
        self.message = message
        self.status = status


class HolidaysConnectionError(HolidaysError):   # timeout, DNS failure, refused connection
    code = "CONNECTION"


class HolidaysHttpError(HolidaysError):         # any non-200 status
    code = "HTTP_ERROR"


class HolidaysBadResponse(HolidaysError):       # bad JSON or wrong shape
    code = "BAD_RESPONSE"


# ------------------------------------------------------------ small helpers

def parse_date(value):
    """Accept a date, a datetime, or 'YYYY-MM-DD'. Anything else raises ValueError."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and _DATE_RE.fullmatch(value):
        return date.fromisoformat(value)   # raises ValueError for 2026-13-01
    raise ValueError("date must look like 2026-11-27")


def _check_year(year):
    if isinstance(year, bool) or not isinstance(year, int) or not MIN_YEAR <= year <= MAX_YEAR:
        raise ValueError(f"year must be a whole number from {MIN_YEAR} to {MAX_YEAR}")
    return year


def _check_country(country):
    if not isinstance(country, str) or _COUNTRY_RE.fullmatch(country) is None:
        raise ValueError("country must be a 2-letter upper-case code such as PH")
    return country


def last_monday_of_august(year):
    """National Heroes Day (last Monday of August)."""
    d = date(year, 8, 31)
    while d.weekday() != 0:
        d -= timedelta(days=1)
    return d


_FIXED_FALLBACK = (
    (1, 1, "New Year's Day"),
    (4, 9, "Araw ng Kagitingan"),
    (5, 1, "Labor Day"),
    (6, 12, "Independence Day"),
    (8, 21, "Ninoy Aquino Day"),
    (11, 1, "All Saints' Day"),
    (11, 30, "Bonifacio Day"),
    (12, 8, "Feast of the Immaculate Conception"),
    (12, 25, "Christmas Day"),
    (12, 30, "Rizal Day"),
)


def fallback_holidays(year):
    """Built-in FIXED-DATE PH holidays. Incomplete by design (no Holy Week, no Eid)."""
    _check_year(year)
    result = {date(year, m, d).isoformat(): name for m, d, name in _FIXED_FALLBACK}
    result[last_monday_of_august(year).isoformat()] = "National Heroes Day"
    return result


def parse_holiday_list(body, year):
    """Turn the Nager.Date JSON into {'YYYY-MM-DD': name}. Strict: any bad entry rejects all."""
    if not isinstance(body, list) or not body:
        raise HolidaysBadResponse("holiday response must be a non-empty JSON list")
    result = {}
    for item in body:
        if not isinstance(item, dict):
            raise HolidaysBadResponse("a holiday entry is not an object")
        text = item.get("date")
        if not isinstance(text, str) or _DATE_RE.fullmatch(text) is None:
            raise HolidaysBadResponse("a holiday entry has a missing or malformed date")
        try:
            parsed = date.fromisoformat(text)
        except ValueError:
            raise HolidaysBadResponse("a holiday entry has an impossible date")
        if parsed.year != year:
            raise HolidaysBadResponse(f"a holiday entry is outside {year}")
        name = item.get("name") or item.get("localName")
        name = name.strip()[:100] if isinstance(name, str) and name.strip() else "Public holiday"
        if text in result:
            if name not in result[text]:
                result[text] = f"{result[text]} / {name}"
        else:
            result[text] = name
    return result


# -------------------------------------------------------------------- client

class HolidaysClient:
    def __init__(self, base_url=None, session=None, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
                 cache_dir=None, clock=time.monotonic):
        base_url = base_url or os.environ.get("HOLIDAYS_BASE_URL") or DEFAULT_BASE_URL
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("HOLIDAYS_BASE_URL must start with http:// or https://")
        self.base_url = base_url.rstrip("/")
        self.session = session if session is not None else requests.Session()
        self.timeout = timeout
        self.cache_dir = Path(cache_dir) if cache_dir else ROOT / "data"
        self.clock = clock
        self._memory = {}

    # ---------------------------------------------------------------- live call
    def fetch_live(self, year, country=DEFAULT_COUNTRY):
        """One call to Nager.Date. Raises a HolidaysError subclass on any problem."""
        year, country = _check_year(year), _check_country(country)
        url = f"{self.base_url}/PublicHolidays/{year}/{country}"
        try:
            resp = self.session.get(url, headers={"Accept": "application/json"}, timeout=self.timeout)
        except requests.exceptions.Timeout:
            raise HolidaysConnectionError("the holiday API timed out")
        except requests.exceptions.RequestException as exc:
            raise HolidaysConnectionError(f"cannot reach the holiday API ({type(exc).__name__})")
        if resp.status_code != 200:
            raise HolidaysHttpError(f"holiday API answered with HTTP {resp.status_code}", status=resp.status_code)
        try:
            body = resp.json()
        except ValueError:
            raise HolidaysBadResponse("holiday API sent a 200 response that is not valid JSON")
        return parse_holiday_list(body, year)

    # --------------------------------------------------------------- disk cache
    def _cache_path(self, country, year):
        return self.cache_dir / f"holidays_{country}_{year}.json"

    def _save_cache(self, country, year, holidays):
        """Best effort. A failed save never breaks a request."""
        payload = {"country": country, "year": year,
                   "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "holidays": holidays}
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(dir=self.cache_dir, suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=1)
            os.replace(tmp_name, self._cache_path(country, year))   # atomic swap
        except OSError:
            pass

    def _load_cache(self, country, year):
        """Return (holidays, fetched_at) from a valid cache file, else None."""
        try:
            data = json.loads(self._cache_path(country, year).read_text(encoding="utf-8"))
            if (not isinstance(data, dict) or data.get("country") != country or data.get("year") != year
                    or not isinstance(data.get("holidays"), dict) or not data["holidays"]
                    or not isinstance(data.get("fetched_at"), str)):
                return None
            for key, value in data["holidays"].items():
                if not isinstance(key, str) or _DATE_RE.fullmatch(key) is None or not isinstance(value, str):
                    return None
                if date.fromisoformat(key).year != year:
                    return None
            return data["holidays"], data["fetched_at"]
        except (OSError, ValueError):
            return None

    # ------------------------------------------------------------ main entrance
    def get_holidays(self, year, country=DEFAULT_COUNTRY):
        """Holidays for one year. Returns:
            {"country", "year", "source": "live"|"cache"|"fallback",
             "holidays": {"YYYY-MM-DD": name}, "warnings": [text, ...]}
        Never raises for network or API problems (it degrades instead). It raises ValueError for a bad
        year/country, and re-raises the API error for non-PH countries that have no fallback."""
        year, country = _check_year(year), _check_country(country)
        key = (country, year)
        hit = self._memory.get(key)
        if hit is not None and self.clock() < hit[0]:
            return copy.deepcopy(hit[1])

        try:
            holidays = self.fetch_live(year, country)
        except HolidaysError as exc:
            result = self._degraded(year, country, exc)
            ttl = DEGRADED_TTL
        else:
            self._save_cache(country, year, holidays)
            result = {"country": country, "year": year, "source": "live",
                      "holidays": holidays, "warnings": []}
            ttl = LIVE_TTL
        self._memory[key] = (self.clock() + ttl, result)
        return copy.deepcopy(result)

    def _degraded(self, year, country, exc):
        cached = self._load_cache(country, year)
        if cached is not None:
            holidays, fetched_at = cached
            return {"country": country, "year": year, "source": "cache", "holidays": holidays,
                    "warnings": [f"Live holiday list unavailable ({exc.code}); using the copy saved on {fetched_at}."]}
        if country != DEFAULT_COUNTRY:
            raise exc
        return {"country": country, "year": year, "source": "fallback",
                "holidays": fallback_holidays(year),
                "warnings": [f"Live holiday list unavailable ({exc.code}) and no saved copy exists. "
                             "Using the built-in fixed-date list: Holy Week, Eid and other moveable "
                             "holidays are NOT included, so the deadline may fall on a real holiday."]}


# ------------------------------------------------------- working-day calendar

class HolidayCalendar:
    """Loads each needed year once (so a deadline that crosses New Year works)."""

    def __init__(self, client=None, country=DEFAULT_COUNTRY):
        self.client = client if client is not None else HolidaysClient()
        self.country = _check_country(country)
        self._years = {}

    def _year(self, year):
        if year not in self._years:
            self._years[year] = self.client.get_holidays(year, self.country)
        return self._years[year]

    def holiday_name(self, day):
        """Holiday name for a date, or None."""
        return self._year(day.year)["holidays"].get(day.isoformat())

    def is_working_day(self, day):
        day = parse_date(day)
        return day.weekday() < 5 and self.holiday_name(day) is None

    def data_sources(self):
        return sorted({r["source"] for r in self._years.values()})

    def warnings(self):
        seen = []
        for r in self._years.values():
            for w in r["warnings"]:
                if w not in seen:
                    seen.append(w)
        return seen


def calculate_deadline(start, days, calendar):
    """Advance `days` working days from `start`. Returns a dict the API can send as JSON:
        {"start", "working_days", "deadline", "skipped": [{"date", "reason"}], "data_sources", "warnings"}
    """
    start = parse_date(start)
    if isinstance(days, bool) or not isinstance(days, int) or not 0 <= days <= MAX_WORKING_DAYS:
        raise ValueError(f"working days must be a whole number from 0 to {MAX_WORKING_DAYS}")
    current, counted, skipped = start, 0, []
    while counted < days:
        current += timedelta(days=1)
        if current.weekday() >= 5:
            skipped.append({"date": current.isoformat(), "reason": _DAY_NAMES[current.weekday()]})
            continue
        name = calendar.holiday_name(current)
        if name is not None:
            skipped.append({"date": current.isoformat(), "reason": f"holiday: {name}"})
            continue
        counted += 1
    return {"start": start.isoformat(), "working_days": days, "deadline": current.isoformat(),
            "skipped": skipped, "data_sources": calendar.data_sources(), "warnings": calendar.warnings()}


def add_working_days(start, days, calendar):
    """Same as calculate_deadline, but returns only the deadline as a date."""
    return date.fromisoformat(calculate_deadline(start, days, calendar)["deadline"])


def main(argv=None):
    """python -m clients.holidays_client 2026-11-27 3"""
    import sys
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print("Usage: python -m clients.holidays_client <start YYYY-MM-DD> <working days>")
        return 1
    try:
        result = calculate_deadline(args[0], int(args[1]), HolidayCalendar())
    except ValueError as exc:
        print("Error:", exc)
        return 1
    print(f"Start {result['start']} + {result['working_days']} working day(s) = {result['deadline']}")
    for s in result["skipped"]:
        print(f"  skipped {s['date']}: {s['reason']}")
    print("Holiday data:", ", ".join(result["data_sources"]))
    for w in result["warnings"]:
        print("WARNING:", w)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())