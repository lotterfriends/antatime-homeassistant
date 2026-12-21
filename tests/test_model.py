"""Datenstand – die Fälle aus antatime-widget/test, dazu freie Tage."""

from datetime import UTC, date, datetime
import json
from typing import Any

import pytest

from custom_components.antatime.model import DayType, Vault

from .conftest import BERLIN

HOUR = 3_600_000
DAY = 24 * HOUR


def at(h: int, m: int = 0, s: int = 0) -> int:
    """Mittwoch, 25.11.2026."""
    return int(datetime(2026, 11, 25, h, m, s, tzinfo=BERLIN).timestamp() * 1000)


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat()


def setup(
    settings: dict[str, Any] | None = None, projects: dict[str, str] | None = None
) -> Vault:
    v = Vault(BERLIN)
    for k, value in (settings or {}).items():
        v.apply_remote(f"c:{k}", 1, json.dumps(value))
    for k, name in (projects or {}).items():
        v.apply_remote(f"p:{k}", 1, json.dumps({"id": k, "name": name}))
    return v


def session(
    v: Vault,
    id_: str,
    start: int,
    end: int | None,
    project: str | None = None,
    modified: int = 1,
) -> None:
    j = {"id": id_, "startUtc": iso(start)}
    if end is not None:
        j["endUtc"] = iso(end)
    if project:
        j["projectId"] = project
    v.apply_remote(f"s:{id_}", modified, json.dumps(j))


def stored(v: Vault, name: str) -> dict[str, Any]:
    return json.loads(v.records[name].content or "")


PROJECTS = {"a": "Webshop", "b": "angebot", "c": "Zentrale"}
BOOKING = {"projectBooking": True}


def test_start_writes_app_format() -> None:
    v = setup()
    assert v.start(at(8))
    assert not v.start(at(8, 5))
    [name] = v.pending()
    j = stored(v, name)
    # Ortszeit des Nutzers, nicht die des Servers, auf dem HA läuft.
    assert j == {
        "id": name[2:],
        "start": "2026-11-25T08:00:00.000",
        "startUtc": "2026-11-25T07:00:00.000Z",
    }
    today = v.today(at(9))
    assert (today.running, today.since, today.worked_ms) == (True, at(8), HOUR)
    assert today.finish == at(16)


def test_short_break_continues() -> None:
    v = setup()
    assert not v.pause(at(7))
    v.start(at(8))
    v.pause(at(9))
    v.start(at(9, 0, 30))
    assert len(v.sessions()) == 1
    v.pause(at(10))
    v.start(at(10, 30))
    assert len(v.sessions()) == 2
    assert v.today(at(11)).worked_ms == 2.5 * HOUR


def test_unknown_fields_survive() -> None:
    v = setup()
    j = {"id": "a", "start": "2026-11-25T08:00:00.123456", "neu": 1.0, "note": "Büro"}
    v.apply_remote("s:a", 5, json.dumps(j))
    v.pause(at(9))
    assert v.records["s:a"].content == (
        '{"id":"a","start":"2026-11-25T08:00:00.123",'
        '"startUtc":"2026-11-25T07:00:00.123Z","end":"2026-11-25T09:00:00.000",'
        '"endUtc":"2026-11-25T08:00:00.000Z","note":"Büro","neu":1.0}'
    )


def test_today_counts_overlaps_once() -> None:
    v = setup()
    session(v, "a", at(0) - 2 * HOUR, at(1))
    session(v, "b", at(8), at(10))
    session(v, "c", at(9), None)
    today = v.today(at(11))
    assert (today.worked_ms, today.last_end) == (4 * HOUR, at(10))


def test_unreadable_records_are_skipped() -> None:
    v = setup()
    v.apply_remote("s:a", 1, "{kaputt")
    v.apply_remote("s:b", 1, '{"id":"b","startUtc":"morgen"}')
    v.apply_remote("a:c", 1, "[]")
    v.apply_remote("p:x", 1, '"nur Text"')
    assert v.sessions() == []
    assert v.today(at(9)).day_type is DayType.WORKDAY


def test_target() -> None:
    v = setup()
    assert v.target_ms(date(2026, 11, 25)) == 8 * HOUR
    assert v.target_ms(date(2026, 11, 28)) == 0
    assert v.target_ms(date(2026, 12, 24)) == 4 * HOUR
    old = {
        "until": "2026-10-31",
        "values": {"dailyHours": 8.0, "workdays": [1, 2, 3, 4, 5]},
    }
    v = setup({"dailyHours": 7.5, "workdays": [1, 2, 3, 4], "periods": [old]})
    assert v.target_ms(date(2026, 11, 25)) == 7.5 * HOUR
    assert v.target_ms(date(2026, 11, 27)) == 0
    assert v.target_ms(date(2026, 10, 30)) == 8 * HOUR
    manual = {"dailyMinutes": {"1": 540}, "manualDailyHours": True, "periods": [old]}
    v = setup(manual)
    assert v.target_ms(date(2026, 11, 23)) == 9 * HOUR
    assert v.target_ms(date(2026, 11, 25)) == 8 * HOUR
    assert v.target_ms(date(2026, 10, 26)) == 8 * HOUR


def test_christmas_settings() -> None:
    v = setup({"christmasEve": "none", "newYearsEve": "full"})
    assert v.target_ms(date(2026, 12, 24)) == 8 * HOUR
    assert v.target_ms(date(2026, 12, 31)) == 0
    assert v.day_type(date(2026, 12, 31)) == (DayType.HOLIDAY, "Silvester")
    assert setup({"halfHolidays": False}).target_ms(date(2026, 12, 24)) == 0


@pytest.mark.parametrize(
    ("day", "state", "name"),
    [
        (date(2026, 4, 3), "nw", "Karfreitag"),
        (date(2026, 5, 14), "nw", "Christi Himmelfahrt"),
        (date(2026, 6, 4), "nw", "Fronleichnam"),
        (date(2026, 6, 4), "be", None),
        (date(2026, 11, 18), "sn", "Buß- und Bettag"),
        (date(2026, 10, 31), "hh", "Reformationstag"),
        (date(2017, 10, 31), "by", "Reformationstag"),
        (date(2026, 12, 25), "by", "1. Weihnachtsfeiertag"),
        (date(2026, 12, 25), None, None),
    ],
)
def test_holidays(day: date, state: str | None, name: str | None) -> None:
    v = setup({"federalState": state})
    expected = (DayType.HOLIDAY, name) if name else v.day_type(day)
    assert v.day_type(day) == expected
    assert (v.day_type(day)[0] is DayType.HOLIDAY) == bool(name)
    if name:
        assert v.target_ms(day) == 0


def test_absences() -> None:
    v = setup()
    span = {"from": "2026-11-23", "to": "2026-11-25"}
    day = date(2026, 11, 25)
    v.apply_remote("a:x", 1, json.dumps({"id": "x", "type": "vacation", **span}))
    assert v.day_type(day)[0] is DayType.VACATION
    assert v.target_ms(day) == 0
    assert v.day_type(date(2026, 11, 26))[0] is DayType.WORKDAY
    v.apply_remote("a:x", 2, None)
    # Überstundenabbau geht vom Stundenkonto ab: Das Soll bleibt.
    v.apply_remote("o:y", 1, json.dumps({"id": "y", "type": "overtime", **span}))
    assert v.day_type(day)[0] is DayType.OVERTIME
    assert v.target_ms(day) == 8 * HOUR


def test_last_writer_wins() -> None:
    v = setup()
    v.start(at(8))
    [name] = v.pending()
    v.acked([(name, at(8))])
    assert v.pending() == []
    v.apply_remote(name, at(8) - 1, None)
    assert v.pending() == [name]
    v.apply_remote(name, at(8) + 1, None)
    assert v.sessions() == []
    assert v.payload(name) == f'{{"k":"{name}","m":{at(8) + 1}}}'


def test_stale_pause_keeps_earlier_end() -> None:
    v = setup()
    session(v, "a", at(8), None, modified=5)
    late = at(8) + 3 * DAY
    v.pause(late)
    saved = Vault(BERLIN)
    saved.load(json.loads(json.dumps(v.as_dict())))
    assert saved.as_dict() == v.as_dict()
    session(saved, "a", at(8), at(17), modified=10)
    assert saved.sessions()[0].end == at(17)
    assert saved.pending() == []
    # Läuft anderswo unverändert weiter: „Pause“ gilt.
    session(v, "a", at(8), None, modified=10)
    assert v.sessions()[0].end == late
    assert v.pending() == ["s:a"]


def names(v: Vault) -> list[str]:
    return [p.name for p in v.projects()]


def test_project_list() -> None:
    assert names(setup({}, PROJECTS)) == []
    assert names(setup(BOOKING)) == []
    v = setup(BOOKING, PROJECTS)
    assert names(v) == ["Allgemein", "angebot", "Webshop", "Zentrale"]
    order = {"projectOrder": ["c", "weg", "a"], "defaultProjectName": "Sonstiges"}
    v = setup(BOOKING | order, PROJECTS)
    assert names(v) == ["Sonstiges", "Zentrale", "Webshop", "angebot"]
    v = setup(BOOKING | {"archivedProjects": ["a", "b"]}, PROJECTS)
    assert names(v) == ["Allgemein", "Zentrale"]
    session(v, "s", at(8), None, "a")
    assert names(v) == ["Allgemein", "Webshop", "Zentrale"]


def test_project_groups_and_equal_names() -> None:
    groups = [
        {"id": "g1", "name": "Kunde A", "projects": ["a"]},
        {"id": "g2", "name": "Kunde B", "projects": ["b", "a"]},
    ]
    settings = BOOKING | {"projectGrouping": True, "projectGroups": groups}
    v = setup(settings, {"a": "Büro", "b": "Büro", "c": "Büro", "d": "Büro"})
    assert names(v) == [
        "Allgemein",
        "Büro",
        "Büro (2)",
        "Kunde A: Büro",
        "Kunde B: Büro",
    ]


def test_switch_project() -> None:
    v = setup(BOOKING, PROJECTS)
    v.start_project("a", at(8))
    assert not v.start_project("a", at(8, 30))
    # Unter einer Minute umbuchen, danach teilen.
    v.start_project("b", at(8, 0, 59))
    assert [s.json.get("projectId") for s in v.sessions()] == ["b"]
    assert v.start_project(None, at(9))
    first, second = v.sessions()
    assert (first.end, second.start, second.end) == (at(9), at(9), None)
    assert "projectId" not in second.json
    running = v.running_project()
    assert running and running.id is None
    # Archivierte und gelöschte zählen als Standardprojekt.
    assert not v.start_project("weg", at(10))


def test_resume_in_same_project_only() -> None:
    for project, count in (("a", 1), ("b", 2)):
        v = setup(BOOKING, PROJECTS)
        session(v, "s", at(8), at(9), "a")
        v.start_project(project, at(9, 0, 30))
        assert len(v.sessions()) == count


def test_start_picks_project() -> None:
    def started(settings: dict[str, Any], last: str | None) -> str | None:
        v = setup(BOOKING | settings, PROJECTS)
        if last:
            session(v, "s", at(8), at(9), last)
        v.start(at(11))
        return v.sessions()[-1].json.get("projectId")

    weekday = {"weekdayProjects": {"3": "c"}}
    assert started({}, "a") == "a"
    assert started({"archivedProjects": ["a"]}, "a") is None
    assert started(weekday, "a") == "a"
    assert started(weekday, None) == "c"
    assert started(weekday | {"resumeLastProject": False}, "a") == "c"
    assert started(weekday | {"projectBooking": False}, None) is None


def test_day_starts_at_local_midnight_across_dst() -> None:
    v = setup()
    noon = datetime(2026, 10, 25, 12, tzinfo=BERLIN).timestamp() * 1000
    assert noon - v.today(int(noon)).day_start == 13 * HOUR
