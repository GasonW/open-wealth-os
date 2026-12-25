"""Expected completed equity sessions. Calendar references in MARKET_RESILIENCE.md."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

VENUES = {"USD": "美股", "CNY": "A股", "HKD": "港股"}
CLOSE = {"美股": ("America/New_York", 16), "港股": ("Asia/Hong_Kong", 16), "A股": ("Asia/Shanghai", 15)}
HOLIDAYS = {
    ("美股", 2026): "0101 0119 0216 0403 0525 0619 0703 0907 1126 1225",
    ("美股", 2027): "0101 0118 0215 0326 0531 0618 0705 0906 1125 1224",
    ("港股", 2026): "0101 0217 0218 0219 0403 0406 0407 0501 0525 0619 0701 1001 1019 1225",
    ("港股", 2027): "0101 0208 0209 0326 0329 0405 0513 0609 0701 0916 1001 1008 1227",
    ("A股", 2026): "0101 0102 0216 0217 0218 0219 0220 0223 0406 0501 0504 0505 0619 0925 1001 1002 1005 1006 1007",
    ("A股", 2027): "0101 0205 0208 0209 0210 0211 0212 0405 0503 0504 0505 0609 0915 1001 1004 1005 1006 1007",
}
EARLY = {"美股": (13, {"2026-11-27", "2026-12-24", "2027-11-26"}),
         "港股": (12, {"2026-02-16", "2026-12-24", "2026-12-31", "2027-02-05", "2027-12-24", "2027-12-31"})}


def session(venue, day, calendar):
    if day.weekday() >= 5 or day.strftime("%m%d") in HOLIDAYS.get((venue, day.year), "").split():
        return False
    # Workspace mappings are inclusive only at the right end (last session, closed through].
    return not any(anchor < str(day) <= end for anchor, end in calendar.get(venue, {}).items()
                   if isinstance(end, str))


def expected_session(venue, through, calendar, now=None):
    zone, hour = CLOSE[venue]
    local = (now or datetime.now().astimezone()).astimezone(ZoneInfo(zone))
    early_hour, days = EARLY.get(venue, (hour, ()))
    # Allow 20 minutes for closing auctions and publication.
    cutoff = time(early_hour if str(local.date()) in days else hour, 20)
    day = min(through, local.date() - timedelta(days=int(local.time() < cutoff)))
    while day > date.min and not session(venue, day, calendar):
        day -= timedelta(days=1)
    return day
