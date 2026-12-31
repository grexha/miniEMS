---
revision_date: 2026-12-31
---

# Wärmepumpen-Wächter

Der Wächter prüft einmal am Tag, ob die Wärmepumpe am Vortag unauffällig lief, und meldet sich nur, wenn etwas nicht stimmt. Einmal pro Woche vergleicht er die Effizienz bei gleicher Außentemperatur.

Er **liest nur**: Er verstellt nichts an der Wärmepumpe und ist unabhängig von der Warmwasser- und Heizungssteuerung. Standard ist aus.

## Einrichten

1. *System → Einstellungen → Wärmepumpen-Wächter* öffnen und die Sensoren prüfen. Für eine Lambda-Wärmepumpe sind sie [vorbelegt](#vorbelegung-fur-lambda-warmepumpen), sonst eintragen. Für den Anfang genügen die zwei Pflichtsensoren.
2. Speichern. Das Add-on startet dabei neu.
3. Oben auf derselben Seite unter *Steuerungsmodus* den Schalter *Wärmepumpen-Wächter* einschalten. Er wirkt sofort, ohne Speichern und ohne Neustart (seit v4.6.0).
4. Unter *Geräte → Wärmepumpen-Wächter* auf *Gestern jetzt prüfen* klicken. Steht dort „Daten unvollständig“, fehlen Außentemperatur oder Vorlauf-Soll für mehr als vier Stunden des Tages.

### Welche Sensoren?

**Pflicht:** Fehlt einer der beiden, prüft der Wächter nichts.

| Sensor | Feld | Einheit | Wofür |
|---|---|---|---|
| Außentemperatur | `hp_watch_ambient_entity` | °C | Heizpause, Vollständigkeit der Daten, Wochenauswertung |
| Vorlauf-Soll des Heizkreises | `hp_watch_flow_setpoint_entity` | °C | Heizpause, Sprünge, Vollständigkeit der Daten |

**Optional für die tägliche Prüfung:** Fehlt einer, entfällt nur das, was in der letzten Spalte steht.

| Sensor | Feld | Einheit | Ohne ihn |
|---|---|---|---|
| Vorlauf-Offset | `hp_watch_offset_entity` | K | Änderungen werden nicht aufgelistet. Eine Verstellung von Hand kann als Sprung (R2) gemeldet werden |
| Raumsoll | `hp_watch_room_setpoint_entity` | °C | wie beim Offset |
| Zustand des E-Managers | `hp_watch_energy_manager_entity` | – | Änderungen des E-Managers werden nicht aufgelistet |
| Raumfühler | `hp_watch_rooms` | °C | keine Prüfung auf zu kalte Räume (R4) |
| Verdichterstarts | `hp_watch_starts_entity` | Zähler | keine Prüfung auf viele Starts (R3), keine Starts in der Wochenauswertung |
| Laufzeit des Heizstabs | `hp_watch_heating_rod_entity` | h, Zähler | keine Meldung, wenn der Heizstab lief (R7) |

**Für die Wochenauswertung und den Mehrverbrauch (R8):** R8 braucht nur die Außentemperatur und den Strom der ganzen Wärmepumpe, der Strom für Warmwasser ist empfohlen. Die Wochenauswertung läuft nur, wenn neben der Außentemperatur **alle drei** Pflichtzähler eingetragen sind.

| Zähler | Feld | Einheit | Nötig? |
|---|---|---|---|
| Erzeugte Wärme des Verdichters | `hp_watch_thermal_entity` | Wh oder kWh | **Pflicht** |
| Strom der ganzen Wärmepumpe | `hp_watch_power_entity` | kWh | **Pflicht** |
| Laufzeit Heizen | `hp_watch_heating_runtime_entity` | h | **Pflicht** |
| Laufzeit Warmwasser | `hp_watch_hw_runtime_entity` | h | empfohlen: hält Warmwasserstunden aus dem Vergleich nach Außentemperatur |
| Laufzeit Abtauen | `hp_watch_defrost_runtime_entity` | h | empfohlen: hält Abtaustunden aus diesem Vergleich |
| Strom für Warmwasser | `hp_watch_hw_power_entity` | kWh | empfohlen: Ohne ihn enthält der Heizstrom auch das Warmwasser |
| Wärme für Warmwasser | `hp_watch_hw_thermal_entity` | kWh | optional: Arbeitszahl des Warmwassers, nur zusammen mit dessen Strom |
| Anzahl Abtauungen | `hp_watch_defrosts_entity` | Zähler | optional: Zahl der Abtauungen je Woche |
| PV-Ertrag | `hp_watch_pv_entity` | kWh | optional: PV-Ertrag je Tag zum Einordnen |

### Vorbelegung für Lambda-Wärmepumpen

Seit v4.4.1 sind die Felder mit den Sensoren der Integration `lambda_heat_pumps` vorbelegt:

| Feld | Standard |
|---|---|
| `hp_watch_ambient_entity` | `sensor.eu08l_ambient_temperature` |
| `hp_watch_flow_setpoint_entity` | `sensor.eu08l_hc1_target_temp_flow_line` |
| `hp_watch_offset_entity` | `sensor.eu08l_hc1_set_flow_line_offset_temperature` |
| `hp_watch_room_setpoint_entity` | `sensor.eu08l_hc1_target_room_temperature` |
| `hp_watch_energy_manager_entity` | `sensor.eu08l_emgr_operating_state` |
| `hp_watch_starts_entity` | `sensor.eu08l_hp1_compressor_start_cycling_total` |
| `hp_watch_heating_rod_entity` | `sensor.eu08l_hp1_heating_rod_runtime_total` |
| `hp_watch_thermal_entity` | `sensor.eu08l_hp1_compressor_thermal_energy_output_accumulated` |
| `hp_watch_hw_thermal_entity` | `sensor.eu08l_hp1_hot_water_thermal_energy_total` |
| `hp_watch_hw_power_entity` | `sensor.eu08l_hp1_hot_water_energy_total` |
| `hp_watch_heating_runtime_entity` | `sensor.eu08l_hp1_heating_runtime_total` |
| `hp_watch_hw_runtime_entity` | `sensor.eu08l_hp1_hot_water_runtime_total` |
| `hp_watch_defrost_runtime_entity` | `sensor.eu08l_hp1_defrost_runtime_total` |
| `hp_watch_defrosts_entity` | `sensor.eu08l_hp1_defrost_cycling_total` |

Das musst du selbst prüfen oder eintragen:

- **Strom der ganzen Wärmepumpe** (`hp_watch_power_entity`) ist leer. Die Integration kennt nur den Verbrauch des Verdichters. Trage den kWh-Zähler deines Strommessers ein, sonst gibt es keine Wochenauswertung. Er sollte derselbe Zähler sein, den die Integration für das Warmwasser verwendet, sonst passen die Werte nicht zusammen.
- **Anderer Name:** `eu08l` ist der Name, der beim Einrichten der Integration vorgeschlagen wird. Hast du einen anderen gewählt, heißen deine Sensoren anders.
- **Nicht vorhandene Sensoren:** Leere das Feld, sonst meldet der Wächter den Sensor als tot (R5). Die Laufzeitsensoren gibt es erst in neueren Versionen der Integration, `ambient_temperature` nicht bei jeder Firmware der Wärmepumpe.
- **Mehrere Wärmepumpen oder Heizkreise:** Vorbelegt sind nur die erste Wärmepumpe (`hp1`) und der erste Heizkreis (`hc1`).

Beim Update von v4.4.0 werden leere Felder nur gefüllt, solange der Wächter aus ist.

### Worauf bei den Sensoren zu achten ist

Der Wächter liest die Langzeitstatistik von Home Assistant. Deshalb:

- **Nur `sensor`-Entitäten mit Statistik eintragen.** `number`- und `climate`-Entitäten haben keine. Für Offset und Raumsoll also den Sensor nehmen, der den Wert der Wärmepumpe anzeigt. Ob ein Sensor Statistik hat, zeigt *Entwicklerwerkzeuge → Statistik*.
- **Ausnahme E-Manager:** Hier genügt der normale Verlauf. Möglich sind `sensor`, `select`, `switch` und `binary_sensor`.
- **Zähler, die immer weiterlaufen:** Bei Wärme, Strom, Laufzeiten, Starts und Abtauungen den Gesamtzähler nehmen, nicht den Tageswert.
- **Außentemperatur:** den gemessenen Wert nehmen, nicht einen gedämpften oder berechneten.

Alle eingetragenen Sensoren außer dem E-Manager prüft der Wächter auch darauf, ob sie fehlen oder seit über einer Stunde nicht verfügbar sind (R5).

**Räume** als Liste `Name:Sensor:Wunschtemperatur`, getrennt durch Kommas:

```
Wohnzimmer:sensor.beispiel_wohnzimmer:21, Bad:sensor.beispiel_bad:22.5, Flur:sensor.beispiel_flur
```

Dezimalstellen mit Punkt, erlaubt sind 5 bis 35 °C. Ohne Temperatur prüft der Wächter nur, ob der Fühler noch Werte liefert.

### Weitere Einstellungen

Alle haben einen Standardwert und können so bleiben.

| Einstellung | Standard | Bedeutung |
|---|---|---|
| `hp_watch_enabled` | aus | Wächter einschalten. Schalter oben unter *Steuerungsmodus*, wirkt sofort |
| `hp_watch_time` | `06:30` | Uhrzeit der täglichen Prüfung, frühestens 00:20 |
| `hp_watch_pause_setpoint_c` | `20` °C | Unter diesem Vorlauf-Soll gilt die Heizung als pausiert (R1) |
| `hp_watch_pause_min_h` | `4` h | Ab dieser Dauer wird eine Heizpause gemeldet (R1) |
| `heating_limit_temp_c` | `15` °C | Heizgrenze (R1), im Abschnitt *Bedarfsprognose und Überbrückungsplanung* |
| `hp_watch_jump_k` | `3` K | Ab dieser Änderung innerhalb einer Stunde gilt es als Sprung (R2) |
| `hp_watch_max_starts` | `6` | Mehr Starts am Tag werden gemeldet (R3) |
| `hp_watch_room_delta_k` | `1` K | So weit darf ein Raum unter der Wunschtemperatur liegen (R4) |
| `hp_watch_excess_pct` | `20` % | So weit darf der Heizstrom über dem Üblichen liegen (R8) |
| `hp_watch_ref_start`, `hp_watch_ref_end` | leer | Vergleichszeitraum der Wochenauswertung und für R8 (`JJJJ-MM-TT`), höchstens 200 Tage |
| `hp_watch_notify_enabled` | an | Dringende Meldungen aufs Handy schicken |
| `hp_watch_ntfy_server` | `https://ntfy.sh` | ntfy-Server |
| `hp_watch_ntfy_topic` | leer | ntfy-Thema. Leer = kein Push |

## Was täglich geprüft wird

| Nr. | Prüfung | Gemeldet wird | Push |
|---|---|---|---|
| R1 | Heizpause | Vorlauf-Soll unter 20 °C, obwohl es draußen kälter als die Heizgrenze ist, ab 4 Stunden. Unterbrechungen bis 3 Stunden zählen als eine Pause | ja |
| R2 | Sprung im Vorlauf-Soll | mindestens 3 K innerhalb einer Stunde, ohne dass Offset oder Raumsoll geändert wurde | – |
| R3 | Viele Starts | mehr als 6 Verdichterstarts am Tag | – |
| R4 | Raum zu kalt | an 2 Tagen in Folge im Mittel mehr als 1 K unter der Wunschtemperatur | ja |
| R5 | Fühler tot | seit über einer Stunde nicht verfügbar. Bei Außentemperatur, Vorlauf-Soll und Räumen auch: seit 24 Stunden keine Werte | ja |
| R6 | Einstellung geändert | Offset, Raumsoll oder E-Manager: steht nur in der Änderungsliste | – |
| R7 | Heizstab lief | Laufzeit über 0 | ja |
| R8 | Mehr Strom als üblich | an 2 Tagen in Folge mehr als 20 % über dem Heizstrom, der bei dieser Außentemperatur üblich ist | ja |

Die Grenzwerte lassen sich in den Einstellungen ändern. Die Heizgrenze ist die Einstellung *Heizgrenze* aus dem Abschnitt *Bedarfsprognose und Überbrückungsplanung*.

Hat ein Tag weniger als 20 Stunden Daten, prüft der Wächter nur die Fühler und zeigt „Daten unvollständig“.

**Was bei R8 „üblich“ heißt:** Der Wächter legt eine Gerade durch Heizstrom und Außentemperatur der Tage im Vergleichszeitraum. Ist keiner eingetragen oder hat er weniger als 10 brauchbare Tage, nimmt er die 28 Tage davor.

- Der Mehrverbrauch muss auch größer sein als das 1,5-Fache der üblichen Schwankung. Bei stark schwankendem Verbrauch meldet er also später.
- Nicht beurteilt werden Tage über der Heizgrenze, Tage mit Datenlücken und Tage, die mehr als 2 K kälter oder wärmer sind als alle Vergleichstage.
- Ohne Vergleichszeitraum gewöhnt sich der Wächter nach einigen Wochen an einen dauerhaft höheren Verbrauch.
- Kleine Änderungen, zum Beispiel wenige Kelvin mehr Vorlauf an einzelnen Stunden, erkennt R8 nicht.

Die Seite zeigt den Vergleich für den letzten Tag auch ohne Auffälligkeit.

Jede Auffälligkeit wird **einmal** gemeldet. Ein Raum, der zu kalt bleibt, anhaltender Mehrverbrauch oder ein toter Fühler meldet sich erst wieder, wenn es zwischendurch in Ordnung war.

## Wo die Ergebnisse stehen

- **Seite *Geräte → Wärmepumpen-Wächter*:** letzte Prüfung, Wochenauswertung, frühere Meldungen, geänderte Einstellungen. *Gestern jetzt prüfen* startet die Prüfung sofort.
- **Protokoll:** jede neue Auffälligkeit und jede geänderte Einstellung.
- **Home Assistant:** `sensor.miniems_heat_pump_watch` zeigt die Zahl der Auffälligkeiten, das Attribut `findings` die Texte.
- **Handy:** dringende Meldungen (Spalte Push) über [ntfy](https://ntfy.sh). Dazu das Thema unter *ntfy-Thema* eintragen und in der ntfy-App abonnieren. *Test-Push senden* auf der Seite prüft den Weg.

!!! warning "Das ntfy-Thema ist wie ein Passwort"
    Wer es kennt, kann mitlesen. Die Meldungen enthalten Raumnamen und Temperaturen und laufen über den eingetragenen Server. Ohne Thema wird nichts verschickt.

## Wochenauswertung

Ausgewertet wird die letzte volle Woche von Montag bis Sonntag. Welche Zähler dafür nötig sind, steht unter [Welche Sensoren?](#welche-sensoren).

- **Arbeitszahl** = Wärme / Strom.
- **Nach Außentemperatur:** nur Stunden, in denen durchgehend geheizt wurde, ohne Warmwasser und Abtauen, in Schritten von 3 K. Eine Zeile erscheint ab 5 Stunden.
- **Vergleich:** Mit einem Vergleichszeitraum (*Vergleichszeitraum*, höchstens 200 Tage) stehen daneben die Werte bei gleicher Außentemperatur. Dafür eignet sich ein Zeitraum, in dem nichts verstellt wurde.
- **Heizstrom je Tag** mit Außentemperatur und PV-Ertrag. Der PV-Ertrag ist ein Maß für die Sonne, die das Haus mitheizt.

Einzelne Wochen schwanken durch Sonne, Lüften und Wind. Aussagekräftig ist erst eine Abweichung, die über mehrere Wochen bleibt.

## Vorher und nachher

Hat eine Änderung etwas gebracht? Auf der Seite unter *Vorher und nachher* den Tag der Änderung wählen, oder in der Liste *Geänderte Einstellungen* auf *Vergleichen* klicken. Der Wächter vergleicht die Tage davor mit den Tagen danach, voreingestellt je 14, möglich sind 3 bis 60. Der Tag der Änderung zählt nicht mit. Das geht auch für Änderungen, die kein Sensor kennt, zum Beispiel an der Heizkurve oder am Heizkörper.

Alles wird bei **gleicher Außentemperatur** verglichen:

| Zeile | Bedeutung |
|---|---|
| Arbeitszahl | nur Stunden, in denen durchgehend geheizt wurde |
| Heizstrom und Heizwärme am Tag | „Vorher“ ist der Verbrauch, der nach den Tagen davor bei diesem Wetter zu erwarten war |
| Vorlauf-Soll | tatsächlicher Mittelwert ohne Heizpausen. Regelt die Wärmepumpe nach der Raumtemperatur, ändert er sich oft weniger als der Offset |
| Räume | mittlere Temperatur je eingetragenem Raum |

- **„Kann Zufall sein“:** Der Unterschied ist kleiner als die Schwankung, die es auch ohne Änderung gibt. Mehr Tage machen das Ergebnis genauer. Sonne, Gäste und Lüften gleicht der Vergleich nicht aus.
- **Kleine Schritte:** 1 K weniger Vorlauf spart nur wenige Prozent Strom. Das geht nach 14 Tagen meist in der Schwankung unter, eher zeigt es sich nach 30 Tagen und mehr.
- **Weitere Änderungen** im selben Zeitraum werden genannt, soweit ein Sensor sie zeigt. Dann lässt sich die Wirkung nicht einer Änderung zuordnen.

Welche Zeilen erscheinen, hängt von den eingetragenen Sensoren ab. Der Vergleich wird nicht gespeichert und ändert nichts.

## Rückblick

Seit v4.5.0 prüft der Wächter auf Wunsch auch einen vergangenen Zeitraum: auf der Seite *Geräte → Wärmepumpen-Wächter* unter *Rückblick* Von und Bis wählen und *Zeitraum prüfen* klicken. Möglich sind höchstens 200 Tage, der letzte Tag ist gestern. Das dauert je nach Zeitraum und Rechner etwas und lässt sich abbrechen.

- **Geprüft werden** Heizpausen (R1), Sprünge (R2), Starts (R3), zu kalte Räume (R4), der Heizstab (R7) und Mehrverbrauch (R8), mit den heutigen Grenzwerten und Wunschtemperaturen. Tote Fühler (R5) und geänderte Einstellungen (R6) gehören nicht dazu.
- **Tage mit Daten:** Die Tabelle zeigt je Prüfung, an wie vielen Tagen es Daten gab. Ein Strich bedeutet: nicht geprüft, nicht „alles in Ordnung“.
- **Fehlende Wochen** werden in die Wochenauswertung nachgetragen, sofern es Statistik zu Wärme und Strom gibt. Aufbewahrt werden 60 Wochen. Die Aufteilung nach Außentemperatur gibt es erst ab dem Tag, an dem der Laufzeitzähler Statistik hat.
- **Ohne Nebenwirkungen:** kein Push, keine Protokolleinträge, der Sensor in Home Assistant bleibt gleich. Ein Abbruch ändert nichts. Gespeichert wird nur das letzte Ergebnis.
