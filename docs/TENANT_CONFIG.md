# Tenant Configuration: Two Files, Two OAuth Clients

If you run both tools, you maintain credentials in two places. This page maps which value goes where — and why it is not a single file.

## The Two Places

| File | Belongs to | Used by | Auth flow |
|---|---|---|---|
| `sap-datasphere-mcp/.env` | MCP server | Consumption / Catalog API calls | `client_credentials` |
| `DataphereCLI/ds-options.json` | CLI | `datasphere login` | `authorization_code` |

Both are gitignored. Verify with `git check-ignore -v <file>`.

An older third file, `sap-datasphere-mcp/config.json`, is unused — `settings.py` / `server.py` read environment variables only. Delete any leftover local copy after confirming its values live in the two files above.

## App Integration: which client is which

In SAP Datasphere, open **System → Administration → App Integration**. Create **two** OAuth clients. The **Purpose** field fixes the grant type:

| Purpose in App Integration | Grant type | Used by | Example name |
|---|---|---|---|
| **Interactive Usage** | `authorization_code` | CLI (`datasphere login`) | e.g. `DS_IU_MCP` |
| **Technical User** | `client_credentials` | MCP server | e.g. `DS MCP` |

Tenant **Authorization URL** and **Token URL** are shared; only Client ID and Secret differ.

### CLI client — Interactive Usage

![Edit OAuth Client — Interactive Usage for CLI](../../DataphereCLI/docs/Datasphere%20Admin%20-%20Interactive%20Usage.png)

| Field | Typical CLI value |
|---|---|
| **Purpose** | Interactive Usage |
| **Authorization Grant** | Authorization Code |
| **Redirect URI** | `http://localhost:8080/callback` (must match the CLI callback; port via `CLI_HTTP_PORT`) |
| **Token Lifetime** | e.g. 1 hour |
| **Refresh Token Lifetime** | e.g. 30 days |

Credentials go into `DataphereCLI/ds-options.json`. Full steps: [DataphereCLI/README.md](../../DataphereCLI/README.md#app-integration-in-datasphere-oauth-client).

### MCP client — Technical User

![Edit OAuth Client — Technical User for MCP](./Datasphere%20App%20Integration%20Technical%20User.png)

| Field | Typical MCP value |
|---|---|
| **Purpose** | Technical User |
| **User ID** | Technical / communication user (e.g. `AD_TECHNICAL`) |
| **Roles** | Roles required for catalog / consumption access |
| **Authorization Grant** | Client Credentials |
| **Token Lifetime** | e.g. 1 hour |
| **Expiry Date** | Optional |

Credentials go into `sap-datasphere-mcp/.env`. Full steps: [OAUTH_SETUP.md](OAUTH_SETUP.md).

> Putting an Interactive Usage client into `.env` fails at the token endpoint with:
>
> ```
> HTTP 401 {"error":"invalid_client","error_description":"Unauthorized grant type"}
> ```
>
> Verified on the demo tenant. The server may only report “Invalid client credentials”, which is misleading — the credentials can be correct while the grant type is wrong.

Naming tip: a client name containing `MCP` does **not** mean it belongs to the MCP server. Match by **Purpose** (Interactive Usage → CLI, Technical User → MCP).

## Field Mapping

| Value | `.env` (MCP) | `ds-options.json` (CLI) |
|---|---|---|
| Tenant URL | `DATASPHERE_BASE_URL` | `host` |
| Client ID | `DATASPHERE_CLIENT_ID` | `client-id` |
| Client Secret | `DATASPHERE_CLIENT_SECRET` | `client-secret` |
| Token endpoint | `DATASPHERE_TOKEN_URL` | `token-url` |
| Authorize endpoint | — (not needed for `client_credentials`) | `authorization-url` |
| Flow | implicit `client_credentials` | `authorization-flow` (always set explicitly) |
| Browser | — | `browser` |

## Why Not One File

These are two identities, not two formats of the same identity:

- The **MCP** runs as a technical user. No browser, no person.
- The **CLI** runs as the interactively signed-in human. Login opens a browser, completes SSO/MFA, and stores tokens under `%USERPROFILE%\.@sap\datasphere-cli\.cache\`.

Consequence: CLI-backed MCP tools (`create_table`, `*_database_user*`, `list_repository_objects`, …) run under the **last locally logged-in CLI identity**, not the MCP technical user. Datasphere audit logs will show that person’s name.

To pin a dedicated CLI session, set `DATASPHERE_CLI_SECRETS_FILE`:

```bash
datasphere config secrets show > cli-secrets.json   # contains tokens — treat like a password
```

```bash
# .env
DATASPHERE_CLI_SECRETS_FILE=/path/to/cli-secrets.json
```

Use `--secrets-file` for follow-up commands. `--options-file` is only for first login — mixing them up is a common, hard-to-diagnose mistake.

## Check Current State

```
datasphere_cli_status          # MCP tool: CLI present, version, host, session
datasphere config host show    # direct
datasphere config secrets check
```

`config secrets check` reports consistency without revealing values. `config secrets show` prints real tokens — keep them out of logs, tickets, and chats.

## Most Common Mistake: Different Tenants

`.env` and `ds-options.json` are maintained independently, so they drift. Empty or placeholder `DATASPHERE_CLIENT_ID` means the OAuth connector is **never initialized**. Consumption tools then return empty results — indistinguishable from “nothing exists there”.

If results look empty, check hosts first:

```bash
datasphere_cli_status                      # MCP tool: which host does the CLI see?
python -c "import os;print(os.getenv('DATASPHERE_BASE_URL'))"
```

If the hosts differ, the tools are looking at different tenants — not at different visibility of the same objects.

## See Also

- [MCP_VS_CLI.md](MCP_VS_CLI.md) — which tool owns which job
- [OAUTH_SETUP.md](OAUTH_SETUP.md) — create the Technical User client for MCP
- [DataphereCLI/README.md](../../DataphereCLI/README.md) — CLI login in detail
