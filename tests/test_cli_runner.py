"""
Tests for cli_runner — the single entry point for `datasphere` CLI invocations.

Two groups:

* Unit tests for path resolution, redaction and error mapping. No CLI needed.
* A verification test that every CLI command this server hardcodes actually
  exists, with the flags used, in the `--help` dumps of the DataphereCLI repo.
  That test is the reason this file exists: an unverified flag makes the CLI
  fail with its generic error message, which is near-impossible to diagnose from
  the outside. It caught nothing on the way in only because the commands were
  verified by hand first — it is here so the next change cannot skip that step.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

from sap_datasphere_mcp.cli_runner import (
    CLI_OBJECT_TYPES,
    DEFAULT_OBJECT_TYPES,
    CLICommandError,
    CLINotFoundError,
    CLIResult,
    CLITimeoutError,
    DatasphereCLIError,
    cli_status,
    global_cli_options,
    redact_secrets,
    reset_cli_cache,
    resolve_datasphere_cli,
    run_datasphere,
)


@pytest.fixture(autouse=True)
def _clean_cli_env(monkeypatch):
    """Isolate every test from the developer's real environment."""
    for var in (
        "DATASPHERE_CLI_PATH",
        "DATASPHERE_CLI_HOST",
        "DATASPHERE_CLI_SECRETS_FILE",
    ):
        monkeypatch.delenv(var, raising=False)
    reset_cli_cache()
    yield
    reset_cli_cache()


# ───────────────────────── executable resolution ─────────────────────────


@pytest.mark.unit
def test_windows_resolution_prefers_cmd_over_extensionless():
    """The regression this module was written for.

    npm installs both `datasphere.cmd` and an extensionless shell script.
    CreateProcess can run neither by bare name, so `.cmd` must be tried first.
    Resolving `datasphere` first is what made the dbusers tools fail on Windows.
    """
    seen = []

    def fake_which(name):
        seen.append(name)
        return r"C:\npm\datasphere.cmd" if name == "datasphere.cmd" else None

    with mock.patch("sap_datasphere_mcp.cli_runner.sys.platform", "win32"), \
         mock.patch("sap_datasphere_mcp.cli_runner.shutil.which", fake_which):
        resolved = resolve_datasphere_cli()

    assert resolved == r"C:\npm\datasphere.cmd"
    assert seen[0] == "datasphere.cmd", (
        f"expected .cmd to be probed first, got probe order {seen}"
    )


@pytest.mark.unit
def test_posix_resolution_uses_plain_name():
    with mock.patch("sap_datasphere_mcp.cli_runner.sys.platform", "linux"), \
         mock.patch(
             "sap_datasphere_mcp.cli_runner.shutil.which",
             lambda name: "/usr/bin/datasphere" if name == "datasphere" else None,
         ):
        assert resolve_datasphere_cli() == "/usr/bin/datasphere"


@pytest.mark.unit
def test_explicit_path_override_wins(monkeypatch, tmp_path):
    binary = tmp_path / "datasphere-custom"
    binary.write_text("#!/bin/sh\n")
    monkeypatch.setenv("DATASPHERE_CLI_PATH", str(binary))

    with mock.patch("sap_datasphere_mcp.cli_runner.shutil.which", lambda name: None):
        assert resolve_datasphere_cli() == str(binary)


@pytest.mark.unit
def test_bad_explicit_path_raises_with_remediation(monkeypatch):
    monkeypatch.setenv("DATASPHERE_CLI_PATH", "/nonexistent/datasphere")

    with mock.patch("sap_datasphere_mcp.cli_runner.shutil.which", lambda name: None):
        with pytest.raises(CLINotFoundError) as exc:
            resolve_datasphere_cli()

    assert exc.value.remediation, "a not-found error must tell the user what to do"


@pytest.mark.unit
def test_missing_cli_raises_not_found():
    with mock.patch("sap_datasphere_mcp.cli_runner.shutil.which", lambda name: None):
        with pytest.raises(CLINotFoundError):
            resolve_datasphere_cli()


# ───────────────────────────── redaction ─────────────────────────────


@pytest.mark.unit
@pytest.mark.parametrize(
    "raw,leaked",
    [
        ("datasphere login --client-secret s3cr3t-value", "s3cr3t-value"),
        ("--password=hunter2 --space X", "hunter2"),
        ('{"password": "generated-pw-42"}', "generated-pw-42"),
        ('{"client_secret":"abc123xyz"}', "abc123xyz"),
        ("Authorization: Bearer eyJhbGciOi.payload.sig", "eyJhbGciOi.payload.sig"),
    ],
)
def test_redaction_removes_secrets(raw, leaked):
    cleaned = redact_secrets(raw)
    assert leaked not in cleaned, f"secret leaked through redaction: {cleaned}"
    assert "***" in cleaned


@pytest.mark.unit
def test_redaction_keeps_harmless_text():
    text = "datasphere dbusers list --space MY_SPACE"
    assert redact_secrets(text) == text


# ─────────────────────────── global options ───────────────────────────


@pytest.mark.unit
def test_global_options_empty_by_default():
    assert global_cli_options() == []


@pytest.mark.unit
def test_global_options_from_env(monkeypatch):
    monkeypatch.setenv("DATASPHERE_CLI_HOST", "https://tenant.eu20.hcs.cloud.sap")
    monkeypatch.setenv("DATASPHERE_CLI_SECRETS_FILE", "/tmp/secrets.json")

    options = global_cli_options()

    assert options == [
        "--host", "https://tenant.eu20.hcs.cloud.sap",
        "--secrets-file", "/tmp/secrets.json",
    ]


@pytest.mark.unit
def test_options_file_is_never_sent_as_a_global_option(monkeypatch):
    """--options-file applies to first login only; follow-up commands use
    --secrets-file. Sending the wrong one is a documented failure mode."""
    monkeypatch.setenv("DATASPHERE_CLI_SECRETS_FILE", "/tmp/secrets.json")
    assert "--options-file" not in global_cli_options()


# ──────────────────────── run_datasphere behaviour ────────────────────────


def _fake_run(returncode=0, stdout="", stderr=""):
    def runner(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)
    return runner


@pytest.mark.unit
def test_successful_run_returns_parsed_data():
    with mock.patch(
        "sap_datasphere_mcp.cli_runner.resolve_datasphere_cli",
        return_value="/usr/bin/datasphere",
    ), mock.patch(
        "sap_datasphere_mcp.cli_runner.subprocess.run",
        _fake_run(stdout='{"users": ["A"]}'),
    ):
        result = run_datasphere(["dbusers", "list", "--space", "X"])

    assert result.returncode == 0
    assert result.data == {"users": ["A"]}


@pytest.mark.unit
def test_non_json_output_is_wrapped_not_lost():
    """Several commands print prose rather than JSON — it must survive."""
    result = CLIResult(returncode=0, stdout="Object created.", stderr="")
    assert result.data == {"raw_output": "Object created."}


@pytest.mark.unit
def test_empty_output_yields_empty_dict():
    assert CLIResult(returncode=0, stdout="   ", stderr="").data == {}


@pytest.mark.unit
def test_nonzero_exit_raises_with_redacted_stderr():
    with mock.patch(
        "sap_datasphere_mcp.cli_runner.resolve_datasphere_cli",
        return_value="/usr/bin/datasphere",
    ), mock.patch(
        "sap_datasphere_mcp.cli_runner.subprocess.run",
        _fake_run(returncode=1, stderr='failed: {"password": "leaked-pw"}'),
    ):
        with pytest.raises(CLICommandError) as exc:
            run_datasphere(["dbusers", "list"], context="listing users")

    assert exc.value.returncode == 1
    assert "leaked-pw" not in exc.value.stderr
    assert "listing users" in exc.value.message
    assert exc.value.remediation


@pytest.mark.unit
def test_check_false_returns_failed_result_instead_of_raising():
    with mock.patch(
        "sap_datasphere_mcp.cli_runner.resolve_datasphere_cli",
        return_value="/usr/bin/datasphere",
    ), mock.patch(
        "sap_datasphere_mcp.cli_runner.subprocess.run",
        _fake_run(returncode=3, stderr="nope"),
    ):
        result = run_datasphere(["config", "host", "show"], check=False)

    assert result.returncode == 3


@pytest.mark.unit
def test_timeout_is_mapped_to_cli_timeout_error():
    def raise_timeout(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 30)

    with mock.patch(
        "sap_datasphere_mcp.cli_runner.resolve_datasphere_cli",
        return_value="/usr/bin/datasphere",
    ), mock.patch("sap_datasphere_mcp.cli_runner.subprocess.run", raise_timeout):
        with pytest.raises(CLITimeoutError):
            run_datasphere(["dbusers", "list"], timeout=30)


@pytest.mark.unit
def test_oserror_is_mapped_to_not_found():
    """CreateProcess rejecting the npm shell script surfaces as OSError."""
    def raise_oserror(cmd, **kwargs):
        raise OSError(8, "%1 is not a valid Win32 application")

    with mock.patch(
        "sap_datasphere_mcp.cli_runner.resolve_datasphere_cli",
        return_value=r"C:\npm\datasphere",
    ), mock.patch("sap_datasphere_mcp.cli_runner.subprocess.run", raise_oserror):
        with pytest.raises(CLINotFoundError):
            run_datasphere(["dbusers", "list"])


@pytest.mark.unit
def test_all_errors_share_a_base_class():
    """Tool handlers catch DatasphereCLIError once, not three exception types."""
    for cls in (CLINotFoundError, CLICommandError, CLITimeoutError):
        assert issubclass(cls, DatasphereCLIError)


# ───────────────────────────── cli_status ─────────────────────────────


@pytest.mark.unit
def test_status_reports_unavailable_cli_without_crashing():
    with mock.patch(
        "sap_datasphere_mcp.cli_runner.resolve_datasphere_cli",
        side_effect=CLINotFoundError("not found", remediation=["install it"]),
    ):
        status = cli_status()

    assert status["cli_available"] is False
    assert status["authenticated"] is False
    assert status["remediation"] == ["install it"]


@pytest.mark.unit
def test_status_never_calls_secrets_show():
    """`config secrets show` prints live tokens — the preflight must not use it."""
    calls = []

    def record(args, **kwargs):
        calls.append(list(args))
        return CLIResult(returncode=0, stdout="ok", stderr="")

    with mock.patch(
        "sap_datasphere_mcp.cli_runner.resolve_datasphere_cli",
        return_value="/usr/bin/datasphere",
    ), mock.patch("sap_datasphere_mcp.cli_runner.run_datasphere", record):
        cli_status()

    assert calls, "expected the preflight to probe the CLI"
    for args in calls:
        assert args[:3] != ["config", "secrets", "show"], (
            f"preflight must never run `config secrets show`, got {args}"
        )


# ──────────────── verification against the CLI help dumps ────────────────

# Every command this server issues, with the flags it passes. Generic options
# (--host, --secrets-file) are excluded: the CLI accepts them broadly but omits
# them from per-command help, so they are not in the dumps.
HARDCODED_COMMANDS = [
    (["dbusers", "list"], ["--space"]),
    (["dbusers", "create"], ["--space", "--databaseuser", "--file-path"]),
    (["dbusers", "update"], ["--space", "--databaseuser", "--file-path"]),
    (["dbusers", "delete"], ["--space", "--databaseuser", "--force"]),
    (["dbusers", "password", "reset"], ["--space", "--databaseuser"]),
    (
        ["objects", "local-tables", "create"],
        ["--space", "--file-path", "--no-deploy"],
    ),
    (["config", "secrets", "check"], []),
    (["config", "host", "show"], []),
]


def _help_dump_dir():
    """Locate the DataphereCLI help dumps, which live in a sibling repo."""
    candidates = [
        Path(__file__).resolve().parents[2] / "DataphereCLI" / "tools" / "cli-help",
        Path(__file__).resolve().parents[3] / "DataphereCLI" / "tools" / "cli-help",
    ]
    override = os.getenv("DATASPHERE_CLI_HELP_DIR")
    if override:
        candidates.insert(0, Path(override))
    return next((p for p in candidates if p.is_dir()), None)


def _read_help(directory: Path, parts: list):
    """Return the help text for a command path, or None if there is no dump.

    Leaf commands have their own file (`leaf__a__b.txt` or `a__b.txt`). Where
    they do not, the parent's file lists them under `Commands:`.
    """
    joined = "__".join(parts)
    for name in (f"leaf__{joined}.txt", f"{joined}.txt"):
        path = directory / name
        if path.is_file():
            return path.read_text(encoding="utf-8-sig")

    # Fall back to the parent, which enumerates its subcommands.
    if len(parts) > 1:
        parent = "__".join(parts[:-1])
        for name in (f"{parent}.txt", f"leaf__{parent}.txt"):
            path = directory / name
            if path.is_file():
                text = path.read_text(encoding="utf-8-sig")
                if parts[-1] in text:
                    return text
    return None


@pytest.mark.unit
@pytest.mark.parametrize(
    "parts,flags", HARDCODED_COMMANDS, ids=lambda v: " ".join(v) if isinstance(v, list) else v
)
def test_hardcoded_commands_exist_in_cli_help(parts, flags):
    """Guards against the `objects create` vs `objects local-tables create` class
    of bug: a command or flag that does not exist, failing with the CLI's
    generic error message."""
    directory = _help_dump_dir()
    if directory is None:
        pytest.skip(
            "DataphereCLI help dumps not found — set DATASPHERE_CLI_HELP_DIR to "
            "tools/cli-help to enable command verification"
        )

    help_text = _read_help(directory, parts)
    assert help_text is not None, (
        f"`datasphere {' '.join(parts)}` has no counterpart in the CLI help dumps"
    )

    for flag in flags:
        assert flag in help_text, (
            f"`{flag}` is not documented for `datasphere {' '.join(parts)}`"
        )


@pytest.mark.unit
def test_default_object_types_are_valid():
    assert set(DEFAULT_OBJECT_TYPES) <= set(CLI_OBJECT_TYPES)


@pytest.mark.unit
def test_every_object_type_declares_a_list_subcommand():
    """list_repository_objects runs `objects <type> list` for each type, so a
    type that does not exist — or cannot list — would fail at runtime.

    Only `local-tables` and `views` have per-leaf dumps; the other types are
    verified through their parent file, which enumerates the subcommands.
    """
    directory = _help_dump_dir()
    if directory is None:
        pytest.skip("DataphereCLI help dumps not found")

    missing = []
    for object_type in CLI_OBJECT_TYPES:
        parent = directory / f"objects__{object_type}.txt"
        if not parent.is_file():
            missing.append(f"{object_type} (no help dump)")
            continue
        text = parent.read_text(encoding="utf-8-sig")
        commands = text.split("Commands:", 1)[-1]
        if not any(line.strip().startswith("list") for line in commands.splitlines()):
            missing.append(f"{object_type} (no list subcommand)")

    assert not missing, f"`objects <type> list` unavailable for: {missing}"


@pytest.mark.unit
@pytest.mark.parametrize("object_type", ["local-tables", "views"])
def test_object_list_flags_where_leaf_dumps_exist(object_type):
    """The flags list_repository_objects passes, checked against the two types
    that do have a full leaf dump."""
    directory = _help_dump_dir()
    if directory is None:
        pytest.skip("DataphereCLI help dumps not found")

    help_text = _read_help(directory, ["objects", object_type, "list"])
    assert help_text is not None

    for flag in ("--space", "--select", "--top", "--skip", "--technical-names", "--filter"):
        assert flag in help_text, f"`{flag}` not documented for `objects {object_type} list`"
