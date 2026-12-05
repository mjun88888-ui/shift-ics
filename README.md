# shift-ics

**Turn a repeating shift pattern into a calendar you can actually read.**

`shift-ics` is a small command-line tool and Python module that converts a shift
rotation — "3 day shifts, 1 evening shift, 2 days off", repeated — into a standard
`.ics` (iCalendar) file. Import that one file into Google Calendar, NAVER Calendar,
Apple Calendar or Outlook and a whole month of work appears at once, with the right
hours, days off marked as free, and a reminder before your duty day.

- **No dependencies.** Python 3.9+ standard library only — one file, runs anywhere.
- **One import.** Every day of the rotation becomes its own calendar event.
- **Reads like a roster.** `day3 swing1 off2`, `D3 E1 O2` and `주간3 탄력1 휴무2`
  all mean the same thing.
- **Reminders per shift.** A popup at noon the day before a 24-hour duty day, a
  heads-up ten minutes before a night shift — whatever you ask for.
- **One-off days.** A duty date from the monthly roster can override the pattern.

```
$ python3 shift_ics.py --pattern "day3 swing1 off2" --start 2026-12-07 --cycles 8 --out shifts.ics
Wrote 48 days (D:24, E:8, O:16) 2026-12-07 to 2027-01-23 -> shifts.ics
```

---

## Contents

- [Why this exists](#why-this-exists)
- [Quick start](#quick-start)
- [The pattern language](#the-pattern-language)
- [Built-in shifts](#built-in-shifts)
- [Custom shifts](#custom-shifts)
- [One-off days (duty from a roster)](#one-off-days-duty-from-a-roster)
- [Reminders](#reminders)
- [Command-line reference](#command-line-reference)
- [Importing the file into your calendar](#importing-the-file-into-your-calendar)
- [Using it as a library](#using-it-as-a-library)
- [What is inside the file](#what-is-inside-the-file)
- [Testing](#testing)
- [Limitations and roadmap](#limitations-and-roadmap)
- [Contributing](#contributing)
- [License](#license)
- [한국어 요약](#한국어-요약)

---

## Why this exists

Shift workers do not have a "9 to 5". Police, nurses, firefighters, factory and
logistics crews rotate through day shifts, evening shifts, nights, duty days and
recovery days, and the rotation is usually printed on a sheet of paper or a photo of
a roster. Typing all of that into a calendar by hand is slow, and every re-entry
brings a new typo.

Most calendar apps can import `.ics` files but know nothing about shifts. Google
Calendar has no "shift pattern" feature; NAVER Calendar has no rota generator. So
this tool fills the gap: describe the rotation once, get a file, import it.

The output is deliberately plain — one event per day, no clever recurrence rules —
because a plain file imports identically everywhere and can be edited by hand if a
single day changes.

## Quick start

Requirements: Python 3.9 or newer. Nothing to install.

```bash
git clone https://github.com/<your-account>/shift-ics.git
cd shift-ics

# Three day shifts, one evening shift, two days off — repeated 8 times (48 days).
python3 shift_ics.py --pattern "day3 swing1 off2" --start 2026-12-07 --cycles 8 --out shifts.ics
```

```
Wrote 48 days (D:24, E:8, O:16) 2026-12-07 to 2027-01-23 -> shifts.ics
```

Open `shifts.ics` (see [importing](#importing-the-file-into-your-calendar)) or send it
to your phone. To see what it will contain before writing anything:

```bash
python3 shift_ics.py --pattern "D3 E1 O2" --start 2026-12-07 --cycles 1 --out -
```

`-o -` writes the calendar to standard output instead of a file.

## The pattern language

A pattern is a list of shifts in the order they happen, separated by spaces or
commas. Each item is a shift name with an optional repeat count:

| Written as | Meaning |
|---|---|
| `D3` | three day shifts |
| `D 3` | not valid — the count belongs to the shift (`D3`, `D:3`, `D x3` are all fine) |
| `D3, E1, O2` | commas, spaces, semicolons and slashes all separate items |
| `day3 swing1 off2` | long names and Korean names work too |
| `D` | one day shift (a count of 1 can be left out) |

The pattern repeats from `--start` until the range is used up. The range can be
given in three ways — use only one:

| Option | Meaning |
|---|---|
| `--cycles 8` | repeat the whole pattern 8 times |
| `--days 30` | produce exactly 30 days, cutting the last cycle short |
| `--until 2027-01-31` | produce days until this date, inclusive |

## Built-in shifts

| Code | Aliases | Event | Time | Blocks time |
|---|---|---|---|---|
| `D` | `day`, `주간` | Day Shift | 08:00–18:00 | yes |
| `E` | `evening`, `swing`, `late`, `탄력` | Evening Shift | 14:00–24:00 | yes |
| `N` | `night`, `야간` | Night Shift | 22:00–08:00 (next day) | yes |
| `R` | `duty`, `oncall`, `당직` | Duty | all day | yes |
| `O` | `off`, `휴무` | Off | all day | no (free) |
| `V` | `leave`, `vacation`, `휴가` | Leave | all day | no (free) |

Times are wall-clock times in the time zone given by `--timezone` (default
`Asia/Seoul`). A shift whose end time is at or before its start time simply runs past
midnight, so `22:00-08:00` becomes an event that ends the next morning.

Run `python3 shift_ics.py --list-shifts` to print this table, and
`--list-timezones` to see the supported zones.

## Custom shifts

Define your own shift names with `--define CODE=LABEL[:HH:MM-HH:MM]`:

```bash
python3 shift_ics.py \
  --pattern "day3 swing1 B1 off2" \
  --start 2026-12-07 --cycles 4 \
  --define "B=Off after night" \
  --define "C=Call shift:09:00-21:00" \
  --out shifts.ics
```

- `CODE=Label:09:00-21:00` — a timed shift. Times are 24-hour; an end time earlier
  than the start time crosses midnight.
- `CODE=Label` — an all-day, *free* (non-blocking) entry, which is the right choice
  for recovery days, training or administrative leave.

A custom code may be 1–8 letters, and can then be used in `--pattern`, `--add` and
`--alarm` exactly like a built-in one.

## One-off days (duty from a roster)

Rotations repeat, monthly rosters do not. Override individual days with
`--add DATE:CODE`:

```bash
python3 shift_ics.py \
  --pattern "day3 swing1 off2" --start 2026-12-07 --until 2026-12-31 \
  --add 2026-12-14:R --add 2026-12-21:R \
  --alarm R:-720 \
  --out december.ics
```

```
Wrote 25 days (D:11, E:4, O:8, R:2) 2026-12-07 to 2026-12-31 -> december.ics
```

The day keeps its date and takes the new shift, so a duty day replaces whatever the
pattern had planned for that day. The date must already be inside the generated
range — extend `--until` if it is not.

## Reminders

`--alarm CODE:MINUTES` adds a display reminder, where `MINUTES` is the offset from
the start of the shift. Negative values fire before it. Repeat the option for more
shifts:

```bash
# a night shift heads-up 1 hour before, and noon the day before a duty day
python3 shift_ics.py -p "D2 N2 O2" -s 2026-12-07 -c 12 -a N:-60 -a R:-720 -o shifts.ics
```

| `--alarm` | When it fires |
|---|---|
| `N:-60` | one hour before the night shift starts |
| `R:-720` | noon the day before an all-day duty day (12 hours before midnight) |
| `D:-30` | 30 minutes before the day shift |
| `V:0` | at the start of the leave day |

Reminders work for all-day shifts too, because an all-day event starts at midnight:
12 hours before midnight is noon on the previous day.

The calendar app may apply its own notification defaults the first time you import a
file, so check one reminder after the first import.

## Command-line reference

```
usage: shift_ics.py [-h] [-p PATTERN] [-s START] [-c CYCLES] [--days DAYS]
                    [--until UNTIL] [-o OUT] [--cal-name CAL_NAME]
                    [--tz TIMEZONE] [-a CODE:MINUTES]
                    [-d CODE=LABEL[:HH:MM-HH:MM]] [--add DATE:CODE]
                    [--uid-domain UID_DOMAIN] [--list-shifts]
                    [--list-timezones] [--version]
```

| Option | Default | Description |
|---|---|---|
| `-p, --pattern` | required | shift sequence, e.g. `"day3 swing1 off2"` |
| `-s, --start` | required | first day, `YYYY-MM-DD` (or `YYYYMMDD`) |
| `-c, --cycles` | `1` | how many times to repeat the pattern |
| `--days` | — | total number of days instead of cycles |
| `--until` | — | last day, inclusive |
| `-o, --out` | `shift.ics` | output file, or `-` for standard output |
| `--cal-name` | `Shift Schedule` | calendar title shown by the client |
| `--tz, --timezone` | `Asia/Seoul` | time zone for timed shifts (fixed-offset zones) |
| `-a, --alarm` | — | reminder `CODE:MINUTES`, repeatable |
| `-d, --define` | — | custom shift `CODE=LABEL[:HH:MM-HH:MM]`, repeatable |
| `--add` | — | override one day, `DATE:CODE`, repeatable |
| `--uid-domain` | `shift-ics` | domain part of event UIDs |
| `--list-shifts` | — | print built-in shifts and exit |
| `--list-timezones` | — | print supported time zones and exit |
| `--version` | — | print the version and exit |

Exit status is `0` on success and `2` on a usage error, with a message that names the
offending pattern token, date, alarm or time zone.

## Importing the file into your calendar

**Google Calendar** (browser, not the mobile app): Settings → *Import & export* →
*Import* → choose the `.ics` file → pick the destination calendar → *Import*. Google
matches events by UID, so re-importing a corrected file normally updates the existing
events instead of duplicating them.

**Apple Calendar** (iPhone, iPad, Mac): open the file — tap the attachment in Mail or
Messages, or double-click it on a Mac — and confirm the calendar to add it to.
On a Mac, *File → Import* works as well.

**NAVER Calendar** (browser): open `calendar.naver.com` → the gear icon next to
*내 캘린더* → *가져오기* (Import) → choose the `.ics` file and the calendar to import
into. Events show up with their hours and reminders.

**Outlook**: *File → Open & Export → Import an iCalendar (.ics) or vCalendar file*.

Menu names move around between versions; the file itself is plain iCalendar, so any
app that offers "import calendar" will take it.

## Using it as a library

```python
import datetime as dt
from shift_ics import Shift, build_schedule, render_ics

events = build_schedule(
    "day3 swing1 off2",
    dt.date(2026, 12, 7),
    cycles=8,
    overrides=[(dt.date(2026, 12, 14), Shift("R", "Duty"))],  # one-off duty day
)
ics = render_ics(events, calendar_name="My Shifts", alarms={"R": -720})
open("shifts.ics", "wb").write(ics.encode("utf-8"))
```

Useful public functions:

| Function | Purpose |
|---|---|
| `parse_pattern(text, shifts=None)` | pattern string → `[(Shift, count), ...]` |
| `build_schedule(pattern, start, cycles=None, days=None, until=None, extra_shifts=(), overrides=None)` | → `[ShiftEvent, ...]` |
| `render_ics(events, calendar_name=..., timezone=..., alarms=None, dtstamp=None, uid_domain=...)` | → iCalendar text |
| `parse_definition(text)`, `parse_addition(text)`, `parse_alarm(text)` | parse the CLI syntax |
| `Shift`, `ShiftEvent` | dataclasses for your own generating code |

Rendering takes an explicit `dtstamp`, so output is reproducible: the same schedule
rendered with the same `dtstamp` produces byte-identical files, which makes the tests
deterministic.

## What is inside the file

The generated file follows [RFC 5545](https://www.rfc-editor.org/rfc/rfc5545) closely,
which is why it imports cleanly into every client rather than only the one it was
tested with:

- `VCALENDAR` 2.0 with `PRODID`, `METHOD:PUBLISH` and a `VTIMEZONE` for the chosen
  zone, so the timestamps are unambiguous.
- Timed shifts use `DTSTART;TZID=...` with second-precision local times; days off and
  duty days use all-day `DTSTART;VALUE=DATE` / `DTEND;VALUE=DATE` with the exclusive
  end date the standard requires.
- Rest days are `TRANSP:TRANSPARENT` so they do not look busy when someone tries to
  book a meeting with you; working shifts are `TRANSP:OPAQUE`.
- Text is escaped (`\,` `\;` `\\` `\n`) and every physical line is folded at 75
  octets without splitting a UTF-8 character, so Korean labels survive intact.
- Lines end with CRLF, as the standard demands.
- UIDs are stable (`20261207-D-1@shift-ics`), so re-importing a corrected file updates
  the same events. Change `--uid-domain` if you keep several independent calendars.

## Testing

From the project directory:

```bash
python3 -m unittest discover -v
```

(or, from the directory that contains it: `python3 -m unittest discover -s shift-ics -v`)

The suite covers pattern parsing (including Korean names and malformed input), day
arithmetic across month and leap-year boundaries, overnight and midnight-ending
shifts, all-day events, alarm triggers, text escaping, byte-safe line folding,
calendar structure, and the command line end to end (file output, stdout output,
custom shifts, one-off days, error exits).

## Limitations and roadmap

- **Fixed-offset time zones only.** A `VTIMEZONE` with a single `STANDARD` component
  is correct for zones without daylight saving (Korea, Japan, China, Singapore, …).
  Zones that observe DST are rejected rather than emitted with wrong offsets;
  `--tz UTC` is available if you prefer UTC timestamps.
- **One event per day.** No `RRULE` is emitted, on purpose: explicit events import
  everywhere, survive hand editing, and let a single day be changed without
  disturbing the rest. A `--rrule` mode is a possible future addition for very long
  schedules.
- **Daily rotations only.** Patterns are sequences of days; a "weekdays 9–5, weekends
  off" pattern would be written as a 7-day cycle (`D5 O2`).
- Time zone conversion is not done: the hours you write are the hours in `--tz`.

Ideas that would make good first contributions: a `--rrule` mode, a Korean README,
exporting several months into one file, a small web form, or a check mode that
compares a previous `.ics` with a new one and reports what changed.

## Contributing

1. Keep the project dependency-free: `shift_ics.py` must keep running on a stock
   Python 3.9 install.
2. Add a test for anything you change and run the suite above.
3. Keep the diff small and the commit message clear.

Bug reports are welcome, especially "this file did not import into my calendar app"
with the app name and version.

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 Myeongjun.

---

## 한국어 요약

교대 근무표를 캘린더 파일(`.ics`)로 만들어 주는 파이썬 도구입니다. 설치할 것이 없고,
파이썬 3.9 이상만 있으면 바로 실행됩니다.

```bash
# 주간 3일 → 탄력 1일 → 휴무 2일을 8번 반복 (48일)
python3 shift_ics.py --pattern "주간3 탄력1 휴무2" --start 2026-12-07 --cycles 8 --out 근무표.ics

# 당직일은 근무표에서 따로 지정하고, 당직 전날 정오에 알림
python3 shift_ics.py -p "주간3 탄력1 휴무2" -s 2026-12-07 --until 2026-12-31 \
    --add 2026-12-14:당직 --add 2026-12-21:당직 -a R:-720 -o 12월근무표.ics
```

만들어진 `.ics` 파일은 구글 캘린더(설정 → 가져오기/내보내기), 네이버 캘린더
(캘린더 설정 → 가져오기), 아이폰 캘린더(파일을 열고 추가)에서 그대로 가져올 수 있습니다.
`--list-shifts`로 기본 근무 코드를, `-h`로 전체 옵션을 볼 수 있습니다.
