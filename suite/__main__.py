"""Mechadomo agent-first CLI entrypoint (`./setup.sh`)."""

from __future__ import annotations

import argparse
import functools
import json
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NoReturn

from suite.agent_mode import (
    EXIT_ERROR,
    EXIT_INVALID_ANSWERS,
    EXIT_NEEDS_INPUT,
    EXIT_OK,
    AgentAnswersError,
    SetupError,
    build_agent_image,
    emit_agent_result,
    get_answers_schema,
    load_agent_answers,
    run_agent_install,
    run_agent_secrets,
    run_agent_users,
)
from suite.backup import get_backup_status, run_backup, run_restore
from suite.catalog import build_catalog_report, load_catalog
from suite.customize import (
    apply_app_config,
    dry_run_csv_parser,
    inspect_csv_structure,
    scaffold_custom_parser,
    validate_custom_hooks,
)
from suite.deploy_config import (
    DeployConfigError,
    build_deploy_commands,
    deploy_config_path,
    init_deploy_config,
    run_deploy,
    save_deploy_config,
)
from suite.dev_tools import (
    run_dev_server,
    run_push_setup,
    run_share_setup,
    run_suite_tests,
    run_ui_lab,
    run_wake_setup,
)
from suite.doctor import run_doctor
from suite.feedback import (
    VALID_STATUSES,
    download_feedback_attachments,
    list_feedback,
    resolve_feedback,
)
from suite.memory_migrate import run_memory_migrate
from suite.process_ctl import (
    logs_app,
    reload_apps,
    remove_apps,
    restart_apps,
    start_apps,
    status_apps,
    stop_apps,
)
from suite.scaffold import scaffold_app
from suite.secret_vault import (
    VaultError,
    get_vault_status,
    run_secret_vault,
    start_detached_vault,
)
from suite.update import run_update

_SUBCOMMANDS = frozenset(
    {
        "catalog",
        "schema",
        "install",
        "secrets",
        "doctor",
        "users",
        "start",
        "stop",
        "restart",
        "reload",
        "status",
        "logs",
        "remove",
        "build-image",
        "backup",
        "restore",
        "update",
        "customize",
        "feedback",
        "scaffold",
        "test",
        "dev",
        "ui-lab",
        "wake-setup",
        "push-setup",
        "share-setup",
        "deploy",
        "memory-migrate",
    }
)

_GLOBAL_FLAGS = frozenset({"--agent", "--json"})
_INSTALL_BOOL_FLAGS = frozenset(
    {"--agent", "--json", "--dry-run", "--skip-image-build", "--no-browser"}
)
_INSTALL_VALUE_FLAGS = frozenset({"--answers", "--port"})

_DEFAULT_NESTED_ACTIONS: dict[str, tuple[str, frozenset[str], frozenset[str]]] = {
    "secrets": (
        "run",
        frozenset({"run", "start", "status"}),
        frozenset({"--app", "--port"}),
    ),
    "feedback": (
        "list",
        frozenset({"list", "resolve", "download"}),
        frozenset({"--app", "--status", "--category", "--trigger", "--limit"}),
    ),
    "deploy": (
        "show",
        frozenset({"show", "init", "set", "run"}),
        frozenset(),
    ),
}


class _CLIUsageError(Exception):
    """Raised by the CLI parser on invalid subcommands, flags, or arguments."""

    def __init__(self, message: str, *, usage: str = "") -> None:
        super().__init__(message)
        self.usage = usage


class _JSONArgumentParser(argparse.ArgumentParser):
    """ArgumentParser subclass that raises `_CLIUsageError` instead of exiting directly."""

    def error(self, message: str) -> NoReturn:
        raise _CLIUsageError(message, usage=self.format_usage().strip())


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _stdin_is_tty() -> bool:
    stream = sys.stdin
    if stream is None:
        return False
    try:
        return bool(stream.isatty())
    except (AttributeError, OSError, ValueError):
        return False


def _argv_wants_json(argv: Sequence[str]) -> bool:
    for tok in argv:
        if tok == "--":
            break
        if tok == "--json":
            return True
    return False


def _normalize_app_list(raw_apps: Sequence[str] | None) -> list[str] | None:
    if raw_apps is None:
        return None
    out: list[str] = []
    for item in raw_apps:
        for part in str(item).split(","):
            norm = part.strip()
            if norm and norm not in out:
                out.append(norm)
    return out


def _normalize_email_list(
    flag_emails: Sequence[str] | None,
    positional_emails: Sequence[str] | None,
) -> list[str]:
    combined: list[str] = []
    for bucket in (flag_emails or (), positional_emails or ()):
        for item in bucket:
            for part in str(item).split(","):
                norm = part.strip()
                if norm and norm not in combined:
                    combined.append(norm)
    return combined


def _validate_port(port: int | None) -> int | None:
    if port is None:
        return None
    if not (0 <= port <= 65535):
        raise ValueError(f"Invalid port: {port!r} (expected 0 or 1-65535).")
    return port


def _insert_default_nested_action(tokens: list[str], cmd_idx: int) -> list[str]:
    cmd = tokens[cmd_idx]
    spec = _DEFAULT_NESTED_ACTIONS.get(cmd)
    if spec is None:
        return tokens
    default_action, _valid_actions, value_flags = spec
    seen_action_specific_flag = False

    i = cmd_idx + 1
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--":
            break
        if tok in {"-h", "--help"}:
            if not seen_action_specific_flag:
                return tokens
            return [*tokens[: cmd_idx + 1], default_action, *tokens[cmd_idx + 1 :]]
        if tok in value_flags:
            seen_action_specific_flag = True
            i += 2
            continue
        if any(tok.startswith(f"{flag}=") for flag in value_flags):
            seen_action_specific_flag = True
            i += 1
            continue
        if tok.startswith("-"):
            if tok not in _GLOBAL_FLAGS:
                seen_action_specific_flag = True
            i += 1
            continue
        # First positional token: either a valid nested action or an invalid choice for argparse.
        return tokens

    return [*tokens[: cmd_idx + 1], default_action, *tokens[cmd_idx + 1 :]]


def _normalize_argv(raw_argv: Sequence[str]) -> list[str]:
    """Normalize legacy top-level invocations and optional nested defaults for argparse."""
    tokens = list(raw_argv)
    if not tokens:
        return ["install"]

    i = 0
    seen_install_only_flag = False
    has_unknown_flag = False
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--":
            break
        if tok in {"-h", "--help"}:
            if seen_install_only_flag and not has_unknown_flag:
                return ["install", *tokens]
            return tokens
        if tok in _INSTALL_VALUE_FLAGS:
            seen_install_only_flag = True
            i += 2
            continue
        if any(tok.startswith(f"{flag}=") for flag in _INSTALL_VALUE_FLAGS):
            seen_install_only_flag = True
            i += 1
            continue
        if tok in _INSTALL_BOOL_FLAGS:
            if tok not in _GLOBAL_FLAGS:
                seen_install_only_flag = True
            i += 1
            continue
        if tok.startswith("-"):
            has_unknown_flag = True
            i += 1
            continue
        # First positional token encountered
        if tok in _SUBCOMMANDS:
            return _insert_default_nested_action(tokens, i)
        # Unknown positional command -> let top-level argparse report invalid subcommand
        return tokens

    if has_unknown_flag:
        return tokens
    return ["install", *tokens]


def _make_json_parent() -> _JSONArgumentParser:
    parent = _JSONArgumentParser(add_help=False)
    parent.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Emit structured JSON output.",
    )
    return parent


def _make_app_parent(*, required: bool = False) -> _JSONArgumentParser:
    parent = _JSONArgumentParser(add_help=False)
    parent.add_argument(
        "--app",
        action="append",
        dest="apps",
        default=None,
        required=required,
        metavar="APP",
        help="Target app key (repeatable).",
    )
    return parent


def _build_parser() -> _JSONArgumentParser:
    json_parent = _make_json_parent()
    app_parent = _make_app_parent(required=False)

    parser = _JSONArgumentParser(
        prog="./setup.sh",
        description=(
            "Mechadomo unified installer, process manager, diagnostics, "
            "customization, and backup CLI."
        ),
    )
    parser.add_argument(
        "--agent",
        action="store_true",
        default=False,
        help="Non-interactive agent mode (legacy prefix compatible with subcommands).",
    )
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        default=False,
        help="Emit structured JSON output.",
    )

    subparsers = parser.add_subparsers(dest="command", metavar="command", required=True)

    # catalog
    p_catalog = subparsers.add_parser(
        "catalog",
        parents=[json_parent],
        help="List bundled apps, ports, bridges, and runtime readiness.",
    )
    p_catalog.add_argument(
        "--check-runtime",
        action="store_true",
        default=False,
        help="Probe live local /healthz endpoints for each app.",
    )

    # schema
    subparsers.add_parser(
        "schema",
        parents=[json_parent],
        help="Print the machine-readable schema for non-secret .setup/answers.json.",
    )

    # install
    p_install = subparsers.add_parser(
        "install",
        parents=[json_parent],
        help="Install or update Mechadomo apps (default when no subcommand is given).",
    )
    p_install.add_argument(
        "--agent",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Non-interactive agent mode.",
    )
    p_install.add_argument(
        "--answers",
        type=Path,
        default=None,
        help="Path to non-secret answers JSON file.",
    )
    p_install.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Compute full install plan without mutating disk or executing host commands.",
    )
    p_install.add_argument(
        "--skip-image-build",
        action="store_true",
        default=False,
        help="Skip building the shared sandbox Docker image during install.",
    )
    p_install.add_argument(
        "--port",
        type=int,
        default=None,
        help="Explicit loopback port for the one-shot browser secret vault (0 = ephemeral).",
    )
    p_install.add_argument(
        "--no-browser",
        action="store_true",
        default=False,
        help="Do not auto-open the localhost browser secret vault.",
    )

    # secrets [run|start|status]
    p_secrets = subparsers.add_parser(
        "secrets",
        parents=[json_parent],
        help="Manage the one-shot localhost browser secret vault (default action: run).",
        description=(
            "Manage the one-shot localhost browser secret vault. "
            "Defaults to `run` when no action is specified."
        ),
    )
    secrets_sub = p_secrets.add_subparsers(dest="secrets_action", metavar="action", required=True)

    def _add_vault_flags(target: _JSONArgumentParser, *, port_default: int | None) -> None:
        target.add_argument(
            "--port",
            type=int,
            default=port_default,
            help="Explicit loopback port for the secret vault (0 = ephemeral).",
        )
        target.add_argument(
            "--no-browser",
            action="store_true",
            default=False,
            help="Do not auto-open the localhost browser vault.",
        )
        target.add_argument(
            "--include-tiingo",
            action="store_true",
            default=False,
            help="Include optional Tiingo API token field in vault.",
        )
        target.add_argument(
            "--include-youtube",
            action="store_true",
            default=False,
            help="Include optional YouTube Data API v3 key field in vault.",
        )
        target.add_argument(
            "--include-tmdb",
            action="store_true",
            default=False,
            help="Include optional TMDB API key field in vault.",
        )
        target.add_argument(
            "--include-google-places",
            action="store_true",
            default=False,
            help="Include optional Google Places API (New) key field in vault.",
        )
        target.add_argument(
            "--include-sentry",
            action="store_true",
            default=False,
            help="Include optional Sentry DSN fields in vault.",
        )
        target.add_argument(
            "--optional-only",
            action="store_true",
            default=False,
            help="Only prompt for requested optional secret(s) without re-entering Gemini API key or Google OAuth Client ID.",
        )

    p_secrets_run = secrets_sub.add_parser(
        "run",
        parents=[json_parent, app_parent],
        help="Run the interactive blocking one-shot browser vault until submission.",
    )
    _add_vault_flags(p_secrets_run, port_default=None)

    p_secrets_start = secrets_sub.add_parser(
        "start",
        parents=[json_parent, app_parent],
        help="Start a detached one-shot browser vault process and return its URL/PID immediately.",
    )
    _add_vault_flags(p_secrets_start, port_default=0)

    secrets_sub.add_parser(
        "status",
        parents=[json_parent],
        help="Return secret-free lifecycle status of the detached browser vault.",
    )

    # doctor
    p_doctor = subparsers.add_parser(
        "doctor",
        parents=[json_parent, app_parent],
        help="Run read-only, secret-free suite diagnostics.",
    )
    p_doctor.add_argument(
        "--no-runtime",
        action="store_true",
        default=False,
        help="Skip live HTTP /healthz and systemd runtime probes.",
    )

    # users <list|add|remove|promote|demote>
    p_users = subparsers.add_parser(
        "users",
        parents=[json_parent],
        help="List or update allowlisted admins and members across apps.",
    )
    users_sub = p_users.add_subparsers(dest="users_action", metavar="action", required=True)

    users_sub.add_parser(
        "list",
        parents=[json_parent, app_parent],
        help="List configured admins and members.",
    )
    for action_name, help_text in (
        ("add", "Add or update user email(s) in app allowlists."),
        ("remove", "Remove user email(s) from app allowlists."),
        ("promote", "Promote user email(s) to admin."),
        ("demote", "Demote admin email(s) to member."),
    ):
        p_uact = users_sub.add_parser(
            action_name,
            parents=[json_parent, app_parent],
            help=help_text,
        )
        p_uact.add_argument(
            "--email",
            action="append",
            dest="email_flags",
            default=None,
            metavar="EMAIL",
            help="User email address (repeatable).",
        )
        p_uact.add_argument(
            "--role",
            default="member",
            choices=("admin", "member"),
            help="User role for `users add` (default: member).",
        )
        p_uact.add_argument(
            "emails",
            nargs="*",
            help="User email address(es).",
        )

    # Process lifecycle commands: start, stop, restart, reload, status
    subparsers.add_parser(
        "start",
        parents=[json_parent, app_parent],
        help="Start selected (or all configured) Toolbox apps.",
    )
    subparsers.add_parser(
        "stop",
        parents=[json_parent, app_parent],
        help="Stop selected (or all configured) Toolbox apps.",
    )
    subparsers.add_parser(
        "restart",
        parents=[json_parent, app_parent],
        help="Restart selected (or all configured) Toolbox apps.",
    )
    p_reload = subparsers.add_parser(
        "reload",
        parents=[json_parent, app_parent],
        help="Validate custom hooks, restart apps, and wait for /healthz.",
    )
    p_reload.add_argument(
        "--health-timeout",
        type=float,
        default=5.0,
        help="Seconds to poll /healthz after restart (default: 5.0).",
    )
    subparsers.add_parser(
        "status",
        parents=[json_parent, app_parent],
        help="Show runtime scope, PID/service state, and /healthz status for apps.",
    )

    # logs <app>
    p_logs = subparsers.add_parser(
        "logs",
        parents=[json_parent],
        help="Show recent log lines for one Toolbox app.",
    )
    p_logs.add_argument("app", help="App key to inspect logs for.")
    p_logs.add_argument(
        "--lines",
        "-n",
        type=int,
        default=80,
        help="Number of recent log lines to return (default: 80).",
    )

    # remove --app <key> [--delete-data]
    p_remove = subparsers.add_parser(
        "remove",
        parents=[json_parent, _make_app_parent(required=True)],
        help="Stop, disable, unlink allowlists/bridges, and remove app configuration.",
    )
    p_remove.add_argument(
        "--delete-data",
        action="store_true",
        default=False,
        help="Also delete SQLite database files (preserved by default).",
    )

    # build-image
    subparsers.add_parser(
        "build-image",
        parents=[json_parent],
        help="Build the shared sandbox Docker image matching host UID/GID.",
    )

    # backup [run|status]
    p_backup = subparsers.add_parser(
        "backup",
        parents=[json_parent, app_parent],
        help="Run a WAL-safe backup or inspect backup status.",
    )
    p_backup.add_argument(
        "backup_action",
        nargs="?",
        choices=("run", "status"),
        default="run",
        help="Backup action: run (default) or status.",
    )
    p_backup.add_argument("--backend", default=None, help="Backup backend: local, gcs, rsync, rclone.")
    p_backup.add_argument("--target", default=None, help="Backup destination URI or path.")
    p_backup.add_argument("--encrypt", default=None, help="Backup encryption mode: none or age.")
    p_backup.add_argument("--age-recipient", default=None, help="age public recipient key (age1...).")
    p_backup.add_argument("--gcloud-account", default=None, help="Explicit gcloud account for GCS.")
    p_backup.add_argument(
        "--if-changed",
        action="store_true",
        default=False,
        help="Skip upload when content digest matches the last backup.",
    )
    p_backup.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="Force backup upload even if --if-changed is set.",
    )
    p_backup.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Stage and verify snapshots locally without uploading.",
    )

    # restore [snapshot]
    p_restore = subparsers.add_parser(
        "restore",
        parents=[json_parent, app_parent],
        help="Verify and restore a WAL-safe Toolbox backup snapshot.",
    )
    p_restore.add_argument(
        "snapshot",
        nargs="?",
        default=None,
        help="Backup snapshot path or URI (or use --from).",
    )
    p_restore.add_argument(
        "--from",
        dest="restore_from",
        default=None,
        help="Backup source URI or local path.",
    )
    p_restore.add_argument("--backend", default=None, help="Restore backend: local, gcs, rsync, rclone.")
    p_restore.add_argument("--target", default=None, help="Optional backup root/base URI or path.")
    p_restore.add_argument("--age-identity", default=None, help="Path to age private identity key.")
    p_restore.add_argument("--gcloud-account", default=None, help="Explicit gcloud account for GCS.")
    p_restore.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Verify checksums and SQLite integrity without mutating live files.",
    )
    p_restore.add_argument(
        "--restore-overlay",
        action="store_true",
        default=False,
        help="Also restore .setup/{answers,backup,deploy}.json, catalog.local.json, and allowlists from overlay.",
    )

    # update
    p_update = subparsers.add_parser(
        "update",
        parents=[json_parent, app_parent],
        help="Backup, fast-forward pull, refresh dependencies, validate hooks, and restart active services.",
    )
    p_update.add_argument("--skip-pull", action="store_true", default=False, help="Skip git pull.")
    p_update.add_argument(
        "--skip-backup",
        action="store_true",
        default=False,
        help="Skip pre-update backup/snapshot.",
    )
    p_update.add_argument(
        "--no-restart",
        action="store_true",
        default=False,
        help="Do not restart active systemd units after updating.",
    )

    # customize <inspect-csv|test-hooks|dry-run|scaffold|apply-config>
    p_customize = subparsers.add_parser(
        "customize",
        parents=[json_parent],
        help="Privacy-safe CSV inspection, parser scaffolding/dry-run, hook validation, and config apply.",
    )
    cust_sub = p_customize.add_subparsers(dest="customize_action", metavar="action", required=True)

    p_csv = cust_sub.add_parser(
        "inspect-csv",
        parents=[json_parent],
        help="Inspect CSV structure locally without printing private rows or values.",
    )
    p_csv.add_argument("csv_path", type=Path, help="Path to CSV file to inspect.")
    p_csv.add_argument(
        "--max-rows",
        type=int,
        default=500,
        help="Maximum data rows to sample for structural detection (default: 500).",
    )

    cust_sub.add_parser(
        "test-hooks",
        parents=[json_parent, app_parent],
        help="Validate custom parser/hook modules under apps/*/data/.",
    )

    p_dry = cust_sub.add_parser(
        "dry-run",
        parents=[json_parent],
        help="Run an app's real CSV parser in its .venv and return privacy-safe aggregate stats only.",
    )
    p_dry.add_argument("--app", dest="app_key", default=None, help="Target app key (spending, portfolio, giving).")
    p_dry.add_argument(
        "target",
        nargs="+",
        help="Either `<csv_path>` (with --app) or `<app> <csv_path>`.",
    )

    p_c_scaf = cust_sub.add_parser(
        "scaffold",
        parents=[json_parent],
        help="Generate a schema-compliant data/custom_*.py parser stub tailored to an inspected CSV.",
    )
    p_c_scaf.add_argument("--app", dest="app_key", default=None, help="Target app key (spending, portfolio, giving).")
    p_c_scaf.add_argument("--name", dest="parser_name", default=None, help="Optional custom parser identifier.")
    p_c_scaf.add_argument("--write", action="store_true", default=False, help="Write the generated stub to disk.")
    p_c_scaf.add_argument(
        "--overwrite",
        action="store_true",
        default=False,
        help="Overwrite an existing custom hook file when --write is set.",
    )
    p_c_scaf.add_argument(
        "target",
        nargs="+",
        help="Either `<csv_path>` (with --app) or `<app> <csv_path>`.",
    )

    p_apply = cust_sub.add_parser(
        "apply-config",
        parents=[json_parent],
        help="Apply structured non-secret JSON config via the app's own WAL-safe db.py.",
    )
    p_apply.add_argument(
        "--app",
        dest="app_key",
        default=None,
        help="Target app key (spending, health, habits, giving).",
    )
    p_apply.add_argument("--email", dest="user_email", default=None, help="Target user email.")
    p_apply.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Validate config JSON without modifying the SQLite database.",
    )
    p_apply.add_argument(
        "target",
        nargs="+",
        help="Either `<config_path>` (with --app) or `<app> <config_path>`.",
    )

    # scaffold <key> --name "..."
    p_scaffold = subparsers.add_parser(
        "scaffold",
        parents=[json_parent],
        help="Scaffold a new toolbox_core-backed app (advisor|studio|minimal) and register it in catalog.local.json.",
    )
    p_scaffold.add_argument("key", help="Lowercase app key slug (e.g. notes, meals).")
    p_scaffold.add_argument("--name", required=True, help="Human display name for the app.")
    p_scaffold.add_argument("--tagline", default="", help="Short description/tagline for the app.")
    p_scaffold.add_argument("--category", default="personal", help="Catalog category (default: personal).")
    p_scaffold.add_argument(
        "--template",
        choices=("advisor", "studio", "minimal"),
        default="advisor",
        help="Starter app template: advisor (AI Advisor + Autofill + PWA, default), studio (3-pane workbench), or minimal.",
    )
    p_scaffold.add_argument("--port", type=int, default=None, help="Explicit loopback port (default: next >= 8170).")
    p_scaffold.add_argument("--accent-light", default=None, help="Light-mode jewel accent hex (#RRGGBB).")
    p_scaffold.add_argument("--accent-dark", default=None, help="Dark-mode jewel accent hex (#RRGGBB).")
    p_scaffold.add_argument("--accent-name", default=None, help="Display name for the jewel accent.")
    p_scaffold.add_argument(
        "--tracked",
        action="store_true",
        default=False,
        help="Scaffold under tracked apps/<key>/ instead of gitignored apps-local/<key>/.",
    )
    p_scaffold.add_argument(
        "--no-register",
        action="store_true",
        default=False,
        help="Do not register the scaffolded app in catalog.local.json.",
    )

    # test [--app ...] [--skip-root] [--skip-core] [--strict]
    p_test = subparsers.add_parser(
        "test",
        parents=[json_parent, app_parent],
        help="Run ruff, ty, node --check, oxlint, tsc, and pytest across root, toolbox-core, and selected/all apps.",
    )
    p_test.add_argument(
        "--skip-root",
        action="store_true",
        default=False,
        help="Skip root suite/portal tests and linters.",
    )
    p_test.add_argument(
        "--skip-core",
        action="store_true",
        default=False,
        help="Skip packages/toolbox-core checks.",
    )
    p_test.add_argument(
        "--strict",
        action="store_true",
        default=False,
        help="Fail if required linters/typecheckers (ruff, ty, node, oxlint, tsc) are unavailable.",
    )

    # dev <app> [--port N] [--ephemeral|--no-ephemeral] [--email ...] [--sample [SCENARIO]] [--dry-run]
    p_dev = subparsers.add_parser(
        "dev",
        parents=[json_parent],
        help="Launch an app locally with dev-bypass auth and an isolated ephemeral data dir.",
    )
    p_dev.add_argument("app", help="Catalog app key to launch.")
    p_dev.add_argument("--port", type=int, default=None, help="Loopback port (default: free ephemeral port).")
    p_dev.add_argument(
        "--ephemeral",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Use a temporary data/ directory instead of prod data/ (default: --ephemeral).",
    )
    p_dev.add_argument(
        "--email",
        default="dev@example.com",
        help="Dev-bypass email address (default: dev@example.com).",
    )
    p_dev.add_argument(
        "--sample",
        nargs="?",
        const="default",
        default=None,
        metavar="SCENARIO",
        help="Auto-enter Sample Workspace on first browser load (default scenario, or e.g. rich/empty).",
    )
    p_dev.add_argument(
        "--sample-role",
        choices=("member", "admin"),
        default="member",
        help="Simulated role when --sample is enabled (default: member).",
    )
    p_dev.add_argument(
        "--bootstrap-venv",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Auto-create/install apps/<dir>/.venv when missing (default: --bootstrap-venv).",
    )
    p_dev.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Return launch config without starting the server process.",
    )

    # ui-lab [--port 8299] [--no-browser] [--dry-run]
    p_uilab = subparsers.add_parser(
        "ui-lab",
        parents=[json_parent],
        help="Launch the live /_toolbox/lab UI Component Showcase on 127.0.0.1.",
    )
    p_uilab.add_argument(
        "--port",
        type=int,
        default=8299,
        help="Loopback port for /_toolbox/lab (default: 8299).",
    )
    p_uilab.add_argument(
        "--no-browser",
        action="store_true",
        default=False,
        help="Do not auto-open /_toolbox/lab in a browser.",
    )
    p_uilab.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Return launch config without starting uvicorn.",
    )

    # wake-setup [--write-sync-env PATH] [--dry-run]
    p_wake = subparsers.add_parser(
        "wake-setup",
        parents=[json_parent],
        help="Generate a 0600 Wake sync env file and merged APP_ROUTES / gcloud / Worker commands.",
    )
    p_wake.add_argument(
        "--write-sync-env",
        type=Path,
        default=None,
        help="Target 0600 env file for WAKE_HUB_URL + SYNC_TOKEN (default: .setup/wake-sync.env).",
    )
    p_wake.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Compute APP_ROUTES and commands without writing files.",
    )

    # push-setup [--write-env PATH] [--app APP | --all] [--dry-run]
    p_push = subparsers.add_parser(
        "push-setup",
        parents=[json_parent],
        help="Generate RFC 8292 VAPID keys + PUSH_API_TOKEN into a 0600 file and Worker setup commands.",
    )
    p_push.add_argument(
        "--write-env",
        type=Path,
        default=None,
        help="Target 0600 env file for VAPID_* + PUSH_API_TOKEN (default: .setup/push-secrets.env).",
    )
    p_push.add_argument(
        "--app",
        dest="app_key",
        default=None,
        help="Single app key for push env hint (default: all push-enabled catalog apps).",
    )
    p_push.add_argument(
        "--all",
        dest="all_apps",
        action="store_true",
        default=False,
        help="Emit push env hints for all catalog apps declaring PUSH_API_TOKEN (default when --app is omitted).",
    )
    p_push.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Compute APP_ROUTES and commands without writing files.",
    )

    # share-setup [--write-env PATH] [--app APP | --all] [--host HOST] [--apply-apps] [--dry-run]
    p_share = subparsers.add_parser(
        "share-setup",
        parents=[json_parent],
        help="Generate SHARE_API_TOKEN into a 0600 file and emit Worker/app public sharing commands.",
    )
    p_share.add_argument(
        "--write-env",
        type=Path,
        default=None,
        help="Target 0600 env file for SHARE_API_TOKEN (default: .setup/share-secrets.env).",
    )
    p_share.add_argument(
        "--app",
        dest="app_key",
        default=None,
        help="Single app key (or comma-separated list) for share setup (default: all share-enabled catalog apps).",
    )
    p_share.add_argument(
        "--all",
        dest="all_apps",
        action="store_true",
        default=False,
        help="Target all catalog apps declaring SHARE_API_TOKEN (default when --app is omitted).",
    )
    p_share.add_argument(
        "--host",
        dest="share_host",
        default=None,
        help="Public share hostname (default: public.<base_domain>).",
    )
    p_share.add_argument(
        "--apply-apps",
        action="store_true",
        default=False,
        help="Write SHARE_API_TOKEN (and non-default SHARE_PUBLIC_ORIGIN) directly into target apps' existing .env files.",
    )
    p_share.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Compute share host and commands without writing files.",
    )

    # memory-migrate [--source learn|language|all] [--dry-run]
    p_mem = subparsers.add_parser(
        "memory-migrate",
        parents=[json_parent],
        help="Idempotently migrate legacy Learn and Language Lab flashcards & FSRS state into Memory.",
    )
    p_mem.add_argument(
        "--source",
        choices=("learn", "language", "all"),
        default="all",
        help="Source app(s) to migrate from (default: all).",
    )
    p_mem.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Inspect source databases and report planned counts without writing to memory.db.",
    )

    # deploy [show|init|set|run]
    p_deploy = subparsers.add_parser(
        "deploy",
        parents=[json_parent],
        help="Inspect, configure, or run Cloud Run (portal/) and Cloudflare Worker (worker/) deploys.",
        description=(
            "Manage non-secret cloud deployment coordinates in .setup/deploy.json, generate "
            "exact Cloud Run / Cloudflare Worker / Tunnel commands, or run Cloud Run / Worker "
            "deploys directly via `deploy run`. Defaults to `show` when no action is specified."
        ),
    )
    deploy_sub = p_deploy.add_subparsers(dest="deploy_action", metavar="action", required=True)

    p_deploy_show = deploy_sub.add_parser(
        "show",
        parents=[json_parent],
        help="Show discovered deployment coordinates, missing fields, and ready-to-paste deploy commands.",
    )
    p_deploy_show.add_argument(
        "--no-gce-metadata",
        action="store_true",
        default=False,
        help="Skip probing GCE instance metadata server.",
    )

    p_deploy_init = deploy_sub.add_parser(
        "init",
        parents=[json_parent],
        help="Auto-discover host/GCE/ops values and write .setup/deploy.json without overwriting existing entries.",
    )
    p_deploy_init.add_argument(
        "--no-gce-metadata",
        action="store_true",
        default=False,
        help="Skip probing GCE instance metadata server.",
    )

    p_deploy_set = deploy_sub.add_parser(
        "set",
        parents=[json_parent],
        help="Set or clear validated non-secret deployment coordinates in .setup/deploy.json.",
    )
    p_deploy_set.add_argument("--gcp-project", default=None, help="GCP project ID.")
    p_deploy_set.add_argument("--cloud-run-service", default=None, help="Cloud Run Wake Portal service name.")
    p_deploy_set.add_argument("--cloud-run-region", default=None, help="Cloud Run region (e.g. us-central1).")
    p_deploy_set.add_argument("--gcs-bucket", default=None, help="Wake Portal GCS config bucket name.")
    p_deploy_set.add_argument("--gce-vm-name", default=None, help="GCE VM instance name.")
    p_deploy_set.add_argument("--gce-zone", default=None, help="GCE VM zone (e.g. us-central1-a).")
    p_deploy_set.add_argument(
        "--sync-token-secret",
        default=None,
        help="Secret Manager secret name for SYNC_TOKEN (resource name only, never value).",
    )
    p_deploy_set.add_argument(
        "--app-secret",
        default=None,
        help="Secret Manager secret name for APP_SECRET_KEY (resource name only, never value).",
    )
    p_deploy_set.add_argument("--worker-name", default=None, help="Cloudflare Worker name.")
    p_deploy_set.add_argument("--cloudflare-zone", default=None, help="Cloudflare DNS zone / base domain.")
    p_deploy_set.add_argument("--wake-url", default=None, help="Wake Portal HTTPS URL.")
    p_deploy_set.add_argument("--push-kv-id", default=None, help="Cloudflare Workers KV namespace ID for Web Push.")
    p_deploy_set.add_argument("--share-host", default=None, help="Public item share hostname (e.g. public.example.com).")
    p_deploy_set.add_argument("--share-kv-id", default=None, help="Optional dedicated Cloudflare KV namespace ID for public shares.")
    p_deploy_set.add_argument("--vapid-subject", default=None, help="VAPID contact URI (mailto:... or https://...).")
    p_deploy_set.add_argument("--tunnel-id", default=None, help="Cloudflare Tunnel UUID.")
    p_deploy_set.add_argument("--notes", default=None, help="Freeform non-secret operational notes.")
    p_deploy_set.add_argument(
        "--clear",
        action="append",
        dest="clear_keys",
        default=None,
        metavar="FIELD",
        help="Remove a field from .setup/deploy.json (repeatable).",
    )

    p_deploy_run = deploy_sub.add_parser(
        "run",
        parents=[json_parent],
        help="Run pre-deploy tests and deploy Cloud Run (portal/) and/or Cloudflare Worker (worker/).",
    )
    p_deploy_run.add_argument(
        "--portal",
        action="store_true",
        default=False,
        help="Deploy Cloud Run Wake Portal (portal/).",
    )
    p_deploy_run.add_argument(
        "--worker",
        action="store_true",
        default=False,
        help="Deploy Cloudflare Worker (worker/) with the complete merged APP_ROUTES map.",
    )
    p_deploy_run.add_argument(
        "--all",
        dest="deploy_all",
        action="store_true",
        default=False,
        help="Deploy both Cloud Run (portal/) and Cloudflare Worker (worker/).",
    )
    p_deploy_run.add_argument(
        "--skip-tests",
        action="store_true",
        default=False,
        help="Skip pre-deploy portal/worker automated test suites.",
    )
    p_deploy_run.add_argument(
        "--skip-health",
        action="store_true",
        default=False,
        help="Skip post-deploy /api/health probe for Cloud Run.",
    )
    p_deploy_run.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Validate coordinates and show planned commands without running tests or deploying.",
    )
    p_deploy_run.add_argument(
        "--no-gce-metadata",
        action="store_true",
        default=False,
        help="Skip probing GCE instance metadata server.",
    )

    # feedback [list|resolve]
    p_feedback = subparsers.add_parser(
        "feedback",
        parents=[json_parent],
        help="List or resolve PII-scrubbed agent/user improvement feedback (default action: list).",
        description=(
            "Inspect or resolve PII-scrubbed improvement feedback. "
            "Defaults to `list` when no action is specified."
        ),
    )
    fb_sub = p_feedback.add_subparsers(dest="feedback_action", metavar="action", required=True)

    p_fb_list = fb_sub.add_parser(
        "list",
        parents=[json_parent],
        help="List feedback items from Wake Hub or local feedback store.",
    )
    p_fb_list.add_argument("--app", default="", help="Filter by app key.")
    p_fb_list.add_argument(
        "--status",
        default="open",
        choices=("open", "new", "triaged", "planned", "done", "wontfix", "all"),
        help="Filter by status (default: open).",
    )
    p_fb_list.add_argument("--category", default="", help="Filter by category.")
    p_fb_list.add_argument("--trigger", default="", help="Filter by trigger.")
    p_fb_list.add_argument("--limit", type=int, default=100, help="Maximum items to return (default: 100).")
    p_fb_list.add_argument(
        "--local",
        action="store_true",
        default=False,
        help="Force reading the local feedback store/outbox instead of Wake Hub.",
    )

    p_fb_resolve = fb_sub.add_parser(
        "resolve",
        parents=[json_parent],
        help="Update a feedback item's status and optional admin notes.",
    )
    p_fb_resolve.add_argument("item_id", help="Feedback item ID (e.g. fb_...).")
    p_fb_resolve.add_argument(
        "--status",
        default="done",
        choices=tuple(sorted(VALID_STATUSES)),
        help="New feedback status (default: done).",
    )
    p_fb_resolve.add_argument(
        "--notes",
        "--admin-notes",
        dest="notes",
        default="",
        help="Optional PII-scrubbed resolution notes.",
    )
    p_fb_resolve.add_argument(
        "--local",
        action="store_true",
        default=False,
        help="Force updating the local feedback store instead of Wake Hub.",
    )

    p_fb_download = fb_sub.add_parser(
        "download",
        parents=[json_parent],
        help="Download screenshot attachments for a feedback item.",
    )
    p_fb_download.add_argument("item_id", help="Feedback item ID (e.g. fb_...).")
    p_fb_download.add_argument(
        "--out-dir",
        default="",
        help="Directory to save screenshots (default: .setup/feedback-attachments/<item_id>).",
    )
    p_fb_download.add_argument(
        "--local",
        action="store_true",
        default=False,
        help="Force reading from the local feedback store instead of Wake Hub.",
    )

    return parser


def _build_error_payload(
    *,
    error_code: str,
    message: str,
    status: str = "error",
    next_actions: Sequence[str] = (),
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": False,
        "status": status,
        "error_code": error_code,
        "message": message,
        "next_actions": list(next_actions),
    }
    if extra:
        for key, value in extra.items():
            if key not in payload:
                payload[key] = value
    return payload


def _infer_error_metadata(message: str) -> tuple[str, list[str]]:
    low = message.lower()
    if "unknown" in low and "app" in low:
        return "unknown_app", ["Run `./setup.sh catalog --json` to list valid app keys."]
    if "no configured apps" in low:
        return "no_configured_apps", [
            "Run `./setup.sh install --agent --answers .setup/answers.json --json` to configure apps first."
        ]
    if "answers file" in low or "unknown field" in low:
        return "invalid_answers", [
            "Run `./setup.sh schema --json` to inspect valid non-secret answers.json fields."
        ]
    if "not found" in low:
        return "not_found", ["Verify that the referenced file path or item ID exists."]
    return "command_error", ["Run `./setup.sh doctor --json` or check command arguments with `--help`."]


def _normalize_payload(
    payload: Mapping[str, Any],
    *,
    exit_code: int,
) -> dict[str, Any]:
    """Ensure every JSON payload has uniform `ok` + `status` keys while preserving all fields."""
    out = dict(payload)

    if "ok" in out:
        ok_val = bool(out["ok"])
    else:
        ok_val = exit_code == EXIT_OK
    out["ok"] = ok_val

    raw_status = out.get("status")
    if isinstance(raw_status, str) and raw_status.strip():
        status_val = raw_status.strip()
    else:
        status_val = "ok" if ok_val else "error"
    out["status"] = status_val

    if not ok_val and status_val == "error":
        message = str(out.get("message") or out.get("error") or "Command failed.")
        out.setdefault("message", message)
        inferred_code, inferred_actions = _infer_error_metadata(message)
        out.setdefault("error_code", inferred_code)
        out.setdefault("next_actions", inferred_actions)

    return out


def _exception_to_error(exc: Exception) -> tuple[int, dict[str, Any]]:
    if isinstance(exc, _CLIUsageError):
        extra = {"usage": exc.usage} if exc.usage else None
        return EXIT_INVALID_ANSWERS, _build_error_payload(
            error_code="invalid_arguments",
            message=str(exc),
            next_actions=[
                "Run `./setup.sh --help` or `./setup.sh <command> --help` to see valid usage."
            ],
            extra=extra,
        )
    if isinstance(exc, AgentAnswersError):
        return exc.exit_code, _build_error_payload(
            error_code="invalid_answers",
            message=str(exc),
            next_actions=["Run `./setup.sh schema --json` to inspect valid non-secret fields."],
        )
    if isinstance(exc, SetupError):
        return exc.exit_code, _build_error_payload(
            error_code="setup_error",
            message=str(exc),
            next_actions=["Run `./setup.sh doctor --json` to inspect environment status."],
        )
    if isinstance(exc, VaultError):
        return EXIT_ERROR, _build_error_payload(
            error_code="vault_error",
            message=str(exc),
            next_actions=["Run `./setup.sh secrets status --json` or start a fresh vault session."],
        )
    if isinstance(exc, KeyError):
        msg = exc.args[0] if (exc.args and isinstance(exc.args[0], str)) else str(exc)
        err_code, actions = _infer_error_metadata(msg)
        if err_code == "command_error":
            err_code = "not_found"
        return EXIT_ERROR, _build_error_payload(
            error_code=err_code,
            message=msg,
            next_actions=actions,
        )
    if isinstance(exc, FileNotFoundError):
        return EXIT_ERROR, _build_error_payload(
            error_code="file_not_found",
            message=str(exc),
            next_actions=["Verify that the specified file path exists and is readable."],
        )
    if isinstance(exc, DeployConfigError):
        return EXIT_INVALID_ANSWERS, _build_error_payload(
            error_code="invalid_deploy_config",
            message=str(exc),
            next_actions=[
                "Run `./setup.sh deploy --help` or `./setup.sh deploy set --help` to see valid non-secret fields."
            ],
        )
    if isinstance(exc, ValueError):
        msg = str(exc)
        err_code, actions = _infer_error_metadata(msg)
        if err_code == "command_error":
            err_code = "invalid_value"
        return EXIT_INVALID_ANSWERS, _build_error_payload(
            error_code=err_code,
            message=msg,
            next_actions=actions,
        )
    if isinstance(exc, subprocess.CalledProcessError):
        raw_out = exc.stderr or exc.stdout or ""
        if isinstance(raw_out, bytes):
            detail = raw_out.decode("utf-8", errors="replace").strip()
        else:
            detail = str(raw_out).strip()
        msg = (
            f"Subprocess failed with exit code {exc.returncode}: {detail[:300]}"
            if detail
            else str(exc)
        )
        code = exc.returncode if isinstance(exc.returncode, int) and exc.returncode > 0 else EXIT_ERROR
        return code, _build_error_payload(
            error_code="subprocess_error",
            message=msg,
            next_actions=["Inspect command output/logs and run `./setup.sh doctor --json`."],
        )
    if isinstance(exc, OSError):
        return EXIT_ERROR, _build_error_payload(
            error_code="os_error",
            message=str(exc),
            next_actions=["Check filesystem permissions and available system resources."],
        )
    msg = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    return EXIT_ERROR, _build_error_payload(
        error_code="unexpected_error",
        message=msg,
        next_actions=["Run `./setup.sh doctor --json` and verify inputs."],
    )


def _status_to_exit_code(payload: Mapping[str, Any]) -> int:
    if payload.get("ok"):
        return EXIT_OK
    status = str(payload.get("status") or "").strip().lower()
    if status in {"needs_input", "needs_action"}:
        return EXIT_NEEDS_INPUT
    if status == "needs_answers":
        return EXIT_INVALID_ANSWERS
    return EXIT_ERROR


def _print_catalog_human(report: dict[str, Any]) -> None:
    print(f"{report['suite_name']} — Available Apps")
    for app in report["apps"]:
        state = "configured" if app["configured"] else "available"
        ports = ", ".join(f":{p}" for p in app["ports"].values())
        print(f"  - {app['key']:<10} {app['name']:<18} [{state}] ({ports}) — {app['tagline']}")
    print("\nOptional modules:")
    for mod in report["optional_modules"]:
        print(f"  - {mod['name']}: {mod['summary']}")


def _print_schema_human(schema: dict[str, Any]) -> None:
    print(f"{schema.get('title', 'Answers Schema')} (v{schema.get('schema_version', 1)})")
    required = set(schema.get("required") or [])
    for field_name, meta in (schema.get("properties") or {}).items():
        req_tag = " [required]" if field_name in required else ""
        desc = meta.get("description", "")
        print(f"  - {field_name}{req_tag}: {desc}")


def _print_doctor_human(report: dict[str, Any]) -> None:
    print(f"Mechadomo Doctor — {report['status'].upper()}")
    for item in report.get("shared_checks", []):
        tag = {"ok": "OK  ", "warn": "WARN", "error": "FAIL"}.get(item["status"], "INFO")
        print(f"  [{tag}] {item['name']}: {item['detail']}")
    for key, app_rep in report.get("apps", {}).items():
        print(f"\n  App: {key} ({app_rep.get('origin') or 'unconfigured'})")
        for item in app_rep.get("checks", []):
            tag = {"ok": "OK  ", "warn": "WARN", "error": "FAIL"}.get(item["status"], "INFO")
            print(f"    [{tag}] {item['name']}: {item['detail']}")
    for warn in report.get("warnings", []):
        print(f"  Note: {warn}")


def _print_process_human(command: str, payload: dict[str, Any]) -> None:
    if not payload.get("ok") and payload.get("message") and not payload.get("apps"):
        print(f"[ERROR] {payload['message']}", file=sys.stderr)
        return
    if command == "logs":
        if not payload.get("ok"):
            print(f"[ERROR] {payload.get('message', 'Could not fetch logs.')}", file=sys.stderr)
            if payload.get("hint"):
                print(f"Hint: {payload['hint']}", file=sys.stderr)
            return
        text = str(payload.get("text") or "")
        if text:
            print(text)
        elif payload.get("note"):
            print(payload["note"])
        return

    print(f"Mechadomo `{command}` — {str(payload.get('status', 'ok')).upper()}")
    for key, info in (payload.get("apps") or {}).items():
        if not isinstance(info, dict):
            continue
        scope = info.get("scope", "local")
        state = info.get("active_state") or info.get("status") or ("ok" if info.get("ok") else "error")
        extra_bits: list[str] = []
        if info.get("pid") is not None:
            extra_bits.append(f"pid={info['pid']}")
        if "healthy" in info:
            extra_bits.append("healthy" if info["healthy"] else "unhealthy")
        if info.get("command"):
            extra_bits.append(f"run: {info['command']}")
        elif info.get("detail"):
            extra_bits.append(str(info["detail"]))
        suffix = f" ({', '.join(extra_bits)})" if extra_bits else ""
        print(f"  - {key:<10} [{scope}] {state}{suffix}")
    for step in payload.get("apply_steps") or []:
        print(f"  Next: {step}")


def _print_feedback_list_human(payload: dict[str, Any]) -> None:
    source = payload.get("source", "local")
    items = payload.get("items") or []
    local_queued = payload.get("local_outbox_queued") or []
    print(f"Mechadomo Feedback ({source}) — {len(items)} item(s)")
    for item in items:
        trig_val = item.get("trigger")
        trig = (
            " [Manual]"
            if trig_val == "manual"
            else " [User Request]"
            if trig_val == "user_request"
            else ""
        )
        occ = f" ({item['occurrences']}x)" if int(item.get("occurrences") or 1) > 1 else ""
        item_id = item.get("id", "")
        id_prefix = f"{item_id} " if item_id else ""
        print(
            f"  - {id_prefix}[{item['app_key']}] ({item['category']}/{item['severity']}/{item['status']})"
            f"{trig}{occ} {item['title']}"
        )
        print(f"      {item['detail']}")
        if item.get("user_context"):
            print(f"      User context: {item['user_context']}")
        if item.get("suggested_fix"):
            print(f"      Suggestion:   {item['suggested_fix']}")
        if item.get("admin_notes"):
            print(f"      Notes:        {item['admin_notes']}")
        atts = item.get("attachments") or []
        if atts:
            summary = ", ".join(
                f"{a.get('filename', a.get('id', 'image'))} ({max(1, round(int(a.get('size_bytes') or 0) / 1024))} KB)"
                for a in atts
            )
            print(f"      Screenshots:  {summary}")
            if item_id:
                print(f"                    -> ./setup.sh feedback download {item_id}")
    if local_queued:
        outbox_dir = payload.get("outbox_dir", "")
        print(f"\nLocal outbox (pending sync): {len(local_queued)} item(s) in {outbox_dir}")


def _print_feedback_resolve_human(payload: dict[str, Any]) -> None:
    item = payload.get("item") or {}
    print(
        f"[OK] Updated feedback {item.get('id', '')} -> {item.get('status', '')} "
        f"(source: {payload.get('source', 'local')})"
    )
    if item.get("admin_notes"):
        print(f"  Notes: {item['admin_notes']}")


def _print_feedback_download_human(payload: dict[str, Any]) -> None:
    files = payload.get("files") or []
    item_id = payload.get("item_id", "")
    if not files:
        print(f"No screenshots attached to {item_id}.")
        return
    print(f"[OK] Downloaded {len(files)} screenshot(s) for {item_id} -> {payload.get('out_dir', '')}")
    for entry in files:
        print(f"  - {entry.get('path')} ({max(1, round(int(entry.get('size_bytes') or 0) / 1024))} KB)")


def _print_secrets_human(action: str, payload: dict[str, Any]) -> None:
    if action == "start":
        print(f"Detached secret vault running (pid={payload.get('pid')}, port={payload.get('port')})")
        print(f"  URL:        {payload.get('url')}")
        print(f"  Expires at: {payload.get('expires_at')}")
        if payload.get("headless"):
            port = payload.get("port")
            print(f"  SSH tip:    ssh -L {port}:127.0.0.1:{port} <user>@<host>")
        return
    if action == "status":
        print(f"Secret vault status: {payload.get('status', 'idle')}")
        if payload.get("pid"):
            print(f"  PID:        {payload['pid']} (port {payload.get('port')})")
        if payload.get("expires_at"):
            print(f"  Expires at: {payload['expires_at']}")
        res = payload.get("result")
        if isinstance(res, dict) and res.get("summary"):
            for line in res["summary"]:
                print(f"  - {line}")
        return
    emit_agent_result(payload, json_output=False)


def _print_users_human(payload: dict[str, Any]) -> None:
    if not payload.get("ok"):
        emit_agent_result(payload, json_output=False)
        return
    action = payload.get("action", "list")
    print(f"Mechadomo Users ({action})")
    for key, info in (payload.get("apps") or {}).items():
        admins = ", ".join(info.get("admins") or []) or "(none)"
        members = ", ".join(info.get("members") or []) or "(none)"
        print(f"  - {key:<10} admins=[{admins}] members=[{members}]")


def _print_deploy_human(payload: dict[str, Any]) -> None:
    action = payload.get("action", "show")
    deploy_file = payload.get("deploy_file", ".setup/deploy.json")
    if action == "run":
        targets = ", ".join(payload.get("targets") or []) or "(none)"
        mode = "dry-run" if payload.get("dry_run") else ("ok" if payload.get("ok") else "failed")
        print(f"Mechadomo Deploy Run ({mode}) — targets: {targets}")
        if payload.get("dry_run"):
            plan = payload.get("plan") or {}
            for target, spec in plan.items():
                print(f"\n[{target}] (dry-run)")
                if spec.get("test_cmd"):
                    print(f"  test:   {' '.join(spec['test_cmd'])}")
                else:
                    print("  test:   (skipped)")
                print(f"  deploy: {' '.join(spec.get('deploy_cmd') or [])}")
                if spec.get("health_url"):
                    print(f"  health: {spec['health_url']}")
                if "app_routes_count" in spec:
                    print(f"  routes: {spec['app_routes_count']} app route(s)")
            return
        results = payload.get("results") or {}
        for target, res in results.items():
            state = "OK" if res.get("ok") else f"FAILED ({res.get('stage', 'error')})"
            print(f"\n[{target}] {state}")
            tests = res.get("tests") or {}
            if tests.get("skipped"):
                print("  tests:  skipped")
            elif tests:
                print(f"  tests:  {'passed' if tests.get('ok') else 'failed'}")
            dep = res.get("deploy") or {}
            if dep:
                print(f"  deploy: {'succeeded' if dep.get('ok') else 'failed'}")
            hc = res.get("health_check") or {}
            if hc and not hc.get("skipped"):
                hc_state = f"OK ({hc.get('status_code')})" if hc.get("ok") else f"FAILED ({hc.get('error')})"
                print(f"  health: {hc.get('url')} -> {hc_state}")
            if res.get("error"):
                print(f"  error:  {res['error']}")
            if res.get("reauth_hint"):
                print(f"  reauth: {res['reauth_hint']}")
        if not payload.get("ok") and not results and payload.get("message"):
            print(f"\nError: {payload['message']}")
            if payload.get("hint"):
                print(f"Hint:  {payload['hint']}")
        return

    print(f"Mechadomo Deploy Registry ({action}) — {deploy_file}")
    cfg = payload.get("config") or {}
    sources = payload.get("sources") or {}
    if cfg:
        print("\nCoordinates:")
        for key, val in cfg.items():
            src = sources.get(key, "")
            src_tag = f"  [{src}]" if src else ""
            print(f"  - {key:<24} {val}{src_tag}")
    else:
        print("\nCoordinates: (none configured yet)")

    missing_portal = payload.get("missing_for_portal_deploy") or []
    missing_worker = payload.get("missing_for_worker_deploy") or []
    if missing_portal:
        print(f"\nMissing for Cloud Run portal deploy: {', '.join(missing_portal)}")
    if missing_worker:
        print(f"Missing for Cloudflare Worker deploy: {', '.join(missing_worker)}")

    print("\nDeploy Commands:")
    if payload.get("portal_deploy"):
        print(f"  portal_deploy:        {payload['portal_deploy']}")
    else:
        print("  portal_deploy:        (not ready — set missing fields via `./setup.sh deploy set`)")
    if payload.get("portal_list_services"):
        print(f"  portal_list_services: {payload['portal_list_services']}")
    if payload.get("worker_deploy"):
        print(f"  worker_deploy:        {payload['worker_deploy']}")
    else:
        print("  worker_deploy:        (not ready — set missing fields via `./setup.sh deploy set`)")
    if payload.get("cloudflared_route_dns_template"):
        print(f"  cloudflared_route:    {payload['cloudflared_route_dns_template']}")


def _prompt_interactive_answers(root: Path) -> dict[str, Any]:
    cat = load_catalog(root)
    print("Mechadomo Interactive Setup")
    print("Non-secret choices are asked here; API keys and OAuth IDs open once in a local browser vault.\n")
    print("Available apps:", ", ".join(cat.apps.keys()))
    apps_raw = input("Apps to enable (comma-separated or 'all') [all]: ").strip() or "all"
    mode_raw = input("Hosting mode — [1] Local (127.0.0.1) or [2] Custom HTTPS domain [1]: ").strip()
    hosting_mode = "domain" if mode_raw in {"2", "domain", "https"} else "local"

    answers: dict[str, Any] = {"apps": apps_raw, "hosting_mode": hosting_mode}
    if hosting_mode == "domain":
        answers["base_domain"] = input("Base domain (e.g. example.com): ").strip()
        wake_raw = input(
            "Wake mode — [1] Always-on local allowlists (recommended) or [2] On-demand GCE Wake Portal [1]: "
        ).strip()
        answers["wake_mode"] = "gce" if wake_raw in {"2", "gce"} else "none"

    answers["admin_emails"] = input("Admin Google email(s) (comma-separated): ").strip()
    members = input("Member Google email(s) (comma-separated, optional): ").strip()
    if members:
        answers["member_emails"] = members

    auth_raw = input(
        "Admin auth mode — [1] GEMINI_API_KEY for everyone (recommended) "
        "or [2] Separate Antigravity login [1]: "
    ).strip()
    answers["admin_auth_mode"] = "antigravity" if auth_raw in {"2", "antigravity"} else "api_key"
    return answers


def _run_install_with_temp_answers(
    root: Path,
    *,
    answers: Mapping[str, Any],
    orig_answers_path: Path | None,
    args: argparse.Namespace,
) -> tuple[int, dict[str, Any]]:
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".json", prefix="toolbox-setup-", delete=False, encoding="utf-8"
    ) as tmp:
        json.dump(dict(answers), tmp)
        tmp_path = Path(tmp.name)
    try:
        kwargs: dict[str, Any] = {
            "answers_path": tmp_path,
            "json_output": args.json_output,
            "dry_run": args.dry_run,
        }
        if args.port is not None:
            kwargs["vault_runner"] = functools.partial(run_secret_vault, port=args.port)
        code, payload = run_agent_install(root, **kwargs)
    finally:
        tmp_path.unlink(missing_ok=True)

    resume_cmd = payload.get("resume_command")
    if isinstance(resume_cmd, str) and str(tmp_path) in resume_cmd:
        if orig_answers_path is not None:
            payload = {
                **payload,
                "resume_command": resume_cmd.replace(str(tmp_path), str(orig_answers_path)),
            }
        else:
            payload = {
                **payload,
                "resume_command": resume_cmd.replace(f"--answers {tmp_path} ", ""),
            }
    return code, payload


def _dispatch_install(args: argparse.Namespace, root: Path) -> tuple[int, dict[str, Any], bool]:
    _validate_port(args.port)
    orig_answers_path: Path | None = args.answers
    if orig_answers_path is None and args.agent:
        default_answers = root / ".setup" / "answers.json"
        if default_answers.is_file():
            orig_answers_path = default_answers

    # Interactive path ONLY when neither --agent nor --answers is supplied
    if not args.agent and orig_answers_path is None:
        if args.json_output or not _stdin_is_tty():
            return (
                EXIT_INVALID_ANSWERS,
                _build_error_payload(
                    error_code="interactive_tty_required",
                    status="needs_answers",
                    message=(
                        "Interactive setup requires a TTY and cannot prompt when --json is set "
                        "or stdin is non-interactive."
                    ),
                    next_actions=["Pass --answers <path> or --agent with .setup/answers.json"],
                ),
                True,
            )
        answers = _prompt_interactive_answers(root)
        if args.no_browser:
            answers["open_browser"] = False
        if args.skip_image_build:
            answers["skip_image_build"] = True
        code, payload = _run_install_with_temp_answers(
            root,
            answers=answers,
            orig_answers_path=None,
            args=args,
        )
        return code, payload, False

    if args.no_browser or args.skip_image_build:
        loaded = load_agent_answers(orig_answers_path)
        merged = dict(loaded)
        if args.no_browser:
            merged["open_browser"] = False
        if args.skip_image_build:
            merged["skip_image_build"] = True
        code, payload = _run_install_with_temp_answers(
            root,
            answers=merged,
            orig_answers_path=orig_answers_path,
            args=args,
        )
        return code, payload, False

    kwargs: dict[str, Any] = {
        "answers_path": orig_answers_path,
        "json_output": args.json_output,
        "dry_run": args.dry_run,
    }
    if args.port is not None:
        kwargs["vault_runner"] = functools.partial(run_secret_vault, port=args.port)
    code, payload = run_agent_install(root, **kwargs)
    return code, payload, False


def _resolve_restore_source(args: argparse.Namespace) -> str:
    if args.restore_from:
        return str(args.restore_from)
    if args.snapshot:
        snap = str(args.snapshot)
        if (
            args.target
            and "://" not in snap
            and ":" not in snap
            and not snap.startswith(("/", "./", "../", "~"))
            and not Path(snap).expanduser().exists()
        ):
            return f"{str(args.target).rstrip('/')}/{snap.lstrip('/')}"
        return snap
    if args.target:
        return str(args.target)
    raise _CLIUsageError("Specify a backup snapshot path/URI or --from <backup-uri-or-path>.")


def _resolve_customize_app_and_path(
    app_flag: str | None, target: Sequence[str], *, path_label: str
) -> tuple[str, Path]:
    if app_flag:
        if len(target) != 1:
            raise _CLIUsageError(f"Expected a single {path_label} when --app is specified.")
        return app_flag.strip().lower(), Path(target[0]).expanduser()
    if len(target) == 2:
        return target[0].strip().lower(), Path(target[1]).expanduser()
    raise _CLIUsageError(f"Specify `--app <app> <{path_label}>` or `<app> <{path_label}>`.")


def _dispatch(args: argparse.Namespace, root: Path) -> tuple[int, dict[str, Any], bool]:
    cmd = args.command

    if cmd == "catalog":
        report = build_catalog_report(root, check_runtime=args.check_runtime)
        return EXIT_OK, report, False

    if cmd == "schema":
        schema = get_answers_schema(root)
        return EXIT_OK, schema, False

    if cmd == "install":
        return _dispatch_install(args, root)

    if cmd == "secrets":
        action = args.secrets_action
        if action == "status":
            status_payload = get_vault_status(root)
            return EXIT_OK, status_payload, False
        apps = _normalize_app_list(args.apps)
        port = _validate_port(args.port)
        if action == "start":
            started = start_detached_vault(
                root,
                apps=apps,
                port=port or 0,
                open_browser=not args.no_browser,
                need_gemini_key=not args.optional_only,
                need_google_client_id=not args.optional_only,
                include_tiingo=args.include_tiingo,
                include_youtube=args.include_youtube,
                include_tmdb=args.include_tmdb,
                include_google_places=args.include_google_places,
                include_sentry=args.include_sentry,
            )
            return EXIT_OK, started, False
        kwargs: dict[str, Any] = {
            "apps": apps,
            "open_browser": not args.no_browser,
            "json_output": args.json_output,
            "need_gemini_key": not args.optional_only,
            "need_google_client_id": not args.optional_only,
            "include_tiingo": args.include_tiingo,
            "include_youtube": args.include_youtube,
            "include_tmdb": args.include_tmdb,
            "include_google_places": args.include_google_places,
            "include_sentry": args.include_sentry,
        }
        if port is not None:
            kwargs["vault_runner"] = functools.partial(run_secret_vault, port=port)
        code, payload = run_agent_secrets(root, **kwargs)
        return code, payload, False

    if cmd == "doctor":
        apps = _normalize_app_list(args.apps)
        report = run_doctor(root, apps=apps, check_runtime=not args.no_runtime)
        return _status_to_exit_code(report), report, False

    if cmd == "users":
        action = args.users_action
        apps = _normalize_app_list(args.apps)
        emails = (
            []
            if action == "list"
            else _normalize_email_list(args.email_flags, args.emails)
        )
        role = getattr(args, "role", "member")
        code, payload = run_agent_users(
            root,
            action=action,
            emails=emails,
            apps=apps,
            role=role,
        )
        return code, payload, False

    if cmd == "start":
        payload = start_apps(root, _normalize_app_list(args.apps))
        return _status_to_exit_code(payload), payload, False

    if cmd == "stop":
        payload = stop_apps(root, _normalize_app_list(args.apps))
        return _status_to_exit_code(payload), payload, False

    if cmd == "restart":
        payload = restart_apps(root, _normalize_app_list(args.apps))
        return _status_to_exit_code(payload), payload, False

    if cmd == "reload":
        payload = reload_apps(
            root,
            _normalize_app_list(args.apps),
            health_timeout=args.health_timeout,
        )
        return _status_to_exit_code(payload), payload, False

    if cmd == "status":
        payload = status_apps(root, _normalize_app_list(args.apps))
        return _status_to_exit_code(payload), payload, False

    if cmd == "logs":
        if args.lines < 1:
            raise ValueError("--lines must be at least 1.")
        payload = logs_app(root, args.app, lines=args.lines)
        return _status_to_exit_code(payload), payload, False

    if cmd == "remove":
        apps = _normalize_app_list(args.apps) or []
        payload = remove_apps(root, apps, delete_data=args.delete_data)
        return _status_to_exit_code(payload), payload, False

    if cmd == "build-image":
        build_agent_image(root)
        return (
            EXIT_OK,
            {
                "ok": True,
                "status": "ok",
                "message": "Built shared sandbox Docker image matching host UID/GID.",
            },
            False,
        )

    if cmd == "backup":
        if args.backup_action == "status":
            payload = get_backup_status(root)
            return _status_to_exit_code(payload), payload, False
        effective_if_changed = bool(args.if_changed and not args.force)
        payload = run_backup(
            root,
            backend=args.backend,
            target=args.target,
            apps=_normalize_app_list(args.apps),
            if_changed=effective_if_changed,
            encrypt=args.encrypt,
            age_recipient=args.age_recipient,
            gcloud_account=args.gcloud_account,
            dry_run=args.dry_run,
        )
        return _status_to_exit_code(payload), payload, False

    if cmd == "restore":
        source = _resolve_restore_source(args)
        payload = run_restore(
            root,
            source=source,
            apps=_normalize_app_list(args.apps),
            dry_run=args.dry_run,
            age_identity=args.age_identity,
            gcloud_account=args.gcloud_account or "",
            backend=args.backend,
            restore_overlay=args.restore_overlay,
        )
        return _status_to_exit_code(payload), payload, False

    if cmd == "update":
        payload = run_update(
            root,
            apps=_normalize_app_list(args.apps),
            skip_backup=args.skip_backup,
            skip_pull=args.skip_pull,
            restart_services=not args.no_restart,
        )
        return _status_to_exit_code(payload), payload, False

    if cmd == "customize":
        action = args.customize_action
        if action == "inspect-csv":
            if args.max_rows < 1:
                raise ValueError("--max-rows must be at least 1.")
            payload = inspect_csv_structure(
                args.csv_path.expanduser(),
                max_scan_rows=args.max_rows,
                root_dir=root,
            )
            return _status_to_exit_code(payload), payload, False
        if action == "test-hooks":
            payload = validate_custom_hooks(root, apps=_normalize_app_list(args.apps))
            return _status_to_exit_code(payload), payload, False
        if action == "dry-run":
            app_key, csv_path = _resolve_customize_app_and_path(
                args.app_key, args.target, path_label="csv_path"
            )
            payload = dry_run_csv_parser(root, app_key, csv_path)
            return _status_to_exit_code(payload), payload, False
        if action == "scaffold":
            app_key, csv_path = _resolve_customize_app_and_path(
                args.app_key, args.target, path_label="csv_path"
            )
            payload = scaffold_custom_parser(
                root,
                app_key,
                csv_path,
                parser_name=args.parser_name,
                write=args.write,
                overwrite=args.overwrite,
            )
            return _status_to_exit_code(payload), payload, False
        if action == "apply-config":
            app_key, cfg_path = _resolve_customize_app_and_path(
                args.app_key, args.target, path_label="config_path"
            )
            payload = apply_app_config(
                root,
                app_key,
                cfg_path,
                user_email=args.user_email,
                dry_run=args.dry_run,
            )
            return _status_to_exit_code(payload), payload, False
        raise _CLIUsageError(f"Unsupported customize action: {action!r}")

    if cmd == "scaffold":
        payload = scaffold_app(
            root,
            args.key,
            args.name,
            tagline=args.tagline,
            category=args.category,
            port=args.port,
            accent_light=args.accent_light,
            accent_dark=args.accent_dark,
            accent_name=args.accent_name,
            register_local=not args.no_register,
            template=args.template,
            tracked=args.tracked,
        )
        return _status_to_exit_code(payload), payload, False

    if cmd == "test":
        payload = run_suite_tests(
            root,
            app_keys=_normalize_app_list(args.apps),
            include_root=not args.skip_root,
            include_core=not args.skip_core,
            strict=args.strict,
        )
        return _status_to_exit_code(payload), payload, False

    if cmd == "dev":
        payload = run_dev_server(
            root,
            args.app,
            port=args.port,
            ephemeral=args.ephemeral,
            email=args.email,
            sample=args.sample,
            sample_role=args.sample_role,
            bootstrap_venv=args.bootstrap_venv,
            dry_run=args.dry_run,
        )
        return _status_to_exit_code(payload), payload, False

    if cmd == "ui-lab":
        payload = run_ui_lab(
            root,
            port=args.port,
            open_browser=not args.no_browser,
            dry_run=args.dry_run,
        )
        return _status_to_exit_code(payload), payload, False

    if cmd == "wake-setup":
        payload = run_wake_setup(
            root,
            write_sync_env=args.write_sync_env,
            dry_run=args.dry_run,
        )
        return _status_to_exit_code(payload), payload, False

    if cmd == "push-setup":
        payload = run_push_setup(
            root,
            write_env=args.write_env,
            app_key=args.app_key,
            all_apps=args.all_apps,
            dry_run=args.dry_run,
        )
        return _status_to_exit_code(payload), payload, False

    if cmd == "share-setup":
        payload = run_share_setup(
            root,
            write_env=args.write_env,
            app_key=args.app_key,
            all_apps=args.all_apps,
            share_host=args.share_host,
            apply_apps=args.apply_apps,
            dry_run=args.dry_run,
        )
        return _status_to_exit_code(payload), payload, False

    if cmd == "memory-migrate":
        payload = run_memory_migrate(
            root,
            source=args.source,
            dry_run=args.dry_run,
        )
        return _status_to_exit_code(payload), payload, False

    if cmd == "deploy":
        action = args.deploy_action
        if action == "show":
            cmd_info = build_deploy_commands(root, probe_gce_metadata=not args.no_gce_metadata)
            payload = {
                "ok": True,
                "status": "ok",
                "action": "show",
                "deploy_file": str(deploy_config_path(root)),
                "deploy_file_exists": deploy_config_path(root).is_file(),
                **cmd_info,
            }
            return EXIT_OK, payload, False
        if action == "init":
            payload = init_deploy_config(root, probe_gce_metadata=not args.no_gce_metadata)
            return EXIT_OK, payload, False
        if action == "set":
            flag_to_key = (
                ("gcp_project", "gcp_project"),
                ("cloud_run_service", "cloud_run_service"),
                ("cloud_run_region", "cloud_run_region"),
                ("gcs_bucket", "gcs_bucket"),
                ("gce_vm_name", "gce_vm_name"),
                ("gce_zone", "gce_zone"),
                ("sync_token_secret", "sync_token_secret_name"),
                ("app_secret", "app_secret_name"),
                ("worker_name", "cloudflare_worker_name"),
                ("cloudflare_zone", "cloudflare_zone"),
                ("wake_url", "wake_url"),
                ("push_kv_id", "push_kv_id"),
                ("share_host", "share_host"),
                ("share_kv_id", "share_kv_id"),
                ("vapid_subject", "vapid_subject"),
                ("tunnel_id", "cloudflared_tunnel_id"),
                ("notes", "notes"),
            )
            updates: dict[str, Any] = {}
            for attr_name, field_key in flag_to_key:
                val = getattr(args, attr_name, None)
                if val is not None:
                    updates[field_key] = val
            clear_keys = list(args.clear_keys or ())
            if not updates and not clear_keys:
                raise _CLIUsageError(
                    "Specify at least one field flag (e.g. --gcp-project, --cloud-run-service, --worker-name) or --clear."
                )
            saved = save_deploy_config(root, updates, clear_keys=clear_keys)
            cmd_info = build_deploy_commands(root, probe_gce_metadata=False)
            payload = {
                "ok": True,
                "status": "ok",
                "action": "set",
                "deploy_file": str(deploy_config_path(root)),
                "updated_keys": sorted(updates.keys()),
                "cleared_keys": sorted(clear_keys),
                "saved_config": saved,
                **cmd_info,
            }
            return EXIT_OK, payload, False
        if action == "run":
            do_portal = bool(args.portal or args.deploy_all)
            do_worker = bool(args.worker or args.deploy_all)
            if not (do_portal or do_worker):
                raise _CLIUsageError(
                    "Specify at least one target: --portal, --worker, or --all."
                )
            payload = run_deploy(
                root,
                portal=do_portal,
                worker=do_worker,
                skip_tests=args.skip_tests,
                skip_health=args.skip_health,
                dry_run=args.dry_run,
                probe_gce_metadata=not args.no_gce_metadata,
            )
            return _status_to_exit_code(payload), payload, False
        raise _CLIUsageError(f"Unsupported deploy action: {action!r}")

    if cmd == "feedback":
        hub_override: str | None = "" if args.local else None
        tok_override: str | None = "" if args.local else None
        if args.feedback_action == "resolve":
            payload = resolve_feedback(
                root,
                args.item_id,
                status=args.status,
                notes=args.notes,
                hub_url=hub_override,
                sync_token=tok_override,
            )
            return _status_to_exit_code(payload), payload, False
        if args.feedback_action == "download":
            payload = download_feedback_attachments(
                root,
                args.item_id,
                out_dir=args.out_dir or None,
                hub_url=hub_override,
                sync_token=tok_override,
            )
            return _status_to_exit_code(payload), payload, False
        if args.limit < 0:
            raise ValueError("--limit must be 0 or greater.")
        payload = list_feedback(
            root,
            status=args.status,
            app_key=args.app.strip().lower() if args.app else "",
            category=args.category.strip().lower() if args.category else "",
            trigger=args.trigger.strip().lower() if args.trigger else "",
            limit=args.limit,
            hub_url=hub_override,
            sync_token=tok_override,
        )
        return _status_to_exit_code(payload), payload, False

    raise _CLIUsageError(f"Unsupported command: {cmd!r}")


def _render_human(args: argparse.Namespace, payload: dict[str, Any]) -> None:
    cmd = args.command
    if cmd == "catalog":
        _print_catalog_human(payload)
    elif cmd == "schema":
        _print_schema_human(payload)
    elif cmd == "doctor":
        _print_doctor_human(payload)
    elif cmd in {"start", "stop", "restart", "reload", "status", "logs", "remove"}:
        _print_process_human(cmd, payload)
    elif cmd == "secrets":
        _print_secrets_human(args.secrets_action, payload)
    elif cmd == "users":
        _print_users_human(payload)
    elif cmd == "deploy":
        _print_deploy_human(payload)
    elif cmd == "feedback":
        if args.feedback_action == "resolve":
            _print_feedback_resolve_human(payload)
        elif args.feedback_action == "download":
            _print_feedback_download_human(payload)
        else:
            _print_feedback_list_human(payload)
    elif cmd in {
        "backup",
        "restore",
        "update",
        "customize",
        "scaffold",
        "test",
        "dev",
        "ui-lab",
        "wake-setup",
        "push-setup",
        "share-setup",
        "memory-migrate",
    }:
        emit_agent_result(payload, json_output=True)
    else:
        emit_agent_result(payload, json_output=False)


def main(argv: Sequence[str] | None = None, *, root_dir: Path | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    wants_json = _argv_wants_json(raw_argv)
    root = (root_dir if root_dir is not None else _repo_root()).resolve()

    parser = _build_parser()
    try:
        normalized_argv = _normalize_argv(raw_argv)
        args = parser.parse_args(normalized_argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_OK
    except _CLIUsageError as exc:
        code, err_payload = _exception_to_error(exc)
        if wants_json:
            emit_agent_result(err_payload, json_output=True)
        else:
            if exc.usage:
                print(exc.usage, file=sys.stderr)
            print(f"./setup.sh: error: {exc}", file=sys.stderr)
        return code

    json_output = bool(getattr(args, "json_output", False) or wants_json)
    args.json_output = json_output

    try:
        code, raw_payload, force_json = _dispatch(args, root)
    except Exception as exc:  # noqa: BLE001
        code, err_payload = _exception_to_error(exc)
        if json_output:
            emit_agent_result(err_payload, json_output=True)
        else:
            if isinstance(exc, _CLIUsageError) and exc.usage:
                print(exc.usage, file=sys.stderr)
            print(f"[ERROR] {err_payload['message']}", file=sys.stderr)
        return code

    normalized = _normalize_payload(raw_payload, exit_code=code)
    if json_output or force_json:
        emit_agent_result(normalized, json_output=True)
    else:
        _render_human(args, normalized)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
