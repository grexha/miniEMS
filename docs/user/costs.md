---
revision_date: 2026-12-27
---

# Kosten & Einsparungen

Diese Seite erklärt jeden Kosten- und Einsparungswert, den miniEMS im Dashboard und als
Home-Assistant-Sensor bereitstellt: was er bedeutet, wie er berechnet wird, und ein
Rechenbeispiel dazu. Für die reine Entitäts-/Einheiten-Referenz siehe
[HA-Sensoren](sensors.md); für die vollständigen Formeln mit Code-Bezug siehe den
Abschnitt „Kosten & Einsparungen" in [Berechnungen](../technical/calculations.md).

## Wie die Werte entstehen

Alle Kosten- und Energiewerte werden von `CostOptimizer` bei **jedem EMS-Tick** (Standard
alle 30 Sekunden) ein Stückchen weiter aufsummiert — nicht einmal am Tagesende neu berechnet.
Das hat zwei Konsequenzen, die beim Lesen der Werte hilfreich sind:

- **Tageswerte wachsen im Tagesverlauf** und werden um Mitternacht auf 0 zurückgesetzt.
- **Ein Neustart des Add-ons verliert bereits Aufgelaufenes nicht:** Alles bis dahin
  Akkumulierte wird aus der SQLite-Datenbank wiederhergestellt, bevor der erste neue Tick
  verarbeitet wird. Was während der Ausfallzeit selbst geflossen ist, kann eine reine
  Tick-Hochrechnung aber grundsätzlich nicht nachholen — dafür siehe den nächsten Absatz.

Für drei kWh-Größen (Netzbezug, Einspeisung, Last) nutzt miniEMS bevorzugt den **eigenen
Tageszähler des Wechselrichters**, wenn er konfiguriert ist — das ist präziser, weil kurze
Messaussetzer *und* Add-on-Neustarts den Wechselrichter-internen Zähler nicht
beeinflussen, eine reine Tick-Hochrechnung aber schon (jeder Neustart reißt dort eine
nie nachgeholte Lücke). Ist die jeweilige Entität nicht gesetzt, rechnet miniEMS
stattdessen aus der Momentanleistung hoch. Wo das zutrifft, steht es beim jeweiligen
Wert.

**Störungsfilter:** Bevor ein Leistungsmesswert in irgendeine Rechnung eingeht, prüft
miniEMS ihn auf unplausible Sprünge (mehr als 500 W *und* mehr als 50 % Änderung
gegenüber dem letzten Wert). Ein solcher Ausreißer — typischerweise eine kurze
Kommunikationsstörung zum Wechselrichter — wird verworfen und beeinflusst die
Tageswerte nicht.

---

## Tageswerte

### Netzkosten heute

`sensor.miniems_today_grid_cost_eur` — **was du heute tatsächlich für bezogenen Netzstrom
bezahlt hast** (bzw. bei einer Vorauszahlung: bezahlt hättest), zum jeweils gültigen
dynamischen Preis.

Bei jedem Tick, in dem Netzbezug (nicht Einspeisung) vorliegt:

```
Kosten += (Netzleistung_W / 1000) × Tick-Dauer_h × aktueller_Preis_€/kWh
```

**Beispiel:** Ein Tick von 30 Sekunden (= 0,008333 h) mit 1200 W Netzbezug bei
0,2744 €/kWh (Niedrigtarif) trägt `1,2 kW × 0,008333 h × 0,2744 €/kWh ≈ 0,0027 €` zur
Tagessumme bei. Über den ganzen Tag ergibt das — abhängig davon, wie viel zu welchem
Tarif bezogen wurde — deine tatsächliche Tagesrechnung.

### PV-Ersparnis heute

`sensor.miniems_today_pv_savings_eur` — der Betrag, den du **eingespart** hast, weil
PV-Strom den Hausverbrauch gedeckt hat, statt ihn zum aktuellen Preis aus dem Netz zu
kaufen. Nur der Anteil der PV, der **direkt** verbraucht wurde, zählt — ins Netz
eingespeiste PV ist hier ausgeschlossen (die wird separat vergütet, siehe unten).

```
PV-zu-Last_W = min(PV-Leistung_W, Last-Leistung_W)     # nie mehr, als gerade gebraucht wird
Ersparnis    += (PV-zu-Last_W / 1000) × Tick-Dauer_h × aktueller_Preis_€/kWh
```

Die Bewertung erfolgt zum **jeweils gültigen Preis** (bei Octopus der Preis des
Zeitfensters) — dieselbe kWh PV spart bei Hochtarif-Last mehr als bei Niedrigtarif-Last.

!!! note "PV über den Akku zählt hier nicht"
    Gezählt wird nur PV, die im selben Moment den Hausverbrauch deckt. PV, die mittags in
    den Akku geht und abends das Haus versorgt, erscheint nicht in diesem Wert – sie
    senkt stattdessen die Netzkosten. Der Wert unterschätzt den Nutzen der Anlage also,
    besonders an Tagen mit viel Akku-Nutzung.

### Gesamtlastkosten heute

`sensor.miniems_today_load_cost_eur` — die **hypothetischen** Kosten, wenn dein gesamter
Hausverbrauch heute zum jeweils gültigen Preis aus dem Netz gekommen wäre — egal, ob
er tatsächlich aus PV, Batterie oder Netz gedeckt wurde:

```
Lastkosten += (Last-Leistung_W / 1000) × Tick-Dauer_h × aktueller_Preis_€/kWh
```

Meist liegt dieser Wert über den echten Netzkosten, weil PV und Batterie einen Teil
abfangen. **An Tagen mit Netzladung kann er darunter liegen:** Dann kauft die Anlage
mehr Strom, als das Haus am selben Tag verbraucht – Energie für den nächsten Morgen und
die Ladeverluste. Die Differenz ist deshalb nur über mehrere Tage ein Maß für den Wert von
PV und Speicher zusammen.

Die Kosten selbst sind — wie bei den Netzkosten oben — zwingend tick-basiert, weil dafür
der Preis zu jedem Zeitpunkt gebraucht wird. Die zugrunde liegende **kWh-Menge**
(`today_load_total_kwh`) kann seit v2.0.3 dagegen optional aus dem Tageszähler des
Wechselrichters kommen (`load_consumption_entity`) statt rein aus Ticks hochgerechnet zu
werden — genau wie bei Netzbezug und Einspeisung. Ohne diese Entität war der Wert
strukturell anfällig: Jeder Neustart des Add-ons ließ eine Lücke, die nie nachgeholt
wurde, weil es keinen Hardware-Zähler als Anker gab. Live gemessen: nach einem einzigen
Neustart lag `today_load_total_kwh` bereits ~1,1 kWh (≈23 %) unter dem
Wechselrichter-eigenen Tageswert.

!!! tip "Zwei verschiedene Verlust-Sensoren"
    Für die [Wechselrichter-Wirkungsgrad-Berechnung](#wechselrichter-wirkungsgrad) weiter
    unten liest miniEMS `today_losses_entity` — standardmäßig
    `sensor.deye8k_today_losses`. Auf manchen Anlagen existiert **zusätzlich** ein
    ähnlich benannter Sensor `sensor.deye8k_loss_daily` (ein separater
    Utility-Meter-Helfer) mit einem leicht abweichenden Wert. Für einen Vergleich mit
    dem Wirkungsgrad-Sensor zählt ausschließlich `today_losses_entity` — mit dem falschen
    Sensor nachgerechnet, weicht das Ergebnis sichtbar ab, obwohl die Formel stimmt.

### Einspeisevergütung heute

`sensor.miniems_today_feed_in_revenue_eur` — deine **Einnahme** aus ins Netz
eingespeister PV-Energie, zum festen Einspeisetarif (`feed_in_tariff_eur_kwh`, Standard
0,08 €/kWh) — **nicht** zum dynamischen Spotpreis, da die Einspeisevergütung vertraglich
fest ist.

```
Einspeisung_kWh   = eingespeiste Energie heute (aus Wechselrichter-Zähler oder Momentanleistung)
Vergütung        = Einspeisung_kWh × feed_in_tariff_eur_kwh
```

Die zugrunde liegende kWh-Menge zeigt die Dashboard-Karte „Einspeisung heute"
(`today_feed_in_kwh`); als eigener HA-Sensor ist nur der Euro-Betrag exponiert.

### Netzladung heute

`sensor.miniems_today_grid_charge_kwh` (Energie) und die daraus abgeleiteten Kosten
zeigen, **wie viel deine Batterie heute aus dem Netz geladen hat** — nicht aus PV-Überschuss.
Das ist unabhängig vom aktuellen EMS-Modus aus der Leistungsbilanz abgeleitet:

```
Batterie-Ladeleistung_W = max(0, −Batterieleistung_W)         # negativ = Laden
PV-Überschuss_W         = max(0, PV-Leistung_W − Last-Leistung_W)
Netzladeleistung_W      = max(0, Batterie-Ladeleistung_W − PV-Überschuss_W)
```

Mit anderen Worten: Was die Batterie mehr lädt, als der PV-Überschuss hergibt, muss aus
dem Netz stammen. Die Kosten dieses Anteils werden — wie bei den Netzkosten oben — zum
jeweils aktuellen Preis aufsummiert.

!!! tip "Genauere Variante, falls konfiguriert"
    Sind zusätzliche Wechselrichter-Sensoren gesetzt (siehe Abschnitt „Erweiterte
    Sensoren für bilanzbasierte Kostenberechnung" in [Konfiguration](configuration.md)),
    ergänzt miniEMS diesen Leistungs-basierten Wert um eine **energiebilanzbasierte**
    Variante, die robuster gegenüber kurzen Messlücken ist — siehe
    [Erweiterte Auswertung](#erweiterte-auswertung-optional) weiter unten.

### Kosten ohne Netzladung

`sensor.miniems_today_cost_without_grid_charge` — die Netzkosten **ohne den Strom, der
heute in die Batterie geladen wurde**, also nur der Teil, der direkt ins Haus ging:

```
Kosten ohne Netzladung = max(0, Netzkosten_heute − Netzladekosten_heute)
```

Als Netzladekosten nimmt miniEMS die bilanzbasierte Variante
(`today_grid_charge_cost_bilanz_eur`, siehe unten), wenn sie verfügbar ist, sonst die
leistungsbasierte (`today_grid_charge_kwh` × Preis).

!!! warning "Das ist nicht „was es ohne Netzladen gekostet hätte“"
    Der Wert zieht die Kosten der Netzladung ab, aber nicht den Nutzen: Ohne Netzladen wäre
    die Energie, die der Akku später abgibt, zu einem späteren, meist teureren Preis aus
    dem Netz gekommen. Der Vergleich mit den Netzkosten zeigt deshalb nur, wie viel heute
    für die Akkuladung ausgegeben wurde – **nicht, ob sich das Netzladen gelohnt hat**.
    Dafür ist der [ROI der Netzladestrategie](#roi-der-netzladestrategie) da, für längere
    Zeiträume die [Ersparnis](#ersparnis-gegen-einen-haushalt-ohne-anlage-seit-v420).

### Kosten zum Festpreis

`sensor.miniems_today_cost_fix_price_tariff` — was der **gesamte Hausverbrauch** heute bei
einem klassischen Festpreistarif gekostet hätte, wenn er komplett aus dem Netz käme:

```
Kosten_Festpreis = Gesamtlast_kWh_heute × fix_price + daily_base_price_eur
```

`fix_price` (Standard 0,30 €/kWh) und der optionale Tages-Grundpreis
`daily_base_price_eur` (Standard 0, eigener Sensor `sensor.miniems_today_base_price_eur`,
sobald gesetzt) sind in den [Einstellungen](configuration.md) einstellbar.

PV und Akku spielen hier keine Rolle. Der passende Vergleichswert ist deshalb
`today_load_cost_eur` (dieselbe Last zum Preis deines Tarifs), **nicht** die Netzkosten.
Der Unterschied beantwortet, ob dein Tarif günstiger ist als der Festpreis – nicht, was
die Anlage bringt.

!!! note "Grundpreis nur auf einer Seite"
    `daily_base_price_eur` wird nur in diesem Festpreis-Szenario addiert, nicht in
    `today_load_cost_eur` oder den Netzkosten. Wenn beide Tarife eine Grundgebühr haben,
    trage hier die Differenz der Grundgebühren ein (oder 0).

### kWh je Tarifstufe

`sensor.miniems_today_kwh_low_rate`, `_medium_rate`, `_high_rate` (und dieselben für den
Kalendermonat, `month_kwh_…`) teilen den **Hausverbrauch** – nicht den Netzbezug – nach dem
Preis zum Zeitpunkt des Verbrauchs auf:

```
Preis < cheap_rate_threshold_eur                       → niedrig
cheap_rate_threshold_eur ≤ Preis < medium_rate_threshold_eur → mittel
Preis ≥ medium_rate_threshold_eur                      → hoch
```

Die Grenzen sind die festen Schwellen aus den Einstellungen, auch wenn die relativen
Preisklassen (A1) eingeschaltet sind – so bleibt die Statistik über Monate vergleichbar.
Sie müssen **zwischen** den Preisstufen deines Tarifs liegen, sonst landet alles in einer
Stufe. Für Octopus (27,44 / 34,44 / 39,44 ct) passen z. B. 0,30 und 0,37 €/kWh.

Weil der Hausverbrauch gezählt wird, zeigen die Sensoren, **wann** das Haus Strom braucht,
nicht, wann gekauft wurde. Strom, der nachts günstig in den Akku geladen und abends
verbraucht wird, zählt als „hoch“.

---

## Die vier Kosten-Szenarien im Vergleich

| Sensor | Szenario | Beantwortet |
|---|---|---|
| `today_grid_cost_eur` | **Ist-Zustand** — was du heute wirklich für Netzbezug bezahlt hast (inkl. Netzladen) | Deine echte Tagesrechnung (ohne Grundpreis, ohne Einspeisung) |
| `today_cost_without_grid_charge` | **Davon direkt fürs Haus** — Netzkosten ohne den heute in den Akku geladenen Strom | Wie viel heute für die Akkuladung ausgegeben wurde – *nicht*, ob es sich lohnt |
| `today_load_cost_eur` | **Ohne Anlage** — gesamte Last zum Preis deines Tarifs, als gäbe es weder PV noch Akku | Über mehrere Tage: was PV und Akku zusammen bringen |
| `today_cost_fix_price_tariff` | **Festtarif** — dieselbe Last zum Festpreis | Im Vergleich mit `today_load_cost_eur`: ist dein Tarif günstiger als der Festpreis? |

Ob sich die **Netzladung** lohnt, beantworten der
[ROI-Sensor](#roi-der-netzladestrategie) (je Tag) und die
[Ersparnis-Kachel](#ersparnis-gegen-einen-haushalt-ohne-anlage-seit-v420) (7 Tage / Monat).

---

## Wochen-, Monats- und Jahreswerte

Dieselben Netzkosten- und PV-Ersparnis-Beträge stehen zusätzlich rollierend bzw.
kalendarisch aggregiert zur Verfügung:

| Zeitraum | Sensoren | Berechnung |
|---|---|---|
| **Woche** (rollierend) | `week_grid_cost_eur`, `week_pv_savings_eur` | Summe der letzten 7 Kalendertage (heute + 6 vorangegangene), direkt aus dem Tagesspeicher — keine Datenbankabfrage nötig |
| **Monat** (Kalendermonat) | `month_grid_cost_eur`, `month_pv_savings_eur`, `month_load_cost_eur` | `SUM(...) WHERE Datum im aktuellen Kalendermonat`, aus der Datenbanktabelle `daily_stats` |
| **Jahr** (Kalenderjahr) | `year_grid_cost_eur`, `year_pv_savings_eur`, `year_load_cost_eur` | `SUM(...) WHERE Jahr = aktuelles Jahr`, ebenfalls aus `daily_stats` |

Der Wochenwert ist **rollierend** (immer die letzten 7 Tage), Monat und Jahr sind
**kalendarisch** (starten jeweils am 1.). Alle drei bauen auf denselben Tageswerten auf,
die oben beschrieben sind — es wird nichts neu berechnet, nur aufsummiert.

Bis v4.2.8 wurde die Woche aus dem Arbeitsspeicher summiert und zählte nach einem
Neustart des Add-ons nur ab dem Neustart. Seit v4.2.9 kommen die sechs Vortage aus der
Datenbank, wie bei Monat und Jahr.

---

## Erweiterte Auswertung (optional)

Drei weitere Sensoren stehen zur Verfügung, sobald die zusätzlichen Wechselrichter-Sensoren
für die bilanzbasierte Berechnung konfiguriert sind (siehe Abschnitt „Erweiterte Sensoren
für bilanzbasierte Kostenberechnung" in [Konfiguration](configuration.md)).
Sie **ergänzen**, ersetzen aber nicht die Werte oben.

### Wechselrichter-Wirkungsgrad

`sensor.miniems_today_efficiency_pct` — das Verhältnis der Deye-Tageszähler:

```
η = (PV-Produktion_heute − Verluste_heute) / PV-Produktion_heute × 100
```

!!! warning "Kein Wirkungsgrad im eigentlichen Sinn"
    Der Verlustzähler des Deye enthält **alle** Verluste des Tages: Eigenverbrauch des
    Wechselrichters rund um die Uhr, Laden aus dem Netz, Akku rein und raus. Geteilt wird
    aber nur durch die PV-Erzeugung. Im Sommer, mit viel PV, ergibt das plausible 85–95 %.
    Im Winter liegen die Verluste weiter bei rund 3–4 kWh am Tag, die PV aber nur bei
    2–15 kWh – der Wert schwankt dann zwischen negativ und 80 % und misst eher das Wetter.
    Im Tagesverlauf ist er morgens oft stark negativ, weil die Verluste der Nacht schon
    gezählt sind.

    Seit v4.2.8 ist der Sensor **nur noch Anzeige**. Entscheidungen und der ROI-Sensor
    rechnen mit dem gelernten Rundlauf-Wirkungsgrad des Akkus (siehe
    [Konfiguration](configuration.md), `battery_learned_values_enabled`).

### Netzladung (Energiebilanz)

`sensor.miniems_today_grid_charge_kwh_bilanz` — dieselbe Größe wie „Netzladung heute"
oben, aber aus den **Tages-Gesamtzählern** des Wechselrichters berechnet statt aus
Momentanleistungen — dadurch robuster gegenüber kurzen Messlücken:

```
Energie_Netzladen = Netz-Import_heute − Hausverbrauch_heute + Batterie-Entladung_heute
```

*Warum nicht einfach den Netz-Import nehmen?* Ein Teil davon deckt direkt den
Haushaltsverbrauch. Die Formel zieht diesen Anteil ab, sodass nur der tatsächliche
Batterielade-Anteil übrig bleibt.

Die Formel rechnet alles, was nicht ins Haus ging, der Netzladung zu – auch den
Eigenverbrauch des Wechselrichters in dieser Zeit (rund 100 W). Sie liegt deshalb etwas
über der leistungsbasierten Netzladung. Die Kosten (`today_grid_charge_cost_bilanz_eur`)
sind diese kWh × dem mittleren Preis der leistungsbasierten Netzladung.

### ROI der Netzladestrategie

`sensor.miniems_today_grid_charge_roi_eur` — der wichtigste Sensor, um zu beurteilen, ob
sich Netzladen heute **finanziell gelohnt hat**:

```
nutzbare_Energie = Netzladung_kWh_bilanz × η_Rundlauf
Einsparung       = nutzbare_Energie × avg_discharge_tariff_eur_kwh
ROI              = Einsparung − Netzladekosten
```

`η_Rundlauf` ist seit v4.2.8 der gelernte Rundlauf-Wirkungsgrad des Akkus (Netz → Akku →
Haus), 90 %, solange noch nichts gelernt ist – nicht mehr das Deye-Verhältnis oben.
`Netzladekosten` sind seit v4.3.0 die Kosten zur selben Energiemenge
(`today_grid_charge_cost_bilanz_eur`, siehe oben).

**Keine Anzeige bei unvollständigen Kosten (seit v4.3.0):** Der Wechselrichter zählt den ganzen Tag, miniEMS nur, solange das Add-on läuft. Fehlen miniEMS mehr als 0,5 kWh und mehr als 20 % des heutigen Netzbezugs, sind die Ladekosten unvollständig. ROI und bilanzbasierte Ladekosten sind dann bis Mitternacht „nicht verfügbar“, statt einen zu hohen Gewinn zu zeigen.

`avg_discharge_tariff_eur_kwh` ist der Tarif, den die geladene Energie sonst beim
Entladen (typischerweise abends/nachts zum Hochtarif) *vermieden* hat. Ist er in den
Einstellungen auf `0.0` (Standard), nimmt miniEMS seit v4.2.9 den aus der Historie
abgeleiteten Wert (entladene kWh × Preis zum Entladezeitpunkt, letzte 7 Tage); vorher
blieb der Sensor dann leer. Ein eingetragener Wert hat Vorrang.

**Beispiel:** 5,5 kWh Netzladung, η_Rundlauf = 92 %, Entladetarif 0,394 €/kWh, Ladekosten 1,51 €:

```
nutzbare Energie = 5,5 × 0,92        = 5,06 kWh
Einsparung        = 5,06 × 0,394      = 1,99 €
ROI               = 1,99 − 1,51       = +0,48 €  ✅
```

- **Positiver ROI** → das Netzladen hat sich heute gelohnt.
- **Negativer ROI** → die Netzladung war teurer als der Nutzen, den sie später bringt.

---

## Ersparnis gegen einen Haushalt ohne Anlage (seit v4.2.0)

Die Kachel „Ersparnis“ auf der Seite **Kosten** und die Sensoren
`sensor.miniems_savings_week_eur` und `_month_eur` vergleichen mit einem Haushalt ohne PV,
Akku und miniEMS, der dasselbe verbraucht:

```text
Vergleich je Tag = Tagesverbrauch × Σ_h (w_h × Preis_h) ÷ Σ_h w_h
Tatsächlich      = Netzkosten − Einspeisevergütung
Ersparnis        = Vergleich − Tatsächlich
```

- **Tagesverbrauch:** die gemessene Last des Tages (`load_total_kwh`).
- **w_h:** Gewicht der Stunde nach einem Standard-Haushaltsprofil. miniEMS nutzt eine
  **Näherung der Tagesform** des BDEW-Standardlastprofils für Haushalte (H0, ab 2025
  H25): eine Werktagsform, normiert. Es ist nicht die offizielle Viertelstundentabelle;
  sie lässt sich in `savings.py` (`PROFILE_WEIGHTS`) ersetzen, ohne dass sich sonst
  etwas ändert.
- **Preis_h:** der tatsächliche mittlere Preis der Stunde. miniEMS zeichnet ihn seit
  v4.2.0 je Stunde auf (`hourly_stats.price_eur_kwh`). Ein Tag zählt erst, wenn für
  mindestens 75 % des Profilgewichts ein Preis vorliegt. Die Kachel füllt sich also
  ab dem ersten vollständigen Tag nach dem Update.
- **Negative Werte bleiben negativ.** Ein Tag, an dem die Anlage teurer war als der
  Vergleich, wird so angezeigt.

Beispiel: 10 kWh Verbrauch, Octopus mit 27,4 ct (NIEDRIG 02–06 und 12–16), 34,4 ct
(STANDARD) und 40 ct (HOCH 18–21). Das Profil legt rund 20 % des Verbrauchs in die
Abendspitze, der Vergleich kostet damit 3,37 €. Hat die Anlage tatsächlich 1,20 €
Netzkosten bei 0,30 € Einspeisevergütung, beträgt die Ersparnis 3,37 − 0,90 = 2,47 €.

Daneben zeigt die Kachel **„Plan spart heute“**: die Ersparnis des Akku-Tagesplans (A6)
gegen reinen Eigenverbrauch mit gleich bewertetem Endstand.

---

## Wo die Werte angezeigt werden

- **Dashboard** (`/`) — die wichtigsten Tageswerte als Karten, siehe
  [Dashboard & Oberfläche](dashboard.md).
- **Home Assistant** — jeder hier beschriebene Wert steht als eigener Sensor zur
  Verfügung, mit Langzeitstatistik-Unterstützung. Vollständige Entitäts-Liste in
  [HA-Sensoren](sensors.md).
- **Datenbank-Tab** (`/database`) — alle Tageswerte historisch durchsuchbar, siehe
  [Datenspeicherung](../technical/data-storage.md).
