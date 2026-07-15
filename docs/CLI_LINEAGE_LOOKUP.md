# Lineage-Abfrage über die SAP Datasphere CLI

Dokumentiert das Vorgehen und die Befehle, um die Lineage eines View-Objekts direkt über die `@sap/datasphere-cli` zu ermitteln — als Fallback, wenn der MCP-Server (Consumption-/Catalog-APIs) das Objekt nicht findet.

## Hintergrund

Die Tools des MCP-Servers (`get_space_assets`, `get_deployed_objects`, `search_catalog`, `get_object_definition`, ...) rufen ausschließlich Consumption-/Catalog-Endpunkte auf (`/api/v1/datasphere/consumption/...`). Diese zeigen nur Objekte, die **deployed** und **für Consumption exponiert** sind.

Ein im Modeler angelegtes, aber nicht exponiertes View-Objekt (z. B. `@DataWarehouse.consumption.external: false`) taucht dort nicht auf, obwohl es im Repository existiert. Die Datasphere-CLI greift auf die Design-Time-/Repository-APIs zu und sieht solche Objekte trotzdem.

## Voraussetzungen

- `@sap/datasphere-cli` global installiert (`npm install -g @sap/datasphere-cli`)
- Bereits erfolgter Login via `datasphere login` (interaktives OAuth); Host und Tokens liegen dann lokal gespeichert vor

Prüfen, ob CLI bereits konfiguriert/eingeloggt ist:

```bash
datasphere config host show
```

## Login-Vorgehen, falls noch keine Session vorhanden ist

Es gibt zwei Auth-Flows, `datasphere login --help` zeigt alle Optionen.

**Variante A: Interaktiver Login (`authorization_code`, Standard)**

```bash
datasphere login --host https://<tenant>.hcs.cloud.sap
```

Öffnet einen **Browser** für den SSO-Login des persönlichen Users. Das kann ein Agent/Skript **nicht selbst** ausführen, da eine echte Benutzerinteraktion (Login/MFA) im Browser nötig ist. In diesem Fall muss der Befehl vom Nutzer selbst ausgeführt werden; danach speichert die CLI Host, Access-Token und Refresh-Token lokal (`datasphere config secrets show`), sodass nachfolgende Befehle ohne erneuten Login funktionieren.

**Variante B: Nicht-interaktiver Login (`client_credentials`)**

```bash
datasphere login --host https://<tenant>.hcs.cloud.sap \
  --client-id <CLIENT_ID> \
  --client-secret <CLIENT_SECRET> \
  --authorization-flow client_credentials
```

Benötigt **keinen Browser** — nur einen vorher in Datasphere unter "App Integration" angelegten OAuth-Client für einen technischen/Communication-User. Genau diese Art von Credentials verwendet bereits der `technical-user`-MCP-Server dieses Projekts (siehe `.env.example`: `DATASPHERE_CLIENT_ID`, `DATASPHERE_CLIENT_SECRET`, `DATASPHERE_TOKEN_URL`). Liegen diese Werte vor, kann der Login vollautomatisch (auch durch einen Agenten) erfolgen.

| Flow | Braucht Browser? | Wer kann ihn ausführen? | Quelle der Credentials |
|---|---|---|---|
| `authorization_code` (Standard) | Ja | Nur der Mensch selbst | Persönlicher SSO-Login |
| `client_credentials` | Nein | Auch ein Agent/Skript | OAuth-Client eines technischen Users (App Integration) |

## Vorgehen Schritt für Schritt

**1. Verfügbare Objekttypen/Subcommands erkunden**

```bash
datasphere --help
datasphere objects --help
datasphere objects views --help
```

**2. Technischen Namen des Objekts ermitteln** (Anzeigename wie "View 1" ≠ technischer Name)

```bash
datasphere objects views list --space DIMITRITEST
```

Ergebnis:
```json
[{ "technicalName": "View_1" }]
```

**3. Design-Time-Definition lesen** — enthält die SQL-Query mit allen Quelltabellen (= Lineage)

```bash
datasphere objects views read \
  --space DIMITRITEST \
  --technical-name View_1 \
  --accept "application/vnd.sap.datasphere.object.content.design-time+json"
```

**4. Lineage aus der Antwort extrahieren**

- `definitions.View_1.query.SELECT...args[].ref` → referenzierte Quelltabellen und Aliase
- `definitions.View_1.@DataWarehouse.sqlEditor.query` → fertiges, lesbares SQL inkl. JOIN-Bedingungen
- `definitions.View_1.@DataWarehouse.consumption.external` → `false` erklärt, warum die Consumption-API das Objekt nicht lieferte

Für das konkrete Beispiel ergab sich: `View_1` joint `T_SAMPLE_TABLE_TARGET` und `T_SAMPLE_TABLE` (INNER JOIN auf `ID`).

## Befehlsreferenz

| Befehl | Zweck |
|---|---|
| `datasphere --help` | Übersicht Top-Level-Commands |
| `datasphere config host show` | Zeigt konfigurierten Tenant-Host (prüft Login-Status) |
| `datasphere objects --help` | Subcommands für Modeling-Objekte (views, local-tables, remote-tables, ...) |
| `datasphere objects views --help` | Subcommands für Views (list, read, create, update, delete) |
| `datasphere objects views list --space <SPACE>` | Technische Namen der Views im Space auflisten |
| `datasphere objects views read --space <SPACE> --technical-name <NAME> --accept "application/vnd.sap.datasphere.object.content.design-time+json"` | Design-Time-Definition (inkl. Query/Lineage) auslesen |

Analog funktioniert `read`/`list` auch für `local-tables`, `remote-tables`, `analytic-models` etc., falls die Lineage-Kette weiter zurückverfolgt werden soll (z. B. Quelltabellen von `T_SAMPLE_TABLE_TARGET`).

## Vorherige Sackgassen (MCP/Consumption API)

| Tool | Ergebnis |
|---|---|
| `get_space_assets` | 0 Assets (View nicht exponiert) |
| `get_deployed_objects` | 0 deployte Objekte |
| `search_catalog` | keine Treffer |
| `get_object_definition` | 404 Not Found (nutzt intern denselben Catalog-Endpunkt wie `get_asset_details`) |

## Sicherheitshinweis

`datasphere config secrets show` gibt Client-Secret, Access-Token und Refresh-Token im Klartext aus. Nur lokal zur Fehlersuche verwenden — Output niemals committen, teilen oder loggen.
