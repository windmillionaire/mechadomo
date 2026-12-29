"""Shared backend plumbing, agent kernel, and UI chassis for Personal Toolbox web applications."""

from __future__ import annotations

import importlib
from typing import Any

from toolbox_core.agent_runner import (
    CANONICAL_SSE_EVENTS,
    ToolboxAgentRunner,
    format_sse_event,
)
from toolbox_core.auth import (
    DEFAULT_SESSION_MAX_AGE,
    AuthError,
    TokenSigner,
    healthz_response,
    install_origin_csrf_middleware,
    is_dev_bypass_allowed,
    verify_google_id_token,
)
from toolbox_core.bootstrap import (
    build_bootstrap_payload,
    register_bootstrap_routes,
)
from toolbox_core.bridges import (
    DEFAULT_BRIDGE_TIMEOUT,
    FORBIDDEN_PROXY_HEADERS,
    INTERNAL_TOKEN_HEADER,
    LOOPBACK_HOSTS,
    WORKSPACE_MANIFEST_FILENAME,
    BridgeHub,
    BridgeSpec,
    build_context_envelope,
    fetch_internal_bridge,
    sanitize_manifest_value,
    verify_internal_bridge_request,
    write_workspace_manifest,
)
from toolbox_core.config import (
    DEFAULT_MODEL_DEFAULTS,
    WEAK_APP_SECRETS,
    AllowlistPolicy,
    AllowlistPolicyCache,
    build_suite_switcher_payload,
    default_activity_file,
    derive_suite_app_url,
    find_monorepo_root,
    get_catalog_app_meta,
    get_suite_apps_for_user,
    load_catalog_suite_apps,
    touch_activity,
    validate_https_runtime,
)
from toolbox_core.gemini_extract import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_MAX_IMAGE_DIM,
    DEFAULT_MAX_MEDIA_BYTES,
    ExtractionError,
    extract_structured_json,
    prepare_media_part,
    register_extract_endpoint,
    resolve_media_mime,
)
from toolbox_core.overrides import (
    DEFAULT_USER_NOTES_MARKER,
    clear_override_caches,
    get_override_errors,
    load_custom_json,
    load_custom_prompt,
    merge_managed_markdown,
)
from toolbox_core.proposals import (
    DEFAULT_UNDO_WINDOW_SECONDS,
    LEGACY_ACTION_KEYS,
    PROPOSAL_SCHEMA_VERSION,
    VALID_PROPOSAL_STATUSES,
    ProposalApplyResult,
    ProposalEnvelope,
    ProposalError,
    ProposalHandler,
    ProposalRegistry,
    ProposalUndoExpiredError,
    extract_proposals_from_text,
    normalize_proposal,
)
from toolbox_core.runtime import (
    detect_git_release,
    init_sentry,
    run_uvicorn,
)
from toolbox_core.sandbox import (
    KEEP_AWAKE_LABEL,
    SANDBOX_BIN_CONTAINER_PATH,
    StreamingProposalSanitizer,
    build_docker_sandbox_args,
    load_suite_feedback,
    normalize_usage,
    prepare_isolated_oauth_dir,
    summarize_tool_step,
)
from toolbox_core.testing import (
    assert_toolbox_app_contract,
    assert_ux_and_autofill_hygiene,
    audit_close_button_glyphs,
)
from toolbox_core.tz import (
    DEFAULT_TZ,
    TZ_COOKIE,
    TZ_HEADER,
    format_local_date,
    local_day_bounds_utc,
    normalize_tz,
    now_in_tz,
    parse_iso_to_local,
    resolve_request_tz,
    today_in_tz,
    today_iso_in_tz,
    utc_iso_to_local_date,
    validate_tz,
    zoneinfo_or_default,
)

_UI_EXPORTS: frozenset[str] = frozenset(
    {
        "create_lab_app",
        "get_ui_version_hash",
        "mount_toolbox_ui",
        "sw_response",
        "toolbox_ui_head_tags",
        "ui_asset_url",
    }
)

try:
    from toolbox_core.ui import (  # type: ignore[import-not-found]
        create_lab_app,
        get_ui_version_hash,
        mount_toolbox_ui,
        sw_response,
        toolbox_ui_head_tags,
        ui_asset_url,
    )
except ImportError:  # pragma: no cover - resolved dynamically via __getattr__ once toolbox_core.ui exists
    pass


def __getattr__(name: str) -> Any:
    if name in _UI_EXPORTS:
        ui_mod = importlib.import_module("toolbox_core.ui")
        val = getattr(ui_mod, name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__version__ = "0.2.0"

__all__ = [
    "__version__",
    # agent_runner
    "CANONICAL_SSE_EVENTS",
    "ToolboxAgentRunner",
    "format_sse_event",
    # auth
    "AuthError",
    "DEFAULT_SESSION_MAX_AGE",
    "TokenSigner",
    "healthz_response",
    "install_origin_csrf_middleware",
    "is_dev_bypass_allowed",
    "verify_google_id_token",
    # bootstrap
    "build_bootstrap_payload",
    "register_bootstrap_routes",
    # bridges
    "BridgeHub",
    "BridgeSpec",
    "DEFAULT_BRIDGE_TIMEOUT",
    "FORBIDDEN_PROXY_HEADERS",
    "INTERNAL_TOKEN_HEADER",
    "LOOPBACK_HOSTS",
    "WORKSPACE_MANIFEST_FILENAME",
    "build_context_envelope",
    "fetch_internal_bridge",
    "sanitize_manifest_value",
    "verify_internal_bridge_request",
    "write_workspace_manifest",
    # config
    "AllowlistPolicy",
    "AllowlistPolicyCache",
    "DEFAULT_MODEL_DEFAULTS",
    "WEAK_APP_SECRETS",
    "build_suite_switcher_payload",
    "default_activity_file",
    "derive_suite_app_url",
    "find_monorepo_root",
    "get_catalog_app_meta",
    "get_suite_apps_for_user",
    "load_catalog_suite_apps",
    "touch_activity",
    "validate_https_runtime",
    # gemini_extract
    "DEFAULT_GEMINI_MODEL",
    "DEFAULT_MAX_IMAGE_DIM",
    "DEFAULT_MAX_MEDIA_BYTES",
    "ExtractionError",
    "extract_structured_json",
    "prepare_media_part",
    "register_extract_endpoint",
    "resolve_media_mime",
    # overrides
    "DEFAULT_USER_NOTES_MARKER",
    "clear_override_caches",
    "get_override_errors",
    "load_custom_json",
    "load_custom_prompt",
    "merge_managed_markdown",
    # proposals
    "DEFAULT_UNDO_WINDOW_SECONDS",
    "LEGACY_ACTION_KEYS",
    "PROPOSAL_SCHEMA_VERSION",
    "ProposalApplyResult",
    "ProposalEnvelope",
    "ProposalError",
    "ProposalHandler",
    "ProposalRegistry",
    "ProposalUndoExpiredError",
    "VALID_PROPOSAL_STATUSES",
    "extract_proposals_from_text",
    "normalize_proposal",
    # runtime
    "detect_git_release",
    "init_sentry",
    "run_uvicorn",
    # sandbox
    "KEEP_AWAKE_LABEL",
    "SANDBOX_BIN_CONTAINER_PATH",
    "StreamingProposalSanitizer",
    "build_docker_sandbox_args",
    "load_suite_feedback",
    "normalize_usage",
    "prepare_isolated_oauth_dir",
    "summarize_tool_step",
    # testing
    "assert_toolbox_app_contract",
    "assert_ux_and_autofill_hygiene",
    "audit_close_button_glyphs",
    # tz
    "DEFAULT_TZ",
    "TZ_COOKIE",
    "TZ_HEADER",
    "format_local_date",
    "local_day_bounds_utc",
    "normalize_tz",
    "now_in_tz",
    "parse_iso_to_local",
    "resolve_request_tz",
    "today_in_tz",
    "today_iso_in_tz",
    "utc_iso_to_local_date",
    "validate_tz",
    "zoneinfo_or_default",
    # ui (re-exported from toolbox_core.ui)
    "create_lab_app",
    "get_ui_version_hash",
    "mount_toolbox_ui",
    "sw_response",
    "toolbox_ui_head_tags",
    "ui_asset_url",
]
