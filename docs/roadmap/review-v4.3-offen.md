---
revision_date: 2026-12-27
---

# Review v4.3.0 – offene Punkte mit Rückfragen

Der Review vom 27.12.2026 (code-review, security-review, simplify) ist in
v4.3.0 umgesetzt, soweit nichts zu entscheiden war (siehe CHANGELOG). Hier
stehen die Punkte, die eine Entscheidung brauchen – je mit Frage, Plan und
Risiko. Reihenfolge = Empfehlung.

## 1. API nur für Ingress und HA Core (Security, hoch)

**Stand:** Der Webserver lauscht auf `0.0.0.0:8080` ohne Anmeldung. Aus dem
Heimnetz ist er nicht erreichbar (kein `ports:` in `config.yaml`), wohl aber
für **jeden Container im internen `hassio`-Netz** – also jedes andere Add-on.
Seit v4.3.0 gibt er den Long-Lived-Token nicht mehr heraus, aber Steuermodus,
Konfiguration und Overrides lassen sich weiter von dort ändern.

**Frage:** Greift außer dem Ingress-Panel und der Integration noch etwas auf
die API zu – eigene Skripte, ein anderes Add-on, `curl` aus dem Devcontainer?

**Plan:**

1. Middleware lässt nur Quell-IPs `172.30.32.2` (Supervisor/Ingress),
   `172.30.32.1` (HA Core, Host-Netz) und `127.0.0.1` zu, alles andere → 403.
2. Option `api_allowed_networks` (Liste, leer = nur obige) für Sonderfälle.
3. Zweite Stufe: gemeinsames Geheimnis – das Add-on erzeugt beim ersten Start
   `/data/api_token`, schreibt es beim Kopieren der Integration in
   `custom_components/miniems/.token`; die Integration sendet
   `Authorization: Bearer …`. Ingress-Anfragen bleiben ohne Token.
4. Tests: erlaubte/abgelehnte IPs, Token richtig/falsch/fehlt; `tests_ha` mit
   Token.

**Risiko:** Falsche IP-Annahme sperrt die Integration aus → im Log sichtbar,
per Option abschaltbar. Vor dem Release auf der Anlage prüfen, von welcher IP
die Integration kommt (Log-Zeile beim ersten 403).

## 2. AppArmor-Profil an die Wirklichkeit anpassen (Härtung)

**Stand:** `apparmor.txt` ist eine Vorlage für s6/bashio und ein
`miniems_app.py`, das es nicht gibt. Das Programm läuft als
`/usr/local/bin/python3 /usr/bin/main.py` unter dem äußeren Profil, und das
erlaubt mit `file,` jeden Dateizugriff – es schützt praktisch nichts.

**Frage:** Testen wir das auf einem HA-OS-System mit aktivem AppArmor (die
Anlage)? Im WSL-Devcontainer greift AppArmor nicht, ein Fehler im Profil
zeigt sich erst dort – im schlimmsten Fall startet das Add-on nicht.

**Plan:** Ein Profil ohne s6-Teil: lesen `/usr/**`, `/etc/**`; schreiben
`/data/**`, `/tmp/**`, `/homeassistant/custom_components/miniems/**`
(Integrations-Kopie); Netz `inet`/`inet6` stream; kein `file,`. Erst im
`complain`-Modus ausliefern, Log auf Verstöße prüfen, dann `enforce`.

## 3. Basis-Image und feste Paketversionen (Reproduzierbarkeit)

**Stand:** `python:3.12-alpine3.19` (Alpine 3.19 ist ohne Support), und
`requirements.txt` gibt nur Mindestversionen an – zwei Builds derselben
Version können verschiedene Pakete enthalten.

**Frage:** Ein Wechsel auf `3.13-alpine3.22` braucht einen Probelauf auf der
Anlage (aarch64/amd64). Wann passt das? Und: Lock-Datei (`requirements.lock`
mit Hashes, per `pip-compile`) oder nur `==`-Pins?

**Plan:** Lock-Datei erzeugen, Dockerfile installiert daraus, CI-Test gegen
dieselbe Datei; Dependabot/Renovate für Updates.

## 4. Altes Netzlade-Gate: 90 % statt „immer laden“ (Verhalten)

**Stand:** Seit v4.2.8 rechnet `_grid_charge_pays_legacy` immer mit dem
Rundlauf (gelernt, sonst 90 %). Vorher lud es ohne Wirkungsgrad-Messwert
bedingungslos. Fachlich ist die neue Rechnung richtiger, bei knappen Preisen
(z. B. 0,30 Entladetarif, 0,27 Kaufpreis, 2 ct Marge) bleibt Netzladen aus.

**Frage:** Ist das so gewollt? Dann nur einen Satz im CHANGELOG von 4.2.8
nachtragen. Sonst: Default-Gate-Marge senken.

## 5. `ems_controller.py` aufteilen (Wartbarkeit)

**Stand:** 2.494 Zeilen, Mixins `phase_b`/`phase_c` gibt es schon.

**Frage:** Jetzt oder erst beim nächsten größeren Umbau? Reines Umsortieren
ohne Verhaltensänderung, aber großer Diff.

**Plan:** Netzlade-Gates (`_grid_charge_pays*`, SoC-Gate) → `grid_charge_gate.py`;
Rundlauf/Lernen (`_round_trip_eta`, `_update_learning`) → `learning_mixin.py`;
Status-Aufbau → `status_builder.py`. Tests bleiben unverändert grün.

## 6. Kleinere Punkte ohne Eile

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
