"""Shared backend plumbing for Personal Toolbox web applications."""

from __future__ import annotations

from toolbox_core.auth import (
    DEFAULT_SESSION_MAX_AGE,
    AuthError,
    TokenSigner,
    healthz_response,
    install_origin_csrf_middleware,
    is_dev_bypass_allowed,
    verify_google_id_token,
)
from toolbox_core.bridges import (
    FORBIDDEN_PROXY_HEADERS,
    INTERNAL_TOKEN_HEADER,
    LOOPBACK_HOSTS,
    fetch_internal_bridge,
    verify_internal_bridge_request,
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

__version__ = "0.1.0"

__all__ = [
    "__version__",
    # auth
    "AuthError",
    "DEFAULT_SESSION_MAX_AGE",
    "TokenSigner",
    "healthz_response",
    "install_origin_csrf_middleware",
    "is_dev_bypass_allowed",
    "verify_google_id_token",
    # bridges
    "FORBIDDEN_PROXY_HEADERS",
    "INTERNAL_TOKEN_HEADER",
    "LOOPBACK_HOSTS",
    "fetch_internal_bridge",
    "verify_internal_bridge_request",
    # config
    "AllowlistPolicy",
    "AllowlistPolicyCache",
    "DEFAULT_MODEL_DEFAULTS",
    "WEAK_APP_SECRETS",
    "build_suite_switcher_payload",
    "default_activity_file",
    "derive_suite_app_url",
    "find_monorepo_root",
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
    "resolve_media_mime",
    # overrides
    "DEFAULT_USER_NOTES_MARKER",
    "clear_override_caches",
    "get_override_errors",
    "load_custom_json",
    "load_custom_prompt",
    "merge_managed_markdown",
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
]
