# AnTaTime für Home Assistant

[AnTaTime](https://github.com/lotterfriends/antatime) in Home Assistant: die Arbeitszeit von heute als Sensoren, Start und Pause als Schalter, das Projekt als Auswahl.

Die Integration verbindet sich wie ein weiteres Gerät mit dem [Sync-Server](https://github.com/lotterfriends/antatime-server), Ende-zu-Ende-verschlüsselt und mit demselben Sync-Code wie die App. Start und Pause erscheinen sofort in der App, auf dem Handy und in den Widgets, und umgekehrt. Eine laufende App oder ein laufendes [Desktop-Widget](https://github.com/lotterfriends/antatime-widget) braucht es dafür nicht.

## Voraussetzungen

- AnTaTime mit eingerichteter **Synchronisation** (*Einstellungen → Synchronisation*)
- Home Assistant ab 2026.3

## Installation

**Von Hand:** den Ordner `custom_components/antatime` in den Ordner `custom_components` der Home-Assistant-Konfiguration kopieren und Home Assistant neu starten.

**Über den Marketplace (früher HACS):** dieses Repository als benutzerdefiniertes Repository der Kategorie *Integration* hinzufügen, AnTaTime installieren und Home Assistant neu starten. Dafür muss das Repository öffentlich sein.

Danach *Einstellungen → Geräte & Dienste → Integration hinzufügen → AnTaTime* öffnen und eintragen:

| Feld | |
| --- | --- |
| Sync-Server | Adresse aus der App, z. B. `https://antatime.de` |
| Sync-Code | 25 Zeichen, aus der App |
| Server-Schlüssel | nur, wenn der Server einen verlangt |

Die Angaben werden gleich am Server geprüft. Gibt es unter dem Sync-Code noch keine Daten, ist er vermutlich vertippt. Ändern lassen sie sich später über *Neu konfigurieren*.

## Entitäten

| Entität | |
| --- | --- |
| Schalter **Zeiterfassung** | an, solange die Arbeitszeit läuft; ein- und ausschalten startet und pausiert |
| Auswahl **Projekt** | das laufende Projekt. Eine Auswahl **startet** die Zeiterfassung in diesem Projekt bzw. wechselt ohne Pause dorthin. Nur verfügbar, wenn in der App *Auf Projekte buchen* eingeschaltet ist |
| Sensor **Arbeitszeit heute** | mit Langzeitstatistik je Tag |
| Sensor **Soll heute** | 0 an Feiertagen, im Urlaub und bei Krankheit; die Hälfte an halben Feiertagen |
| Sensor **Verbleibend heute** | Soll minus Arbeitszeit, mindestens 0 |
| Sensor **Feierabend** | Uhrzeit, zu der das Soll erreicht ist, solange die Arbeitszeit läuft |
| Sensor **Läuft seit** / **Pause seit** | Beginn der laufenden Arbeitszeit bzw. der Pause |
| Sensor **Tag** | `workday`, `weekend` (arbeitsfrei), `holiday`, `vacation`, `sick`, `overtime` (Überstundenabbau) oder `other`; bei Feiertagen der Name im Attribut `holiday` |
| Binärsensor **Konnektivität** (Diagnose) | Verbindung zum Sync-Server; das Attribut `problem` nennt den Grund, wenn der Server die Integration nicht hereinlässt |

## Beispiele

Zeiterfassung beim Verlassen des Büros pausieren:

```yaml
triggers:
  - trigger: state
    entity_id: person.ich
    from: Büro
actions:
  - action: switch.turn_off
    target:
      entity_id: switch.antatime_zeiterfassung
```

An Arbeitstagen um 9:30 Uhr erinnern, wenn noch nichts läuft:

```yaml
triggers:
  - trigger: time
    at: "09:30:00"
conditions:
  - condition: state
    entity_id: sensor.antatime_tag
    state: workday
  - condition: state
    entity_id: switch.antatime_zeiterfassung
    state: "off"
actions:
  - action: notify.send_message
    target:
      entity_id: notify.mein_handy
    data:
      message: Zeiterfassung noch nicht gestartet
```

## Verhalten

- Start, Pause und Projektwechsel verhalten sich wie in App und Widget: Eine Unterbrechung unter einer Minute setzt die letzte Arbeitszeit fort, und nach einer Pause geht es im letzten Projekt des Tages weiter (in der App abschaltbar).
- **Ohne Verbindung** gilt der letzte Stand weiter. Start und Pause werden vorgemerkt und später übertragen.
- Verlangt der Server einen anderen Schlüssel oder wurde die Synchronisation auf einem anderen Gerät beendet, fragt Home Assistant nach neuen Zugangsdaten.
- Die Integration ändert nur Arbeitszeiten. Bearbeiten, Abwesenheiten und Stundenkonto bleiben Sache der App; das Stundenkonto gibt es noch nicht als Sensor.
- Der gesetzliche Pausenabzug der App wird wie in den Widgets nicht berücksichtigt. „Arbeitszeit heute“ und „Feierabend“ weichen dann von der App ab.

**Datenschutz:** Home Assistant speichert den Sync-Code und eine entschlüsselte Kopie der Daten in seinem Ordner `.storage`, also auch in Backups. Wer den Sync-Code kennt, hat vollen Zugriff auf die Zeiten. Beim Entfernen der Integration wird beides aus `.storage` gelöscht.

## Entwicklung

```bash
python3.14 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest
ruff check . && ruff format --check .
```

Mit `ANTATIME_SERVER_DIR=../antatime-server pytest` laufen die wichtigsten Tests zusätzlich gegen den echten Sync-Server (dort vorher `npm install`).

```
custom_components/antatime/
  crypto.py       Schlüssel aus dem Sync-Code, AES-256-GCM
  protocol.py     binäres Sync-Protokoll
  sync.py         Verbindung zum Server, Abgleich, Neuverbinden
  model.py        Datensätze, Start/Pause, Projekte, Arbeitszeit und Soll von heute
  holidays.py     Feiertage je Bundesland (wie in der App)
  coordinator.py  Bindeglied zu Home Assistant
```
