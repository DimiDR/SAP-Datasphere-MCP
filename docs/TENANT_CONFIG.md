# Tenant-Konfiguration: drei Dateien, ein OAuth-Client

Wer beide Werkzeuge betreibt, pflegt dieselben Zugangsdaten an drei Stellen. Diese Seite ordnet zu, welcher Wert wohin gehört und warum es nicht eine Datei ist.

## Die drei Orte

| Datei | Gehört zu | Verwendet von | Auth-Flow |
|---|---|---|---|
| `sap-datasphere-mcp/.env` | MCP-Server | Consumption-/Catalog-API-Aufrufe | `client_credentials` |
| `DataphereCLI/ds-options.json` | CLI | `datasphere login` | `authorization_code` |
| `sap-datasphere-mcp/config.json` | Altlast | nichts im aktuellen Code | — |

Alle drei sind gitignored. Prüfen mit `git check-ignore -v <datei>`.

## Feldzuordnung

Derselbe OAuth-Client kann beide bedienen — die Client-ID ist in `.env` und `ds-options.json` identisch. Nur der Flow unterscheidet sich.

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

## `config.json`

Trägt Tenant-URL, Client-ID/Secret und zusätzlich `cli_client_id` / `cli_client_secret`. Kein Modul im aktuellen Code liest die Datei; `settings.py` und `server.py` beziehen alles aus Umgebungsvariablen. Sie stammt aus einer früheren Iteration und kann gelöscht werden, sobald die Werte in `.env` und `ds-options.json` stehen.

## Siehe auch

- [MCP_VS_CLI.md](MCP_VS_CLI.md) — welches Werkzeug welche Aufgabe hat
- [OAUTH_SETUP.md](OAUTH_SETUP.md) — App Integration und OAuth-Client anlegen
- `DataphereCLI/README.md` — CLI-Login im Detail
