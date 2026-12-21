"""Datenstand: die synchronisierten Datensätze und was Home Assistant daraus braucht.

Aufbau wie in der App (lib/sync/sync_records.dart), Verhalten von Start, Pause
und Projektwechsel wie im Widget (antatime-widget/src/model.ts):

* `s:<id>`   eine Arbeitszeit
* `a:<id>`   eine Abwesenheit
* `o:<id>`   Überstundenabbau
* `p:<id>`   ein Projekt
* `c:<feld>` eine Einstellung

Inhalte bleiben als JSON-Text gespeichert, so wie sie vom Server kamen.
Geändert werden ausschließlich Arbeitszeiten. Zeitpunkte sind Millisekunden
seit 1970.
"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from enum import StrEnum
import json
import random
from typing import Any

from .holidays import holiday_name

# Kürzere Unterbrechungen gelten nicht als Pause (wie in der App).
MIN_BREAK_MS = 60_000

# Name des Standardprojekts, solange in der App keiner vergeben ist.
DEFAULT_PROJECT_NAME = "Allgemein"


class DayType(StrEnum):
    """Art eines Tages, wie in den Widgets der App (lib/free_day.dart)."""

    WORKDAY = "workday"
    WEEKEND = "weekend"
    HOLIDAY = "holiday"
    VACATION = "vacation"
    SICK = "sick"
    OVERTIME = "overtime"
    OTHER = "other"


# An diesen Tagen schreibt die App das Soll gut. Überstundenabbau fehlt: Er
# geht vom Stundenkonto ab, das Soll bleibt.
_CREDITED = {DayType.HOLIDAY, DayType.VACATION, DayType.SICK, DayType.OTHER}


@dataclass(slots=True)
class Entry:
    """Ein Datensatz."""

    # JSON-Text; `None` = gelöscht.
    content: str | None
    # Zeitstempel der Änderung (Hybrid-Uhr) – neuester gewinnt.
    modified: int
    # Lokale Änderung, die der Server noch nicht bestätigt hat.
    pending: bool = False
    # Nur bei ausstehenden Änderungen, die eine laufende Arbeitszeit beendet
    # oder umgebucht haben: Zeitstempel des Stands, auf dem das beruhte (siehe
    # `Vault.apply_remote`).
    stop_base: int | None = None


@dataclass(frozen=True, slots=True)
class Session:
    """Eine Arbeitszeit; ohne `end` läuft sie gerade."""

    id: str
    start: int
    end: int | None
    json: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Project:
    """Ein wählbares Projekt; `id` `None` = Standardprojekt."""

    id: str | None
    name: str


@dataclass(frozen=True, slots=True)
class Today:
    """Stand von heute."""

    day_start: int
    running: bool
    # Beginn der laufenden Arbeitszeit.
    since: int | None
    # Letztes Ende heute.
    last_end: int | None
    worked_ms: int
    target_ms: int
    # Wann das Soll erreicht ist (bzw. war), solange die Arbeitszeit läuft.
    finish: int | None
    day_type: DayType
    # Name des Feiertags.
    holiday: str | None


def _dumps(value: Any) -> str:
    """JSON ohne Leerzeichen, wie `jsonEncode` in Dart."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _loads(content: str | None) -> Any:
    """JSON lesen; `None`, wenn es fehlt oder unlesbar ist."""
    if content is None:
        return None
    try:
        return json.loads(content)
    except ValueError:
        return None


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _session_ended(content: str) -> bool:
    j = _loads(content)
    return isinstance(j, dict) and (
        j.get("endUtc") is not None or j.get("end") is not None
    )


def _utf16(text: str) -> bytes:
    """Vergleichsschlüssel: Dart und JavaScript ordnen nach UTF-16."""
    return text.encode("utf-16-be", "surrogatepass")


def _new_id(now: int) -> str:
    """Wie in der App: Mikrosekunden und Zufall, jeweils zur Basis 36."""
    return _base36(now * 1000) + _base36(random.getrandbits(31))


def _base36(value: int) -> str:
    out = ""
    while True:
        value, digit = divmod(value, 36)
        out = "0123456789abcdefghijklmnopqrstuvwxyz"[digit] + out
        if not value:
            return out


class Vault:
    """Alle Datensätze eines Sync-Codes."""

    def __init__(self, tz: tzinfo) -> None:
        """Leerer Stand; `tz` bestimmt, wann ein Tag beginnt."""
        self.tz = tz
        # Höchste Sequenznummer des Servers, die vollständig übernommen ist.
        self.seq = 0
        # Hybrid-Uhr: nie kleiner als ein bereits gesehener Zeitstempel.
        self.clock = 0
        # Epoche des Vaults beim letzten Abgleich.
        self.epoch: int | None = None
        self.records: dict[str, Entry] = {}
        self._sessions: list[Session] | None = None

    # -- Abgleich ----------------------------------------------------------

    def _tick(self, now: int) -> int:
        self.clock = max(now, self.clock + 1)
        return self.clock

    def apply_remote(self, name: str, modified: int, content: str | None) -> None:
        """Datensatz vom Server übernehmen (Last-Writer-Wins nach Zeitstempel).

        Ausnahme wie in der App: Wurde hier eine laufende Arbeitszeit beendet
        oder umgebucht, ohne zu wissen, dass sie anderswo längst beendet (oder
        gelöscht) ist, gilt deren Stand. Sonst ersetzte „Pause“ nach Tagen ohne
        Verbindung das richtige Ende durch „jetzt“.
        """
        self.clock = max(self.clock, modified)
        local = self.records.get(name)
        if local is not None:
            stale_stop = (
                local.pending
                and local.stop_base is not None
                and modified > local.stop_base
                and (content is None or _session_ended(content))
            )
            if not stale_stop:
                if local.modified > modified:
                    # Unser Stand ist neuer; der Server hat ihn überschrieben.
                    local.pending = True
                    return
                if local.modified == modified:
                    if content == local.content:
                        local.pending = False
                        return
                    # Gleicher Zeitstempel, anderer Inhalt: Der Inhalt
                    # entscheidet, damit alle Geräte denselben Stand behalten.
                    if _utf16(content or "") < _utf16(local.content or ""):
                        local.pending = True
                        return
        self.records[name] = Entry(content, modified)
        self._sessions = None

    def pending(self) -> list[str]:
        """Namen der Datensätze, die der Server noch nicht bestätigt hat."""
        return [name for name, entry in self.records.items() if entry.pending]

    def acked(self, sent: Iterable[tuple[str, int]]) -> None:
        """Der Server hat `sent` (Name, Zeitstempel) gespeichert."""
        for name, modified in sent:
            entry = self.records.get(name)
            if entry and entry.modified == modified:
                entry.pending = False

    def payload(self, name: str) -> str:
        """Inhalt für den Server (wird anschließend verschlüsselt)."""
        entry = self.records[name]
        head = f'{{"k":{_dumps(name)},"m":{entry.modified}'
        return f"{head}}}" if entry.content is None else f'{head},"v":{entry.content}}}'

    def reset_remote(self, epoch: int) -> None:
        """Der Vault wurde auf dem Server neu angelegt: von vorn abgleichen.

        Nur noch nicht bestätigte eigene Änderungen bleiben.
        """
        self.seq = 0
        self.epoch = epoch
        self.records = {n: e for n, e in self.records.items() if e.pending}
        self._sessions = None

    def clear(self) -> None:
        """Alles verwerfen."""
        self.seq = 0
        self.clock = 0
        self.epoch = None
        self.records.clear()
        self._sessions = None

    # -- Speichern ---------------------------------------------------------

    def as_dict(self) -> dict[str, Any]:
        """Stand zum Speichern."""
        return {
            "seq": self.seq,
            "clock": self.clock,
            "epoch": self.epoch,
            "records": {
                name: [e.content, e.modified, e.pending, e.stop_base]
                for name, e in self.records.items()
            },
        }

    def load(self, data: dict[str, Any]) -> None:
        """Gespeicherten Stand übernehmen."""
        self.clear()
        self.seq = data["seq"]
        self.clock = data["clock"]
        self.epoch = data["epoch"]
        self.records = {name: Entry(*v) for name, v in data["records"].items()}

    # -- Zeiten ------------------------------------------------------------

    def _local(self, ms: int) -> datetime:
        return datetime.fromtimestamp(ms / 1000, self.tz)

    def _day_start(self, day: date) -> int:
        return round(datetime.combine(day, time(), self.tz).timestamp() * 1000)

    def _parse_time(self, utc: Any, local: Any) -> int | None:
        # `startUtc`/`endUtc` gehen vor; `start`/`end` sind Ortszeit ohne Zone.
        text = utc if isinstance(utc, str) else local
        if not isinstance(text, str):
            return None
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=self.tz)
        # Ganzzahlig: Mikrosekunden (native App) werden abgeschnitten.
        delta = parsed - datetime(1970, 1, 1, tzinfo=UTC)
        return delta // timedelta(milliseconds=1)

    def _format_local(self, ms: int) -> str:
        """Ortszeit ohne Zone, wie Darts `toIso8601String()`."""
        return self._local(ms).replace(tzinfo=None).isoformat(timespec="milliseconds")

    # -- Arbeitszeiten -----------------------------------------------------

    def sessions(self) -> list[Session]:
        """Gültige Arbeitszeiten, nach Beginn sortiert."""
        if self._sessions is None:
            out: list[Session] = []
            for name, entry in self.records.items():
                if not name.startswith("s:"):
                    continue
                j = _loads(entry.content)
                if not isinstance(j, dict) or j.get("id") != name[2:]:
                    continue
                try:
                    start = self._parse_time(j.get("startUtc"), j.get("start"))
                    end = self._parse_time(j.get("endUtc"), j.get("end"))
                except ValueError, OverflowError:
                    # Unlesbar (z. B. von einer neueren App-Version).
                    continue
                if start is not None:
                    out.append(Session(name[2:], start, end, j))
            out.sort(key=lambda s: (s.start, s.id))
            self._sessions = out
        return self._sessions

    def _running(self) -> list[Session]:
        return [s for s in self.sessions() if s.end is None]

    def _last_ended(self) -> Session | None:
        ended = [s for s in self.sessions() if s.end is not None]
        return max(ended, key=lambda s: s.end or 0, default=None)

    def _session_content(self, j: dict[str, Any], start: int, end: int | None) -> str:
        """Felder in der Reihenfolge der App; unbekannte (neuere Version) bleiben."""
        out: dict[str, Any] = {"id": j["id"]}
        for field, value in (("start", start), ("end", end)):
            if value is not None:
                out[field] = self._format_local(value)
                utc = datetime.fromtimestamp(value / 1000, UTC).replace(tzinfo=None)
                out[f"{field}Utc"] = utc.isoformat(timespec="milliseconds") + "Z"
        if isinstance(note := j.get("note"), str) and note:
            out["note"] = note
        known = {"id", "start", "startUtc", "end", "endUtc", "note"}
        return _dumps(out | {k: v for k, v in j.items() if k not in known})

    def _update_session(
        self,
        session: Session,
        end: int | None,
        now: int,
        j: dict[str, Any] | None = None,
    ) -> None:
        """Arbeitszeit beenden, fortsetzen oder (mit `j`) umbuchen."""
        name = f"s:{session.id}"
        before = self.records[name]
        entry = Entry(
            self._session_content(j or session.json, session.start, end),
            self._tick(now),
            pending=True,
        )
        # Mehrere solche Änderungen nacheinander beruhen alle auf dem Stand vor
        # der ersten.
        if session.end is None:
            if before.pending and before.stop_base is not None:
                entry.stop_base = before.stop_base
            else:
                entry.stop_base = before.modified
        self.records[name] = entry
        self._sessions = None

    def _add_session(self, now: int, project_id: str | None) -> None:
        j = {"id": _new_id(now)}
        if project_id is not None:
            j["projectId"] = project_id
        self.records[f"s:{j['id']}"] = Entry(
            self._session_content(j, now, None), self._tick(now), pending=True
        )
        self._sessions = None

    def _stop(self, running: list[Session], now: int) -> None:
        # Mehrere laufende gibt es nur kurz nach einem doppelten Start auf zwei
        # Geräten; dann enden alle.
        for session in running:
            self._update_session(session, max(now, session.start), now)

    def start(self, now: int) -> bool:
        """Starten, falls nichts läuft; gibt zurück, ob etwas geändert wurde.

        Nach weniger als einer Minute Pause läuft der letzte Abschnitt weiter.
        """
        if self._running():
            return False
        last = self._last_ended()
        if last and last.end is not None and 0 <= now - last.end < MIN_BREAK_MS:
            self._update_session(last, None, now)
        else:
            self._add_session(now, self._auto_project_id(now))
        return True

    def pause(self, now: int) -> bool:
        """Laufende Arbeitszeit beenden; gibt zurück, ob etwas geändert wurde."""
        running = self._running()
        self._stop(running, now)
        return bool(running)

    def start_project(self, project_id: str | None, now: int) -> bool:
        """Im Projekt starten bzw. ohne Pause dorthin wechseln.

        Ein Abschnitt, der erst seit weniger als einer Minute läuft, wird
        umgebucht statt geteilt. Ein gelöschtes oder archiviertes Projekt zählt
        als Standardprojekt – ebenso jedes, solange in der App nicht auf
        Projekte gebucht wird.
        """
        target = self._active_project(project_id) if self._books_projects else None
        if running := self._running():
            if all(self._booked_project(s) == target for s in running):
                return False
            if len(running) == 1 and now - running[0].start < MIN_BREAK_MS:
                j = {k: v for k, v in running[0].json.items() if k != "projectId"}
                if target is not None:
                    j["projectId"] = target
                self._update_session(running[0], None, now, j)
                return True
            self._stop(running, now)
        elif (
            (last := self._last_ended())
            and last.end is not None
            and 0 <= now - last.end < MIN_BREAK_MS
            and (last.json.get("projectId") or None) == target
        ):
            self._update_session(last, None, now)
            return True
        self._add_session(now, target)
        return True

    # -- Projekte ----------------------------------------------------------

    @property
    def _books_projects(self) -> bool:
        return self._setting("projectBooking") is True

    def projects(self) -> list[Project]:
        """Projekte, die zur Wahl stehen, mit eindeutigen Namen.

        Das Standardprojekt zuerst, dann in der Reihenfolge der App (mit
        Projektgruppen erst die ohne Gruppe). Archivierte fehlen, außer dem
        gerade laufenden. Leer, wenn nicht auf Projekte gebucht wird oder außer
        dem Standardprojekt keines zur Wahl steht.
        """
        if not self._books_projects:
            return []
        running = self.running_project()
        archived = self._list_setting("archivedProjects")
        found = [
            Project(id_, name)
            for key in self.records
            if key.startswith("p:")
            and (name := self._project_name(id_ := key[2:])) is not None
            and (id_ not in archived or (running and running.id == id_))
        ]
        if not found:
            return []

        order = [i for i in self._list_setting("projectOrder") if isinstance(i, str)]
        groups = self._project_groups()

        def sort_key(p: Project) -> tuple[Any, ...]:
            group = next((i for i, g in enumerate(groups) if p.id in g[1]), -1)
            rank = order.index(p.id) if p.id in order else len(order)
            return group, rank, "" if p.id in order else p.name.lower(), p.id

        found.sort(key=sort_key)

        # Gleiche Namen unterscheidbar machen: mit der Gruppe, sonst nummeriert.
        rows = [Project(None, self._default_project_name()), *found]
        counts = Counter(p.name for p in rows)
        names: set[str] = set()
        out: list[Project] = []
        for p in rows:
            base = p.name or "–"
            if counts[p.name] > 1:
                group = next((g[0] for g in groups if p.id in g[1]), None)
                if group:
                    base = f"{group}: {base}"
            name, n = base, 1
            while name in names:
                n += 1
                name = f"{base} ({n})"
            names.add(name)
            out.append(Project(p.id, name))
        return out

    def running_project(self) -> Project | None:
        """Projekt der laufenden Arbeitszeit; `None`, wenn nichts läuft."""
        if not (running := self._running()):
            return None
        if (id_ := self._booked_project(running[0])) is None:
            return Project(None, self._default_project_name())
        return Project(id_, self._project_name(id_) or "")

    def _default_project_name(self) -> str:
        name = self._setting("defaultProjectName")
        return name if isinstance(name, str) and name else DEFAULT_PROJECT_NAME

    def _project_groups(self) -> list[tuple[str, list[Any]]]:
        """Gruppen (Name, Projekte), falls in der App eingeschaltet."""
        if self._setting("projectGrouping") is not True:
            return []
        out: dict[str, tuple[str, list[Any]]] = {}
        for g in self._list_setting("projectGroups"):
            if not isinstance(g, dict):
                continue
            id_, name, members = g.get("id"), g.get("name"), g.get("projects")
            if not isinstance(members, list):
                members = []
            if isinstance(id_, str) and id_ and isinstance(name, str):
                out.setdefault(id_, (name, members))
        return list(out.values())

    def _project_name(self, id_: Any) -> str | None:
        """Name des Projekts; `None`, wenn es fehlt oder unlesbar ist."""
        if not isinstance(id_, str) or not id_:
            return None
        entry = self.records.get(f"p:{id_}")
        j = _loads(entry.content) if entry else None
        if not isinstance(j, dict):
            return None
        name = j.get("name")
        return name if isinstance(name, str) else ""

    def _booked_project(self, session: Session) -> str | None:
        """Projekt der Arbeitszeit; `None` = Standardprojekt, auch für gelöschte."""
        id_ = session.json.get("projectId")
        return id_ if self._project_name(id_) is not None else None

    def _active_project(self, id_: Any) -> str | None:
        """`id_`, falls es das Projekt gibt und es nicht archiviert ist."""
        if id_ in self._list_setting("archivedProjects"):
            return None
        return id_ if self._project_name(id_) is not None else None

    def _auto_project_id(self, now: int) -> str | None:
        """Projekt für einen neuen Abschnitt, wie `AppData.autoProjectId`.

        Nach einer Pause das zuletzt beendete von heute (in der App
        abschaltbar), sonst das Standardprojekt des Wochentags.
        """
        if not self._books_projects:
            return None
        day = self._local(now).date()
        if self._setting("resumeLastProject") is not False:
            start = self._day_start(day)
            end = self._day_start(day + timedelta(days=1))
            today = [s for s in self.sessions() if s.end and start <= s.end < end]
            if today:
                last = max(today, key=lambda s: s.end or 0)
                return self._active_project(last.json.get("projectId"))
        weekdays = self._setting("weekdayProjects")
        if not isinstance(weekdays, dict):
            return None
        return self._active_project(weekdays.get(str(day.isoweekday())))

    # -- Einstellungen und Tag ---------------------------------------------

    def _setting(self, field: str) -> Any:
        entry = self.records.get(f"c:{field}")
        return _loads(entry.content) if entry else None

    def _list_setting(self, field: str) -> list[Any]:
        value = self._setting(field)
        return value if isinstance(value, list) else []

    def _settings_on(self, day: date) -> dict[str, Any]:
        """Arbeitszeitmodell, das am `day` galt."""
        fields = (
            "dailyHours",
            "workdays",
            "manualDailyHours",
            "dailyMinutes",
            "federalState",
            "christmasEve",
            "newYearsEve",
            "halfHolidays",
        )
        values = {field: self._setting(field) for field in fields}
        # Frühere Einstellungen gelten für alle Tage bis einschließlich `until`.
        periods = [
            p
            for p in self._list_setting("periods")
            if isinstance(p, dict)
            and isinstance(p.get("until"), str)
            and isinstance(p.get("values"), dict)
            and day.isoformat() <= p["until"]
        ]
        if periods:
            old = min(periods, key=lambda p: p["until"])["values"]
            # Zeiträume von vor dem manuellen Modus kennen ihn nicht: dort aus.
            values |= {"manualDailyHours": False} | old
            # Zeiträume früherer Versionen: dort gilt ihr `halfHolidays`.
            if "halfHolidays" in old and "christmasEve" not in old:
                values |= {"christmasEve": None, "newYearsEve": None}
        return values

    @staticmethod
    def _christmas(day: date, settings: dict[str, Any]) -> tuple[str, str] | None:
        """Heiligabend/Silvester: Name und `none`, `half` oder `full`."""
        match day.month, day.day:
            case 12, 24:
                name, value = "Heiligabend", settings["christmasEve"]
            case 12, 31:
                name, value = "Silvester", settings["newYearsEve"]
            case _:
                return None
        if value not in ("none", "half", "full"):
            # Frühere App-Versionen kannten nur einen Schalter für beide Tage.
            value = "full" if settings["halfHolidays"] is False else "half"
        return name, value

    def _absence_on(self, day: date) -> DayType | None:
        key = day.isoformat()
        for name, entry in self.records.items():
            if not name.startswith(("a:", "o:")):
                continue
            j = _loads(entry.content)
            if not isinstance(j, dict):
                continue
            first, last = j.get("from"), j.get("to")
            if not isinstance(first, str) or not isinstance(last, str):
                continue
            if not first[:10] <= key <= last[:10]:
                continue
            if name.startswith("o:"):
                return DayType.OVERTIME
            kind = j.get("type")
            return DayType(kind) if kind in ("vacation", "sick") else DayType.OTHER
        return None

    def day_type(self, day: date) -> tuple[DayType, str | None]:
        """Art des Tages und ggf. Name des Feiertags, wie `freeDayOn` der App."""
        settings = self._settings_on(day)
        state = settings["federalState"]
        holiday = holiday_name(day, state) if isinstance(state, str) else None
        if (christmas := self._christmas(day, settings)) and christmas[1] == "full":
            holiday = christmas[0]
        if holiday:
            return DayType.HOLIDAY, holiday
        if absence := self._absence_on(day):
            return absence, None
        if day.isoweekday() in self._workdays(settings):
            return DayType.WORKDAY, None
        return DayType.WEEKEND, None

    @staticmethod
    def _workdays(settings: dict[str, Any]) -> list[Any]:
        workdays = settings["workdays"]
        return workdays if isinstance(workdays, list) else [1, 2, 3, 4, 5]

    def target_ms(self, day: date) -> int:
        """Zu leistende Arbeitszeit des Tages.

        An Feiertagen und bei Abwesenheiten 0, denn dann schreibt die App das
        Soll gut; an halben Feiertagen die Hälfte.
        """
        settings = self._settings_on(day)
        weekday = day.isoweekday()
        if (
            weekday not in self._workdays(settings)
            or self.day_type(day)[0] in _CREDITED
        ):
            return 0
        hours = settings["dailyHours"]
        minutes = round((hours if _is_number(hours) else 8) * 60)
        # Im manuellen Modus gilt die je Wochentag festgelegte Zeit.
        manual = settings["dailyMinutes"]
        if (
            settings["manualDailyHours"] is True
            and isinstance(manual, dict)
            and _is_number(own := manual.get(str(weekday)))
        ):
            minutes = round(own)
        target = minutes * 60_000
        christmas = self._christmas(day, settings)
        return target // 2 if christmas and christmas[1] == "half" else target

    def today(self, now: int) -> Today:
        """Stand von heute (nur der Anteil des Tages, bis `now`)."""
        day = self._local(now).date()
        day_start = self._day_start(day)
        day_end = self._day_start(day + timedelta(days=1))
        since: int | None = None
        last_end: int | None = None
        worked = 0
        # Überschneidungen (doppelter Start auf zwei Geräten) nicht doppelt zählen.
        covered = day_start
        for s in self.sessions():
            if s.end is None:
                since = s.start if since is None else since
            elif day_start <= s.end <= now:
                last_end = max(last_end or 0, s.end)
            start = max(s.start, covered)
            end = min(now if s.end is None else s.end, day_end)
            if end > start:
                worked += end - start
                covered = end
        kind, holiday = self.day_type(day)
        target = self.target_ms(day)
        return Today(
            day_start=day_start,
            running=since is not None,
            since=since,
            last_end=last_end,
            worked_ms=worked,
            target_ms=target,
            finish=now + target - worked if since is not None and target else None,
            day_type=kind,
            holiday=holiday,
        )


def parse_payload(payload: str) -> tuple[str, int, str | None]:
    """Entschlüsselten Datensatz lesen: Name, Zeitstempel und Inhalt."""
    j = json.loads(payload)
    if not isinstance(j, dict):
        raise ValueError("Format")
    name, modified = j.get("k"), j.get("m")
    if not isinstance(name, str) or type(modified) is not int:
        raise ValueError("Format")
    if "v" not in j:
        return name, modified, None
    # Den Inhalt möglichst als Originaltext übernehmen (Zahlen wie 8.0 sähen neu
    # kodiert womöglich anders aus).
    head = f'{{"k":{_dumps(name)},"m":{modified},"v":'
    if payload.startswith(head):
        return name, modified, payload[len(head) : -1]
    return name, modified, _dumps(j["v"])
