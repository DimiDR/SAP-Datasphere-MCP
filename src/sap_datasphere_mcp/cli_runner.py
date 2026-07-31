#!/usr/bin/env python3
"""
Central entry point for every `datasphere` CLI invocation this server makes.

Division of labour between the two tools (see docs/MCP_VS_CLI.md):
the MCP server reads data and metadata through the Consumption/Catalog APIs,
while object creation and tenant administration belong to the CLI. A handful of
tools therefore shell out to `@sap/datasphere-cli`. Those invocations used to be
scattered across server.py with inconsistent path resolution, timeouts and error
handling — they all go through this module now.

Two things worth knowing before touching this file:

1. **Auth here is not the server's OAuth.** The MCP server authenticates with
   `client_credentials` from `.env`. The CLI has its own session (interactive
   `authorization_code`, tokens cached under the user profile). Unless
   DATASPHERE_CLI_SECRETS_FILE is configured, CLI-backed tools run under the
   identity of whoever last ran `datasphere login` on this machine.

2. **Never add a flag you have not verified** against `datasphere <cmd> --help`
   or the help dumps in the DataphereCLI repo. The CLI reports most failures
   with the same generic message, so a wrong option fails silently and costs
   hours. tests/test_cli_runner.py enforces this for the commands used here.
"""

import json
import logging
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

# Most CLI calls are quick metadata operations. Object creation with deployment
# is the outlier and passes its own timeout.
DEFAULT_TIMEOUT = 60

# The object types `datasphere objects <type>` accepts, verified against the
# 2026.14.0 help output. All 18 support list/read/create/update/delete.
CLI_OBJECT_TYPES = [
    "remote-tables",
    "local-tables",
    "er-models",
    "views",
    "analytic-models",
    "task-chains",
    "data-flows",
    "replication-flows",
    "transformation-flows",
    "data-access-controls",
    "business-entities",
    "fact-models",
    "consumption-models",
    "intelligent-lookups",
    "ontologies",
    "contexts",
    "types",
    "services",
]

# Listing costs one CLI round-trip per type, so sweeping all 18 is slow. These
# three cover the overwhelming majority of modeling objects people look for.
DEFAULT_OBJECT_TYPES = ["views", "local-tables", "analytic-models"]

# Patterns scrubbed from anything that reaches a log line, an error message or
# the LLM. Applies to logging and errors only — a tool that legitimately returns
# generated credentials (dbusers create) still gets the raw stdout.
_SECRET_PATTERNS: List[tuple] = [
    # CLI flags: --client-secret <value>, --password=<value>, -C <value>
    (
        re.compile(
            r"(--(?:client-secret|password|passcode|access-token|refresh-token|secret)[=\s]+)(\S+)",
            re.IGNORECASE,
        ),
        r"\1***",
    ),
    # JSON payloads: "password": "value"
    (
        re.compile(
            r"(\"(?:password|client_secret|clientSecret|access_token|refresh_token|secret)\"\s*:\s*\")([^\"]*)(\")",
            re.IGNORECASE,
        ),
        r"\1***\3",
    ),
    # Authorization headers
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE), r"\1***"),
]


def redact_secrets(text: str) -> str:
    """Strip credentials from text destined for a log or an error message."""
    if not text:
        return text
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class DatasphereCLIError(Exception):
    """Base class for CLI invocation failures.

    Carries a remediation list so tool handlers can render actionable guidance
    instead of a bare subprocess traceback.
    """

    def __init__(self, message: str, remediation: Optional[List[str]] = None):
        super().__init__(message)
        self.message = message
        self.remediation = remediation or []

    def as_dict(self) -> Dict[str, Any]:
        return {
            "status": "ERROR",
            "error": self.message,
            "remediation": self.remediation,
        }


class CLINotFoundError(DatasphereCLIError):
    """The `datasphere` executable could not be located."""


class CLICommandError(DatasphereCLIError):
    """The CLI ran but exited non-zero."""

    def __init__(
        self,
        message: str,
        returncode: int,
        stderr: str = "",
        stdout: str = "",
        remediation: Optional[List[str]] = None,
    ):
        super().__init__(message, remediation)
        self.returncode = returncode
        self.stderr = stderr
        self.stdout = stdout

    def as_dict(self) -> Dict[str, Any]:
        payload = super().as_dict()
        payload["exit_code"] = self.returncode
        if self.stderr:
            payload["cli_stderr"] = self.stderr
        return payload


class CLITimeoutError(DatasphereCLIError):
    """The CLI did not finish within the allotted time."""


@dataclass
class CLIResult:
    """Outcome of a successful CLI invocation."""

    returncode: int
    stdout: str
    stderr: str
    command: List[str] = field(default_factory=list)

    @property
    def data(self) -> Any:
        """CLI output parsed as JSON, or `{"raw_output": ...}` when it is not.

        The CLI emits JSON for most read commands but plain prose for others,
        so callers must tolerate both.
        """
        text = self.stdout.strip()
        if not text:
            return {}
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"raw_output": text}


# Resolution is stable for the life of the process; cached to avoid hitting the
# filesystem on every tool call.
_resolved_cli: Optional[str] = None


def reset_cli_cache() -> None:
    """Drop the memoized executable path (used by tests)."""
    global _resolved_cli
    _resolved_cli = None


def resolve_datasphere_cli() -> str:
    """Return an absolute path to the `datasphere` executable.

    On Windows the CLI is installed by npm as `datasphere.cmd` alongside an
    extensionless shell script of the same name. `subprocess.run` without
    `shell=True` goes through CreateProcess, which cannot execute either the
    shell script or a `.cmd` given only its bare name — so the extension is
    resolved explicitly and *first*. Relying on `shutil.which("datasphere")`
    alone is what made the dbusers tools fail on Windows.

    Raises:
        CLINotFoundError: if no executable can be found.
    """
    global _resolved_cli
    if _resolved_cli is not None:
        return _resolved_cli

    override = os.environ.get("DATASPHERE_CLI_PATH", "").strip()
    if override:
        # An explicit path may be a bare name on PATH or a full path.
        candidate = shutil.which(override) or (
            override if os.path.isfile(override) else None
        )
        if not candidate:
            raise CLINotFoundError(
                f"DATASPHERE_CLI_PATH points to '{override}', which is not an executable file.",
                remediation=[
                    "Correct DATASPHERE_CLI_PATH, or unset it to search PATH instead.",
                    "Verify with: datasphere --version",
                ],
            )
        _resolved_cli = candidate
        logger.debug(f"datasphere CLI resolved via DATASPHERE_CLI_PATH: {candidate}")
        return candidate

    if sys.platform == "win32":
        names = ["datasphere.cmd", "datasphere.exe", "datasphere.bat", "datasphere"]
    else:
        names = ["datasphere"]

    for name in names:
        found = shutil.which(name)
        if found:
            _resolved_cli = found
            logger.debug(f"datasphere CLI resolved: {found}")
            return found

    raise CLINotFoundError(
        "The `datasphere` CLI was not found on PATH.",
        remediation=[
            "Install it: npm install -g @sap/datasphere-cli",
            "Verify it is on PATH: datasphere --version",
            "Or set DATASPHERE_CLI_PATH to the executable's absolute path.",
        ],
    )


def global_cli_options() -> List[str]:
    """Generic options appended to every command, derived from configuration.

    `--host` and `--secrets-file` are generic options the CLI accepts on
    commands generally, even where `--help` omits them (handbook ch. 3.3).

    Deliberately *not* included: `--options-file`. That one carries client
    credentials for a **first login** only; for follow-up commands the documented
    option is `--secrets-file`, which carries existing tokens. Passing the wrong
    one is a common and confusing failure.
    """
    options: List[str] = []

    host = os.environ.get("DATASPHERE_CLI_HOST", "").strip()
    if host:
        options.extend(["--host", host])

    secrets_file = os.environ.get("DATASPHERE_CLI_SECRETS_FILE", "").strip()
    if secrets_file:
        options.extend(["--secrets-file", secrets_file])

    return options


def run_datasphere(
    args: Sequence[str],
    timeout: int = DEFAULT_TIMEOUT,
    check: bool = True,
    context: str = "",
) -> CLIResult:
    """Run a `datasphere` command and return its result.

    Args:
        args: Command and options *without* the executable, e.g.
            `["dbusers", "list", "--space", "MY_SPACE"]`.
        timeout: Seconds before the call is aborted.
        check: Raise CLICommandError on a non-zero exit (default) instead of
            returning the failed result.
        context: Short description used in log lines and error messages.

    Raises:
        CLINotFoundError, CLICommandError, CLITimeoutError
    """
    executable = resolve_datasphere_cli()
    command = [executable, *args, *global_cli_options()]

    printable = redact_secrets(" ".join(command))
    logger.info(f"Executing CLI: {printable}")

    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise CLITimeoutError(
            f"The datasphere CLI did not respond within {timeout}s"
            + (f" while {context}" if context else "")
            + ".",
            remediation=[
                "Check tenant reachability and network/proxy settings.",
                "Deployment-heavy commands can be slow — retry with a longer timeout.",
            ],
        )
    except OSError as exc:
        # CreateProcess rejecting an npm shell script surfaces here.
        raise CLINotFoundError(
            f"The datasphere CLI at '{executable}' could not be started: {exc}",
            remediation=[
                "Reinstall the CLI: npm install -g @sap/datasphere-cli",
                "Or point DATASPHERE_CLI_PATH at the correct executable "
                "(on Windows: datasphere.cmd).",
            ],
        )

    result = CLIResult(
        returncode=proc.returncode,
        stdout=proc.stdout or "",
        stderr=proc.stderr or "",
        command=command,
    )

    if check and proc.returncode != 0:
        stderr = redact_secrets(result.stderr.strip())
        logger.error(f"CLI command failed (exit {proc.returncode}): {stderr}")
        raise CLICommandError(
            f"The datasphere CLI failed"
            + (f" while {context}" if context else "")
            + f" (exit code {proc.returncode}).",
            returncode=proc.returncode,
            stderr=stderr,
            stdout=redact_secrets(result.stdout.strip()),
            remediation=[
                "Check whether the CLI has a valid session: datasphere_cli_status",
                "Log in if needed (interactive, cannot be done by an agent): "
                "datasphere login --options-file ds-options.json --force",
                "Verify the space ID and your role assignment for it.",
            ],
        )

    return result


def cli_status() -> Dict[str, Any]:
    """Preflight check: is the CLI usable right now?

    Answers the three questions that decide whether a CLI-backed tool can work
    at all, so failures are diagnosed once rather than per tool call.

    Never calls `datasphere config secrets show` — that prints live tokens, and
    they must not reach a log file or the LLM. `config secrets check` reports
    session consistency without disclosing anything.
    """
    status: Dict[str, Any] = {
        "cli_available": False,
        "cli_path": None,
        "version": None,
        "host": None,
        "authenticated": False,
        "notes": [],
    }

    try:
        status["cli_path"] = resolve_datasphere_cli()
        status["cli_available"] = True
    except CLINotFoundError as exc:
        status["notes"].append(exc.message)
        status["remediation"] = exc.remediation
        return status

    try:
        version = run_datasphere(["--version"], timeout=20, context="reading the CLI version")
        status["version"] = version.stdout.strip() or None
    except DatasphereCLIError as exc:
        status["notes"].append(f"Version could not be determined: {exc.message}")

    # `config host show` prints the globally configured tenant URL.
    try:
        host = run_datasphere(
            ["config", "host", "show"], timeout=20, context="reading the configured host"
        )
        status["host"] = host.stdout.strip() or None
    except DatasphereCLIError:
        status["notes"].append(
            "No global host configured (datasphere config host set <url>), "
            "or the CLI could not read it."
        )

    # A zero exit from `config secrets check` means a consistent, usable session.
    try:
        run_datasphere(
            ["config", "secrets", "check"], timeout=20, context="checking the CLI session"
        )
        status["authenticated"] = True
    except DatasphereCLIError:
        status["authenticated"] = False
        status["notes"].append(
            "No valid CLI session. Interactive login is required and cannot be "
            "performed by an agent — run yourself: "
            "datasphere login --options-file ds-options.json --force"
        )

    env_host = os.environ.get("DATASPHERE_CLI_HOST", "").strip()
    env_secrets = os.environ.get("DATASPHERE_CLI_SECRETS_FILE", "").strip()
    status["configured_overrides"] = {
        "DATASPHERE_CLI_PATH": os.environ.get("DATASPHERE_CLI_PATH", "") or None,
        "DATASPHERE_CLI_HOST": env_host or None,
        "DATASPHERE_CLI_SECRETS_FILE": env_secrets or None,
    }

    if not env_secrets:
        status["notes"].append(
            "DATASPHERE_CLI_SECRETS_FILE is not set: CLI-backed tools run under "
            "the locally cached session, i.e. the identity of whoever last logged "
            "in on this machine — not the server's technical OAuth user."
        )

    return status
