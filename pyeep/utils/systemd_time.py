import re
import itertools
from collections.abc import Generator, Iterator, Iterable
import datetime as dt
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pathlib import Path

import pytz


# Reference: src/basic/time-util.c as of systemd 257.13

MSEC_PER_SEC = 1000
USEC_PER_SEC = 1_000_000
USEC_PER_MSEC = 1_000
NSEC_PER_SEC = 1_000_000_000
NSEC_PER_MSEC = 1_000_000
NSEC_PER_USEC = 1_000

USEC_PER_MINUTE = 60 * USEC_PER_SEC
NSEC_PER_MINUTE = 60 * NSEC_PER_SEC
USEC_PER_HOUR = 60 * USEC_PER_MINUTE
NSEC_PER_HOUR = 60 * NSEC_PER_MINUTE
USEC_PER_DAY = 24 * USEC_PER_HOUR
NSEC_PER_DAY = 24 * NSEC_PER_HOUR
USEC_PER_WEEK = 7 * USEC_PER_DAY
NSEC_PER_WEEK = 7 * NSEC_PER_DAY
USEC_PER_MONTH = 2629800 * USEC_PER_SEC
NSEC_PER_MONTH = 2629800 * NSEC_PER_SEC
USEC_PER_YEAR = 31557600 * USEC_PER_SEC
NSEC_PER_YEAR = 31557600 * NSEC_PER_SEC

DAYS_PER_MONTH = 30.44
DAYS_PER_YEAR = 365.25

EPOCH_NAIVE = dt.datetime(1970, 1, 1, 0, 0, 0)


re_timespan = re.compile(
    r"""
    \s*
    (?P<value>(?:\+?[0-9.]*)[0-9]|infinity)\s*
    (?P<unit>
    usec|us|\u03bcs|\u00b5s
    |msec|ms
    |seconds|second|sec|s
    |minutes|minute|min|m
    |hours|hour|hr|h
    |days|day|d
    |weeks|week|w
    |months|month|M
    |years|year|y
    )?
    \s*
    """,
    re.VERBOSE,
)


def tokenize_timespan(value: str) -> Generator[tuple[str, str]]:
    """Split a timespan into a sequence of (value, unit)."""
    pos = 0
    while pos < len(value):
        if not (mo := re_timespan.match(value, pos)):
            raise ValueError(f"invalid timespan: {value!r}")
        yield mo.group("value"), mo.group("unit")
        pos = mo.end(0)


def timespan_item_to_timedelta(value: str, unit: str) -> dt.timedelta:
    """Convert a value with unit to a timedelta."""
    if value == "infinity":
        return dt.timedelta.max
    try:
        match unit:
            case "usec" | "us" | "\u03bcs" | "\u00b5s":
                if "." in value:
                    return dt.timedelta(microseconds=float(value))
                else:
                    return dt.timedelta(microseconds=int(value))
            case "msec" | "ms":
                if "." in value:
                    return dt.timedelta(
                        microseconds=float(value) * USEC_PER_MSEC
                    )
                else:
                    return dt.timedelta(microseconds=int(value) * USEC_PER_MSEC)
            case "seconds" | "second" | "sec" | "s" | None:
                if "." in value:
                    return dt.timedelta(seconds=float(value))
                else:
                    return dt.timedelta(seconds=int(value))
            case "minutes" | "minute" | "min" | "m":
                if "." in value:
                    return dt.timedelta(minutes=float(value))
                else:
                    return dt.timedelta(minutes=int(value))
            case "hours" | "hour" | "hr" | "h":
                if "." in value:
                    return dt.timedelta(hours=float(value))
                else:
                    return dt.timedelta(hours=int(value))
            case "days" | "day" | "d":
                if "." in value:
                    return dt.timedelta(days=float(value))
                else:
                    return dt.timedelta(days=int(value))
            case "weeks" | "week" | "w":
                if "." in value:
                    return dt.timedelta(days=float(value) * 7)
                else:
                    return dt.timedelta(days=int(value) * 7)
            case "months" | "month" | "M":
                # Defined as 30.44 days
                return dt.timedelta(days=float(value) * DAYS_PER_MONTH)
            case "years" | "year" | "y":
                # Defined as 365.25 days
                return dt.timedelta(days=float(value) * DAYS_PER_YEAR)
            case _:
                raise ValueError(f"invalid timespan unit: {unit!r}")
    except OverflowError:
        raise ValueError(f"invalid timespan: {value + unit!r}")


def tokenized_timespans_to_timedeltas(
    values: Iterator[tuple[str, str]],
) -> Generator[dt.timedelta]:
    """Convert tokenized timespans to timedeltas."""
    for value, unit in values:
        yield timespan_item_to_timedelta(value, unit)


def parse_timespan(value: str) -> dt.timedelta:
    """
    Parse a timespan into a timedelta.

    See "PARSING TIME SPANS" in ``systemd.time(7)``.

    Values of ``"infinity"`` are parsed as ``timedelta.max``.
    """
    res: dt.timedelta | None = None
    for td in tokenized_timespans_to_timedeltas(tokenize_timespan(value)):
        if res is None:
            res = td
        elif res is not None and (
            res == dt.timedelta.max or td == dt.timedelta.max
        ):
            raise ValueError(f"invalid timespan: {value!r}")
        else:
            res += td
    if res is None:
        raise ValueError(f"invalid timespan: {value!r}")
    return res


re_timezone = re.compile(
    r"""
    (?<=[a-z0-9])
    (?:
      Z
      |\s?[+-][0-9:]+
      |\s[A-Za-z_/]+
    )$
    """,
    re.VERBOSE,
)


def lookup_timezone(zone: str) -> dt.tzinfo:
    """Instantiate a timezone from a string."""
    if not zone:
        raise ValueError(f"Invalid timezone: {zone!r}")

    if zone in ("Z", "UTC"):
        return dt.UTC

    if zone[0] in ("+", "-"):
        match len(zone):
            case 6:
                if zone[3] != ":":
                    raise ValueError(f"Invalid timezone: {zone!r}")
                minutes = int(zone[1:3]) * 60 + int(zone[4:6])
            case 5:
                minutes = int(zone[1:3]) * 60 + int(zone[3:5])
            case 3:
                minutes = int(zone[1:3]) * 60
            case _:
                raise ValueError(f"Invalid timezone: {zone!r}")

        if zone[0] == "-":
            minutes = -minutes
        return dt.timezone(dt.timedelta(minutes=minutes), name=zone)

    return ZoneInfo(zone)


def get_system_timezone_name() -> str | None:
    """
    Try to find the default timezone name of the current system.

    :returns: the timezone name, or None if it could not be looked up.
    """
    localtime = Path("/etc/localtime")
    if not localtime.is_symlink():
        return None
    target = localtime.readlink()
    return f"{target.parent.name}/{target.name}"


def lookup_timezone_alias(at: dt.datetime, zone: str) -> dt.datetime | None:
    """
    Look up a timezone from a point in time and an alias.

    This tries harder by iterating pytz.common_timezones and checking the alias
    for the given time. For example, in Europe CET exists only in
    winter, CEST only in summer.

    :returns: The time with timezone, or None if the alias was not found
    """
    names: Iterable[str] = pytz.common_timezones
    if system_name := get_system_timezone_name():
        names = itertools.chain((system_name,), pytz.common_timezones)
    for name in names:
        sample = at.replace(tzinfo=ZoneInfo(name))
        if sample.strftime("%Z") == zone:
            return sample
    return None


def split_timezone(value: str) -> tuple[str, str | None]:
    """Split a timezone from a timestamp."""
    if not (mo := re_timezone.search(value)):
        return value, None

    stamp, zone = value[: mo.start(0)], value[mo.start(0) :]
    zone = zone.strip()
    # Deal with "left" and "ago" possibly posing as timezones in valid systemd
    # timestamps
    if zone in ("", "left", "ago"):
        return value, None
    return stamp, zone


def now() -> dt.datetime:
    """Return the current naive datetime."""
    return dt.datetime.now()


def today() -> dt.datetime:
    """Return the naive datetime of midnight today."""
    return now().replace(hour=0, minute=0, second=0, microsecond=0)


re_timestamp = re.compile(
    r"""
        (?P<time>
            (?P<ymd_HMS>\d{2}-\d{2}-\d{2}\s\d{2}:\d{2}:\d{2})
          | (?P<Ymd_HMS>\d{4}-\d{2}-\d{2}\s\d{2}:\d{2}:\d{2})
          | (?P<ymd_HM>\d{2}-\d{2}-\d{2}\s\d{2}:\d{2})
          | (?P<Ymd_HM>\d{4}-\d{2}-\d{2}\s\d{2}:\d{2})
          | (?P<ymdTHMS>\d{2}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})
          | (?P<YmdTHMS>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})
          | (?P<ymdTHM>\d{2}-\d{2}-\d{2}T\d{2}:\d{2})
          | (?P<YmdTHM>\d{4}-\d{2}-\d{2}T\d{2}:\d{2})
          | (?P<ymd>\d{2}-\d{2}-\d{2})
          | (?P<Ymd>\d{4}-\d{2}-\d{2})
          | (?P<HMS>\d{2}:\d{2}:\d{2})
          | (?P<HM>\d{2}:\d{2})
          | (?P<bdHMS>\w+ \d{2} \d{2}:\d{2}:\d{2})
        )
        (?P<usecs>\.\d+)?
        """,
    re.VERBOSE,
)

STRPTIME_FORMATS = {
    "ymd_HMS": "%y-%m-%d %H:%M:%S",
    "Ymd_HMS": "%Y-%m-%d %H:%M:%S",
    "ymd_HM": "%y-%m-%d %H:%M",
    "Ymd_HM": "%Y-%m-%d %H:%M",
    "ymdTHMS": "%y-%m-%dT%H:%M:%S",
    "YmdTHMS": "%Y-%m-%dT%H:%M:%S",
    "ymdTHM": "%y-%m-%dT%H:%M",
    "YmdTHM": "%Y-%m-%dT%H:%M",
    "ymd": "%y-%m-%d",
    "Ymd": "%Y-%m-%d",
    "HMS": "%H:%M:%S",
    "HM": "%H:%M",
    "bdHMS": "%b %d %H:%M:%S",
}

WEEKDAYS = {
    "Monday": 0,
    "Mon": 0,
    "Tuesday": 1,
    "Tue": 1,
    "Wednesday": 2,
    "Wed": 2,
    "Thursday": 3,
    "Thu": 3,
    "Friday": 4,
    "Fri": 4,
    "Saturday": 5,
    "Sat": 5,
    "Sunday": 6,
    "Sun": 6,
}

re_weekdays = re.compile(rf"(?P<day>{"|".join(WEEKDAYS.keys())})\s")


def parse_timestamp_without_timezone(value: str) -> dt.datetime:
    """
    Parse a timestamp, without a timezone.

    See "PARSING TIMESTAMPS" in ``systemd.time(7)``.

    :returns: a naive datetime
    """

    if value.startswith("@"):
        # Yes, systemd-analyze timestamp "@3y" works
        return EPOCH_NAIVE + parse_timespan(value[1:])

    if value == "now":
        return now()

    if value.startswith("+"):
        return now() + parse_timespan(value[1:])

    if value.startswith("-"):
        return now() - parse_timespan(value[1:])

    if (ts_ago := value.removesuffix(" ago")) != value:
        return now() - parse_timespan(ts_ago)
    if (ts_left := value.removesuffix(" left")) != value:
        return now() + parse_timespan(ts_left)

    if value == "today":
        return today()
    if value == "yesterday":
        return today() - dt.timedelta(days=1)
    if value == "tomorrow":
        return today() + dt.timedelta(days=1)

    # Remove leading weekday, if present
    weekday: int | None = None
    if mo := re_weekdays.match(value):
        value = value[mo.end(0) :]
        weekday = WEEKDAYS[mo.group("day")]

    if not (mo := re_timestamp.fullmatch(value)):
        raise ValueError(f"Invalid timestamp: {value!r}")

    base: dt.datetime | None = None
    for name, strptime_format in STRPTIME_FORMATS.items():
        if mo.group(name):
            base = dt.datetime.strptime(mo.group("time"), strptime_format)
            # Some formats require adjustment
            match (name):
                case "HMS" | "HM":
                    base = now().replace(
                        hour=base.hour, minute=base.minute, second=base.second
                    )
                case "bdHMS":
                    base = base.replace(year=now().year)

    if base is None:
        raise ValueError(f"Invalid timestamp: {value!r}")

    # Add mo.group("usecs") if present
    if mo.group("usecs"):
        base = base.replace(
            microsecond=round(float(mo.group("usecs")) * USEC_PER_SEC)
        )
    else:
        base = base.replace(microsecond=0)

    # If there was a weekday, enforce its correctness
    if weekday is not None:
        if base.weekday() != weekday:
            raise ValueError(f"Invalid timestamp: {value!r}")

    return base


def parse_timestamp(value: str) -> dt.datetime:
    """
    Parse a timestamp.

    See "PARSING TIMESTAMPS" in ``systemd.time(7)``.

    :returns: the datetime, with timezone information
    """
    # Allowed syntaxes:
    #
    #   2012-09-22 16:34:22.1[2[3[4[5[6]]]]]
    #   2012-09-22 16:34:22  (µsec will be set to 0)
    #   2012-09-22 16:34     (seconds will be set to 0)
    #   2012-09-22T16:34:22.1[2[3[4[5[6]]]]]
    #   2012-09-22T16:34:22  (µsec will be set to 0)
    #   2012-09-22T16:34     (seconds will be set to 0)
    #   2012-09-22           (time will be set to 00:00:00)
    #   16:34:22             (date will be set to today)
    #   16:34                (date will be set to today, seconds to 0)
    #   now
    #   yesterday            (time is set to 00:00:00)
    #   today                (time is set to 00:00:00)
    #   tomorrow             (time is set to 00:00:00)
    #   +5min
    #   -5days
    #   @2147483647          (seconds since epoch)
    #
    # Note, on DST change, 00:00:00 may not exist and in that case the time part may be shifted.
    # E.g. "Sun 2023-03-13 America/Havana" is parsed as "Sun 2023-03-13 01:00:00 CDT".
    #
    # A simplified strptime-spelled RFC3339 ABNF looks like
    #   "%Y-%m-%d" "T" "%H" ":" "%M" ":" "%S" [".%N"] ("Z" / (("+" / "-") "%H:%M"))
    # We additionally allow no seconds and inherited timezone
    # for symmetry with our other syntaxes and improved interactive usability:
    #   "%Y-%m-%d" "T" "%H" ":" "%M" ":" ["%S" [".%N"]] ["Z" / (("+" / "-") "%H:%M")]
    # RFC3339 defines time-secfrac to as "." 1*DIGIT, but we limit to 6 digits,
    # since we're limited to 1µs resolution.
    # We also accept "Sat 2012-09-22T16:34:22", RFC3339 warns against it.

    stamp, zone = split_timezone(value)
    base = parse_timestamp_without_timezone(stamp)
    if zone is None:
        return base.replace(tzinfo=dt.UTC)

    try:
        return base.replace(tzinfo=lookup_timezone(zone))
    except ZoneInfoNotFoundError:
        pass

    # Try harder to find a timezone alias based on the time
    if (aware := lookup_timezone_alias(base, zone)) is not None:
        return aware

    raise ValueError(f"Invalid timestamp: {value!r}")
