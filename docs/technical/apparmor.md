---
revision_date: 2026-12-27
---

# AppArmor-Profil

`miniems/apparmor.txt` legt fest, was das Add-on auf HA OS darf. Der Supervisor
lädt es beim Installieren und Aktualisieren.

| Bereich | Erlaubt |
|---|---|
| `/data`, `/tmp` | lesen und schreiben |
| `/homeassistant/custom_components/miniems` | lesen und schreiben (Kopie der Integration) |
| `/homeassistant/configuration.yaml` | lesen (Prüfung, ob es HAs Ordner ist) |
| Programm, Python, Systemdateien | lesen |
| Netz | TCP und UDP (IPv4, IPv6) |

Alles andere – etwa `secrets.yaml` oder `.storage` – ist nicht freigegeben.

## Lernmodus

Das Profil trägt das Flag `complain`: Verstöße werden protokolliert, aber
**nicht blockiert**. Es schützt also noch nicht. Scharf schalten:

1. Add-on einige Tage laufen lassen, dabei einmal neu starten, die Einstellungen
   speichern und ein Update installieren.
2. Im Host-Log (**Einstellungen → System → Protokolle → Host**) nach
   `apparmor="ALLOWED"` mit `miniems` suchen. Jede Zeile ist ein Zugriff, der
   später blockiert würde: Regel ergänzen oder klären, warum er passiert.
3. Ohne Treffer `complain` aus der Zeile `profile miniems flags=(…)` entfernen
   und als neue Version ausliefern.

## Syntax prüfen

Im Devcontainer (WSL) ist AppArmor nicht aktiv, das Profil lässt sich dort nur
übersetzen:

```bash
docker run --rm -v "$PWD/miniems/apparmor.txt":/p:ro debian:stable-slim sh -c \
  "apt-get -qq update && apt-get -qq install -y apparmor >/dev/null && \
   apparmor_parser -Q -K -M /etc/apparmor.d/abi/4.0 /p && echo OK"
```
