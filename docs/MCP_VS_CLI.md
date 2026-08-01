# MCP-Server vs. Datasphere CLI — Fähigkeitsvergleich

Ordnet ein, welche Aufgaben dieser MCP-Server abdeckt, welche nur die `@sap/datasphere-cli` kann, und welche keiner von beiden kann. Gedacht als Entscheidungshilfe, ob eine Anforderung überhaupt über den MCP lösbar ist oder ob CLI bzw. UI der richtige Weg sind.

Stand: 2026-07-31, verifiziert gegen CLI `2026.14.0` und die Help-Portal-Doku für `version=cloud`.

> **Dieses Dokument ist die maßgebliche Routing-Quelle.** Die Skill-Seite spiegelt
> es in [`mcp-interop.md`](../../DataphereCLI/.cursor/skills/datasphere-cli/mcp-interop.md).
> Wer hier etwas ändert, zieht die Skill-Tabelle nach — und umgekehrt.
>
> **Grundregel:** Schreiben ist Sache der CLI, Lesen Sache des MCP. Ein Write
> gehört nur dann in den MCP, wenn seine Nutzlast aus MCP-Lesedaten stammt
> (heute genau ein Fall: `create_table`). Stammt sie aus einer Nutzerabsicht,
> gehört er in die CLI.

## Die grundsätzliche Trennlinie

Beide Werkzeuge greifen auf unterschiedliche API-Familien zu, und daraus folgt fast der ganze Unterschied:

| | Zugriff auf | Kann damit |
|---|---|---|
| **CLI** | Design-Time-/Repository- und Admin-APIs | Objekte und Tenant **verwalten** |
| **MCP** | Consumption-, Catalog- und (für `create_table`) die CLI | Daten und Metadaten **lesen** |

Die CLI kennt 15 Top-Level-Kommandos: `login`, `logout`, `config`, `configuration`, `users`, `global-roles`, `scoped-roles`, `spaces`, `dbusers`, `workload`, `objects`, `tasks`, `job-status`, `marketplace`, `catalog`. Alle sind Login, Design-Time oder Administration. **Kein einziges liefert Datenzeilen** — verifiziert über die Help-Dumps: keine Treffer für `insert`, `upload`, `import`, `load data`, `csv`, `preview`, `query`. `objects <typ> read` liest die JSON-*Definition* eines Objekts, nicht dessen Inhalt.

## Nur der MCP kann das

### 1. Daten lesen — die größte Lücke der CLI

Die CLI hat keinen Datenzugriff. Der MCP nutzt dafür `/api/v1/datasphere/consumption/relational|analytical/`:

| Tool | Zweck |
|---|---|
| `execute_query` | SELECT über **eine** Entity (Spalten/`*`, WHERE, ORDER BY, LIMIT). Kein JOIN, kein GROUP BY, keine Aggregate — das wird mit Verweis auf das passende Tool abgelehnt, nicht ignoriert |
| `smart_query` | Routet automatisch analytisch vs. relational |
| `query_relational_entity` | Relationale Entity-Abfrage |
| `query_analytical_data` | Analytische Abfrage mit Dimensionen/Measures |

### 2. Katalog und Suche

Die CLI hat kein Katalog- oder Suchkommando. Über die Catalog-API:

`search_catalog` · `list_catalog_assets` · `search_tables` · `get_asset_details` · `get_asset_by_compound_key` · `get_space_assets`

### 3. Zusammengesetzte Logik, die in keiner API existiert

Das ist der eigentliche Mehrwert — hier wrappt der MCP nicht bloß einen Endpunkt, sondern komponiert:

| Tool | Was es zusätzlich tut |
|---|---|
| `find_assets_by_column` | Beantwortet "welche Tabellen haben `CUSTOMER_ID`" über Spaces hinweg — kein Endpunkt kann das direkt |
| `smart_query` | Erkennt Aggregationen; kann das Asset sie nicht, fällt es auf Client-seitige Aggregation zurück |
| `analyze_column_distribution` | Perzentile, IQR-Outlier-Erkennung, Completeness-Rate |
| `get_analytical_metadata` | Parst CSDL-Annotationen, um Dimensionen von Measures zu trennen |
| `get_relational_metadata` | Mappt OData- auf SQL-Typen für ETL-Planung |

### 4. Guardrails

Die CLI hat davon nichts:

- **PII-Masking** (`pii_masking.py`, `pii_policy.yaml`)
- **SQL-Sanitizing** — nur SELECT, keine Kommentare, Injection-Schutz (`auth/sql_sanitizer.py`)
- **Consent-Gating** für High-Risk-Tools (`auth/consent_manager.py`)
- **Authorization und Audit-Logging** (`auth/authorization.py`, `telemetry.py`)

## Nur die CLI kann das

Hier ist die CLI dem MCP deutlich voraus — der MCP liest Spaces nur, verwalten kann er sie nicht:

| Bereich | CLI-Kommando | MCP |
|---|---|---|
| Spaces anlegen/ändern/löschen | `spaces create`, `update`, `delete` | nur lesen (`list_spaces`, `get_space_info`) |
| Benutzer (Tenant, nicht DB) | `users` | — |
| Globale Rollen | `global-roles` | — |
| Scoped Roles | `scoped-roles` | — |
| Priorität & Statement-Limits | `workload` | — |
| TLS-Zertifikate | `configuration` | — |
| Verbindungen anlegen/ändern | `spaces` (Connections) | nur lesen (`list_connections`, `test_connection`) |

Ebenso beim Anlegen von Modellierungsobjekten. `datasphere objects <typ>` unterstützt 18 Typen: `remote-tables`, `local-tables`, `er-models`, `views`, `analytic-models`, `task-chains`, `data-flows`, `replication-flows`, `transformation-flows`, `data-access-controls`, `business-entities`, `fact-models`, `consumption-models`, `intelligent-lookups`, `ontologies`, `contexts`, `types`, `services`. Alle 18 beherrschen `list`, `read`, `create`, `update`, `delete`.

**Der MCP erzeugt davon nur Local Tables** (`create_table`, intern via CLI). Alles andere geht ausschließlich über CLI oder UI.

Die Ausnahme auf der Leseseite: **`list_repository_objects`** ruft `objects <typ> list` über die CLI auf und sieht damit auch Objekte, die deployed, aber nicht für Consumption exponiert sind — genau die Lücke aus [CLI_LINEAGE_LOOKUP.md](CLI_LINEAGE_LOOKUP.md). Das bleibt konsistent mit der Rollentrennung: Lesen im MCP, Schreiben in der CLI.

Wo sich beide überlappen: Datenbankbenutzer (`dbusers` ↔ `create_database_user`, `list_database_users`, `update_database_user`, `delete_database_user`, `reset_database_user_password`), Tasks (`tasks` ↔ `get_task_status`, `get_task_log`, `get_task_history`, `run_task_chain`) und Marketplace (`marketplace` ↔ `browse_marketplace`).

## Weder MCP noch CLI: Folders

Folders sind **UI-only** (Repository Explorer, Data Builder, Business Builder). Es gibt keine API-Oberfläche dafür:

1. Die Doku sagt es explizit — der Hinweis steht zweimal auf der Seite *Managing Modeling Objects via the Command Line*:

   > "You cannot manage connections, folders, or packages, and you cannot assign modeling objects to folders or packages with the `create` and `update` commands."

2. `folders` ist kein Objekttyp in `datasphere objects <typ>` (Liste siehe oben), und es gibt kein Top-Level-`datasphere folders`.
3. Das öffentliche API-Paket auf api.sap.com enthält acht APIs — Catalog, Catalog (deprecated), Certificates, Connections, Consumption, Consumption (deprecated), Data Sharing Cockpit, Tasks. Keine für Repository- oder Folder-Verwaltung.

Dass ein interner Endpunkt existiert, verrät das Privileg `Data Warehouse Folder (C-UD----)`. Ihn zu nutzen wäre Reverse Engineering: nicht supportet, bricht bei Wave-Updates, und er braucht eine UI-Session mit CSRF-Token statt des OAuth-Client-Credentials-Flows dieses Servers. Nicht empfohlen.

## Einordnung

Zwei Dinge, die dieser Vergleich nicht behaupten soll:

**Der MCP hat keinen exklusiven Zugang.** Die Consumption- und Catalog-APIs aus Abschnitten 1 und 2 lassen sich ebenso direkt per `curl` ansprechen. Die CLI wrappt sie bloß nicht. Der nicht anders reproduzierbare Teil ist die Komposition (Abschnitt 3), die Guardrails (Abschnitt 4) und die natürlichsprachliche Bedienung.

**Sichtbarkeit ist nicht gleich Existenz.** Consumption-/Catalog-Endpunkte zeigen nur Objekte, die deployed *und* für Consumption exponiert sind. Ein im Modeler angelegtes, nicht exponiertes View existiert im Repository, ist für den MCP aber unsichtbar — die CLI sieht es über die Design-Time-APIs trotzdem. Details siehe [CLI_LINEAGE_LOOKUP.md](CLI_LINEAGE_LOOKUP.md).

Gemessen am 2026-07-31 gegen `DIMITRITEST` (Demo-Tenant), mit funktionierendem OAuth-Connector:

| Sicht | Anzahl | Objekte |
|---|---|---|
| Katalog (`get_space_assets`) | 5 | `AM_SD_SALES`, `AV_SD_SALES_FACT`, `AV_SD_SALES_ORG_DIM`, `AV_SD_MATERIAL_DIM`, `AV_SD_CUSTOMER_DIM` |
| Repository (`list_repository_objects`) | 11 | zusätzlich die sechs Basistabellen `SD_CUSTOMER`, `SD_MATERIAL`, `SD_SALES_FACT`, `SD_SALES_ORDER`, `SD_SALES_ORDER_ITEM`, `SD_SALES_ORG` |

Alle elf sind `Deployed`. Die sechs Tabellen fehlen im Katalog nicht wegen eines Fehlers, sondern weil nur die Views und das Analytic Model für Consumption exponiert sind — das ist der Normalfall eines sauber modellierten Space, nicht die Ausnahme. Wer nur den Katalog befragt, hält gut die Hälfte des Space für nicht existent.

## Quellen

- [Accessing SAP Datasphere via the Command Line](https://help.sap.com/docs/SAP_DATASPHERE/d0ecd6f297ac40249072a44df0549c1a/3f9a42ccde6b4b6aba121e2aab79c36d.html?version=cloud&locale=en-US) — Liste der zehn CLI-Kommandos
- [Managing Modeling Objects via the Command Line](https://help.sap.com/docs/SAP_DATASPHERE/d0ecd6f297ac40249072a44df0549c1a/e3b2cbef9d1f4b38b51c64fe9e88c0aa.html?version=cloud&locale=en-US) — Objekttypen, Folder-Einschränkung, Definition-Syntax
- [Folders](https://help.sap.com/docs/SAP_DATASPHERE/c8a54ee704e94e15926551293243fd1d/bbedad63821443518fcd8fe56f7d26f7.html?version=cloud&locale=en-US) — Folder-Verwaltung in der UI, benötigte Privilegien
- [SAP Datasphere API Package](https://api.sap.com/package/sapdatasphere/overview) — die acht öffentlichen APIs
