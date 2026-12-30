"""Shared backend plumbing, agent kernel, and UI chassis for Personal Toolbox web applications."""

from __future__ import annotations

import importlib
from typing import Any

from toolbox_core.advisor_store import (
    AdvisorStoreConfig,
    AdvisorStoreMixin,
    build_advisor_schema_sql,
    estimate_gemini_cost_usd,
)
from toolbox_core.agent_runner import (
    CANONICAL_SSE_EVENTS,
    ToolboxAgentRunner,
    format_recovery_transcript,
    format_sse_event,
    is_conversation_not_found_error,
)
from toolbox_core.agy_json import (
    call_agy_json,
    extract_json_dict,
    has_admin_oauth_creds,
    resolve_agy_model,
    strip_json_fences,
    to_json_schema,
)
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_advisor_routes,
    register_auth_routes,
    register_shell_routes,
)
from toolbox_core.auth import (
    DEFAULT_SESSION_MAX_AGE,
    AuthError,
    TokenSigner,
    healthz_response,
    install_origin_csrf_middleware,
    is_dev_bypass_allowed,
    is_loopback_request,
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
    BaseToolboxSettings,
    build_suite_switcher_payload,
    check_usage_budget,
    default_activity_file,
    derive_suite_app_url,
    find_monorepo_root,
    get_catalog_app_meta,
    get_suite_apps_for_user,
    load_base_settings,
    load_base_settings_kwargs,
    load_catalog_suite_apps,
    parse_csv_emails,
    touch_activity,
    validate_https_runtime,
)
from toolbox_core.csp import (
    SENTRY_CDN_ORIGIN,
    CSPPolicy,
    build_csp_header,
    expand_loopback_origin_twin,
    extract_importmap_sha256,
    extract_inline_module_script_sha256s,
    parse_origin,
    sha256_csp_hash,
    strip_sentry_script_tag,
    with_sentry_csp,
)
from toolbox_core.csv_safe import (
    sanitize_csv_cell,
    sanitize_csv_dict,
    sanitize_csv_row,
)
from toolbox_core.egress_proxy import (
    DEFAULT_EGRESS_ALLOW_HOSTS,
    DEFAULT_RESTRICTED_NETWORK,
    SandboxEgressProxy,
    is_host_allowed,
    is_public_ip,
    resolve_egress_allow_hosts,
)
from toolbox_core.fsrs import (
    format_interval,
    preview_intervals,
    schedule_review,
)
from toolbox_core.gemini_extract import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_MAX_IMAGE_DIM,
    DEFAULT_MAX_MEDIA_BYTES,
    ExtractionError,
    extract_structured_json,
    extract_structured_json_with_usage,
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
    ToolboxGZipMiddleware,
    detect_git_release,
    init_sentry,
    install_gzip_middleware,
    run_dual_uvicorn,
    run_uvicorn,
    serve_uvicorn_servers,
)
from toolbox_core.sandbox import (
    KEEP_AWAKE_LABEL,
    RESTRICTED_DEFAULT_APPS,
    SANDBOX_BIN_CONTAINER_PATH,
    StreamingProposalSanitizer,
    build_docker_sandbox_args,
    load_suite_feedback,
    normalize_usage,
    prepare_isolated_oauth_dir,
    resolve_egress_mode,
    summarize_tool_step,
    write_private_env_file,
)
from toolbox_core.sqlite import (
    DEFAULT_BUSY_TIMEOUT_MS,
    DEFAULT_SQLITE_TIMEOUT,
    Migration,
    SQLiteDatabase,
    ensure_columns,
    init_wal_mode,
    run_migrations,
    sqlite_connection,
)
from toolbox_core.testing import (
    assert_toolbox_app_contract,
    assert_ux_and_autofill_hygiene,
    audit_advisor_chassis_contract,
    audit_auth_and_csrf_contract,
    audit_close_button_glyphs,
    audit_js_api_routes,
    audit_multipart_uploads_contract,
    audit_runtime_security_contract,
    audit_sqlite_chassis_contract,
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
from toolbox_core.ui import (
    app_static_asset_urls,
    collect_modulepreload_urls,
    create_lab_app,
    get_app_accent,
    get_ui_version_hash,
    list_ui_accents,
    manifest_response,
    mount_app_static,
    mount_toolbox_ui,
    rewrite_static_asset_attrs,
    sw_response,
    toolbox_modulepreload_tags,
    toolbox_ui_head_tags,
    ui_asset_url,
)
from toolbox_core.uploads import (
    ParsedFormRequest,
    ParsedUpload,
    UploadError,
    parse_multipart_or_json,
    process_image_bytes,
    read_request_body_capped,
    read_upload_capped,
    sanitize_filename,
    save_upload_file,
)
from toolbox_core.url_safe import sanitize_http_url

_UI_EXPORTS: frozenset[str] = frozenset(
    {
        "app_static_asset_urls",
        "collect_modulepreload_urls",
        "create_lab_app",
        "get_app_accent",
        "get_ui_version_hash",
        "list_ui_accents",
        "manifest_response",
        "mount_app_static",
        "mount_toolbox_ui",
        "rewrite_static_asset_attrs",
        "sw_response",
        "toolbox_modulepreload_tags",
        "toolbox_ui_head_tags",
        "ui_asset_url",
    }
)


def __getattr__(name: str) -> Any:
    if name in _UI_EXPORTS:
        ui_mod = importlib.import_module("toolbox_core.ui")
        val = getattr(ui_mod, name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__version__ = "1.0.0"

__all__ = [
    "__version__",
    # advisor_store
    "AdvisorStoreConfig",
    "AdvisorStoreMixin",
    "build_advisor_schema_sql",
    "estimate_gemini_cost_usd",
    # agent_runner
    "CANONICAL_SSE_EVENTS",
    "ToolboxAgentRunner",
    "format_recovery_transcript",
    "format_sse_event",
    "is_conversation_not_found_error",
    # agy_json
    "call_agy_json",
    "extract_json_dict",
    "has_admin_oauth_creds",
    "resolve_agy_model",
    "strip_json_fences",
    "to_json_schema",
    # app_routes
    "make_current_user_dependency",
    "register_advisor_routes",
    "register_auth_routes",
    "register_shell_routes",
    # auth
    "AuthError",
    "DEFAULT_SESSION_MAX_AGE",
    "TokenSigner",
    "healthz_response",
    "install_origin_csrf_middleware",
    "is_dev_bypass_allowed",
    "is_loopback_request",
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
    "BaseToolboxSettings",
    "DEFAULT_MODEL_DEFAULTS",
    "WEAK_APP_SECRETS",
    "build_suite_switcher_payload",
    "check_usage_budget",
    "default_activity_file",
    "derive_suite_app_url",
    "find_monorepo_root",
    "get_catalog_app_meta",
    "get_suite_apps_for_user",
    "load_base_settings",
    "load_base_settings_kwargs",
    "load_catalog_suite_apps",
    "parse_csv_emails",
    "touch_activity",
    "validate_https_runtime",
    # csp
    "CSPPolicy",
    "SENTRY_CDN_ORIGIN",
    "build_csp_header",
    "expand_loopback_origin_twin",
    "extract_importmap_sha256",
    "extract_inline_module_script_sha256s",
    "parse_origin",
    "sha256_csp_hash",
    "strip_sentry_script_tag",
    "with_sentry_csp",
    # csv_safe
    "sanitize_csv_cell",
    "sanitize_csv_dict",
    "sanitize_csv_row",
    # egress_proxy
    "DEFAULT_EGRESS_ALLOW_HOSTS",
    "DEFAULT_RESTRICTED_NETWORK",
    "SandboxEgressProxy",
    "is_host_allowed",
    "is_public_ip",
    "resolve_egress_allow_hosts",
    # fsrs
    "format_interval",
    "preview_intervals",
    "schedule_review",
    # gemini_extract
    "DEFAULT_GEMINI_MODEL",
    "DEFAULT_MAX_IMAGE_DIM",
    "DEFAULT_MAX_MEDIA_BYTES",
    "ExtractionError",
    "extract_structured_json",
    "extract_structured_json_with_usage",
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
    "ToolboxGZipMiddleware",
    "detect_git_release",
    "init_sentry",
    "install_gzip_middleware",
    "run_dual_uvicorn",
    "run_uvicorn",
    "serve_uvicorn_servers",
    # sandbox
    "KEEP_AWAKE_LABEL",
    "RESTRICTED_DEFAULT_APPS",
    "SANDBOX_BIN_CONTAINER_PATH",
    "StreamingProposalSanitizer",
    "build_docker_sandbox_args",
    "load_suite_feedback",
    "normalize_usage",
    "prepare_isolated_oauth_dir",
    "resolve_egress_mode",
    "summarize_tool_step",
    "write_private_env_file",
    # sqlite
    "DEFAULT_BUSY_TIMEOUT_MS",
    "DEFAULT_SQLITE_TIMEOUT",
    "Migration",
    "SQLiteDatabase",
    "ensure_columns",
    "init_wal_mode",
    "run_migrations",
    "sqlite_connection",
    # testing
    "assert_toolbox_app_contract",
    "assert_ux_and_autofill_hygiene",
    "audit_advisor_chassis_contract",
    "audit_auth_and_csrf_contract",
    "audit_close_button_glyphs",
    "audit_js_api_routes",
    "audit_multipart_uploads_contract",
    "audit_runtime_security_contract",
    "audit_sqlite_chassis_contract",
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
    "app_static_asset_urls",
    "collect_modulepreload_urls",
    "create_lab_app",
    "get_app_accent",
    "get_ui_version_hash",
    "list_ui_accents",
    "manifest_response",
    "mount_app_static",
    "mount_toolbox_ui",
    "rewrite_static_asset_attrs",
    "sw_response",
    "toolbox_modulepreload_tags",
    "toolbox_ui_head_tags",
    "ui_asset_url",
    # uploads
    "ParsedFormRequest",
    "ParsedUpload",
    "UploadError",
    "parse_multipart_or_json",
    "process_image_bytes",
    "read_request_body_capped",
    "read_upload_capped",
    "sanitize_filename",
    "save_upload_file",
    # url_safe
    "sanitize_http_url",
]
