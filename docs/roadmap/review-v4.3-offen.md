---
revision_date: 2026-12-27
---

# Review v4.3.0 – offene Punkte

Der Review vom 27.12.2026 (code-review, security-review, simplify) ist in
v4.3.0 umgesetzt (siehe CHANGELOG), auch die am selben Tag entschiedenen Punkte:
API nur für Ingress und HA Core, neues AppArmor-Profil im Lernmodus, Lock-Datei
mit Prüfsummen, Netzlade-Gate rechnet immer. Offen sind:

## 1. AppArmor scharf schalten

Nach einigen Tagen Betrieb das Host-Log prüfen und `complain` entfernen –
Ablauf in [AppArmor-Profil](../technical/apparmor.md).

## 2. API: Token für die Integration

Die IP-Sperre lässt alles aus dem Host-Netz als „HA Core“ durch, also auch
Add-ons mit `host_network`. Zweite Stufe: Das Add-on erzeugt beim ersten Start
`/data/api_token` und legt ihn der kopierten Integration bei, die ihn als
`Authorization: Bearer …` sendet; Ingress bleibt ohne Token.

## 3. Neues Basis-Image

`python:3.12-alpine3.19` ist ohne Support. Wechsel auf ein aktuelles
Python/Alpine, Lock-Datei darin neu erzeugen, Probelauf auf der Anlage.

## 4. `ems_controller.py` aufteilen (Wartbarkeit)

**Stand:** 2.494 Zeilen, Mixins `phase_b`/`phase_c` gibt es schon.

**Frage:** Jetzt oder erst beim nächsten größeren Umbau? Reines Umsortieren
ohne Verhaltensänderung, aber großer Diff.

**Plan:** Netzlade-Gates (`_grid_charge_pays*`, SoC-Gate) → `grid_charge_gate.py`;
Rundlauf/Lernen (`_round_trip_eta`, `_update_learning`) → `learning_mixin.py`;
Status-Aufbau → `status_builder.py`. Tests bleiben unverändert grün.

## 5. Kleinere Punkte ohne Eile

- **Escaping als Standard:** ein Tagged Template `P.html\`…\`` in
  `static/pages.js`, das jeden Wert escaped, statt `esc()` an jeder Stelle –
  neue Felder wären dann automatisch sicher. Mittlerer Umbau aller Seiten.
- **Monat/Jahr:** `summary_with_db` fragt beide Summen weiter pro Tick ab
  (billige SQLite-Aggregate, ≤ 365 Zeilen). Cachen nur, wenn die Anlage Last
  zeigt.
- **Blockierende Dateizugriffe** in den Config-Handlern (`open` in `async def`)
  – klein, Dateien sind winzig; bei Gelegenheit `asyncio.to_thread`.
- **Ø-Preis:** zwei Bezugszähler (Tageszähler des WR und Tick-Summe) nebeneinander;
  vereinfachbar, sobald der Upgrade-Tag vorbei ist.
