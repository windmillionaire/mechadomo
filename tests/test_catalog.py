"""Tests for catalog.json integrity, overlays, ports, optional secrets, and public-repo hygiene."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from suite.catalog import (
    build_catalog_report,
    catalog_optional_secrets,
    catalog_summary,
    get_effective_ports,
    load_catalog,
)

ROOT = Path(__file__).resolve().parents[1]

_GOOGLE_API_KEY_RE = re.compile(r"AIza[0-9A-Za-z_-]{35}")
_GOOGLE_OAUTH_SECRET_RE = re.compile(r"GOCSPX-[0-9A-Za-z_-]{10,}")
_PRIVATE_KEY_HEADER_RE = re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----")
_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-]+)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
_PLACEHOLDER_EMAIL_DOMAINS = frozenset(
    {
        "example.com",
        "example.org",
        "example.net",
        "yourdomain.com",
        "your-domain.com",
        "domain.com",
        "company.com",
        "localhost",
        "users.noreply.github.com",
    }
)
_PLACEHOLDER_EMAIL_LOCALS = frozenset(
    {
        "you",
        "user",
        "admin",
        "member",
        "partner",
        "spouse",
        "parent",
        "student",
        "kid",
        "family",
        "alice",
        "bob",
        "backup",
    }
)


def _sample_custom_app(
    *,
    port: int = 8230,
    subdomain: str = "notes",
    service_name: str = "notes-lab",
    runtime_dir: str = "notes-lab",
    env_prefix: str = "NOTES",
    extra: dict | None = None,
) -> dict:
    entry = {
        "name": "Notes Lab",
        "tagline": "Custom local overlay app",
        "category": "productivity",
        "path": "apps/notes-lab",
        "group": "advisor",
        "accent": {"name": "Slate", "light": "#334155", "dark": "#94a3b8"},
        "ports": {"main": port},
        "subdomains": {"main": subdomain},
        "env_prefix": env_prefix,
        "origin_env": f"{env_prefix}_ORIGIN",
        "port_env": f"{env_prefix}_PORT",
        "run_module": "app.run_server",
        "service_name": service_name,
        "runtime_dir": runtime_dir,
        "activity_env": f"{env_prefix}_ACTIVITY_FILE",
        "dev_bypass_env": f"{env_prefix}_DEV_BYPASS_EMAIL",
        "agent_image_env": f"{env_prefix}_AGENT_IMAGE",
        "sandbox_network_env": f"{env_prefix}_SANDBOX_NETWORK",
        "secrets_needed": ["GEMINI_API_KEY", "GOOGLE_OAUTH_CLIENT_ID"],
        "optional_secrets": [],
        "backup": {"sqlite_db": "data/notes.db", "include_globs": ["data/custom_*"], "exclude_globs": []},
        "customization_hooks": [],
    }
    if extra:
        entry.update(extra)
    return entry


def test_catalog_loads_all_twelve_apps_and_paths_exist() -> None:
    raw = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
    for key, entry in raw["apps"].items():
        assert "consumes_bridge" not in entry, f"{key} should use unified consumes_bridges list"

    bundled_keys = {
        "study",
        "travel",
        "portfolio",
        "spending",
        "health",
        "habits",
        "language",
        "giving",
        "decisions",
        "schedule",
        "learn",
        "picks",
        "radar",
        "memory",
    }
    assert set(raw["apps"].keys()) == bundled_keys

    cat = load_catalog(ROOT)
    assert bundled_keys.issubset(set(cat.apps.keys()))
    for key in bundled_keys:
        spec = cat.get(key)
        assert spec.app_dir(ROOT).is_dir(), f"Missing app dir for {key}: {spec.path}"
        assert (spec.app_dir(ROOT) / "pyproject.toml").is_file()
        assert (spec.app_dir(ROOT) / "tests" / "test_autofill_hygiene.py").is_file()
        assert "data/custom_*" in spec.backup.include_globs, f"{key} missing data/custom_* backup glob"

    study = cat.get("study")
    assert study.extra_port_envs == {"artifacts": "ARTIFACT_PORT"}
    assert study.ports == {"main": 8080, "artifacts": 8081}

    learn = cat.get("learn")
    assert learn.ports == {"main": 8190, "artifacts": 8191}
    assert learn.extra_subdomains == {"artifacts": "artifacts"}
    assert learn.extra_subdomain_paths == {"artifacts": "/learn"}
    assert "YOUTUBE_API_KEY" in learn.optional_secrets

    picks = cat.get("picks")
    assert picks.ports == {"main": 8200}
    assert "TMDB_API_KEY" in picks.optional_secrets

    radar = cat.get("radar")
    assert radar.ports == {"main": 8210}
    assert "GOOGLE_PLACES_API_KEY" in radar.optional_secrets
    assert "PUSH_API_TOKEN" in radar.optional_secrets
    assert "VAPID_PUBLIC_KEY" in radar.optional_envs
    assert "PUSH_WORKER_URL" in radar.optional_envs
    assert radar.provides_bridge is not None and radar.provides_bridge.name == "radar_context"

    memory = cat.get("memory")
    assert memory.ports == {"main": 8220}
    assert memory.provides_bridge is not None and memory.provides_bridge.name == "memory_context"

    for push_key in ("health", "habits", "decisions", "radar", "memory"):
        spec = cat.get(push_key)
        assert "PUSH_API_TOKEN" in spec.optional_secrets
        assert "VAPID_PUBLIC_KEY" in spec.optional_envs
        assert "PUSH_WORKER_URL" in spec.optional_envs

    for share_key in ("picks", "radar"):
        spec = cat.get(share_key)
        assert "SHARE_API_TOKEN" in spec.optional_secrets
        assert "SHARE_WORKER_URL" in spec.optional_envs
        assert "SHARE_PUBLIC_ORIGIN" in spec.optional_envs

    health = cat.get("health")
    assert health.provides_bridge is not None and health.provides_bridge.name == "health_context"
    focus = cat.get("habits")
    assert [b.from_app for b in focus.consumes_bridges] == ["health", "memory"]
    assert focus.consumes_bridges[0].url_env == "HEALTH_BRIDGE_URL"
    assert focus.consumes_bridges[0].token_env == "HEALTH_BRIDGE_TOKEN"


def test_catalog_accent_keys_match_portal_static_assets() -> None:
    from portal.config import load_portal_catalog

    cat = load_catalog(ROOT)

    # Cloud Run image must include catalog.json
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    dockerignore_lines = {
        ln.strip() for ln in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    }
    assert "catalog.json" in dockerfile
    assert "catalog.json" not in dockerignore_lines

    # Portal static assets load accents dynamically via CSS variables instead of hardcoding apps
    app_js = (ROOT / "portal" / "static" / "app.js").read_text(encoding="utf-8")
    admin_js = (ROOT / "portal" / "static" / "admin.js").read_text(encoding="utf-8")
    feedback_js = (ROOT / "portal" / "static" / "feedback.js").read_text(encoding="utf-8")
    styles_css = (ROOT / "portal" / "static" / "styles.css").read_text(encoding="utf-8")
    for text in (app_js, admin_js, feedback_js):
        assert "APP_ACCENT_KEYS" not in text
        assert "--app-accent-light" in text
        assert "--app-accent-dark" in text
    assert "--app-accent-light" in styles_css
    assert "--app-accent-dark" in styles_css
    assert '[data-app-key="study"]' not in styles_css

    # Portal catalog loader dynamically exposes every catalog app's exact light/dark jewel accent
    portal_catalog = load_portal_catalog(ROOT)
    assert set(portal_catalog.keys()) == set(cat.apps.keys())
    for key, spec in cat.apps.items():
        assert portal_catalog[key]["name"] == spec.name
        assert portal_catalog[key]["accent_light"] == spec.accent_light
        assert portal_catalog[key]["accent_dark"] == spec.accent_dark


def test_catalog_report_lists_modules_and_bridges(tmp_path: Path) -> None:
    shutil.copy2(ROOT / "catalog.json", tmp_path / "catalog.json")
    report = build_catalog_report(tmp_path, check_runtime=False)
    assert catalog_summary is build_catalog_report
    assert report["status"] == "ok"
    assert len(report["apps"]) == 14
    spending = next(a for a in report["apps"] if a["key"] == "spending")
    assert spending["optional_bridges_from"] == ["portfolio", "memory"]
    assert "optional_bridge_from" not in spending
    giving = next(a for a in report["apps"] if a["key"] == "giving")
    assert giving["optional_bridges_from"] == ["portfolio", "memory"]
    assert "optional_bridge_from" not in giving
    health = next(a for a in report["apps"] if a["key"] == "health")
    assert "PUSH_API_TOKEN" in health["optional_secrets"]
    assert "VAPID_PUBLIC_KEY" in health["optional_envs"]
    focus = next(a for a in report["apps"] if a["key"] == "habits")
    assert focus["optional_bridges_from"] == ["health", "memory"]


def test_catalog_local_overlay_merges_overrides_and_supports_legacy_singular_bridge(
    tmp_path: Path,
) -> None:
    shutil.copy2(ROOT / "catalog.json", tmp_path / "catalog.json")
    local_overlay = {
        "apps": {
            "study": {
                "ports": {"main": 9080},
            },
            "notes": _sample_custom_app(
                extra={
                    "optional_secrets": ["CUSTOM_NOTES_API_KEY"],
                    "consumes_bridge": {
                        "from_app": "portfolio",
                        "url_env": "PORTFOLIO_BRIDGE_URL",
                        "token_env": "PORTFOLIO_BRIDGE_TOKEN",
                    },
                }
            ),
        }
    }
    (tmp_path / "catalog.local.json").write_text(json.dumps(local_overlay), encoding="utf-8")

    cat = load_catalog(tmp_path)
    assert "notes" in cat.apps
    # Nested dict merge keeps artifacts port alongside overridden main port
    assert cat.get("study").ports == {"main": 9080, "artifacts": 8081}

    notes = cat.get("notes")
    assert [b.from_app for b in notes.consumes_bridges] == ["portfolio"]
    assert [b.from_app for b in notes.all_consumed_bridges()] == ["portfolio"]
    assert notes.consumes_bridge is not None and notes.consumes_bridge.from_app == "portfolio"

    report = build_catalog_report(tmp_path, check_runtime=False)
    notes_rep = next(a for a in report["apps"] if a["key"] == "notes")
    assert notes_rep["optional_bridges_from"] == ["portfolio"]
    assert notes_rep["optional_secrets"] == ["CUSTOM_NOTES_API_KEY"]


def test_catalog_validates_bridge_provider_and_unique_identifiers(tmp_path: Path) -> None:
    shutil.copy2(ROOT / "catalog.json", tmp_path / "catalog.json")

    # 1. Consuming a bridge from an app that does not define provides_bridge must fail
    (tmp_path / "catalog.local.json").write_text(
        json.dumps(
            {
                "apps": {
                    "notes": _sample_custom_app(
                        extra={
                            "consumes_bridges": [
                                {
                                    "from_app": "study",
                                    "url_env": "STUDY_BRIDGE_URL",
                                    "token_env": "STUDY_BRIDGE_TOKEN",
                                }
                            ]
                        }
                    )
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="provides_bridge"):
        load_catalog(tmp_path)

    # 2. Duplicate service_name must fail
    (tmp_path / "catalog.local.json").write_text(
        json.dumps({"apps": {"notes": _sample_custom_app(service_name="study-studio")}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate service_name"):
        load_catalog(tmp_path)

    # 3. Duplicate runtime_dir must fail
    (tmp_path / "catalog.local.json").write_text(
        json.dumps({"apps": {"notes": _sample_custom_app(runtime_dir="travel-planner")}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate runtime_dir"):
        load_catalog(tmp_path)

    # 4. Duplicate env_prefix (case-insensitive) must fail
    (tmp_path / "catalog.local.json").write_text(
        json.dumps({"apps": {"notes": _sample_custom_app(env_prefix="study")}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate env_prefix"):
        load_catalog(tmp_path)


def test_get_effective_ports_reads_env_overrides_and_falls_back_cleanly(tmp_path: Path) -> None:
    shutil.copy2(ROOT / "catalog.json", tmp_path / "catalog.json")
    study_dir = tmp_path / "apps" / "study-studio"
    study_dir.mkdir(parents=True)

    cat = load_catalog(tmp_path)
    study = cat.get("study")

    # No .env -> catalog defaults
    assert get_effective_ports(study, tmp_path) == {"main": 8080, "artifacts": 8081}

    # Valid .env overrides reflected in both helper and catalog report
    (study_dir / ".env").write_text("STUDIO_PORT=9180\nARTIFACT_PORT=9181\n", encoding="utf-8")
    assert get_effective_ports(study, tmp_path) == {"main": 9180, "artifacts": 9181}
    report = build_catalog_report(tmp_path, check_runtime=False)
    study_rep = next(a for a in report["apps"] if a["key"] == "study")
    assert study_rep["ports"] == {"main": 9180, "artifacts": 9181}

    # Malformed / out-of-range .env ports gracefully fall back to defaults
    (study_dir / ".env").write_text("STUDIO_PORT=abc\nARTIFACT_PORT=70000\n", encoding="utf-8")
    assert get_effective_ports(study, tmp_path) == {"main": 8080, "artifacts": 8081}


def test_catalog_optional_secrets_deduplicates_across_selected_apps(tmp_path: Path) -> None:
    shutil.copy2(ROOT / "catalog.json", tmp_path / "catalog.json")
    (tmp_path / "catalog.local.json").write_text(
        json.dumps(
            {
                "apps": {
                    "notes": _sample_custom_app(
                        extra={"optional_secrets": ["TIINGO_API_KEY", "CUSTOM_FEED_KEY"]}
                    )
                }
            }
        ),
        encoding="utf-8",
    )
    cat = load_catalog(tmp_path)
    assert catalog_optional_secrets(cat, ["study", "travel"]) == []
    assert catalog_optional_secrets(cat, ["health", "habits", "radar"]) == [
        "PUSH_API_TOKEN",
        "GOOGLE_PLACES_API_KEY",
        "SHARE_API_TOKEN",
    ]
    assert catalog_optional_secrets(cat, ["portfolio", "language", "health"]) == [
        "TIINGO_API_KEY",
        "YOUTUBE_API_KEY",
        "PUSH_API_TOKEN",
    ]
    assert catalog_optional_secrets(cat, ["portfolio", "notes", "language"]) == [
        "TIINGO_API_KEY",
        "CUSTOM_FEED_KEY",
        "YOUTUBE_API_KEY",
    ]


def test_pyproject_slim_dependencies_and_setup_sh_python_pin() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = pyproject["project"]
    assert "six" not in project["description"].lower()

    core_deps = [d.lower() for d in project["dependencies"]]
    for heavy in (
        "fastapi",
        "uvicorn",
        "google-cloud-compute",
        "google-cloud-storage",
        "google-auth",
        "httpx",
        "itsdangerous",
    ):
        assert not any(d.startswith(heavy) for d in core_deps), f"{heavy} should be in [portal], not core deps"

    opt_deps = project["optional-dependencies"]
    portal_deps = [d.lower() for d in opt_deps["portal"]]
    for heavy in (
        "fastapi",
        "uvicorn",
        "google-cloud-compute",
        "google-cloud-storage",
        "google-auth",
        "httpx",
        "itsdangerous",
    ):
        assert any(d.startswith(heavy) for d in portal_deps), f"{heavy} missing from [portal] extra"
    assert "toolbox[portal]" in opt_deps["dev"]

    setup_sh = (ROOT / "setup.sh").read_text(encoding="utf-8")
    assert ".python-version" in setup_sh
    assert "uv venv --python" in setup_sh
    proc = subprocess.run(["sh", "-n", str(ROOT / "setup.sh")], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr


def test_multi_assistant_discovery_shims_exist_and_enforce_safety() -> None:
    shims = [
        ROOT / "AGENTS.md",
        ROOT / "CLAUDE.md",
        ROOT / "GEMINI.md",
        ROOT / ".cursor" / "rules" / "toolbox.mdc",
        ROOT / ".github" / "copilot-instructions.md",
    ]
    required_secret_tokens = (
        "GEMINI_API_KEY",
        "YOUTUBE_API_KEY",
        "PUSH_API_TOKEN",
        "VAPID_PRIVATE_KEY",
        ".env",
    )
    for path in shims:
        assert path.is_file(), f"Missing multi-assistant discovery shim: {path.relative_to(ROOT)}"
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(ROOT)
        assert "NEVER" in text, f"Missing hard prohibition wording in {rel}"
        for token in required_secret_tokens:
            assert token in text, f"Missing secret-safety token {token!r} in {rel}"
        assert ".agents/skills/" in text, f"Missing bundled skills pointer in {rel}"
        if path.name != "AGENTS.md":
            assert "AGENTS.md" in text, f"Missing AGENTS.md pointer in {rel}"
        assert 'autocomplete="off"' in text, f"Missing autofill suppression rule in {rel}"
        assert "filled_black" in text, f"Missing dark-mode Google Sign-In rule in {rel}"

    claude_md = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    assert "@AGENTS.md" in claude_md
    assert "@.agents/rules/toolbox-rules.md" in claude_md

    cursor_mdc = (ROOT / ".cursor" / "rules" / "toolbox.mdc").read_text(encoding="utf-8")
    assert cursor_mdc.startswith("---\n")
    assert "description:" in cursor_mdc
    assert "alwaysApply: true" in cursor_mdc


def test_bundled_agent_skills_and_public_repo_hygiene() -> None:
    entrypoints = [
        ROOT / "AGENTS.md",
        ROOT / "CLAUDE.md",
        ROOT / "GEMINI.md",
        ROOT / ".cursor" / "rules" / "toolbox.mdc",
        ROOT / ".github" / "copilot-instructions.md",
        ROOT / ".agents" / "rules" / "toolbox-rules.md",
        ROOT / "README.md",
    ]
    for path in entrypoints:
        assert path.is_file(), f"Missing agent entrypoint: {path}"

    skill_files: list[Path] = []
    for skill in ("toolbox-ux", "toolbox-hosting", "toolbox-install", "toolbox-customize"):
        skill_file = ROOT / ".agents" / "skills" / skill / "SKILL.md"
        assert skill_file.is_file(), f"Missing bundled skill: {skill}"
        text = skill_file.read_text(encoding="utf-8")
        assert f"name: {skill}" in text
        skill_files.append(skill_file)

    # Generic public-repo hygiene & OAuth guidance checks across shims, rules, skills, and docs
    doc_files = sorted((ROOT / "docs").glob("*.md")) if (ROOT / "docs").is_dir() else []
    oauth_anti_pattern_re = re.compile(r"\b(?:test users|publish app)\b", re.IGNORECASE)
    for path in [*entrypoints, *skill_files, *doc_files]:
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(ROOT)
        assert not _GOOGLE_API_KEY_RE.search(text), f"Real Google API key pattern found in {rel}"
        assert not _GOOGLE_OAUTH_SECRET_RE.search(text), f"Google OAuth client secret found in {rel}"
        assert not _PRIVATE_KEY_HEADER_RE.search(text), f"Private key PEM header found in {rel}"
        assert not oauth_anti_pattern_re.search(text), (
            f"OAuth docs should not instruct Test Users or Publish app in {rel}"
        )
        for match in _EMAIL_RE.finditer(text):
            local = match.group(1).lower()
            domain = match.group(2).lower()
            is_placeholder = (
                domain in _PLACEHOLDER_EMAIL_DOMAINS
                or domain.endswith((".example.com", ".example.org", ".example.net", ".invalid", ".test", ".local"))
                or (domain == "gmail.com" and local in _PLACEHOLDER_EMAIL_LOCALS)
            )
            assert is_placeholder, f"Non-placeholder email {match.group(0)!r} found in {rel}"

    # Verify git never tracks .env files, .setup/, catalog.local.json, or SQLite database files
    tracked = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True).splitlines()
    for rel_path in tracked:
        name = Path(rel_path).name
        assert name not in {".env", ".env.local", "catalog.local.json"}, f"Tracked secret/local file: {rel_path}"
        assert not rel_path.startswith(".setup/"), f"Tracked .setup file: {rel_path}"
        assert not rel_path.endswith(".db"), f"Tracked database file: {rel_path}"

    gitignore_lines = {
        line.strip() for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    }
    assert "catalog.local.json" in gitignore_lines
    assert ".setup/" in gitignore_lines


def test_catalog_accents_and_fallback_metadata_stay_in_sync_with_core() -> None:
    from toolbox_core.config import _FALLBACK_APP_META
    from toolbox_core.ui import _CURATED_APP_ACCENTS

    raw_apps = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))["apps"]
    assert set(_CURATED_APP_ACCENTS.keys()) == set(raw_apps.keys())
    assert set(_FALLBACK_APP_META.keys()) == set(raw_apps.keys())
    for key, entry in raw_apps.items():
        accent = entry["accent"]
        assert _CURATED_APP_ACCENTS[key]["light"].lower() == accent["light"].lower(), key
        assert _CURATED_APP_ACCENTS[key]["dark"].lower() == accent["dark"].lower(), key
        assert _FALLBACK_APP_META[key]["accent_light"].lower() == accent["light"].lower(), key
        assert _FALLBACK_APP_META[key]["accent_dark"].lower() == accent["dark"].lower(), key
        assert _FALLBACK_APP_META[key]["port"] == entry["ports"]["main"], key
