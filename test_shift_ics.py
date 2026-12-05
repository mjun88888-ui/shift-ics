#!/usr/bin/env python3
"""Unit tests for shift-ics.

Run with:
    python3 -m unittest discover -s shift-ics -v
"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from shift_ics import (
    DEFAULT_SHIFTS,
    DEFAULT_TIMEZONE,
    Shift,
    build_schedule,
    build_shift_table,
    escape_text,
    fold_line,
    format_minute,
    main,
    parse_addition,
    parse_alarm,
    parse_definition,
    parse_pattern,
    render_ics,
)

HERE = Path(__file__).resolve().parent
SCRIPT = str(HERE / "shift_ics.py")


def unfold(text: str) -> str:
    """Join folded content lines back together (RFC 5545 section 3.1)."""

    return text.replace("\r\n ", "")


def events_of(ics: str) -> list:
    return re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", ics, re.DOTALL)


def field_of(block: str, name: str) -> list:
    return [
        match.strip()
        for match in re.findall(rf"^{name}[;:](.*?)\r?$", block, re.MULTILINE)
    ]


class PatternTests(unittest.TestCase):
    def test_compact_pattern(self):
        parsed = parse_pattern("D3,E1,O2")
        self.assertEqual([(s.code, c) for s, c in parsed], [("D", 3), ("E", 1), ("O", 2)])

    def test_word_pattern_with_spaces(self):
        parsed = parse_pattern("  day3   swing1 off2  ")
        self.assertEqual([(s.code, c) for s, c in parsed], [("D", 3), ("E", 1), ("O", 2)])

    def test_various_separators_and_counts(self):
        for pattern in ("D3 E1 O2", "D3;E1;O2", "D3/E1/O2", "D×3 E:1 O*2"):
            parsed = parse_pattern(pattern)
            self.assertEqual([c for _, c in parsed], [3, 1, 2], pattern)

    def test_count_defaults_to_one(self):
        parsed = parse_pattern("D E O")
        self.assertEqual([c for _, c in parsed], [1, 1, 1])

    def test_names_are_case_insensitive(self):
        self.assertEqual(parse_pattern("DAY3")[0][0].code, "D")
        self.assertEqual(parse_pattern("Night2")[0][0].code, "N")

    def test_korean_aliases(self):
        parsed = parse_pattern("주간3 탄력1 휴무2 당직1 휴가1 야간2")
        self.assertEqual(
            [s.code for s, _ in parsed], ["D", "E", "O", "R", "V", "N"]
        )

    def test_unknown_shift_is_rejected(self):
        with self.assertRaises(ValueError) as caught:
            parse_pattern("D3 X2")
        self.assertIn("unknown shift", str(caught.exception))

    def test_empty_pattern_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_pattern("   ")

    def test_zero_count_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_pattern("D0")

    def test_bare_number_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_pattern("3")

    def test_custom_shift_is_usable_in_pattern(self):
        extra = [parse_definition("C=Call Shift:09:00-21:00")]
        parsed = parse_pattern("C2", build_shift_table(extra))
        shift, count = parsed[0]
        self.assertEqual((shift.code, count), ("C", 2))
        self.assertEqual(shift.duration_minutes, 12 * 60)


class DefinitionTests(unittest.TestCase):
    def test_timed_definition(self):
        shift = parse_definition("C=Call Shift:09:00-21:00")
        self.assertEqual((shift.code, shift.label), ("C", "Call Shift"))
        self.assertEqual((shift.start_minute, shift.end_minute), (9 * 60, 21 * 60))
        self.assertFalse(shift.all_day)

    def test_all_day_definition_is_free(self):
        shift = parse_definition("B=Off after night")
        self.assertTrue(shift.all_day)
        self.assertTrue(shift.transparent)

    def test_overnight_definition_crosses_midnight(self):
        shift = parse_definition("L=Long night:20:00-06:00")
        self.assertEqual(shift.code, "L")
        self.assertEqual(shift.duration_minutes, 10 * 60)

    def test_bad_definition_is_rejected(self):
        for bad in ("no equals sign", "=Label", "C=", "1C=Label"):
            with self.assertRaises(ValueError, msg=bad):
                parse_definition(bad)

    def test_minute_formatting(self):
        self.assertEqual(format_minute(0), "00:00")
        self.assertEqual(format_minute(8 * 60 + 30), "08:30")
        self.assertEqual(format_minute(1440), "24:00")


class ScheduleTests(unittest.TestCase):
    def test_cycles_repeat_the_pattern(self):
        events = build_schedule("D3 E1 O2", dt.date(2026, 12, 7), cycles=2)
        self.assertEqual(len(events), 12)
        self.assertEqual(
            [e.shift.code for e in events],
            ["D", "D", "D", "E", "O", "O"] * 2,
        )
        self.assertEqual(events[0].date, dt.date(2026, 12, 7))
        self.assertEqual(events[-1].date, dt.date(2026, 12, 18))

    def test_default_is_one_cycle(self):
        self.assertEqual(len(build_schedule("D2 O2", dt.date(2026, 12, 7))), 4)

    def test_days_option(self):
        events = build_schedule("D1 O1", dt.date(2026, 12, 7), days=5)
        self.assertEqual(len(events), 5)
        self.assertEqual([e.shift.code for e in events], ["D", "O", "D", "O", "D"])

    def test_until_is_inclusive(self):
        events = build_schedule("D1 O1", dt.date(2026, 12, 7), until=dt.date(2026, 12, 10))
        self.assertEqual(len(events), 4)
        self.assertEqual(events[-1].date, dt.date(2026, 12, 10))

    def test_until_before_start_is_rejected(self):
        with self.assertRaises(ValueError):
            build_schedule("D1", dt.date(2026, 12, 7), until=dt.date(2026, 12, 6))

    def test_conflicting_end_options_are_rejected(self):
        with self.assertRaises(ValueError):
            build_schedule("D1", dt.date(2026, 12, 7), cycles=2, days=4)

    def test_leap_day_is_kept(self):
        events = build_schedule("D1", dt.date(2028, 2, 28), days=3)
        self.assertEqual(events[1].date, dt.date(2028, 2, 29))

    def test_single_day_override_replaces_the_pattern(self):
        day, duty = parse_addition("2026-12-08:R")
        events = build_schedule("D2 O2", dt.date(2026, 12, 7), overrides=[(day, duty)])
        self.assertEqual([e.shift.code for e in events], ["D", "R", "O", "O"])
        self.assertEqual(events[1].date, dt.date(2026, 12, 8))

    def test_override_outside_the_range_is_rejected(self):
        with self.assertRaises(ValueError) as caught:
            build_schedule(
                "D2",
                dt.date(2026, 12, 7),
                overrides=[(dt.date(2026, 12, 20), DEFAULT_SHIFTS[3])],
            )
        self.assertIn("outside", str(caught.exception))

    def test_addition_parsing(self):
        day, shift = parse_addition("2026-12-14:duty")
        self.assertEqual((day, shift.code), (dt.date(2026, 12, 14), "R"))
        for bad in ("2026-12-14", "2026-12-14:X", "14/12/2026:R"):
            with self.assertRaises(ValueError, msg=bad):
                parse_addition(bad)


class CalendarStructureTests(unittest.TestCase):
    def setUp(self):
        self.events = build_schedule("D3 E1 O2 R1", dt.date(2026, 12, 7), cycles=1)
        self.ics = render_ics(
            self.events,
            calendar_name="명준 근무표",
            alarms={"R": -720},
            dtstamp=dt.datetime(2026, 12, 5, 10, 0, tzinfo=dt.timezone.utc),
        )

    def test_document_is_wrapped_and_crlf_terminated(self):
        self.assertTrue(self.ics.startswith("BEGIN:VCALENDAR\r\n"))
        self.assertTrue(self.ics.endswith("END:VCALENDAR\r\n"))
        self.assertIn("VERSION:2.0", self.ics)
        self.assertIn("PRODID:-//shift-ics//", self.ics)
        self.assertIn("BEGIN:VTIMEZONE", self.ics)
        self.assertIn(f"TZID:{DEFAULT_TIMEZONE}", self.ics)
        self.assertEqual(self.ics.count("BEGIN:VEVENT"), self.ics.count("END:VEVENT"))
        self.assertEqual(len(events_of(self.ics)), 7)

    def test_no_bare_lf_line_endings(self):
        self.assertNotRegex(self.ics.replace("\r\n", ""), "\n")

    def test_every_physical_line_is_at_most_75_octets(self):
        for line in self.ics.split("\r\n"):
            self.assertLessEqual(len(line.encode("utf-8")), 75, line)

    def test_folding_round_trip_keeps_calendar_name(self):
        self.assertIn("X-WR-CALNAME:명준 근무표", unfold(self.ics))

    def test_timed_shift_uses_tzid(self):
        day_block = events_of(self.ics)[0]
        self.assertIn(f"DTSTART;TZID={DEFAULT_TIMEZONE}:20261207T080000", day_block)
        self.assertIn(f"DTEND;TZID={DEFAULT_TIMEZONE}:20261207T180000", day_block)
        self.assertIn("SUMMARY:Day Shift", day_block)
        self.assertIn("TRANSP:OPAQUE", day_block)

    def test_evening_shift_ends_at_midnight(self):
        evening = events_of(self.ics)[3]
        self.assertIn("20261210T140000", evening)
        self.assertIn("20261211T000000", evening)

    def test_all_day_shift_spans_one_day(self):
        off = events_of(self.ics)[4]
        self.assertIn("DTSTART;VALUE=DATE:20261211", off)
        self.assertIn("DTEND;VALUE=DATE:20261212", off)
        self.assertIn("TRANSP:TRANSPARENT", off)

    def test_duty_reminder_fires_at_noon_the_day_before(self):
        duty = events_of(self.ics)[6]
        self.assertIn("DTSTART;VALUE=DATE:20261213", duty)
        self.assertIn("BEGIN:VALARM", duty)
        self.assertIn("TRIGGER:-PT12H", duty)
        self.assertIn("ACTION:DISPLAY", duty)

    def test_only_requested_shifts_get_alarms(self):
        self.assertEqual(self.ics.count("BEGIN:VALARM"), 1)

    def test_uids_are_unique(self):
        uids = field_of(self.ics, "UID")
        self.assertEqual(len(uids), len(set(uids)))
        self.assertTrue(all(uid.endswith("@shift-ics") for uid in uids))

    def test_dtstamp_is_utc(self):
        self.assertIn("DTSTAMP:20261205T100000Z", self.ics)

    def test_description_carries_the_shift_code(self):
        self.assertIn("DESCRIPTION:shift-ics code D", events_of(self.ics)[0])

    def test_custom_uid_domain(self):
        ics = render_ics(self.events, uid_domain="example.com")
        self.assertTrue(all(uid.endswith("@example.com") for uid in field_of(ics, "UID")))

    def test_alarm_trigger_formats(self):
        for minutes, expected in (
            (-720, "-PT12H"),
            (-60, "-PT1H"),
            (-90, "-PT1H30M"),
            (-30, "-PT30M"),
            (0, "PT0M"),
            (45, "PT45M"),
        ):
            with self.subTest(minutes=minutes):
                blocks = events_of(
                    render_ics(
                        build_schedule("R1", dt.date(2026, 12, 7)),
                        alarms={"R": minutes},
                    )
                )
                self.assertIn(f"TRIGGER:{expected}", blocks[0])

    def test_unsupported_timezone_is_rejected(self):
        with self.assertRaises(ValueError):
            render_ics(self.events, timezone="Europe/Berlin")

    def test_empty_schedule_still_renders_a_valid_calendar(self):
        ics = render_ics([])
        self.assertTrue(ics.startswith("BEGIN:VCALENDAR"))
        self.assertTrue(ics.endswith("END:VCALENDAR\r\n"))
        self.assertNotIn("BEGIN:VEVENT", ics)


class EscapingTests(unittest.TestCase):
    def test_text_specials_are_escaped(self):
        self.assertEqual(escape_text("a,b;c\\d"), "a\\,b\\;c\\\\d")

    def test_newlines_become_literal_n(self):
        self.assertEqual(escape_text("line1\nline2"), "line1\\nline2")

    def test_newline_at_line_start_keeps_lf_handling(self):
        self.assertEqual(escape_text("line1\r\nline2"), "line1\\nline2")

    def test_summary_special_characters_survive_in_output(self):
        shift = Shift("C", "Call, on-call; night", 9 * 60, 18 * 60)
        ics = render_ics(build_schedule("C1", dt.date(2026, 12, 7), extra_shifts=[shift]))
        self.assertIn("SUMMARY:Call\\, on-call\\; night", events_of(ics)[0])


class FoldingTests(unittest.TestCase):
    def test_short_lines_are_untouched(self):
        self.assertEqual(fold_line("SUMMARY:Day Shift"), "SUMMARY:Day Shift")

    def test_long_line_is_folded_at_75_octets(self):
        text = "SUMMARY:" + "가" * 40
        folded = fold_line(text)
        physical = folded.split("\r\n")
        self.assertGreater(len(physical), 1)
        for line in physical:
            self.assertLessEqual(len(line.encode("utf-8")), 75)
        self.assertTrue(physical[1].startswith(" "))
        self.assertEqual(folded.replace("\r\n ", ""), text)

    def test_multibyte_characters_are_never_split(self):
        text = "X-WR-CALNAME:" + "근무표" * 30
        folded = fold_line(text)
        for line in folded.split("\r\n"):
            line.encode("utf-8").decode("utf-8")  # raises if a character was cut
        self.assertEqual(folded.replace("\r\n ", ""), text)


class CommandLineTests(unittest.TestCase):
    def test_writes_file_and_reports_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "shifts.ics"
            code = main(
                [
                    "-p",
                    "day3 swing1 off2",
                    "-s",
                    "2026-12-07",
                    "-c",
                    "2",
                    "-o",
                    str(out),
                    "--alarm",
                    "R:-720",
                    "--cal-name",
                    "My Shifts",
                ]
            )
            self.assertEqual(code, 0)
            text = out.read_bytes().decode("utf-8")
            self.assertIn("BEGIN:VCALENDAR", text)
            self.assertEqual(len(events_of(text)), 12)
            self.assertIn("X-WR-CALNAME:My Shifts", text)

    def test_end_date_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "shifts.ics"
            main(["-p", "D1 O1", "-s", "2026-12-07", "--until", "2026-12-10", "-o", str(out)])
            self.assertEqual(len(events_of(out.read_text(encoding="utf-8"))), 4)

    def test_stdout_output(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = main(["-p", "D1", "-s", "2026-12-07", "-o", "-"])
        self.assertEqual(code, 0)
        self.assertTrue(buffer.getvalue().startswith("BEGIN:VCALENDAR"))
        self.assertIn("SUMMARY:Day Shift", buffer.getvalue())

    def test_alarm_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "shifts.ics"
            main(["-p", "D1", "-s", "2026-12-07", "-o", str(out), "-a", "D:-30"])
            self.assertIn("TRIGGER:-PT30M", out.read_text(encoding="utf-8"))

    def test_custom_shift_via_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "shifts.ics"
            main(
                [
                    "-p",
                    "B1 C1",
                    "-s",
                    "2026-12-07",
                    "-d",
                    "B=Off after night",
                    "-d",
                    "C=Call:09:00-21:00",
                    "-o",
                    str(out),
                ]
            )
            text = out.read_text(encoding="utf-8")
            self.assertIn("SUMMARY:Off after night", text)
            self.assertIn("T090000", text)
            self.assertIn("T210000", text)

    def test_missing_arguments_exit_with_error(self):
        with self.assertRaises(SystemExit) as caught:
            main(["-p", "D1"])
        self.assertEqual(caught.exception.code, 2)

    def test_add_option_places_a_duty_day_with_its_reminder(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "shifts.ics"
            main(
                [
                    "-p",
                    "day3 off2",
                    "-s",
                    "2026-12-07",
                    "--until",
                    "2026-12-20",
                    "--add",
                    "2026-12-14:R",
                    "-a",
                    "R:-720",
                    "-o",
                    str(out),
                ]
            )
            blocks = events_of(out.read_text(encoding="utf-8"))
            duty = [block for block in blocks if "SUMMARY:Duty" in block]
            self.assertEqual(len(duty), 1)
            self.assertIn("DTSTART;VALUE=DATE:20261214", duty[0])
            self.assertIn("TRIGGER:-PT12H", duty[0])

    def test_add_outside_range_exits_with_error(self):
        with self.assertRaises(SystemExit):
            main(["-p", "D2", "-s", "2026-12-07", "--add", "2026-12-20:R", "-o", os.devnull])

    def test_unknown_alarm_code_exits_with_error(self):
        with self.assertRaises(SystemExit) as caught:
            main(["-p", "D1", "-s", "2026-12-07", "-a", "Z:-30", "-o", os.devnull])
        self.assertEqual(caught.exception.code, 2)

    def test_bad_timezone_exits_with_error(self):
        with self.assertRaises(SystemExit) as caught:
            main(["-p", "D1", "-s", "2026-12-07", "--tz", "Mars/Base", "-o", os.devnull])
        self.assertEqual(caught.exception.code, 2)


class EndToEndTests(unittest.TestCase):
    def test_script_runs_as_a_program(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "shifts.ics"
            result = subprocess.run(
                [
                    sys.executable,
                    SCRIPT,
                    "--pattern",
                    "주간3 탄력1 휴무2",
                    "--start",
                    "2026-12-07",
                    "--cycles",
                    "1",
                    "--alarm",
                    "R:-720",
                    "--out",
                    str(out),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Wrote 6 days", result.stderr)
            text = out.read_bytes().decode("utf-8")
            self.assertEqual(len(events_of(text)), 6)

    def test_version_flag(self):
        result = subprocess.run(
            [sys.executable, SCRIPT, "--version"], capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("shift-ics", result.stdout)


class AlarmParsingTests(unittest.TestCase):
    def test_negative_minutes(self):
        self.assertEqual(parse_alarm("R:-720"), ("R", -720))

    def test_lowercase_code_is_normalised(self):
        self.assertEqual(parse_alarm("d:-30"), ("D", -30))

    def test_invalid_alarms(self):
        for bad in ("R", "R:soon", ":-30"):
            with self.assertRaises(ValueError, msg=bad):
                parse_alarm(bad)


if __name__ == "__main__":
    unittest.main()
