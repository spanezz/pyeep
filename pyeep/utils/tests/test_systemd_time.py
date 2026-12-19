# SPDX-License-Identifier: LGPL-2.1-or-later
# Python porting of system's src/test/test-time-util.c as of systemd 257.13

import datetime as dt
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

from .. import systemd_time
from ..systemd_time import (
    lookup_timezone,
    lookup_timezone_alias,
    split_timezone,
    tokenize_timespan,
    timespan_item_to_timedelta,
    parse_timespan,
    parse_timestamp,
    parse_timestamp_without_timezone,
    USEC_PER_MSEC,
    USEC_PER_SEC,
    USEC_PER_MINUTE,
    USEC_PER_YEAR,
    DAYS_PER_YEAR,
)


class ParseTimespanTests(unittest.TestCase):
    def test_tokenize_timespan(self) -> None:
        for value, expected in (
            ("5s", [("5", "s")]),
            ("5s500ms", [("5", "s"), ("500", "ms")]),
            (" 5s 500ms  ", [("5", "s"), ("500", "ms")]),
            (" 5.5s  ", [("5.5", "s")]),
            (" 5.5s 0.5ms ", [("5.5", "s"), ("0.5", "ms")]),
            (" .22s ", [(".22", "s")]),
            (" .50y ", [(".50", "y")]),
            ("2.5", [("2.5", None)]),
            (".7", [(".7", None)]),
            ("23us", [("23", "us")]),
            ("23\u03bcs", [("23", "μs")]),  # greek small letter mu
            ("23\u00b5s", [("23", "µs")]),  # micro symbol
            ("infinity", [("infinity", None)]),
            (" infinity ", [("infinity", None)]),
            ("+3.1s", [("+3.1", "s")]),
            ("3.1s.2", [("3.1", "s"), (".2", None)]),
            ("3.1 .2", [("3.1", None), (".2", None)]),
            ("3.1 sec .2 sec", [("3.1", "sec"), (".2", "sec")]),
            ("3.1 sec 1.2 sec", [("3.1", "sec"), ("1.2", "sec")]),
        ):
            with self.subTest(value=value):
                self.assertEqual(list(tokenize_timespan(value)), expected)

    def test_timespan_item_to_timedelta(self) -> None:
        for value, expected in (
            (("5", "s"), dt.timedelta(seconds=5)),
            (("500", "ms"), dt.timedelta(milliseconds=500)),
            (("5.5", "s"), dt.timedelta(seconds=5.5)),
            (("0.5", "ms"), dt.timedelta(milliseconds=0.5)),
            ((".22", "s"), dt.timedelta(seconds=0.22)),
            ((".50", "y"), dt.timedelta(days=0.5 * DAYS_PER_YEAR)),
            (("2.5", None), dt.timedelta(seconds=2.5)),
            ((".7", None), dt.timedelta(seconds=0.7)),
            (("23", "us"), dt.timedelta(microseconds=23)),
            (("23", "μs"), dt.timedelta(microseconds=23)),
            (("23", "µs"), dt.timedelta(microseconds=23)),
            (("infinity", None), dt.timedelta.max),
            (("infinity", None), dt.timedelta.max),
            (("+3.1", "s"), dt.timedelta(seconds=3.1)),
            (("3.1", "s"), dt.timedelta(seconds=3.1)),
            ((".2", None), dt.timedelta(seconds=0.2)),
            (("3.1", None), dt.timedelta(seconds=3.1)),
            ((".2", None), dt.timedelta(seconds=0.2)),
            (("3.1", "sec"), dt.timedelta(seconds=3.1)),
            ((".2", "sec"), dt.timedelta(seconds=0.2)),
            (("1.2", "sec"), dt.timedelta(seconds=1.2)),
        ):
            with self.subTest(value=value):
                self.assertEqual(timespan_item_to_timedelta(*value), expected)

    def test_valid(self) -> None:
        expected: float | dt.timedelta
        for value, expected in (
            ("5s", 5 * USEC_PER_SEC),
            ("5s500ms", 5 * USEC_PER_SEC + 500 * USEC_PER_MSEC),
            (" 5s 500ms  ", 5 * USEC_PER_SEC + 500 * USEC_PER_MSEC),
            (" 5.5s  ", 5 * USEC_PER_SEC + 500 * USEC_PER_MSEC),
            (" 5.5s 0.5ms ", 5 * USEC_PER_SEC + 500 * USEC_PER_MSEC + 500),
            (" .22s ", 220 * USEC_PER_MSEC),
            (" .50y ", USEC_PER_YEAR / 2),
            ("2.5", 2500 * USEC_PER_MSEC),
            (".7", 700 * USEC_PER_MSEC),
            ("23us", 23),
            ("23μs", 23),
            ("23µs", 23),
            ("infinity", dt.timedelta.max),
            (" infinity ", dt.timedelta.max),
            ("+3.1s", 3100 * USEC_PER_MSEC),
            ("3.1s.2", 3300 * USEC_PER_MSEC),
            ("3.1 .2", 3300 * USEC_PER_MSEC),
            ("3.1 sec .2 sec", 3300 * USEC_PER_MSEC),
            ("3.1 sec 1.2 sec", 4300 * USEC_PER_MSEC),
            ("1.1111111111111y", dt.timedelta(days=405, seconds=72000)),
        ):
            with self.subTest(value=value):
                if isinstance(expected, dt.timedelta):
                    self.assertEqual(parse_timespan(value), expected)
                else:
                    self.assertEqual(
                        parse_timespan(value),
                        dt.timedelta(microseconds=expected),
                    )

    def test_invalid(self) -> None:
        for value in (
            " xyz ",
            "",
            " . ",
            " 5. ",
            ".s ",
            "-5s ",
            "-0.3s ",
            "-0.0s ",
            "-0.-0s ",
            "0.-0s ",
            "3.-0s ",
            " infinity .7",
            ".3 infinity",
            "3.+1s",
            "3. 1s",
            "3.s",
            "12.34.56",
            "12..34",
            "..1234",
            "1234..",
            "11111111111111y",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_timespan(value)


class ParseTimestampTests(unittest.TestCase):
    def test_lookup_timezone(self) -> None:
        for value, expected in (
            ("UTC", dt.UTC),
            ("Z", dt.UTC),
            ("+00:00", dt.timezone(dt.timedelta(0), name="+00:00")),
            ("-00:00", dt.timezone(dt.timedelta(0), name="-00:00")),
            ("+0200", dt.timezone(dt.timedelta(hours=2), name="+0200")),
            ("+02:00", dt.timezone(dt.timedelta(hours=2), name="+02:00")),
            ("-06", dt.timezone(dt.timedelta(hours=-6), name="-06")),
            ("-06:00", dt.timezone(dt.timedelta(hours=-6), name="-06:00")),
            ("-0600", dt.timezone(dt.timedelta(hours=-6), name="-0600")),
            ("-08:00", dt.timezone(dt.timedelta(hours=-8), name="-08:00")),
            (
                "+08:45",
                dt.timezone(dt.timedelta(hours=8, minutes=45), name="+08:45"),
            ),
            ("America/New_York", ZoneInfo("America/New_York")),
            ("Asia/Tokyo", ZoneInfo("Asia/Tokyo")),
            ("EST", ZoneInfo("EST")),
            ("NZ", ZoneInfo("NZ")),
            # These are timezone names that depend on the time
            # ("JST", ZoneInfo("JST")),
            # ("CET", ZoneInfo("CET")),
            # ("CEST", ZoneInfo("CEST")),
        ):
            with self.subTest(value=value):
                self.assertEqual(lookup_timezone(value), expected)

    def test_lookup_timezone_alias(self) -> None:
        self.enterContext(
            mock.patch.object(
                systemd_time,
                "get_system_timezone_name",
                return_value="Europe/Paris",
            )
        )

        for at, zone, expected in (
            (dt.datetime(1970, 1, 1), "JST", ZoneInfo("Asia/Tokyo")),
            (dt.datetime(2025, 6, 1), "CEST", ZoneInfo("Europe/Paris")),
            (dt.datetime(2025, 1, 1), "CET", ZoneInfo("Europe/Paris")),
            # Algiers has no DST
            (dt.datetime(2025, 6, 1), "CET", ZoneInfo("Africa/Algiers")),
            (dt.datetime(2025, 1, 1), "CEST", None),
        ):
            with self.subTest(at=at, zone=zone):
                res = lookup_timezone_alias(at, zone)
                if expected is None:
                    self.assertIsNone(res)
                else:
                    assert res
                    self.assertEqual(res.tzinfo, expected)

    def test_split_timezone(self) -> None:
        for value in (
            # * UTC
            "Thu 1970-01-01 00:01~ UTC",
            "Thu 1970-01-01 00:00:01~ UTC",
            "Thu 1970-01-01 00:00:01.001~ UTC",
            "Thu 1970-01-01 00:00:01.0010~ UTC",
            "Thu 70-01-01 00:01~ UTC",
            "Thu 70-01-01 00:00:01~ UTC",
            "Thu 70-01-01 00:00:01.001~ UTC",
            "Thu 70-01-01 00:00:01.0010~ UTC",
            "1970-01-01 00:01~ UTC",
            "1970-01-01 00:00:01~ UTC",
            "1970-01-01 00:00:01.001~ UTC",
            "1970-01-01 00:00:01.0010~ UTC",
            "70-01-01 00:01~ UTC",
            "70-01-01 00:00:01~ UTC",
            "70-01-01 00:00:01.001~ UTC",
            "70-01-01 00:00:01.0010~ UTC",
            # * Examples from RFC3339
            "1985-04-12T23:20:50.52~Z",
            "1996-12-19T16:39:57~-08:00",
            "1996-12-20T00:39:57~Z",
            "1990-12-31T23:59:60~Z",
            "1990-12-31T15:59:60~-08:00",
            # We accept timestamps without seconds as well
            "1996-12-20T00:39~Z",
            "1990-12-31T15:59~-08:00",
            # We drop day-of-week before parsing the timestamp
            "Thu 1970-01-01T00:01~ UTC",
            "Thu 1970-01-01T00:00:01~ UTC",
            "Thu 1970-01-01T00:01~Z",
            "Thu 1970-01-01T00:00:01~Z",
            # TODO: /* RFC3339-style timezones can be welded to all formats */
            "today~ UTC",
            "today~Z",
            "today~ +0200",
            "today~+02:00",
            # * https://ijmacd.github.io/rfc3339-iso8601/
            "2023-09-06 12:49:27~-00:00",
            "2023-09-06 12:49:27.284~-00:00",
            "2023-09-06 12:49:27.284029~Z",
            "2023-09-06 12:49:27.284~Z",
            "2023-09-06 12:49:27.28~Z",
            "2023-09-06 12:49:27.2~Z",
            "2023-09-06 12:49:27~Z",
            "2023-09-06 14:49:27~+02:00",
            "2023-09-06 14:49:27.2~+02:00",
            "2023-09-06 14:49:27.28~+02:00",
            "2023-09-06 14:49:27.284~+02:00",
            "2023-09-06 14:49:27.284029~+02:00",
            "2023-09-06T12:49:27~+00:00",
            "2023-09-06T12:49:27~-00:00",
            "2023-09-06T12:49:27.284~+00:00",
            "2023-09-06T12:49:27.284~-00:00",
            "2023-09-06T12:49:27.284029~Z",
            "2023-09-06T12:49:27.284~Z",
            "2023-09-06T12:49:27.28~Z",
            "2023-09-06T12:49:27.2~Z",
            "2023-09-06T12:49:27~Z",
            "2023-09-06T14:49:27~+02:00",
            "2023-09-06T14:49:27.284~+02:00",
            "2023-09-06T14:49:27.284029~+02:00",
            "2023-09-06T21:34:27~+08:45",
            # * Asia/Tokyo (+0900)
            "Thu 1970-01-01 09:01~ Asia/Tokyo",
            "Thu 1970-01-01 09:00:01~ Asia/Tokyo",
            "Thu 1970-01-01 09:00:01.001~ Asia/Tokyo",
            "Thu 1970-01-01 09:00:01.0010~ Asia/Tokyo",
            #
            "Thu 70-01-01 09:01~ Asia/Tokyo",
            "Thu 70-01-01 09:00:01~ Asia/Tokyo",
            "Thu 70-01-01 09:00:01.001~ Asia/Tokyo",
            "Thu 70-01-01 09:00:01.0010~ Asia/Tokyo",
            #
            "1970-01-01 09:01~ Asia/Tokyo",
            "1970-01-01 09:00:01~ Asia/Tokyo",
            "1970-01-01 09:00:01.001~ Asia/Tokyo",
            "1970-01-01 09:00:01.0010~ Asia/Tokyo",
            #
            "70-01-01 09:01~ Asia/Tokyo",
            "70-01-01 09:00:01~ Asia/Tokyo",
            "70-01-01 09:00:01.001~ Asia/Tokyo",
            "70-01-01 09:00:01.0010~ Asia/Tokyo",
            #
            # * JST (+0900)
            "Thu 1970-01-01 09:01~ JST",
            "Thu 1970-01-01 09:00:01~ JST",
            "Thu 1970-01-01 09:00:01.001~ JST",
            "Thu 1970-01-01 09:00:01.0010~ JST",
            #
            "Thu 70-01-01 09:01~ JST",
            "Thu 70-01-01 09:00:01~ JST",
            "Thu 70-01-01 09:00:01.001~ JST",
            "Thu 70-01-01 09:00:01.0010~ JST",
            #
            "1970-01-01 09:01~ JST",
            "1970-01-01 09:00:01~ JST",
            "1970-01-01 09:00:01.001~ JST",
            "1970-01-01 09:00:01.0010~ JST",
            #
            "70-01-01 09:01~ JST",
            "70-01-01 09:00:01~ JST",
            "70-01-01 09:00:01.001~ JST",
            "70-01-01 09:00:01.0010~ JST",
            #
            # * America/New_York (-0500)
            "Wed 1969-12-31 19:01~ America/New_York",
            "Wed 1969-12-31 19:00:01~ America/New_York",
            "Wed 1969-12-31 19:00:01.001~ America/New_York",
            "Wed 1969-12-31 19:00:01.0010~ America/New_York",
            #
            "Wed 69-12-31 19:01~ America/New_York",
            "Wed 69-12-31 19:00:01~ America/New_York",
            "Wed 69-12-31 19:00:01.001~ America/New_York",
            "Wed 69-12-31 19:00:01.0010~ America/New_York",
            #
            "1969-12-31 19:01~ America/New_York",
            "1969-12-31 19:00:01~ America/New_York",
            "1969-12-31 19:00:01.001~ America/New_York",
            "1969-12-31 19:00:01.0010~ America/New_York",
            #
            "69-12-31 19:01~ America/New_York",
            "69-12-31 19:00:01~ America/New_York",
            "69-12-31 19:00:01.001~ America/New_York",
            "69-12-31 19:00:01.0010~ America/New_York",
            #
            # * EST (-0500)
            "Wed 1969-12-31 19:01~ EST",
            "Wed 1969-12-31 19:00:01~ EST",
            "Wed 1969-12-31 19:00:01.001~ EST",
            "Wed 1969-12-31 19:00:01.0010~ EST",
            #
            "Wed 69-12-31 19:01~ EST",
            "Wed 69-12-31 19:00:01~ EST",
            "Wed 69-12-31 19:00:01.001~ EST",
            "Wed 69-12-31 19:00:01.0010~ EST",
            #
            "1969-12-31 19:01~ EST",
            "1969-12-31 19:00:01~ EST",
            "1969-12-31 19:00:01.001~ EST",
            "1969-12-31 19:00:01.0010~ EST",
            #
            "69-12-31 19:01~ EST",
            "69-12-31 19:00:01~ EST",
            "69-12-31 19:00:01.001~ EST",
            "69-12-31 19:00:01.0010~ EST",
            #
            # * NZ (+1200)
            "Thu 1970-01-01 12:01~ NZ",
            "Thu 1970-01-01 12:00:01~ NZ",
            "Thu 1970-01-01 12:00:01.001~ NZ",
            "Thu 1970-01-01 12:00:01.0010~ NZ",
            #
            "Thu 70-01-01 12:01~ NZ",
            "Thu 70-01-01 12:00:01~ NZ",
            "Thu 70-01-01 12:00:01.001~ NZ",
            "Thu 70-01-01 12:00:01.0010~ NZ",
            #
            "1970-01-01 12:01~ NZ",
            "1970-01-01 12:00:01~ NZ",
            "1970-01-01 12:00:01.001~ NZ",
            "1970-01-01 12:00:01.0010~ NZ",
            #
            "70-01-01 12:01~ NZ",
            "70-01-01 12:00:01~ NZ",
            "70-01-01 12:00:01.001~ NZ",
            "70-01-01 12:00:01.0010~ NZ",
            #
            # * -06
            "Wed 1969-12-31 18:01~ -06",
            "Wed 1969-12-31 18:00:01~ -06",
            "Wed 1969-12-31 18:00:01.001~ -06",
            "Wed 1969-12-31 18:00:01.0010~ -06",
            #
            "Wed 69-12-31 18:01~ -06",
            "Wed 69-12-31 18:00:01~ -06",
            "Wed 69-12-31 18:00:01.001~ -06",
            "Wed 69-12-31 18:00:01.0010~ -06",
            #
            "1969-12-31 18:01~ -06",
            "1969-12-31 18:00:01~ -06",
            "1969-12-31 18:00:01.001~ -06",
            "1969-12-31 18:00:01.0010~ -06",
            #
            "69-12-31 18:01~ -06",
            "69-12-31 18:00:01~ -06",
            "69-12-31 18:00:01.001~ -06",
            "69-12-31 18:00:01.0010~ -06",
            #
            # * -0600
            "Wed 1969-12-31 18:01~ -0600",
            "Wed 1969-12-31 18:00:01~ -0600",
            "Wed 1969-12-31 18:00:01.001~ -0600",
            "Wed 1969-12-31 18:00:01.0010~ -0600",
            #
            "Wed 69-12-31 18:01~ -0600",
            "Wed 69-12-31 18:00:01~ -0600",
            "Wed 69-12-31 18:00:01.001~ -0600",
            "Wed 69-12-31 18:00:01.0010~ -0600",
            #
            "1969-12-31 18:01~ -0600",
            "1969-12-31 18:00:01~ -0600",
            "1969-12-31 18:00:01.001~ -0600",
            "1969-12-31 18:00:01.0010~ -0600",
            #
            "69-12-31 18:01~ -0600",
            "69-12-31 18:00:01~ -0600",
            "69-12-31 18:00:01.001~ -0600",
            "69-12-31 18:00:01.0010~ -0600",
            #
            # * -06:00
            "Wed 1969-12-31 18:01~ -06:00",
            "Wed 1969-12-31 18:00:01~ -06:00",
            "Wed 1969-12-31 18:00:01.001~ -06:00",
            "Wed 1969-12-31 18:00:01.0010~ -06:00",
            #
            "Wed 69-12-31 18:01~ -06:00",
            "Wed 69-12-31 18:00:01~ -06:00",
            "Wed 69-12-31 18:00:01.001~ -06:00",
            "Wed 69-12-31 18:00:01.0010~ -06:00",
            #
            "1969-12-31 18:01~ -06:00",
            "1969-12-31 18:00:01~ -06:00",
            "1969-12-31 18:00:01.001~ -06:00",
            "1969-12-31 18:00:01.0010~ -06:00",
            #
            "69-12-31 18:01~ -06:00",
            "69-12-31 18:00:01~ -06:00",
            "69-12-31 18:00:01.001~ -06:00",
            "69-12-31 18:00:01.0010~ -06:00",
            # * without date
            "00:01~",
            "00:00:01~",
            "00:00:01.001~",
            "00:00:01.0010~",
            #
            "tomorrow~",
            "yesterday~",
            # * relative
            "+5hours~",
            "-10days~",
            "2weeks left~",
            "30minutes ago~",
        ):
            with self.subTest(value=value):
                stamp, zone = value.split("~")
                self.assertEqual(
                    split_timezone(stamp + zone), (stamp, zone.strip() or None)
                )

    def test_parse_timestamp_without_timezone(self) -> None:
        now = dt.datetime(2025, 6, 1, 12, 30, 45, 12345)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        self.enterContext(
            mock.patch.object(systemd_time, "now", return_value=now)
        )
        for value, expected in (
            ("Thu 1970-01-01 00:01", dt.datetime(1970, 1, 1, 0, 1, 0)),
            ("Thu 1970-01-01 00:00:01", dt.datetime(1970, 1, 1, 0, 0, 1)),
            (
                "Thu 1970-01-01 00:00:01.001",
                dt.datetime(1970, 1, 1, 0, 0, 1, 1000),
            ),
            (
                "Thu 1970-01-01 00:00:01.0010",
                dt.datetime(1970, 1, 1, 0, 0, 1, 1000),
            ),
            #
            ("1970-01-01 00:01", dt.datetime(1970, 1, 1, 0, 1, 0)),
            ("1970-01-01 00:00:01", dt.datetime(1970, 1, 1, 0, 0, 1)),
            (
                "1970-01-01 00:00:01.001",
                dt.datetime(1970, 1, 1, 0, 0, 1, 1000),
            ),
            (
                "1970-01-01 00:00:01.0010",
                dt.datetime(1970, 1, 1, 0, 0, 1, 1000),
            ),
            #
            ("70-01-01 00:01", dt.datetime(1970, 1, 1, 0, 1, 0)),
            ("70-01-01 00:00:01", dt.datetime(1970, 1, 1, 0, 0, 1)),
            (
                "70-01-01 00:00:01.001",
                dt.datetime(1970, 1, 1, 0, 0, 1, 1000),
            ),
            (
                "70-01-01 00:00:01.0010",
                dt.datetime(1970, 1, 1, 0, 0, 1, 1000),
            ),
            # * Examples from RFC3339
            (
                "1985-04-12T23:20:50.52",
                dt.datetime(1985, 4, 12, 23, 20, 50, microsecond=520000),
            ),
            ("1996-12-19T16:39:57", dt.datetime(1996, 12, 19, 16, 39, 57)),
            ("1996-12-20T00:39:57", dt.datetime(1996, 12, 20, 00, 39, 57)),
            # FIXME: Python does not support leap seconds
            # ("1990-12-31T23:59:60", dt.datetime(1990, 12, 31, 23, 59, 60)),
            # ("1990-12-31T15:59:60", dt.datetime(1990, 12, 31, 15, 59, 60)),
            # We accept timestamps without seconds as well
            ("1996-12-20T00:39", dt.datetime(1996, 12, 20, 0, 39, 0)),
            ("1990-12-31T15:59", dt.datetime(1990, 12, 31, 15, 59, 0)),
            # * https://ijmacd.github.io/rfc3339-iso8601/
            (
                "2023-09-06 12:49:27.284",
                dt.datetime(2023, 9, 6, 12, 49, 27, microsecond=284000),
            ),
            (
                "2023-09-06 12:49:27.284029",
                dt.datetime(2023, 9, 6, 12, 49, 27, microsecond=284029),
            ),
            (
                "2023-09-06 12:49:27.284",
                dt.datetime(2023, 9, 6, 12, 49, 27, microsecond=284000),
            ),
            (
                "2023-09-06 12:49:27.28",
                dt.datetime(2023, 9, 6, 12, 49, 27, microsecond=280000),
            ),
            (
                "2023-09-06 12:49:27.2",
                dt.datetime(2023, 9, 6, 12, 49, 27, microsecond=200000),
            ),
            (
                "2023-09-06 12:49:27",
                dt.datetime(2023, 9, 6, 12, 49, 27, microsecond=0),
            ),
            # * without date
            ("00:01", now.replace(hour=0, minute=1, second=0, microsecond=0)),
            (
                "00:00:01",
                now.replace(hour=0, minute=0, second=1, microsecond=0),
            ),
            (
                "00:00:01.001",
                now.replace(hour=0, minute=0, second=1, microsecond=1000),
            ),
            (
                "00:00:01.0010",
                now.replace(hour=0, minute=0, second=1, microsecond=1000),
            ),
            #
            ("today", now.replace(hour=0, minute=0, second=0, microsecond=0)),
            ("tomorrow", today + dt.timedelta(days=1)),
            ("yesterday", today - dt.timedelta(days=1)),
            # * relative
            ("+5hours", now + dt.timedelta(hours=5)),
            ("-10days", now - dt.timedelta(days=10)),
            ("2weeks left", now + dt.timedelta(days=14)),
            ("30minutes ago", now - dt.timedelta(minutes=30)),
        ):
            with self.subTest(value=value):
                self.assertEqual(
                    parse_timestamp_without_timezone(value), expected
                )

    def test_parse_timestamp(self) -> None:
        now = dt.datetime(2025, 6, 1, 12, 30, 45, 12345, tzinfo=dt.UTC)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        self.enterContext(
            mock.patch.object(systemd_time, "now", return_value=now)
        )
        for value, expected in (
            # * UTC
            ("Thu 1970-01-01 00:01 UTC", USEC_PER_MINUTE),
            ("Thu 1970-01-01 00:00:01 UTC", USEC_PER_SEC),
            ("Thu 1970-01-01 00:00:01.001 UTC", USEC_PER_SEC + 1000),
            ("Thu 1970-01-01 00:00:01.0010 UTC", USEC_PER_SEC + 1000),
            #
            ("Thu 70-01-01 00:01 UTC", USEC_PER_MINUTE),
            ("Thu 70-01-01 00:00:01 UTC", USEC_PER_SEC),
            ("Thu 70-01-01 00:00:01.001 UTC", USEC_PER_SEC + 1000),
            ("Thu 70-01-01 00:00:01.0010 UTC", USEC_PER_SEC + 1000),
            #
            ("1970-01-01 00:01 UTC", USEC_PER_MINUTE),
            ("1970-01-01 00:00:01 UTC", USEC_PER_SEC),
            ("1970-01-01 00:00:01.001 UTC", USEC_PER_SEC + 1000),
            ("1970-01-01 00:00:01.0010 UTC", USEC_PER_SEC + 1000),
            #
            ("70-01-01 00:01 UTC", USEC_PER_MINUTE),
            ("70-01-01 00:00:01 UTC", USEC_PER_SEC),
            ("70-01-01 00:00:01.001 UTC", USEC_PER_SEC + 1000),
            ("70-01-01 00:00:01.0010 UTC", USEC_PER_SEC + 1000),
            # * Examples from RFC3339
            ("1985-04-12T23:20:50.52Z", 482196050 * USEC_PER_SEC + 520000),
            ("1996-12-19T16:39:57-08:00", 851042397 * USEC_PER_SEC + 000000),
            ("1996-12-20T00:39:57Z", 851042397 * USEC_PER_SEC + 000000),
            # FIXME: Python does not support leap seconds
            # ("1990-12-31T23:59:60Z", 662688000 * USEC_PER_SEC + 000000),
            # ("1990-12-31T15:59:60-08:00", 662688000 * USEC_PER_SEC + 000000),
            # We accept timestamps without seconds as well
            ("1996-12-20T00:39Z", (851042397 - 57) * USEC_PER_SEC + 000000),
            (
                "1990-12-31T15:59-08:00",
                (662688000 - 60) * USEC_PER_SEC + 000000,
            ),
            # We drop day-of-week before parsing the timestamp
            ("Thu 1970-01-01T00:01 UTC", USEC_PER_MINUTE),
            ("Thu 1970-01-01T00:00:01 UTC", USEC_PER_SEC),
            ("Thu 1970-01-01T00:01Z", USEC_PER_MINUTE),
            ("Thu 1970-01-01T00:00:01Z", USEC_PER_SEC),
            # * RFC3339-style timezones can be welded to all formats
            ("today UTC", today),
            ("todayZ", today),
            (
                "today +0200",
                today.replace(tzinfo=dt.timezone(dt.timedelta(hours=2))),
            ),
            (
                "today+02:00",
                today.replace(tzinfo=dt.timezone(dt.timedelta(hours=2))),
            ),
            # * https://ijmacd.github.io/rfc3339-iso8601/
            ("2023-09-06 12:49:27-00:00", 1694004567 * USEC_PER_SEC + 000000),
            (
                "2023-09-06 12:49:27.284-00:00",
                1694004567 * USEC_PER_SEC + 284000,
            ),
            ("2023-09-06 12:49:27.284029Z", 1694004567 * USEC_PER_SEC + 284029),
            ("2023-09-06 12:49:27.284Z", 1694004567 * USEC_PER_SEC + 284000),
            ("2023-09-06 12:49:27.28Z", 1694004567 * USEC_PER_SEC + 280000),
            ("2023-09-06 12:49:27.2Z", 1694004567 * USEC_PER_SEC + 200000),
            ("2023-09-06 12:49:27Z", 1694004567 * USEC_PER_SEC + 000000),
            ("2023-09-06 14:49:27+02:00", 1694004567 * USEC_PER_SEC + 000000),
            ("2023-09-06 14:49:27.2+02:00", 1694004567 * USEC_PER_SEC + 200000),
            (
                "2023-09-06 14:49:27.28+02:00",
                1694004567 * USEC_PER_SEC + 280000,
            ),
            (
                "2023-09-06 14:49:27.284+02:00",
                1694004567 * USEC_PER_SEC + 284000,
            ),
            (
                "2023-09-06 14:49:27.284029+02:00",
                1694004567 * USEC_PER_SEC + 284029,
            ),
            ("2023-09-06T12:49:27+00:00", 1694004567 * USEC_PER_SEC + 000000),
            ("2023-09-06T12:49:27-00:00", 1694004567 * USEC_PER_SEC + 000000),
            (
                "2023-09-06T12:49:27.284+00:00",
                1694004567 * USEC_PER_SEC + 284000,
            ),
            (
                "2023-09-06T12:49:27.284-00:00",
                1694004567 * USEC_PER_SEC + 284000,
            ),
            ("2023-09-06T12:49:27.284029Z", 1694004567 * USEC_PER_SEC + 284029),
            ("2023-09-06T12:49:27.284Z", 1694004567 * USEC_PER_SEC + 284000),
            ("2023-09-06T12:49:27.28Z", 1694004567 * USEC_PER_SEC + 280000),
            ("2023-09-06T12:49:27.2Z", 1694004567 * USEC_PER_SEC + 200000),
            ("2023-09-06T12:49:27Z", 1694004567 * USEC_PER_SEC + 000000),
            ("2023-09-06T14:49:27+02:00", 1694004567 * USEC_PER_SEC + 000000),
            (
                "2023-09-06T14:49:27.284+02:00",
                1694004567 * USEC_PER_SEC + 284000,
            ),
            (
                "2023-09-06T14:49:27.284029+02:00",
                1694004567 * USEC_PER_SEC + 284029,
            ),
            ("2023-09-06T21:34:27+08:45", 1694004567 * USEC_PER_SEC + 000000),
            # * Asia/Tokyo (+0900)
            ("Thu 1970-01-01 09:01 Asia/Tokyo", USEC_PER_MINUTE),
            ("Thu 1970-01-01 09:00:01 Asia/Tokyo", USEC_PER_SEC),
            ("Thu 1970-01-01 09:00:01.001 Asia/Tokyo", USEC_PER_SEC + 1000),
            ("Thu 1970-01-01 09:00:01.0010 Asia/Tokyo", USEC_PER_SEC + 1000),
            #
            ("Thu 70-01-01 09:01 Asia/Tokyo", USEC_PER_MINUTE),
            ("Thu 70-01-01 09:00:01 Asia/Tokyo", USEC_PER_SEC),
            ("Thu 70-01-01 09:00:01.001 Asia/Tokyo", USEC_PER_SEC + 1000),
            ("Thu 70-01-01 09:00:01.0010 Asia/Tokyo", USEC_PER_SEC + 1000),
            #
            ("1970-01-01 09:01 Asia/Tokyo", USEC_PER_MINUTE),
            ("1970-01-01 09:00:01 Asia/Tokyo", USEC_PER_SEC),
            ("1970-01-01 09:00:01.001 Asia/Tokyo", USEC_PER_SEC + 1000),
            ("1970-01-01 09:00:01.0010 Asia/Tokyo", USEC_PER_SEC + 1000),
            #
            ("70-01-01 09:01 Asia/Tokyo", USEC_PER_MINUTE),
            ("70-01-01 09:00:01 Asia/Tokyo", USEC_PER_SEC),
            ("70-01-01 09:00:01.001 Asia/Tokyo", USEC_PER_SEC + 1000),
            ("70-01-01 09:00:01.0010 Asia/Tokyo", USEC_PER_SEC + 1000),
            #
            # * JST (+0900)
            ("Thu 1970-01-01 09:01 JST", USEC_PER_MINUTE),
            ("Thu 1970-01-01 09:00:01 JST", USEC_PER_SEC),
            ("Thu 1970-01-01 09:00:01.001 JST", USEC_PER_SEC + 1000),
            ("Thu 1970-01-01 09:00:01.0010 JST", USEC_PER_SEC + 1000),
            #
            ("Thu 70-01-01 09:01 JST", USEC_PER_MINUTE),
            ("Thu 70-01-01 09:00:01 JST", USEC_PER_SEC),
            ("Thu 70-01-01 09:00:01.001 JST", USEC_PER_SEC + 1000),
            ("Thu 70-01-01 09:00:01.0010 JST", USEC_PER_SEC + 1000),
            #
            ("1970-01-01 09:01 JST", USEC_PER_MINUTE),
            ("1970-01-01 09:00:01 JST", USEC_PER_SEC),
            ("1970-01-01 09:00:01.001 JST", USEC_PER_SEC + 1000),
            ("1970-01-01 09:00:01.0010 JST", USEC_PER_SEC + 1000),
            #
            ("70-01-01 09:01 JST", USEC_PER_MINUTE),
            ("70-01-01 09:00:01 JST", USEC_PER_SEC),
            ("70-01-01 09:00:01.001 JST", USEC_PER_SEC + 1000),
            ("70-01-01 09:00:01.0010 JST", USEC_PER_SEC + 1000),
            #
            # * America/New_York (-0500)
            ("Wed 1969-12-31 19:01 America/New_York", USEC_PER_MINUTE),
            ("Wed 1969-12-31 19:00:01 America/New_York", USEC_PER_SEC),
            (
                "Wed 1969-12-31 19:00:01.001 America/New_York",
                USEC_PER_SEC + 1000,
            ),
            (
                "Wed 1969-12-31 19:00:01.0010 America/New_York",
                USEC_PER_SEC + 1000,
            ),
            #
            ("Wed 69-12-31 19:01 America/New_York", USEC_PER_MINUTE),
            ("Wed 69-12-31 19:00:01 America/New_York", USEC_PER_SEC),
            ("Wed 69-12-31 19:00:01.001 America/New_York", USEC_PER_SEC + 1000),
            (
                "Wed 69-12-31 19:00:01.0010 America/New_York",
                USEC_PER_SEC + 1000,
            ),
            #
            ("1969-12-31 19:01 America/New_York", USEC_PER_MINUTE),
            ("1969-12-31 19:00:01 America/New_York", USEC_PER_SEC),
            ("1969-12-31 19:00:01.001 America/New_York", USEC_PER_SEC + 1000),
            ("1969-12-31 19:00:01.0010 America/New_York", USEC_PER_SEC + 1000),
            #
            ("69-12-31 19:01 America/New_York", USEC_PER_MINUTE),
            ("69-12-31 19:00:01 America/New_York", USEC_PER_SEC),
            ("69-12-31 19:00:01.001 America/New_York", USEC_PER_SEC + 1000),
            ("69-12-31 19:00:01.0010 America/New_York", USEC_PER_SEC + 1000),
            #
            # * EST (-0500)
            ("Wed 1969-12-31 19:01 EST", USEC_PER_MINUTE),
            ("Wed 1969-12-31 19:00:01 EST", USEC_PER_SEC),
            ("Wed 1969-12-31 19:00:01.001 EST", USEC_PER_SEC + 1000),
            ("Wed 1969-12-31 19:00:01.0010 EST", USEC_PER_SEC + 1000),
            #
            ("Wed 69-12-31 19:01 EST", USEC_PER_MINUTE),
            ("Wed 69-12-31 19:00:01 EST", USEC_PER_SEC),
            ("Wed 69-12-31 19:00:01.001 EST", USEC_PER_SEC + 1000),
            ("Wed 69-12-31 19:00:01.0010 EST", USEC_PER_SEC + 1000),
            #
            ("1969-12-31 19:01 EST", USEC_PER_MINUTE),
            ("1969-12-31 19:00:01 EST", USEC_PER_SEC),
            ("1969-12-31 19:00:01.001 EST", USEC_PER_SEC + 1000),
            ("1969-12-31 19:00:01.0010 EST", USEC_PER_SEC + 1000),
            #
            ("69-12-31 19:01 EST", USEC_PER_MINUTE),
            ("69-12-31 19:00:01 EST", USEC_PER_SEC),
            ("69-12-31 19:00:01.001 EST", USEC_PER_SEC + 1000),
            ("69-12-31 19:00:01.0010 EST", USEC_PER_SEC + 1000),
            #
            # * NZ (+1200)
            ("Thu 1970-01-01 12:01 NZ", USEC_PER_MINUTE),
            ("Thu 1970-01-01 12:00:01 NZ", USEC_PER_SEC),
            ("Thu 1970-01-01 12:00:01.001 NZ", USEC_PER_SEC + 1000),
            ("Thu 1970-01-01 12:00:01.0010 NZ", USEC_PER_SEC + 1000),
            #
            ("Thu 70-01-01 12:01 NZ", USEC_PER_MINUTE),
            ("Thu 70-01-01 12:00:01 NZ", USEC_PER_SEC),
            ("Thu 70-01-01 12:00:01.001 NZ", USEC_PER_SEC + 1000),
            ("Thu 70-01-01 12:00:01.0010 NZ", USEC_PER_SEC + 1000),
            #
            ("1970-01-01 12:01 NZ", USEC_PER_MINUTE),
            ("1970-01-01 12:00:01 NZ", USEC_PER_SEC),
            ("1970-01-01 12:00:01.001 NZ", USEC_PER_SEC + 1000),
            ("1970-01-01 12:00:01.0010 NZ", USEC_PER_SEC + 1000),
            #
            ("70-01-01 12:01 NZ", USEC_PER_MINUTE),
            ("70-01-01 12:00:01 NZ", USEC_PER_SEC),
            ("70-01-01 12:00:01.001 NZ", USEC_PER_SEC + 1000),
            ("70-01-01 12:00:01.0010 NZ", USEC_PER_SEC + 1000),
            #
            # * -06
            ("Wed 1969-12-31 18:01 -06", USEC_PER_MINUTE),
            ("Wed 1969-12-31 18:00:01 -06", USEC_PER_SEC),
            ("Wed 1969-12-31 18:00:01.001 -06", USEC_PER_SEC + 1000),
            ("Wed 1969-12-31 18:00:01.0010 -06", USEC_PER_SEC + 1000),
            #
            ("Wed 69-12-31 18:01 -06", USEC_PER_MINUTE),
            ("Wed 69-12-31 18:00:01 -06", USEC_PER_SEC),
            ("Wed 69-12-31 18:00:01.001 -06", USEC_PER_SEC + 1000),
            ("Wed 69-12-31 18:00:01.0010 -06", USEC_PER_SEC + 1000),
            #
            ("1969-12-31 18:01 -06", USEC_PER_MINUTE),
            ("1969-12-31 18:00:01 -06", USEC_PER_SEC),
            ("1969-12-31 18:00:01.001 -06", USEC_PER_SEC + 1000),
            ("1969-12-31 18:00:01.0010 -06", USEC_PER_SEC + 1000),
            #
            ("69-12-31 18:01 -06", USEC_PER_MINUTE),
            ("69-12-31 18:00:01 -06", USEC_PER_SEC),
            ("69-12-31 18:00:01.001 -06", USEC_PER_SEC + 1000),
            ("69-12-31 18:00:01.0010 -06", USEC_PER_SEC + 1000),
            #
            # * -0600
            ("Wed 1969-12-31 18:01 -0600", USEC_PER_MINUTE),
            ("Wed 1969-12-31 18:00:01 -0600", USEC_PER_SEC),
            ("Wed 1969-12-31 18:00:01.001 -0600", USEC_PER_SEC + 1000),
            ("Wed 1969-12-31 18:00:01.0010 -0600", USEC_PER_SEC + 1000),
            #
            ("Wed 69-12-31 18:01 -0600", USEC_PER_MINUTE),
            ("Wed 69-12-31 18:00:01 -0600", USEC_PER_SEC),
            ("Wed 69-12-31 18:00:01.001 -0600", USEC_PER_SEC + 1000),
            ("Wed 69-12-31 18:00:01.0010 -0600", USEC_PER_SEC + 1000),
            #
            ("1969-12-31 18:01 -0600", USEC_PER_MINUTE),
            ("1969-12-31 18:00:01 -0600", USEC_PER_SEC),
            ("1969-12-31 18:00:01.001 -0600", USEC_PER_SEC + 1000),
            ("1969-12-31 18:00:01.0010 -0600", USEC_PER_SEC + 1000),
            #
            ("69-12-31 18:01 -0600", USEC_PER_MINUTE),
            ("69-12-31 18:00:01 -0600", USEC_PER_SEC),
            ("69-12-31 18:00:01.001 -0600", USEC_PER_SEC + 1000),
            ("69-12-31 18:00:01.0010 -0600", USEC_PER_SEC + 1000),
            #
            # * -06:00
            ("Wed 1969-12-31 18:01 -06:00", USEC_PER_MINUTE),
            ("Wed 1969-12-31 18:00:01 -06:00", USEC_PER_SEC),
            ("Wed 1969-12-31 18:00:01.001 -06:00", USEC_PER_SEC + 1000),
            ("Wed 1969-12-31 18:00:01.0010 -06:00", USEC_PER_SEC + 1000),
            #
            ("Wed 69-12-31 18:01 -06:00", USEC_PER_MINUTE),
            ("Wed 69-12-31 18:00:01 -06:00", USEC_PER_SEC),
            ("Wed 69-12-31 18:00:01.001 -06:00", USEC_PER_SEC + 1000),
            ("Wed 69-12-31 18:00:01.0010 -06:00", USEC_PER_SEC + 1000),
            #
            ("1969-12-31 18:01 -06:00", USEC_PER_MINUTE),
            ("1969-12-31 18:00:01 -06:00", USEC_PER_SEC),
            ("1969-12-31 18:00:01.001 -06:00", USEC_PER_SEC + 1000),
            ("1969-12-31 18:00:01.0010 -06:00", USEC_PER_SEC + 1000),
            #
            ("69-12-31 18:01 -06:00", USEC_PER_MINUTE),
            ("69-12-31 18:00:01 -06:00", USEC_PER_SEC),
            ("69-12-31 18:00:01.001 -06:00", USEC_PER_SEC + 1000),
            ("69-12-31 18:00:01.0010 -06:00", USEC_PER_SEC + 1000),
            #
            # * without date
            ("00:01", today + dt.timedelta(microseconds=USEC_PER_MINUTE)),
            ("00:00:01", today + dt.timedelta(microseconds=USEC_PER_SEC)),
            (
                "00:00:01.001",
                today + dt.timedelta(microseconds=USEC_PER_SEC + 1000),
            ),
            (
                "00:00:01.0010",
                today + dt.timedelta(microseconds=USEC_PER_SEC + 1000),
            ),
            #
            ("tomorrow", today + dt.timedelta(days=1)),
            ("yesterday", today - dt.timedelta(days=1)),
            # * relative
            ("+5hours", now + dt.timedelta(hours=5)),
            ("-10days", now - dt.timedelta(days=10)),
            ("2weeks left", now + dt.timedelta(days=14)),
            ("30minutes ago", now - dt.timedelta(minutes=30)),
            # Systemd does not support pre-epoch timestamps, but we do
            (
                "1937-01-01T12:00:27.87+00:20",
                dt.datetime(
                    1937,
                    1,
                    1,
                    12,
                    0,
                    27,
                    870000,
                    tzinfo=dt.timezone(dt.timedelta(minutes=20)),
                ),
            ),
        ):
            with self.subTest(value=value):
                if isinstance(expected, dt.datetime):
                    expected_dt = expected
                else:
                    expected_dt = dt.datetime.fromtimestamp(
                        expected / USEC_PER_SEC, tz=dt.UTC
                    )
                self.assertEqual(parse_timestamp(value), expected_dt)

    # def test_invalid(self) -> None:
    #     for value in (
    #         # we don't support pre-epoch timestamps
    #         "1937-01-01T12:00:27.87+00:20",
    #     ):
    #         with self.subTest(value=value), self.assertRaises(ValueError):
    #             parse_timestamp(value)
