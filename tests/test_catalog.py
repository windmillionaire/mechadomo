"""Tests for catalog.json integrity, portal accent parity, bundled agent skills, and public-repo hygiene."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from suite.catalog import build_catalog_report, load_catalog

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


def test_catalog_loads_all_nine_apps_and_paths_exist() -> None:
    cat = load_catalog(ROOT)
    assert set(cat.apps.keys()) == {"study", "travel", "portfolio", "spending", "health", "focus", "language", "giving", "tax"}
    for key, spec in cat.apps.items():
        assert spec.app_dir(ROOT).is_dir(), f"Missing app dir for {key}: {spec.path}"
        assert (spec.app_dir(ROOT) / "pyproject.toml").is_file()
        assert (spec.app_dir(ROOT) / "tests" / "test_autofill_hygiene.py").is_file()


def test_catalog_accent_keys_match_portal_static_assets() -> None:
    cat = load_catalog(ROOT)
    app_js = (ROOT / "portal" / "static" / "app.js").read_text(encoding="utf-8")
    admin_js = (ROOT / "portal" / "static" / "admin.js").read_text(encoding="utf-8")
    feedback_js = (ROOT / "portal" / "static" / "feedback.js").read_text(encoding="utf-8")
    styles_css = (ROOT / "portal" / "static" / "styles.css").read_text(encoding="utf-8")
    for key in cat.apps:
        assert f'"{key}"' in app_js
        assert f'"{key}"' in admin_js
        assert f'"{key}"' in feedback_js
        assert f'data-app-key="{key}"' in styles_css


def test_catalog_report_lists_modules_and_bridges() -> None:
    report = build_catalog_report(ROOT, check_runtime=False)
    assert report["status"] == "ok"
    assert len(report["apps"]) == 9
    spending = next(a for a in report["apps"] if a["key"] == "spending")
    assert spending["optional_bridge_from"] == "portfolio"
    giving = next(a for a in report["apps"] if a["key"] == "giving")
    assert giving["optional_bridge_from"] == "portfolio"
    tax = next(a for a in report["apps"] if a["key"] == "tax")
    assert tax["optional_bridges_from"] == ["portfolio", "giving", "spending"]


def test_bundled_agent_skills_and_public_repo_hygiene() -> None:
    entrypoints = [
        ROOT / "AGENTS.md",
        ROOT / "CLAUDE.md",
        ROOT / ".agents" / "rules" / "toolbox-rules.md",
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

    # Generic public-repo hygiene checks across bundled skills, entrypoints, and docs
    doc_files = sorted((ROOT / "docs").glob("*.md")) if (ROOT / "docs").is_dir() else []
    for path in [*entrypoints, *skill_files, *doc_files]:
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(ROOT)
        assert not _GOOGLE_API_KEY_RE.search(text), f"Real Google API key pattern found in {rel}"
        assert not _GOOGLE_OAUTH_SECRET_RE.search(text), f"Google OAuth client secret found in {rel}"
        assert not _PRIVATE_KEY_HEADER_RE.search(text), f"Private key PEM header found in {rel}"
        for match in _EMAIL_RE.finditer(text):
            local = match.group(1).lower()
            domain = match.group(2).lower()
            is_placeholder = (
                domain in _PLACEHOLDER_EMAIL_DOMAINS
                or domain.endswith((".example.com", ".example.org", ".example.net", ".invalid", ".test", ".local"))
                or (domain == "gmail.com" and local in _PLACEHOLDER_EMAIL_LOCALS)
            )
            assert is_placeholder, f"Non-placeholder email {match.group(0)!r} found in {rel}"

    # Verify git never tracks .env files, .setup/, or SQLite database files
    tracked = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True).splitlines()
    for rel_path in tracked:
        name = Path(rel_path).name
        assert name not in {".env", ".env.local"}, f"Tracked secret env file: {rel_path}"
        assert not rel_path.startswith(".setup/"), f"Tracked .setup file: {rel_path}"
        assert not rel_path.endswith(".db"), f"Tracked database file: {rel_path}"
