#!/usr/bin/env python3
"""shift-ics - turn a repeating shift pattern into an iCalendar (.ics) file.

Write once, import anywhere: Google Calendar, NAVER Calendar, Apple Calendar,
Outlook and any other RFC 5545 client can read the file this produces.

No third-party dependencies: Python 3.9+ standard library only.

Quick start
-----------
    python3 shift_ics.py --pattern "day3 swing1 off2" --start 2026-12-07 --cycles 8 \
        --alarm R:-720 --out shifts.ics

Library use
-----------
    from shift_ics import build_schedule, render_ics

    events = build_schedule("day3 swing1 off2", date(2026, 12, 7), cycles=8)
    ics = render_ics(events, alarms={"R": -720})
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

__version__ = "1.0.0"

PRODID = f"-//shift-ics//shift-ics {__version__}//EN"
CRLF = "\r\n"
DEFAULT_TIMEZONE = "Asia/Seoul"
DEFAULT_UID_DOMAIN = "shift-ics"
MAX_LINE_OCTETS = 75  # RFC 5545 section 3.1

# Zones written as a fixed UTC offset. IANA zone names are used as TZID so that
# every calendar client resolves them itself; the embedded VTIMEZONE keeps
# stricter parsers happy. Regions with daylight saving time are intentionally
# not offered: a fixed-offset VTIMEZONE would be wrong for half of the year.
TIMEZONES: Dict[str, Tuple[str, int]] = {
    "Asia/Seoul": ("KST", 9 * 60),
    "Asia/Pyongyang": ("KST", 9 * 60),
    "Asia/Tokyo": ("JST", 9 * 60),
    "Asia/Shanghai": ("CST", 8 * 60),
    "Asia/Taipei": ("CST", 8 * 60),
    "Asia/Hong_Kong": ("HKT", 8 * 60),
    "Asia/Singapore": ("SGT", 8 * 60),
    "Asia/Bangkok": ("ICT", 7 * 60),
    "Asia/Kolkata": ("IST", 5 * 60 + 30),
    "Asia/Dubai": ("GST", 4 * 60),
    "UTC": ("UTC", 0),
}


# --------------------------------------------------------------------------
# Shifts
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Shift:
    """One kind of working (or resting) day inside a rotation.

    A timed shift carries ``start_minute``/``end_minute`` as minutes after
    midnight; an end at or before the start means the shift runs past
    midnight (for example 22:00-08:00). A shift with no start time is an
    all-day entry such as a day off or a 24-hour duty day.
    """

    code: str
    label: str
    start_minute: Optional[int] = None
    end_minute: Optional[int] = None
    transparent: bool = False

    @property
    def all_day(self) -> bool:
        return self.start_minute is None

    @property
    def duration_minutes(self) -> Optional[int]:
        if self.all_day:
            return None
        assert self.end_minute is not None
        span = self.end_minute - self.start_minute
        return span if span > 0 else span + 24 * 60

    def time_range(self) -> str:
        """Return "08:00-18:00" for timed shifts, "" for all-day ones."""

        if self.all_day:
            return ""
        return f"{format_minute(self.start_minute)}-{format_minute(self.end_minute)}"


DEFAULT_SHIFTS: Tuple[Shift, ...] = (
    Shift("D", "Day Shift", 8 * 60, 18 * 60),
    Shift("E", "Evening Shift", 14 * 60, 24 * 60),
    Shift("N", "Night Shift", 22 * 60, 8 * 60),
    Shift("R", "Duty", None, None),
    Shift("O", "Off", None, None, transparent=True),
    Shift("V", "Leave", None, None, transparent=True),
)

# Letters, words and Korean names all work in a pattern string.
ALIASES: Dict[str, str] = {
    "d": "D",
    "day": "D",
    "주간": "D",
    "e": "E",
    "evening": "E",
    "swing": "E",
    "late": "E",
    "탄력": "E",
    "n": "N",
    "night": "N",
    "야간": "N",
    "r": "R",
    "duty": "R",
    "oncall": "R",
    "on-call": "R",
    "당직": "R",
    "o": "O",
    "off": "O",
    "휴무": "O",
    "v": "V",
    "leave": "V",
    "vacation": "V",
    "휴가": "V",
}

_TOKEN_RE = re.compile(r"^([^\W\d_][\w\-]*?)\s*(?:[xX*:]\s*)?(\d{1,3})?$", re.UNICODE)
_TIME_RANGE_RE = re.compile(
    r":\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$", re.UNICODE
)
_CODE_RE = re.compile(r"^[^\W\d_]{1,8}$", re.UNICODE)


def format_minute(minute: int) -> str:
    """Minutes after midnight -> "HH:MM" (24:00 stays 24:00)."""

    return f"{minute // 60:02d}:{minute % 60:02d}"


def parse_time(text: str, *, allow_24: bool = False) -> int:
    """Parse "H:MM"/"HH:MM" into minutes after midnight."""

    match = re.fullmatch(r"(\d{1,2}):(\d{2})", text.strip())
    if not match:
        raise ValueError(f"invalid time {text!r}; expected HH:MM")
    hour, minute = int(match.group(1)), int(match.group(2))
    limit = 24 if allow_24 else 23
    if not 0 <= hour <= limit or not 0 <= minute <= 59:
        raise ValueError(f"invalid time {text!r}; expected HH:MM")
    if hour == 24 and minute != 0:
        raise ValueError(f"invalid time {text!r}; 24:00 is the latest end time")
    return hour * 60 + minute


def build_shift_table(extra: Iterable[Shift] = ()) -> Dict[str, Shift]:
    """Alias -> Shift, including every alias and code lower-cased."""

    by_code: Dict[str, Shift] = {shift.code.upper(): shift for shift in DEFAULT_SHIFTS}
    for shift in extra:
        by_code[shift.code.upper()] = shift
    table: Dict[str, Shift] = {code.lower(): shift for code, shift in by_code.items()}
    for alias, code in ALIASES.items():
        if code in by_code:
            table.setdefault(alias, by_code[code])
    return table


def parse_definition(text: str) -> Shift:
    """Parse ``--define`` syntax: ``CODE=Label`` or ``CODE=Label:08:00-18:00``.

    Without a time range the shift becomes an all-day, free (non-blocking)
    entry, which is what rest days and leave usually should be.
    """

    if "=" not in text:
        raise ValueError(
            f"invalid shift definition {text!r}; expected CODE=Label[:HH:MM-HH:MM]"
        )
    code, rest = text.split("=", 1)
    code = code.strip()
    rest = rest.strip()
    if not _CODE_RE.match(code):
        raise ValueError(f"invalid shift code {code!r}; use 1-8 letters")
    if not rest:
        raise ValueError(f"invalid shift definition {text!r}; label is missing")

    match = _TIME_RANGE_RE.search(rest)
    if match:
        label = rest[: match.start()].strip()
        if not label:
            raise ValueError(f"invalid shift definition {text!r}; label is missing")
        start = parse_time(f"{match.group(1)}:{match.group(2)}")
        end = parse_time(f"{match.group(3)}:{match.group(4)}", allow_24=True)
        return Shift(code.upper(), label, start, end)
    return Shift(code.upper(), rest, None, None, transparent=True)


def parse_pattern(
    pattern: str, shifts: Optional[Dict[str, Shift]] = None
) -> List[Tuple[Shift, int]]:
    """Parse ``"day3 swing1 off2"`` into ``[(Shift, 3), (Shift, 1), (Shift, 2)]``.

    Separators are spaces, commas, semicolons or slashes; the count may be
    attached (``D3``), separated by x, * or : (``D x3``) or omitted (``D``).
    """

    table = shifts if shifts is not None else build_shift_table()
    tokens = [token for token in re.split(r"[\s,;/]+", (pattern or "").strip()) if token]
    if not tokens:
        raise ValueError("pattern is empty; try something like 'day3 swing1 off2'")

    parsed: List[Tuple[Shift, int]] = []
    for token in tokens:
        match = _TOKEN_RE.match(token.replace("×", "x"))
        if not match:
            raise ValueError(
                f"cannot read pattern token {token!r}; expected a shift code with an "
                "optional count, e.g. 'D3' or 'day3'"
            )
        name = match.group(1).lower()
        count = int(match.group(2) or 1)
        if count <= 0:
            raise ValueError(f"invalid count in pattern token {token!r}; must be 1 or more")
        shift = table.get(name)
        if shift is None:
            known = ", ".join(sorted({s.code for s in table.values()}))
            raise ValueError(
                f"unknown shift {name!r} in pattern; known codes: {known} "
                "(add your own with --define CODE=Label)"
            )
        parsed.append((shift, count))
    return parsed


# --------------------------------------------------------------------------
# Schedule
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ShiftEvent:
    """A shift placed on a calendar day."""

    date: dt.date
    shift: Shift


def build_schedule(
    pattern: str,
    start: dt.date,
    cycles: Optional[int] = None,
    days: Optional[int] = None,
    until: Optional[dt.date] = None,
    extra_shifts: Iterable[Shift] = (),
    overrides: Optional[Sequence[Tuple[dt.date, Shift]]] = None,
) -> List[ShiftEvent]:
    """Repeat ``pattern`` from ``start`` and return one event per day.

    Exactly one way of ending the schedule may be given: ``cycles`` repeats,
    ``days`` counts days, ``until`` is an inclusive last date. With none of
    them the pattern is used once. ``overrides`` replaces single days, which
    is how one-off duty days from a monthly roster are added.
    """

    parsed = parse_pattern(pattern, build_shift_table(extra_shifts))
    per_cycle = sum(count for _, count in parsed)

    given = [value for value in (cycles, days, until) if value is not None]
    if len(given) > 1:
        raise ValueError("use only one of cycles, days or until")

    if until is not None:
        total = (until - start).days + 1
        if total <= 0:
            raise ValueError("the end date must be on or after the start date")
    elif days is not None:
        if days <= 0:
            raise ValueError("days must be 1 or more")
        total = days
    else:
        repeats = cycles if cycles is not None else 1
        if repeats <= 0:
            raise ValueError("cycles must be 1 or more")
        total = per_cycle * repeats

    sequence = [shift for shift, count in parsed for _ in range(count)]
    events = [
        ShiftEvent(start + dt.timedelta(days=index), sequence[index % len(sequence)])
        for index in range(total)
    ]

    if overrides:
        positions = {event.date: position for position, event in enumerate(events)}
        for day, shift in overrides:
            if day not in positions:
                raise ValueError(
                    f"cannot place {shift.code} on {day}: that day is outside "
                    f"{events[0].date} to {events[-1].date}; extend the range first"
                )
            events[positions[day]] = ShiftEvent(day, shift)
    return events


# --------------------------------------------------------------------------
# iCalendar rendering
# --------------------------------------------------------------------------


def escape_text(value: str) -> str:
    """Escape a TEXT value as RFC 5545 section 3.3.11 requires."""

    return (
        value.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace("\r", "\\n")
    )


def fold_line(line: str, limit: int = MAX_LINE_OCTETS) -> str:
    """Fold one content line to ``limit`` octets per physical line.

    The cut is made on UTF-8 character boundaries so Korean or emoji labels
    never break mid-character; continuation lines start with a single space.
    """

    if len(line.encode("utf-8")) <= limit:
        return line

    chunks: List[str] = []
    buffer = ""
    size = 0
    budget = limit
    for char in line:
        char_size = len(char.encode("utf-8"))
        if size + char_size > budget:
            chunks.append(buffer)
            buffer = ""
            size = 0
            budget = limit - 1  # the leading space of a continuation line
        buffer += char
        size += char_size
    chunks.append(buffer)
    return f"{CRLF} ".join(chunks)


def _utc_stamp(moment: Optional[dt.datetime]) -> str:
    stamp = moment or dt.datetime.now(dt.timezone.utc)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=dt.timezone.utc)
    return stamp.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _offset_text(minutes: int) -> str:
    sign = "-" if minutes < 0 else "+"
    minutes = abs(minutes)
    return f"{sign}{minutes // 60:02d}{minutes % 60:02d}"


def _trigger(minutes: int) -> str:
    """Minutes relative to the event start -> RFC 5545 DURATION, e.g. -PT12H."""

    sign = "-" if minutes < 0 else ""
    total = abs(int(minutes))
    hours, rest = divmod(total, 60)
    if total == 0:
        return "PT0M"
    if rest == 0:
        return f"{sign}PT{hours}H"
    if hours:
        return f"{sign}PT{hours}H{rest}M"
    return f"{sign}PT{rest}M"


def _timezone_block(timezone: str) -> List[str]:
    name, offset = TIMEZONES[timezone]
    return [
        "BEGIN:VTIMEZONE",
        f"TZID:{timezone}",
        f"X-LIC-LOCATION:{timezone}",
        "BEGIN:STANDARD",
        "DTSTART:19700101T000000",
        f"TZOFFSETFROM:{_offset_text(offset)}",
        f"TZOFFSETTO:{_offset_text(offset)}",
        f"TZNAME:{name}",
        "END:STANDARD",
        "END:VTIMEZONE",
    ]


def _event_block(
    event: ShiftEvent,
    index: int,
    timezone: str,
    alarms: Dict[str, int],
    stamp: str,
    uid_domain: str,
) -> List[str]:
    shift = event.shift
    lines = [
        "BEGIN:VEVENT",
        f"UID:{event.date:%Y%m%d}-{shift.code}-{index}@{uid_domain}",
        f"DTSTAMP:{stamp}",
    ]

    if shift.all_day:
        next_day = event.date + dt.timedelta(days=1)
        lines.append(f"DTSTART;VALUE=DATE:{event.date:%Y%m%d}")
        lines.append(f"DTEND;VALUE=DATE:{next_day:%Y%m%d}")
    else:
        midnight = dt.datetime.combine(event.date, dt.time())
        begin = midnight + dt.timedelta(minutes=shift.start_minute)
        end = midnight + dt.timedelta(minutes=shift.start_minute + shift.duration_minutes)
        lines.append(f"DTSTART;TZID={timezone}:{begin:%Y%m%dT%H%M%S}")
        lines.append(f"DTEND;TZID={timezone}:{end:%Y%m%dT%H%M%S}")

    lines.append(f"SUMMARY:{escape_text(shift.label)}")
    lines.append(f"DESCRIPTION:{escape_text(f'shift-ics code {shift.code}')}")
    lines.append("CATEGORIES:Shift")
    lines.append("STATUS:CONFIRMED")
    lines.append(f"TRANSP:{'TRANSPARENT' if shift.transparent else 'OPAQUE'}")

    minutes = alarms.get(shift.code.upper())
    if minutes is not None:
        lines.extend(
            [
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{escape_text(shift.label)}",
                f"TRIGGER:{_trigger(minutes)}",
                "END:VALARM",
            ]
        )

    lines.append("END:VEVENT")
    return lines


def render_ics(
    events: Sequence[ShiftEvent],
    calendar_name: str = "Shift Schedule",
    timezone: str = DEFAULT_TIMEZONE,
    alarms: Optional[Dict[str, int]] = None,
    dtstamp: Optional[dt.datetime] = None,
    uid_domain: str = DEFAULT_UID_DOMAIN,
) -> str:
    """Render events as an RFC 5545 iCalendar document (CRLF line endings)."""

    if timezone not in TIMEZONES:
        raise ValueError(
            f"unsupported time zone {timezone!r}; choose one of "
            + ", ".join(sorted(TIMEZONES))
        )

    stamp = _utc_stamp(dtstamp)
    alarm_map = {code.upper(): int(minutes) for code, minutes in (alarms or {}).items()}

    lines: List[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escape_text(calendar_name)}",
        f"X-WR-TIMEZONE:{timezone}",
        "X-WR-CALDESC:Shift schedule generated by shift-ics",
    ]
    lines.extend(_timezone_block(timezone))

    for index, event in enumerate(events, start=1):
        lines.extend(_event_block(event, index, timezone, alarm_map, stamp, uid_domain))

    lines.append("END:VCALENDAR")
    return CRLF.join(fold_line(line) for line in lines) + CRLF


def parse_alarm(text: str) -> Tuple[str, int]:
    """Parse ``CODE:MINUTES`` (``R:-720``) from ``--alarm``."""

    if ":" not in text:
        raise ValueError(f"invalid alarm {text!r}; expected CODE:MINUTES, e.g. R:-720")
    code, minutes = text.rsplit(":", 1)
    code = code.strip().upper()
    if not _CODE_RE.match(code):
        raise ValueError(f"invalid alarm {text!r}; shift code is missing")
    try:
        value = int(minutes.strip())
    except ValueError:
        raise ValueError(
            f"invalid alarm {text!r}; minutes must be a whole number, e.g. R:-720"
        ) from None
    return code, value


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def parse_date(text: str) -> dt.date:
    text = text.strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise argparse.ArgumentTypeError(f"invalid date {text!r}; use YYYY-MM-DD")


def parse_addition(text: str, shifts: Optional[Dict[str, Shift]] = None) -> Tuple[dt.date, Shift]:
    """Parse ``DATE:CODE`` from ``--add``, e.g. ``2026-12-14:R``."""

    if ":" not in text:
        raise ValueError(f"invalid --add value {text!r}; expected DATE:CODE, e.g. 2026-12-14:R")
    date_text, code = text.rsplit(":", 1)
    try:
        day = parse_date(date_text)
    except argparse.ArgumentTypeError as exc:
        raise ValueError(str(exc)) from None
    table = shifts if shifts is not None else build_shift_table()
    shift = table.get(code.strip().lower())
    if shift is None:
        known = ", ".join(sorted({s.code for s in table.values()}))
        raise ValueError(f"unknown shift {code.strip()!r} in --add; known codes: {known}")
    return day, shift


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shift_ics.py",
        description="Turn a repeating shift pattern into an .ics file that any "
        "calendar app can import.",
        epilog=(
            "examples:\n"
            "  shift_ics.py -p 'day3 swing1 off2' -s 2026-12-07 -c 8 -o shifts.ics\n"
            "  shift_ics.py -p '주간3 탄력1 휴무2' -s 2026-12-07 --until 2027-01-31\n"
            "  shift_ics.py -p 'D2 N2 O2' -s 2026-12-07 -c 12 -a N:-60 -a R:-720\n"
            "  shift_ics.py -p 'day3 off2' -s 2026-12-01 --until 2026-12-31 --add 2026-12-14:R\n\n"
            "pattern tokens: CODE or CODE+count, separated by spaces or commas.\n"
            "  D/day/주간 = 08:00-18:00   E/swing/탄력 = 14:00-24:00\n"
            "  N/night/야간 = 22:00-08:00  R/duty/당직 = all day\n"
            "  O/off/휴무 = all day (free)  V/leave/휴가 = all day (free)"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("-p", "--pattern", help="shift pattern, e.g. 'day3 swing1 off2'")
    parser.add_argument("-s", "--start", type=parse_date, help="first day, YYYY-MM-DD")
    parser.add_argument("-c", "--cycles", type=int, help="how many times to repeat the pattern")
    parser.add_argument("--days", type=int, help="total number of days instead of cycles")
    parser.add_argument("--until", type=parse_date, help="last day, inclusive (YYYY-MM-DD)")
    parser.add_argument("-o", "--out", default="shift.ics", help="output file, or - for stdout")
    parser.add_argument("--cal-name", default="Shift Schedule", help="calendar title")
    parser.add_argument(
        "--tz",
        "--timezone",
        dest="timezone",
        default=DEFAULT_TIMEZONE,
        help=f"time zone for timed shifts (default {DEFAULT_TIMEZONE})",
    )
    parser.add_argument(
        "-a",
        "--alarm",
        action="append",
        metavar="CODE:MINUTES",
        help="reminder before a shift, e.g. R:-720 for noon the day before a duty day; "
        "repeat for more shifts",
    )
    parser.add_argument(
        "-d",
        "--define",
        action="append",
        metavar="CODE=LABEL[:HH:MM-HH:MM]",
        help="add a custom shift, e.g. 'B=Off after night' or 'C=Call:09:00-21:00'",
    )
    parser.add_argument(
        "--add",
        action="append",
        metavar="DATE:CODE",
        help="override a single day, e.g. 2026-12-14:R for a duty day from a roster; "
        "repeat for more days",
    )
    parser.add_argument(
        "--uid-domain",
        default=DEFAULT_UID_DOMAIN,
        help="domain part of event UIDs (change it if you keep several calendars)",
    )
    parser.add_argument("--list-shifts", action="store_true", help="print shift codes and exit")
    parser.add_argument("--list-timezones", action="store_true", help="print time zones and exit")
    parser.add_argument("--version", action="version", version=f"shift-ics {__version__}")
    return parser


def _print_shifts() -> None:
    print("code  label            time           free")
    for shift in DEFAULT_SHIFTS:
        print(
            f"{shift.code:<5} {shift.label:<16} {shift.time_range() or 'all day':<14} "
            f"{'yes' if shift.transparent else 'no'}"
        )
    print("\naliases: " + ", ".join(sorted(ALIASES, key=lambda a: (ALIASES[a], a))))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list_shifts:
        _print_shifts()
        return 0
    if args.list_timezones:
        for name, (abbr, offset) in sorted(TIMEZONES.items()):
            print(f"{name:<16} {abbr:<4} {_offset_text(offset)}")
        return 0
    if not args.pattern or not args.start:
        parser.error("--pattern and --start are required")

    try:
        extra = [parse_definition(item) for item in args.define or []]
        table = build_shift_table(extra)
        additions = [parse_addition(item, table) for item in args.add or []]
        events = build_schedule(
            args.pattern,
            args.start,
            cycles=args.cycles,
            days=args.days,
            until=args.until,
            extra_shifts=extra,
            overrides=additions,
        )
        alarms = dict(parse_alarm(item) for item in args.alarm or [])
        unknown = sorted(code for code in alarms if code.lower() not in table)
        if unknown:
            parser.error(f"alarm for unknown shift code(s): {', '.join(unknown)}")
        ics = render_ics(
            events,
            calendar_name=args.cal_name,
            timezone=args.timezone,
            alarms=alarms,
            uid_domain=args.uid_domain,
        )
    except ValueError as exc:
        parser.error(str(exc))

    if args.out == "-":
        sys.stdout.write(ics)
        sys.stdout.flush()
        destination = "stdout"
    else:
        Path(args.out).write_bytes(ics.encode("utf-8"))
        destination = args.out

    counts: Dict[str, int] = {}
    for event in events:
        counts[event.shift.code] = counts.get(event.shift.code, 0) + 1
    breakdown = ", ".join(f"{code}:{count}" for code, count in sorted(counts.items()))
    unit = "day" if len(events) == 1 else "days"
    print(
        f"Wrote {len(events)} {unit} ({breakdown}) "
        f"{events[0].date} to {events[-1].date} -> {destination}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
