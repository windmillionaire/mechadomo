"""Tests for app scaffolding, dev tools, extensible Docker sandbox, and toolbox-core auto-install."""

from __future__ import annotations

import base64
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import suite.agent_mode as agent_mode
from suite.catalog import load_catalog
from suite.dev_tools import (
    _P256_A,
    _P256_P,
    generate_vapid_keypair,
    run_dev_server,
    run_push_setup,
    run_suite_tests,
    run_ui_lab,
    run_wake_setup,
)
from suite.scaffold import _JEWEL_PALETTE, scaffold_app

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_scaffold_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    shutil.copy2(REPO_ROOT / "catalog.json", root / "catalog.json")
    (root / "packages").mkdir()
    (root / "packages" / "toolbox-core").symlink_to(REPO_ROOT / "packages" / "toolbox-core")
    if (REPO_ROOT / "types").is_dir():
        (root / "types").symlink_to(REPO_ROOT / "types")
    return root


def test_scaffold_app_generates_passing_app_and_registers_in_catalog_local(tmp_path: Path) -> None:
    root = _make_scaffold_repo(tmp_path)
    orig_catalog = (root / "catalog.json").read_text(encoding="utf-8")

    res1 = scaffold_app(root, "meals", "Meal Planner", tagline="Family meal prep & recipes")
    assert res1["ok"] is True
    assert res1["port"] == 8230
    assert res1["path"] == "apps-local/meals"
    assert res1["tracked"] is False
    assert (root / "catalog.local.json").is_file()
    assert (root / "apps-local" / ".gitignore").is_file()
    # Root catalog.json is never mutated so git pull never conflicts
    assert (root / "catalog.json").read_text(encoding="utf-8") == orig_catalog

    # Catalog loader picks up the newly scaffolded app automatically
    cat = load_catalog(root)
    assert "meals" in cat.apps
    assert cat.get("meals").main_port == 8230
    assert cat.get("meals").path == "apps-local/meals"

    # A second scaffolded app gets the next unused port (8240) and distinct jewel accent
    res2 = scaffold_app(root, "books", "Book Club", tagline="Reading list")
    assert res2["ok"] is True
    assert res2["port"] == 8240
    assert res2["path"] == "apps-local/books"
    assert res2["accent"]["light"] != res1["accent"]["light"]

    # Explicit tracked=True scaffolds under apps/<key>
    res_tracked = scaffold_app(root, "recipes", "Recipes", tracked=True)
    assert res_tracked["ok"] is True
    assert res_tracked["tracked"] is True
    assert res_tracked["path"] == "apps/recipes"
    assert (root / "apps" / "recipes" / "app" / "main.py").is_file()

    # Actually run the generated test_app.py (including assert_ux_and_autofill_hygiene!)
    meals_dir = root / "apps-local" / "meals"
    meals_pyproject = (meals_dir / "pyproject.toml").read_text(encoding="utf-8")
    assert '"personal-toolbox-core>=0.1.0"' in meals_pyproject
    assert "[tool.uv.sources]" in meals_pyproject
    assert 'personal-toolbox-core = { path = "../../packages/toolbox-core", editable = true }' in meals_pyproject
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(meals_dir), str(REPO_ROOT / "packages" / "toolbox-core")])
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-v", str(meals_dir / "tests" / "test_app.py")],
        cwd=str(meals_dir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Generated app tests failed:\n{proc.stdout}\n{proc.stderr}"

    # Verify suite.dev_tools.run_suite_tests runs ruff + ty + node --check + oxlint + pytest cleanly on it
    suite_res = run_suite_tests(root, app_keys=["meals"], include_root=False, include_core=False)
    assert suite_res["ok"] is True, json.dumps(suite_res, indent=2)
    checks = {c["name"]: c for c in suite_res["targets"]["apps"]["meals"]["checks"]}
    assert checks["pytest"]["ok"] is True
    assert checks["ty"]["ok"] is True
    assert not checks["ty"].get("skipped")
    assert checks["node --check"]["ok"] is True
    assert checks["node --check"]["files_checked"] >= 4
    assert checks["oxlint"]["ok"] is True


def test_run_dev_server_isolates_ephemeral_data_and_never_leaks_secret(tmp_path: Path) -> None:
    root = _make_scaffold_repo(tmp_path)
    scaffold_app(root, "meals", "Meal Planner")
    meals_dir = root / "apps-local" / "meals"
    prod_env = meals_dir / ".env"
    prod_env.write_text("MEALS_PORT=8200\nAPP_SECRET_KEY=prod-secret-untouched\n", encoding="utf-8")

    captured: dict[str, Any] = {}

    def _fake_runner(cmd: list[str], *, cwd: str, env: dict[str, str], check: bool) -> Any:
        captured["cmd"] = cmd
        captured["cwd"] = cwd
        captured["env"] = dict(env)
        captured["data_dir_exists_during_run"] = Path(env["DATA_DIR"]).is_dir()
        return subprocess.CompletedProcess(cmd, 0)

    res = run_dev_server(
        root,
        "meals",
        ephemeral=True,
        email="DevUser@Example.com",
        runner=_fake_runner,
    )
    assert res["ok"] is True
    assert res["app"] == "meals"
    assert res["ephemeral"] is True
    assert res["email"] == "devuser@example.com"
    assert 1 <= res["port"] <= 65535
    assert captured["data_dir_exists_during_run"] is True
    assert captured["env"]["MEALS_DEV_BYPASS_EMAIL"] == "devuser@example.com"
    assert captured["env"]["MEALS_ORIGIN"] == f"http://127.0.0.1:{res['port']}"
    # Ephemeral data dir cleaned up after exit, prod .env untouched, APP_SECRET_KEY never printed
    assert not Path(res["data_dir"]).exists()
    assert prod_env.read_text(encoding="utf-8") == "MEALS_PORT=8200\nAPP_SECRET_KEY=prod-secret-untouched\n"
    assert captured["env"]["APP_SECRET_KEY"] not in json.dumps(res)


def test_wake_setup_and_push_setup_0600_files_merged_routes_and_zero_secret_leak(tmp_path: Path) -> None:
    root = _make_scaffold_repo(tmp_path)
    # Mark focus + health as configured on custom domain
    for app_dir, env_text in (
        ("habits", "BASE_DOMAIN=mybox.example.com\nHABITS_ORIGIN=https://habits.mybox.example.com\n"),
        ("health-tracker", "BASE_DOMAIN=mybox.example.com\nHEALTH_ORIGIN=https://health.mybox.example.com\n"),
    ):
        p = root / "apps" / app_dir / ".env"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(env_text, encoding="utf-8")

    # Wake setup
    sync_env = tmp_path / "sync.env"
    wk = run_wake_setup(root, write_sync_env=sync_env)
    assert wk["ok"] is True
    assert wk["sync_token_written"] is True
    assert wk["sync_token_reused"] is False
    assert wk["app_routes"] == {
        "health.mybox.example.com": "health",
        "habits.mybox.example.com": "habits",
    }
    assert stat.S_IMODE(sync_env.stat().st_mode) == 0o600
    raw_sync = sync_env.read_text(encoding="utf-8")
    token = [ln.split("=", 1)[1] for ln in raw_sync.splitlines() if ln.startswith("SYNC_TOKEN=")][0]
    assert len(token) == 64
    assert token not in json.dumps(wk)
    assert "--data-file=-" in wk["commands"]["gcloud_secret_upload"]

    # Re-run reuses existing SYNC_TOKEN
    wk2 = run_wake_setup(root, write_sync_env=sync_env)
    assert wk2["sync_token_reused"] is True
    token2 = [
        ln.split("=", 1)[1]
        for ln in sync_env.read_text(encoding="utf-8").splitlines()
        if ln.startswith("SYNC_TOKEN=")
    ][0]
    assert token2 == token

    # Push setup
    push_env = tmp_path / "push.env"
    ps = run_push_setup(root, write_env=push_env, app_key="health")
    assert ps["ok"] is True
    assert ps["secrets_written"] is True
    assert ps["app_routes"] == wk["app_routes"]
    assert stat.S_IMODE(push_env.stat().st_mode) == 0o600

    # Validate generated RFC 8292 P-256 public key (uncompressed 65-byte SEC1 point on curve!)
    pub_b64 = ps["vapid_public_key"]
    pad = "=" * ((4 - len(pub_b64) % 4) % 4)
    pub_bytes = base64.urlsafe_b64decode(pub_b64 + pad)
    assert len(pub_bytes) == 65 and pub_bytes[0] == 4
    x = int.from_bytes(pub_bytes[1:33], "big")
    y = int.from_bytes(pub_bytes[33:65], "big")
    p256_b = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
    assert (y * y - (pow(x, 3, _P256_P) + _P256_A * x + p256_b)) % _P256_P == 0

    # Ensure private VAPID key and PUSH_API_TOKEN never appear in output
    kv = dict(
        ln.split("=", 1)
        for ln in push_env.read_text(encoding="utf-8").splitlines()
        if "=" in ln and not ln.startswith("#")
    )
    assert kv["VAPID_PUBLIC_KEY"] == pub_b64
    assert kv["VAPID_PRIVATE_KEY"] not in json.dumps(ps)
    assert kv["PUSH_API_TOKEN"] not in json.dumps(ps)
    assert any("npx cf workers secrets update PUSH_API_TOKEN" in c for c in ps["commands"]["worker_secrets_update"])

    # Verify standalone generate_vapid_keypair returns all 3 keys
    direct = generate_vapid_keypair()
    assert set(direct.keys()) == {"VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "PUSH_API_TOKEN"}

    # Push setup with omitted app_key or app_key="all" emits hints for ALL catalog apps declaring PUSH_API_TOKEN
    ps_all = run_push_setup(root, write_env=push_env)
    assert ps_all["ok"] is True
    assert ps_all["app"] == "all"
    assert ps_all["push_apps"] == ["health", "habits", "decisions", "radar", "memory"]
    hints = ps_all["commands"]["app_env_hints"]
    assert set(hints.keys()) == {"health", "habits", "decisions", "radar", "memory"}
    assert "PUSH_WORKER_URL is optional" in ps_all["commands"]["app_env_hint"]
    assert "ORIGIN" in ps_all["commands"]["app_env_hint"]
    for k, origin_var, sub in (
        ("health", "HEALTH_ORIGIN", "health"),
        ("habits", "HABITS_ORIGIN", "habits"),
        ("decisions", "DECISIONS_ORIGIN", "decisions"),
        ("radar", "RADAR_ORIGIN", "radar"),
        ("memory", "MEMORY_ORIGIN", "memory"),
    ):
        assert "PUSH_WORKER_URL is optional" in hints[k]
        assert origin_var in hints[k]
        assert f"https://{sub}.mybox.example.com" in hints[k]

    ps_explicit_all = run_push_setup(root, write_env=push_env, app_key="all", dry_run=True)
    assert ps_explicit_all["push_apps"] == ["health", "habits", "decisions", "radar", "memory"]

    ps_focus = run_push_setup(root, write_env=push_env, app_key="habits", dry_run=True)
    assert ps_focus["app"] == "habits"
    assert ps_focus["push_apps"] == ["habits"]
    assert list(ps_focus["commands"]["app_env_hints"].keys()) == ["habits"]
    assert "HABITS_ORIGIN" in ps_focus["commands"]["app_env_hint"]
    assert "PUSH_WORKER_URL is optional" in ps_focus["commands"]["app_env_hint"]


def test_extensible_docker_sandbox_and_toolbox_core_venv_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Verify docker/agent.Dockerfile has optional EXTRA_APT/PIP layers after /opt/study-venv
    dockerfile_text = (REPO_ROOT / "docker" / "agent.Dockerfile").read_text(encoding="utf-8")
    assert 'ARG EXTRA_APT_PACKAGES=""' in dockerfile_text
    assert 'ARG EXTRA_PIP_PACKAGES=""' in dockerfile_text
    assert dockerfile_text.index("EXTRA_APT_PACKAGES") > dockerfile_text.index("/opt/study-venv")
    assert dockerfile_text.index("EXTRA_PIP_PACKAGES") > dockerfile_text.index("/opt/study-venv")

    # 2. Verify build_agent_image reads .setup/sandbox.json, handles agent.local.Dockerfile, writes .setup/agent-image.sha
    root = tmp_path / "sandbox_repo"
    (root / "docker").mkdir(parents=True)
    (root / ".setup").mkdir(parents=True)
    shutil.copy2(REPO_ROOT / "catalog.json", root / "catalog.json")
    (root / "docker" / "agent.Dockerfile").write_text("FROM ubuntu:24.04\n", encoding="utf-8")
    (root / ".setup" / "sandbox.json").write_text(
        json.dumps({"extra_apt_packages": ["graphviz"], "extra_pip_packages": ["polars>=1.0"]}),
        encoding="utf-8",
    )

    cmds: list[list[str]] = []

    def _fake_run(cmd: list[str], *args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        cmds.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(agent_mode.subprocess, "run", _fake_run)

    agent_mode.build_agent_image(root)
    assert len(cmds) == 1
    assert "EXTRA_APT_PACKAGES=graphviz" in cmds[0]
    assert "EXTRA_PIP_PACKAGES=polars>=1.0" in cmds[0]
    sha_file = root / ".setup" / "agent-image.sha"
    assert sha_file.is_file()
    sha1 = sha_file.read_text(encoding="utf-8").strip()
    assert len(sha1) == 64

    # Stacking docker/agent.local.Dockerfile (FROM study-agent:latest) builds base then local
    cmds.clear()
    (root / "docker" / "agent.local.Dockerfile").write_text(
        "FROM study-agent:latest\nRUN echo extra\n",
        encoding="utf-8",
    )
    agent_mode.build_agent_image(root)
    assert len(cmds) == 2
    assert str(root / "docker" / "agent.Dockerfile") in cmds[0]
    assert str(root / "docker" / "agent.local.Dockerfile") in cmds[1]
    assert "BASE_IMAGE=study-agent:latest" in cmds[1]
    sha2 = sha_file.read_text(encoding="utf-8").strip()
    assert sha2 != sha1

    # Standalone docker/agent.local.Dockerfile builds directly in 1 pass
    cmds.clear()
    (root / "docker" / "agent.local.Dockerfile").write_text(
        "FROM ubuntu:24.04\nRUN echo standalone\n",
        encoding="utf-8",
    )
    agent_mode.build_agent_image(root)
    assert len(cmds) == 1
    assert str(root / "docker" / "agent.local.Dockerfile") in cmds[0]

    # Unsafe package name in sandbox.json is rejected
    (root / ".setup" / "sandbox.json").write_text(
        json.dumps({"extra_apt_packages": ["graphviz; rm -rf /"]}),
        encoding="utf-8",
    )
    with pytest.raises(agent_mode.SetupError, match="Unsafe package"):
        agent_mode.build_agent_image(root)

    # 3. Verify _ensure_app_venv installs local packages/toolbox-core together with .[dev] on fresh venvs
    #    and backfills pre-existing venvs with --no-deps
    venv_root = tmp_path / "venv_repo"
    app_dir = venv_root / "apps" / "demo-app"
    venv_py = app_dir / ".venv" / "bin" / "python"
    venv_py.parent.mkdir(parents=True)
    venv_py.write_text("#!/bin/sh\n", encoding="utf-8")
    core_dir = venv_root / "packages" / "toolbox-core"
    core_dir.mkdir(parents=True)
    (core_dir / "pyproject.toml").write_text("[project]\nname='personal-toolbox-core'\n", encoding="utf-8")

    # 3a. Fresh venv: fastapi missing -> single install passes -e <core_dir> BEFORE -e .[dev]
    fresh_cmds: list[list[str]] = []

    def _fake_fresh_venv_run(cmd: list[str], *args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        fresh_cmds.append(list(cmd))
        if len(cmd) >= 3 and cmd[1] == "-c" and cmd[2] == "import fastapi":
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="ModuleNotFoundError")
        if len(cmd) >= 3 and cmd[1] == "-c" and "toolbox_core" in cmd[2]:
            return subprocess.CompletedProcess(
                cmd, 0, stdout=str(core_dir.resolve() / "toolbox_core" / "__init__.py") + "\n", stderr=""
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(agent_mode.subprocess, "run", _fake_fresh_venv_run)
    monkeypatch.setattr(agent_mode.shutil, "which", lambda name: "/usr/bin/uv" if name == "uv" else None)

    agent_mode._ensure_app_venv(app_dir, root_dir=venv_root)
    fresh_install_cmds = [c for c in fresh_cmds if "install" in c]
    assert len(fresh_install_cmds) == 1
    assert fresh_install_cmds[0] == [
        "uv",
        "pip",
        "install",
        "--quiet",
        "--python",
        str(venv_py),
        "-e",
        str(core_dir),
        "-e",
        ".[dev]",
    ]

    # 3b. Pre-existing venv: fastapi installed, toolbox_core NOT installed yet -> --no-deps -e <core_dir>
    venv_cmds: list[list[str]] = []

    def _fake_venv_run(cmd: list[str], *args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        venv_cmds.append(list(cmd))
        if len(cmd) >= 3 and cmd[1] == "-c" and "toolbox_core" in cmd[2]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="ModuleNotFoundError")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(agent_mode.subprocess, "run", _fake_venv_run)
    monkeypatch.setattr(agent_mode.shutil, "which", lambda name: "/usr/bin/uv" if name == "uv" else None)

    agent_mode._ensure_app_venv(app_dir, root_dir=venv_root)
    install_cmds = [c for c in venv_cmds if "install" in c]
    assert len(install_cmds) == 1
    assert install_cmds[0][:6] == ["uv", "pip", "install", "--quiet", "--python", str(venv_py)]
    assert "--no-deps" in install_cmds[0]
    assert "-e" in install_cmds[0]
    assert str(core_dir) in install_cmds[0]


def test_jewel_palette_is_fresh_and_wcag_aa_compliant() -> None:
    cat = load_catalog(REPO_ROOT)
    used_lights = {s.accent_light.lower() for s in cat.apps.values() if s.accent_light}
    used_darks = {s.accent_dark.lower() for s in cat.apps.values() if s.accent_dark}
    assert len(_JEWEL_PALETTE) >= 8

    def _lum(hx: str) -> float:
        r, g, b = (int(hx[i : i + 2], 16) / 255.0 for i in (1, 3, 5))

        def _lin(c: float) -> float:
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

        return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)

    def _contrast(a: str, b: str) -> float:
        hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
        return (hi + 0.05) / (lo + 0.05)

    for name, light, dark, dark_fg in _JEWEL_PALETTE:
        assert light.lower() not in used_lights, f"{name} light {light} collides with catalog.json"
        assert dark.lower() not in used_darks, f"{name} dark {dark} collides with catalog.json"
        assert _contrast(light, "#ffffff") >= 4.5, f"{name} light fails WCAG AA on white"
        assert _contrast(light, "#f8f7f4") >= 4.5, f"{name} light fails WCAG AA on warm paper"
        assert _contrast(dark, "#1b1e23") >= 4.5, f"{name} dark fails WCAG AA on charcoal"
        assert _contrast(dark, dark_fg) >= 4.5, f"{name} dark_fg fails WCAG AA on dark accent"


@pytest.mark.parametrize("template", ["minimal", "advisor", "studio"])
def test_scaffold_templates_generate_thin_contract_passing_apps(
    tmp_path: Path, template: str
) -> None:
    import suite.dev_tools as dev_tools

    root = _make_scaffold_repo(tmp_path)
    key = f"demo-{template}"
    res = scaffold_app(root, key, f"Demo {template.title()}", template=template)
    assert res["ok"] is True
    assert res["template"] == template

    cat = load_catalog(root)
    assert cat.get(key).group == ("studio" if template == "studio" else "advisor")

    app_dir = root / "apps-local" / key
    assert (app_dir / "app" / "db.py").is_file()
    assert (app_dir / "app" / "static" / "icon.svg").is_file()
    assert (app_dir / "app" / "static" / "manifest.json").is_file()
    assert (app_dir / "app" / "static" / "js" / "dom.js").is_file()
    assert (app_dir / "app" / "routes" / "deps.py").is_file()

    # Zero raw sqlite3.connect handles or PRAGMA journal_mode in generated backend code
    all_py = "\n".join(p.read_text(encoding="utf-8") for p in sorted((app_dir / "app").rglob("*.py")))
    assert "sqlite3.connect(" not in all_py
    assert "PRAGMA journal_mode" not in all_py
    assert "SQLiteDatabase" in (app_dir / "app" / "db.py").read_text(encoding="utf-8")
    assert "run_migrations" in (app_dir / "app" / "db.py").read_text(encoding="utf-8")
    assert "openapi_url=None" in (app_dir / "app" / "main.py").read_text(encoding="utf-8")
    assert "register_settings_routes(" in (app_dir / "app" / "main.py").read_text(encoding="utf-8")
    index_html = (app_dir / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "/static/icon.svg" in index_html
    assert '<tb-settings-modal id="settings-modal"></tb-settings-modal>' in index_html
    app_js = (app_dir / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "initToolboxTimezone(" in app_js
    assert "initSettingsModal(" in app_js
    assert "/static/icon.svg" in (app_dir / "app" / "static" / "manifest.json").read_text(encoding="utf-8")

    test_app_src = (app_dir / "tests" / "test_app.py").read_text(encoding="utf-8")
    for flag in (
        "strict_auth_csrf=True",
        "strict_sqlite_chassis=True",
        "strict_multipart_uploads=True",
        "strict_runtime_security=True",
        "strict_settings_contract=True",
        f"strict_advisor_chassis={template == 'advisor'!r}",
    ):
        assert flag in test_app_src

    if template == "advisor":
        assert "AdvisorStoreMixin" in (app_dir / "app" / "db.py").read_text(encoding="utf-8")
        assert (app_dir / "app" / "prompts.py").is_file()
        assert (app_dir / "app" / "static" / "js" / "advisor.js").is_file()
        assert (app_dir / "app" / "routes" / "items.py").is_file()
    elif template == "studio":
        assert not (app_dir / "app" / "prompts.py").exists()
        assert (app_dir / "app" / "static" / "js" / "workspaces.js").is_file()
        assert (app_dir / "app" / "routes" / "workspaces.py").is_file()
    else:
        assert not (app_dir / "app" / "prompts.py").exists()
        assert (app_dir / "app" / "static" / "js" / "items.js").is_file()
        assert (app_dir / "app" / "routes" / "items.py").is_file()

    suite_res = run_suite_tests(root, app_keys=[key], include_root=False, include_core=False)
    assert suite_res["ok"] is True, json.dumps(suite_res, indent=2)
    checks = {c["name"]: c for c in suite_res["targets"]["apps"][key]["checks"]}
    assert checks["pytest"]["ok"] is True
    assert checks["ruff"]["ok"] is True
    assert checks["ty"]["ok"] is True
    assert not checks["ty"].get("skipped")
    assert checks["node --check"]["ok"] is True
    assert checks["oxlint"]["ok"] is True

    # Verify tsc --noEmit --checkJs passes on the scaffolded app's static JS modules
    tsc_cmd = dev_tools._find_tsc_cmd(REPO_ROOT)
    if tsc_cmd:
        tsconfig_data = json.loads((REPO_ROOT / "tsconfig.json").read_text(encoding="utf-8"))
        tsconfig_data["include"] = [
            "types/toolbox-globals.d.ts",
            "packages/toolbox-core/toolbox_core/ui/static/*.js",
            f"apps-local/{key}/app/static/**/*.js",
        ]
        scaffold_tsconfig = root / f"tsconfig.{key}.json"
        scaffold_tsconfig.write_text(json.dumps(tsconfig_data, indent=2) + "\n", encoding="utf-8")
        tsc_proc = subprocess.run(
            [*tsc_cmd, "-p", str(scaffold_tsconfig)],
            cwd=str(root),
            capture_output=True,
            text=True,
            check=False,
        )
        assert tsc_proc.returncode == 0, (
            f"tsc --noEmit --checkJs failed for {template} template:\n"
            f"{tsc_proc.stdout}\n{tsc_proc.stderr}"
        )


def test_ui_lab_runner_and_cli_dispatch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import suite.__main__ as suite_cli

    # Direct run_ui_lab with dry_run
    dry = run_ui_lab(REPO_ROOT, port=8311, open_browser=False, dry_run=True)
    assert dry["ok"] is True
    assert dry["status"] == "dry_run"
    assert dry["port"] == 8311
    assert dry["url"] == "http://127.0.0.1:8311/_toolbox/lab"

    # Direct run_ui_lab invokes app_factory + uvicorn_runner cleanly
    seen: dict[str, Any] = {}

    def _fake_uvicorn(app: Any, *, host: str, port: int) -> None:
        seen["app"] = app
        seen["host"] = host
        seen["port"] = port

    res = run_ui_lab(
        REPO_ROOT,
        port=8312,
        open_browser=False,
        dry_run=False,
        uvicorn_runner=_fake_uvicorn,
    )
    assert res["ok"] is True
    assert seen["host"] == "127.0.0.1"
    assert seen["port"] == 8312
    assert seen["app"] is not None

    # CLI dispatch `./setup.sh ui-lab --port 8315 --no-browser --dry-run --json`
    rc = suite_cli.main(
        ["ui-lab", "--port", "8315", "--no-browser", "--dry-run", "--json"],
        root_dir=REPO_ROOT,
    )
    assert rc == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["ok"] is True
    assert cli_out["port"] == 8315
    assert cli_out["url"] == "http://127.0.0.1:8315/_toolbox/lab"

    # CLI dispatch `./setup.sh scaffold --template minimal --json`
    root = _make_scaffold_repo(tmp_path)
    rc_sc = suite_cli.main(
        ["scaffold", "notes", "--name", "Notes", "--template", "minimal", "--json"],
        root_dir=root,
    )
    assert rc_sc == 0
    sc_out = json.loads(capsys.readouterr().out)
    assert sc_out["ok"] is True
    assert sc_out["template"] == "minimal"

    # CLI dispatch `./setup.sh push-setup` (omitted --app, --all, and --app focus)
    rc_ps_default = suite_cli.main(["push-setup", "--dry-run", "--json"], root_dir=root)
    assert rc_ps_default == 0
    ps_default_out = json.loads(capsys.readouterr().out)
    assert ps_default_out["push_apps"] == ["health", "habits", "decisions", "radar", "memory"]

    rc_ps_all = suite_cli.main(["push-setup", "--all", "--dry-run", "--json"], root_dir=root)
    assert rc_ps_all == 0
    ps_all_out = json.loads(capsys.readouterr().out)
    assert ps_all_out["push_apps"] == ["health", "habits", "decisions", "radar", "memory"]

    rc_ps_focus = suite_cli.main(
        ["push-setup", "--app", "habits", "--dry-run", "--json"], root_dir=root
    )
    assert rc_ps_focus == 0
    ps_focus_out = json.loads(capsys.readouterr().out)
    assert ps_focus_out["app"] == "habits"
    assert ps_focus_out["push_apps"] == ["habits"]


@pytest.mark.parametrize("template", ["advisor", "studio"])
def test_scaffold_special_characters_escape_cleanly_and_stream_tests_pass(
    tmp_path: Path, template: str
) -> None:
    import tomllib

    root = _make_scaffold_repo(tmp_path)
    key = f"quoted-{template}"
    special_name = 'Quoted & <Safe> "App"'
    special_tagline = 'Notes for "A & B" <team>'
    res = scaffold_app(root, key, special_name, tagline=special_tagline, template=template)
    assert res["ok"] is True

    app_dir = root / "apps-local" / key
    # pyproject.toml parses cleanly with valid TOML escaping
    pyproject_data = tomllib.loads((app_dir / "pyproject.toml").read_text(encoding="utf-8"))
    assert special_name in pyproject_data["project"]["description"]

    # index.html properly escapes &, <, >
    html_text = (app_dir / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "Quoted &amp; &lt;Safe&gt;" in html_text
    assert "<Safe>" not in html_text

    # config.py delegates to BaseToolboxSettings which carries all sandbox & auth_mode fields
    config_text = (app_dir / "app" / "config.py").read_text(encoding="utf-8")
    assert "BaseToolboxSettings" in config_text
    from toolbox_core.config import load_base_settings

    loaded_cfg = load_base_settings(key, special_name, special_tagline, "TEST", 8299, app_dir=app_dir)
    for field_name in ("admin_auth_mode", "admin_gemini_dir", "agent_image", "sandbox_network", "users_dir"):
        assert hasattr(loaded_cfg, field_name)

    # Generated ruff + node --check + oxlint + pytest (including mocked streaming, cancel, and Studio ownership 404!) pass
    suite_res = run_suite_tests(root, app_keys=[key], include_root=False, include_core=False)
    assert suite_res["ok"] is True, json.dumps(suite_res, indent=2)
    checks = {c["name"]: c for c in suite_res["targets"]["apps"][key]["checks"]}
    assert checks["pytest"]["ok"] is True
    assert checks["ruff"]["ok"] is True
    assert checks["ty"]["ok"] is True
    assert not checks["ty"].get("skipped")
    assert checks["node --check"]["ok"] is True
    assert checks["oxlint"]["ok"] is True


def test_dev_server_overrides_extra_ports_and_wake_setup_grants_group_read(tmp_path: Path) -> None:
    root = _make_scaffold_repo(tmp_path)
    (root / "apps" / "study-studio").mkdir(parents=True)
    (root / "apps" / "learn").mkdir(parents=True)

    captured_envs: dict[str, dict[str, str]] = {}

    def _capture(app_key: str) -> Any:
        def _runner(cmd: list[str], *, cwd: str, env: dict[str, str], check: bool) -> Any:
            captured_envs[app_key] = dict(env)
            return subprocess.CompletedProcess(cmd, 0)

        return _runner

    res_study = run_dev_server(root, "study", ephemeral=True, runner=_capture("study"))
    res_learn = run_dev_server(root, "learn", ephemeral=True, runner=_capture("learn"))

    assert res_study["ok"] is True and res_learn["ok"] is True
    study_art = int(captured_envs["study"]["ARTIFACT_PORT"])
    learn_art = int(captured_envs["learn"]["LEARN_ARTIFACT_PORT"])
    assert study_art != res_study["port"]
    assert learn_art != res_learn["port"]
    assert captured_envs["study"]["ARTIFACT_ORIGIN"] == f"http://127.0.0.1:{study_art}"
    assert captured_envs["learn"]["LEARN_ARTIFACT_ORIGIN"] == f"http://127.0.0.1:{learn_art}"
    assert res_study["extra_ports"]["artifacts"] == study_art
    assert res_learn["extra_ports"]["artifacts"] == learn_art

    # wake-setup host_sync_env_install grants group read so non-root CLI can read SYNC_TOKEN
    wk = run_wake_setup(root, write_sync_env=tmp_path / "sync.env", dry_run=True)
    install_cmd = wk["commands"]["host_sync_env_install"]
    assert "0750" in install_cmd
    assert "0640" in install_cmd
    assert " -g " in install_cmd


def test_ty_check_discovery_command_layout_and_error_detection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import suite.dev_tools as dev_tools

    # 1. Discovery priority: root .venv/bin/ty > python_exe sibling > PATH ty > uvx ty > None
    fake_root = tmp_path / "fake_root"
    fake_root.mkdir()
    fake_py_dir = tmp_path / "alt_venv" / "bin"
    fake_py_dir.mkdir(parents=True)
    fake_py = str(fake_py_dir / "python")

    monkeypatch.setattr(dev_tools.shutil, "which", lambda _name: None)
    assert dev_tools._find_ty_cmd(fake_root, fake_py) is None
    skipped = dev_tools._run_ty_check(
        ["suite"],
        root=fake_root,
        python_exe=fake_py,
        extra_search_paths=[fake_root],
        cwd=fake_root,
    )
    assert skipped == {"name": "ty", "ok": True, "skipped": True, "reason": "ty not installed"}

    monkeypatch.setattr(
        dev_tools.shutil,
        "which",
        lambda name: "/usr/local/bin/uvx" if name == "uvx" else None,
    )
    assert dev_tools._find_ty_cmd(fake_root, fake_py) == ["/usr/local/bin/uvx", "ty"]

    monkeypatch.setattr(
        dev_tools.shutil,
        "which",
        lambda name: "/usr/bin/ty" if name == "ty" else "/usr/local/bin/uvx",
    )
    assert dev_tools._find_ty_cmd(fake_root, fake_py) == ["/usr/bin/ty"]

    sibling_ty = fake_py_dir / "ty"
    sibling_ty.write_text("#!/bin/sh\n", encoding="utf-8")
    assert dev_tools._find_ty_cmd(fake_root, fake_py) == [str(sibling_ty)]

    root_ty = fake_root / ".venv" / "bin" / "ty"
    root_ty.parent.mkdir(parents=True)
    root_ty.write_text("#!/bin/sh\n", encoding="utf-8")
    assert dev_tools._find_ty_cmd(fake_root, fake_py) == [str(root_ty)]

    # 2. Verify exact ty command layout across root, toolbox-core, and per-app targets
    monkeypatch.undo()
    layout_base = tmp_path / "layout"
    layout_base.mkdir()
    layout_root = _make_scaffold_repo(layout_base)
    for pkg in ("suite", "portal", "host"):
        (layout_root / pkg).mkdir()
    scaffold_app(layout_root, "notes", "Notes", template="minimal")
    notes_dir = layout_root / "apps-local" / "notes"
    app_venv_py = notes_dir / ".venv" / "bin" / "python"
    app_venv_py.parent.mkdir(parents=True)
    app_venv_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    app_venv_py.chmod(0o755)
    scaffold_app(layout_root, "uninstalled", "Uninstalled", template="minimal")

    captured_ty_cmds: list[tuple[Path, list[str]]] = []
    real_run_check = dev_tools._run_check

    def _recording_run_check(
        name: str,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        timeout: int = 180,
    ) -> dict[str, Any]:
        if name == "ty":
            captured_ty_cmds.append((cwd, list(cmd)))
        return {"name": name, "ok": True, "returncode": 0, "output": ""}

    monkeypatch.setattr(dev_tools, "_find_ruff_cmd", lambda _r, _p: ["/fake/ruff"])
    monkeypatch.setattr(dev_tools, "_find_ty_cmd", lambda _r, _p: ["/fake/ty"])
    monkeypatch.setattr(dev_tools, "_run_check", _recording_run_check)

    res = run_suite_tests(layout_root, include_root=True, include_core=True, max_workers=1)
    assert res["ok"] is True

    core_dir = layout_root / "packages" / "toolbox-core"
    by_cwd = {cwd: cmd for cwd, cmd in captured_ty_cmds}
    assert by_cwd[layout_root] == [
        "/fake/ty",
        "check",
        "--python",
        sys.executable,
        "--extra-search-path",
        str(layout_root),
        "--extra-search-path",
        str(core_dir),
        "suite",
        "portal",
        "host",
    ]
    assert by_cwd[core_dir] == [
        "/fake/ty",
        "check",
        "--python",
        sys.executable,
        "--extra-search-path",
        str(core_dir),
        str(core_dir / "toolbox_core"),
    ]
    assert by_cwd[notes_dir] == [
        "/fake/ty",
        "check",
        "--python",
        str(app_venv_py),
        "--extra-search-path",
        str(notes_dir),
        "--extra-search-path",
        str(core_dir),
        str(notes_dir / "app"),
    ]
    uninstalled_checks = {
        c["name"]: c for c in res["targets"]["apps"]["uninstalled"]["checks"]
    }
    assert uninstalled_checks["ty"]["skipped"] is True

    # 3. End-to-end real ty failure detection on a broken scaffolded app
    monkeypatch.undo()
    broken_base = tmp_path / "broken"
    broken_base.mkdir()
    broken_root = _make_scaffold_repo(broken_base)
    scaffold_app(broken_root, "broken", "Broken", template="minimal")
    broken_main = broken_root / "apps-local" / "broken" / "app" / "main.py"
    broken_main.write_text(
        broken_main.read_text(encoding="utf-8") + '\n_bad_int: int = "not-an-int"\n',
        encoding="utf-8",
    )
    assert real_run_check is dev_tools._run_check
    fail_res = run_suite_tests(
        broken_root,
        app_keys=["broken"],
        include_root=False,
        include_core=False,
    )
    assert fail_res["ok"] is False
    fail_checks = {c["name"]: c for c in fail_res["targets"]["apps"]["broken"]["checks"]}
    assert fail_checks["ty"]["ok"] is False
    assert "invalid-assignment" in fail_checks["ty"]["output"]


def test_strict_mode_fails_closed_for_missing_tools_and_mjs_discovery_and_tsc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import suite.dev_tools as dev_tools

    # 1. _iter_js_files includes both *.js and *.mjs and skips hidden/node_modules dirs
    js_root = tmp_path / "js_scan"
    (js_root / "sub").mkdir(parents=True)
    (js_root / "node_modules").mkdir()
    (js_root / ".hidden").mkdir()
    (js_root / "a.js").write_text("export const a = 1;\n", encoding="utf-8")
    (js_root / "sub" / "b.mjs").write_text("export const b = 2;\n", encoding="utf-8")
    (js_root / "node_modules" / "ignored.js").write_text("var x = 1;\n", encoding="utf-8")
    (js_root / ".hidden" / "ignored.mjs").write_text("var y = 1;\n", encoding="utf-8")
    found = [p.relative_to(js_root).as_posix() for p in dev_tools._iter_js_files(js_root)]
    assert found == ["a.js", "sub/b.mjs"]

    # 2. _find_tsc_cmd priority: root/node_modules > root/worker/node_modules > PATH
    tsc_root = tmp_path / "tsc_repo"
    tsc_root.mkdir()
    monkeypatch.setattr(dev_tools.shutil, "which", lambda name: "/usr/bin/tsc" if name == "tsc" else None)
    # Only verify explicit local overrides take precedence over fallback/PATH
    worker_tsc = tsc_root / "worker" / "node_modules" / ".bin" / "tsc"
    worker_tsc.parent.mkdir(parents=True)
    worker_tsc.write_text("#!/bin/sh\n", encoding="utf-8")
    assert dev_tools._find_tsc_cmd(tsc_root) == [str(worker_tsc)]

    root_tsc = tsc_root / "node_modules" / ".bin" / "tsc"
    root_tsc.parent.mkdir(parents=True)
    root_tsc.write_text("#!/bin/sh\n", encoding="utf-8")
    assert dev_tools._find_tsc_cmd(tsc_root) == [str(root_tsc)]

    # 3. Missing ruff, ty, node, oxlint, tsc skip when strict=False and fail when strict=True or TOOLBOX_CI_STRICT=1
    strict_base = tmp_path / "strict_case"
    strict_base.mkdir()
    strict_root = _make_scaffold_repo(strict_base)
    (strict_root / "suite").mkdir()
    (strict_root / "tests").mkdir()
    (strict_root / "tests" / "sample.mjs").write_text("export const ok = true;\n", encoding="utf-8")
    (strict_root / "tsconfig.json").write_text("{}\n", encoding="utf-8")
    (strict_root / "tsconfig.sw.json").write_text("{}\n", encoding="utf-8")

    monkeypatch.delenv("TOOLBOX_CI_STRICT", raising=False)
    monkeypatch.setattr(dev_tools, "_find_ruff_cmd", lambda _r, _p: None)
    monkeypatch.setattr(dev_tools, "_find_ty_cmd", lambda _r, _p: None)
    monkeypatch.setattr(dev_tools, "_find_oxlint_cmd", lambda _r: None)
    monkeypatch.setattr(dev_tools, "_find_tsc_cmd", lambda _r: None)
    monkeypatch.setattr(dev_tools.shutil, "which", lambda _name: None)
    monkeypatch.setattr(
        dev_tools,
        "_run_check",
        lambda name, cmd, **kw: {"name": name, "ok": True, "returncode": 0, "output": ""},
    )

    non_strict = run_suite_tests(strict_root, app_keys=[], include_root=True, include_core=False, strict=False)
    assert non_strict["ok"] is True
    assert non_strict["strict"] is False
    ns_checks = {c["name"]: c for c in non_strict["targets"]["root"]["checks"]}
    for tool_name in ("ruff", "ty", "node --check", "oxlint", "tsc"):
        assert ns_checks[tool_name]["ok"] is True
        assert ns_checks[tool_name]["skipped"] is True

    strict_res = run_suite_tests(strict_root, app_keys=[], include_root=True, include_core=False, strict=True)
    assert strict_res["ok"] is False
    assert strict_res["strict"] is True
    st_checks = {c["name"]: c for c in strict_res["targets"]["root"]["checks"]}
    for tool_name in ("ruff", "ty", "node --check", "oxlint", "tsc"):
        assert st_checks[tool_name]["ok"] is False
        assert st_checks[tool_name]["skipped"] is False
        assert "--strict" in st_checks[tool_name]["output"]

    # TOOLBOX_CI_STRICT=1 activates strict mode even when strict=False
    monkeypatch.setenv("TOOLBOX_CI_STRICT", "1")
    env_strict = run_suite_tests(strict_root, app_keys=[], include_root=True, include_core=False, strict=False)
    assert env_strict["ok"] is False
    assert env_strict["strict"] is True

    # 4. _typecheck_js runs both tsconfig.json and tsconfig.sw.json when present
    monkeypatch.delenv("TOOLBOX_CI_STRICT", raising=False)
    seen_tsc_cmds: list[list[str]] = []

    def _fake_tsc_run(cmd: list[str], *args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen_tsc_cmds.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(dev_tools, "_find_tsc_cmd", lambda _r: ["/fake/tsc"])
    monkeypatch.setattr(dev_tools.subprocess, "run", _fake_tsc_run)
    tc = dev_tools._typecheck_js(strict_root, strict=True)
    assert tc is not None and tc["ok"] is True
    assert tc["configs_checked"] == ["tsconfig.json", "tsconfig.sw.json"]
    assert seen_tsc_cmds == [
        ["/fake/tsc", "-p", str(strict_root / "tsconfig.json")],
        ["/fake/tsc", "-p", str(strict_root / "tsconfig.sw.json")],
    ]


def test_run_dev_server_sample_flags_and_auto_venv_bootstrap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import suite.dev_tools as dev_tools
    from suite.__main__ import _build_parser

    root = _make_scaffold_repo(tmp_path)
    (root / ".python-version").write_text("3.12\n", encoding="utf-8")
    scaffold_app(root, "meals", "Meal Planner")
    meals_dir = root / "apps-local" / "meals"

    # 1. Dry run reports missing venv and sample env without bootstrapping
    dry = run_dev_server(root, "meals", sample="default", sample_role="admin", dry_run=True)
    assert dry["ok"] is True
    assert dry["venv_ready"] is False
    assert dry["will_bootstrap_venv"] is True
    assert dry["sample"] == "default"
    assert dry["sample_role"] == "admin"
    assert "TOOLBOX_DEV_SAMPLE_SCENARIO" in dry["env_keys_set"]
    assert "TOOLBOX_DEV_SAMPLE_ROLE" in dry["env_keys_set"]
    assert not (meals_dir / ".venv").exists()

    # 2. Invalid sample_role is rejected
    with pytest.raises(ValueError, match="Invalid sample role"):
        run_dev_server(root, "meals", sample="rich", sample_role="superuser", dry_run=True)

    # 3. Bootstrapping hook runs when bootstrap_venv=True and feeds its python into cmd[0]
    bootstrapped_calls: list[tuple[Path, Path]] = []
    captured: dict[str, Any] = {}

    def _fake_bootstrap(app_dir: Path, repo_root: Path) -> Path:
        bootstrapped_calls.append((app_dir, repo_root))
        py = app_dir / ".venv" / "bin" / "python"
        py.parent.mkdir(parents=True, exist_ok=True)
        py.write_text("#!/bin/sh\n", encoding="utf-8")
        return py

    def _fake_runner(cmd: list[str], *, cwd: str, env: dict[str, str], check: bool) -> Any:
        captured["cmd"] = list(cmd)
        captured["env"] = dict(env)
        return subprocess.CompletedProcess(cmd, 0)

    res = run_dev_server(
        root,
        "meals",
        sample="empty",
        sample_role="member",
        bootstrap_venv=True,
        runner=_fake_runner,
        venv_bootstrapper=_fake_bootstrap,
    )
    assert res["ok"] is True
    assert res["venv_bootstrapped"] is True
    assert res["venv_ready"] is True
    assert len(bootstrapped_calls) == 1
    assert captured["cmd"][0] == str(meals_dir / ".venv" / "bin" / "python")
    assert captured["env"]["TOOLBOX_DEV_SAMPLE_SCENARIO"] == "empty"
    assert captured["env"]["TOOLBOX_DEV_SAMPLE_ROLE"] == "member"

    # When bootstrap_venv=False, bootstrapper is skipped
    bootstrapped_calls.clear()
    res_no_bs = run_dev_server(
        root,
        "meals",
        bootstrap_venv=False,
        runner=_fake_runner,
        venv_bootstrapper=_fake_bootstrap,
    )
    assert res_no_bs["venv_bootstrapped"] is False
    assert bootstrapped_calls == []

    # 4. _ensure_dev_app_venv invokes uv venv --python 3.12 and installs toolbox-core + app editable
    fresh_app = root / "apps-local" / "fresh"
    fresh_app.mkdir(parents=True)
    (fresh_app / "pyproject.toml").write_text("[project]\nname='fresh'\n", encoding="utf-8")
    seen_cmds: list[list[str]] = []

    def _fake_subproc(cmd: list[str], *args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen_cmds.append(list(cmd))
        if cmd[:2] == ["uv", "venv"]:
            py = fresh_app / ".venv" / "bin" / "python"
            py.parent.mkdir(parents=True, exist_ok=True)
            py.write_text("#!/bin/sh\n", encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if len(cmd) >= 3 and cmd[1] == "-c" and "fastapi" in cmd[2]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="ModuleNotFoundError")
        if len(cmd) >= 3 and cmd[1] == "-c" and "toolbox_core" in cmd[2]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=str((root / "packages" / "toolbox-core" / "toolbox_core" / "__init__.py").resolve()) + "\n",
                stderr="",
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(dev_tools.shutil, "which", lambda name: "/usr/bin/uv" if name == "uv" else None)
    monkeypatch.setattr(dev_tools.subprocess, "run", _fake_subproc)
    py_out = dev_tools._ensure_dev_app_venv(fresh_app, root)
    assert py_out == fresh_app / ".venv" / "bin" / "python"
    assert seen_cmds[0] == ["uv", "venv", "--python", "3.12", str(fresh_app / ".venv")]
    install_cmds = [c for c in seen_cmds if c[:3] == ["uv", "pip", "install"]]
    assert len(install_cmds) == 1
    assert "-e" in install_cmds[0]
    assert str((root / "packages" / "toolbox-core").resolve()) in install_cmds[0]
    assert "." in install_cmds[0]

    # 5. CLI parser handles --sample (default & explicit), --sample-role, and --no-bootstrap-venv
    parser = _build_parser()
    a1 = parser.parse_args(["dev", "spending", "--sample", "--port", "8199"])
    assert a1.app == "spending" and a1.sample == "default" and a1.sample_role == "member" and a1.port == 8199
    assert a1.bootstrap_venv is True
    a2 = parser.parse_args(["dev", "spending", "--sample", "empty", "--sample-role", "admin", "--no-bootstrap-venv"])
    assert a2.sample == "empty" and a2.sample_role == "admin" and a2.bootstrap_venv is False

