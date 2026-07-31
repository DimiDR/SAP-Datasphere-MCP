# Tenant-Konfiguration: zwei Dateien, ein OAuth-Client

Wer beide Werkzeuge betreibt, pflegt dieselben Zugangsdaten an zwei Stellen. Diese Seite ordnet zu, welcher Wert wohin gehört und warum es nicht eine Datei ist.

## Die zwei Orte

| Datei | Gehört zu | Verwendet von | Auth-Flow |
|---|---|---|---|
| `sap-datasphere-mcp/.env` | MCP-Server | Consumption-/Catalog-API-Aufrufe | `client_credentials` |
| `DataphereCLI/ds-options.json` | CLI | `datasphere login` | `authorization_code` |

Beide sind gitignored. Prüfen mit `git check-ignore -v <datei>`.

Eine dritte Datei, `sap-datasphere-mcp/config.json`, gab es früher. Kein Modul hat sie gelesen — `settings.py` und `server.py` beziehen alles aus Umgebungsvariablen — sie ist entfernt. Wer noch eine lokale Kopie hat, kann sie löschen, nachdem er geprüft hat, dass ihre Werte in den beiden Dateien oben stehen.

## Feldzuordnung

**Es braucht zwei OAuth-Clients, nicht einen.** In SAP Datasphere legt man einen OAuth-Client unter *System > Administration > App Integration* mit einem festen Zweck an, und der bestimmt den erlaubten Grant Type:

| Zweck bei der Anlage | Grant Type | Wird verwendet von |
|---|---|---|
| *Interactive Usage* | `authorization_code` | CLI (`datasphere login`) |
| *API Access* | `client_credentials` | dieser MCP-Server |

Ein interaktiver Client, den man in `.env` einträgt, liefert am Token-Endpunkt:

```
HTTP 401 {"error":"invalid_client","error_description":"Unauthorized grant type"}
```

Das ist gegen den Demo-Tenant verifiziert. Die Fehlermeldung des Servers lautet dabei nur „Invalid client credentials", was in die falsche Richtung zeigt — die Zugangsdaten sind korrekt, der Grant Type ist es nicht.

Tenant-URL und Token-Endpunkt sind für beide Clients dieselben; nur ID und Secret unterscheiden sich.

**Wo die Zugangsdaten auf dieser Maschine liegen:** beide Clients stehen in den Cline-MCP-Einstellungen unter
`%APPDATA%\Code\User\globalStorage\saoudrizwan.claude-dev\settings\cline_mcp_settings.json`
— der Eintrag `sap-datasphere-technical-user` trägt den *API-Access*-Client (der, den `.env` braucht), `sap-datasphere-interactive-user` den CLI-Client. Der interaktive Client steht zusätzlich in `DataphereCLI/ds-options.json` und `DataphereCLI/config.json`. Wer den falschen der beiden nach `.env` kopiert, bekommt den 401 von oben.

| Wert | `.env` (MCP) | `ds-options.json` (CLI) |
|---|---|---|
| Tenant-URL | `DATASPHERE_BASE_URL` | `host` |
| Client-ID | `DATASPHERE_CLIENT_ID` | `client-id` |
| Client-Secret | `DATASPHERE_CLIENT_SECRET` | `client-secret` |
| Token-Endpunkt | `DATASPHERE_TOKEN_URL` | `token-url` |
| Authorize-Endpunkt | — (bei `client_credentials` nicht nötig) | `authorization-url` |
| Flow | implizit `client_credentials` | `authorization-flow` (immer explizit setzen) |
| Browser | — | `browser` |

## Warum nicht eine Datei

Weil es zwei verschiedene Identitäten sind, nicht zwei Formate derselben:

- Der **MCP** läuft als technischer Benutzer. Er braucht kein Browserfenster und keine Person.
- Die **CLI** läuft standardmäßig als der interaktiv angemeldete Mensch. Der Login öffnet einen Browser, macht SSO/MFA und legt Tokens unter `%USERPROFILE%\.@sap\datasphere-cli\.cache\` ab.

Das hat eine Konsequenz, die man kennen sollte: die CLI-gestützten MCP-Tools (`create_table`, alle `*_database_user*`, `list_repository_objects`) laufen **unter der zuletzt lokal angemeldeten Identität**, nicht unter dem technischen Benutzer des Servers. Im Datasphere-Audit-Log steht dann dein Name.

Wer das entkoppeln will, setzt `DATASPHERE_CLI_SECRETS_FILE` und hinterlegt eine definierte Session:

```bash
datasphere config secrets show > cli-secrets.json   # enthält Tokens — behandeln wie ein Passwort
```

```bash
# .env
DATASPHERE_CLI_SECRETS_FILE=/pfad/zu/cli-secrets.json
```

`--secrets-file` ist für Folgebefehle das richtige Flag. `--options-file` gilt nur für den Erstlogin — die beiden zu verwechseln ist ein häufiger und schlecht diagnostizierbarer Fehler.

## Aktuellen Zustand prüfen

```
datasphere_cli_status          # MCP-Tool: CLI vorhanden, Version, Host, Session
datasphere config host show    # direkt
datasphere config secrets check
```

`config secrets check` meldet Konsistenz, ohne Werte preiszugeben. `config secrets show` gibt echte Tokens aus — nicht in Logs, Tickets oder Chats.

## Häufigster Fehler: die beiden zeigen auf verschiedene Tenants

`.env` und `ds-options.json` werden unabhängig gepflegt, also driften sie auseinander. Das fällt spät auf, weil der Fehler nicht wie ein Fehler aussieht: Ist `DATASPHERE_CLIENT_ID` leer oder ein Platzhalter, wird der OAuth-Connector **gar nicht erst initialisiert**. Die Consumption-Tools melden dann nicht „nicht authentifiziert", sondern liefern leere Ergebnisse — ununterscheidbar von „es gibt dort nichts".

Wer ein leeres Ergebnis bekommt, prüft daher zuerst:

```bash
datasphere_cli_status                      # MCP-Tool: welchen Host sieht die CLI?
python -c "import os;print(os.getenv('DATASPHERE_BASE_URL'))"
```

Stimmen die Hosts nicht überein, vergleichen die beiden Werkzeuge Äpfel mit Birnen — die CLI listet Objekte eines Tenants, der MCP sucht sie in einem anderen. Ein Vergleich der beiden Sichten (etwa „Katalog sieht 0, Repository sieht 11") ist dann kein Befund über Sichtbarkeit, sondern nur über die Konfiguration.

## Siehe auch

- [MCP_VS_CLI.md](MCP_VS_CLI.md) — welches Werkzeug welche Aufgabe hat
- [OAUTH_SETUP.md](OAUTH_SETUP.md) — App Integration und OAuth-Client anlegen
- `DataphereCLI/README.md` — CLI-Login im Detail
