"""Gesetzliche Feiertage in Deutschland je Bundesland.

Dieselben Regeln wie in der App (lib/holidays.dart), damit beide denselben Tag
als frei ansehen: nur landesweit geltende Feiertage.
"""

from datetime import date, timedelta

STATES = frozenset(
    ("bw", "by", "be", "bb", "hb", "hh", "he", "mv")
    + ("ni", "nw", "rp", "sl", "sn", "st", "sh", "th")
)


def easter_sunday(year: int) -> date:
    """Ostersonntag (Algorithmus nach Meeus/Jones/Butcher)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


def holiday_name(day: date, state: str) -> str | None:
    """Name des gesetzlichen Feiertags am `day` im Bundesland, sonst `None`."""
    if state not in STATES:
        return None
    year = day.year

    match (day - easter_sunday(year)).days:
        case -2:
            return "Karfreitag"
        case 0 if state == "bb":
            return "Ostersonntag"
        case 1:
            return "Ostermontag"
        case 39:
            return "Christi Himmelfahrt"
        case 49 if state == "bb":
            return "Pfingstsonntag"
        case 50:
            return "Pfingstmontag"
        case 60 if state in {"bw", "by", "he", "nw", "rp", "sl"}:
            return "Fronleichnam"

    match day.month, day.day:
        case 1, 1:
            return "Neujahr"
        case 1, 6 if state in {"bw", "by", "st"}:
            return "Heilige Drei Könige"
        case 3, 8 if (state == "be" and year >= 2019) or (
            state == "mv" and year >= 2023
        ):
            return "Internationaler Frauentag"
        case 5, 1:
            return "Tag der Arbeit"
        case 5, 8 if state == "be" and year in {2020, 2025}:
            return "Tag der Befreiung"
        case 8, 15 if state == "sl":
            return "Mariä Himmelfahrt"
        case 9, 20 if state == "th" and year >= 2019:
            return "Weltkindertag"
        case 10, 3:
            return "Tag der Deutschen Einheit"
        case 10, 31 if (
            year == 2017
            or state in {"bb", "mv", "sn", "st", "th"}
            or (year >= 2018 and state in {"hb", "hh", "ni", "sh"})
        ):
            return "Reformationstag"
        case 11, 1 if state in {"bw", "by", "nw", "rp", "sl"}:
            return "Allerheiligen"
        case 12, 25:
            return "1. Weihnachtsfeiertag"
        case 12, 26:
            return "2. Weihnachtsfeiertag"

    if state == "sn" and day == repentance_day(year):
        return "Buß- und Bettag"
    return None


def repentance_day(year: int) -> date:
    """Buß- und Bettag: Mittwoch vor dem 23. November."""
    last = date(year, 11, 22)
    return last - timedelta(days=(last.weekday() - 2) % 7)
