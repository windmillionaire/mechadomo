"""Tests for WAL-safe SQLite backups, include/exclude filters, git overlay, flock, and verified restore."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from suite.backup import (
    _backup_lock,
    resolve_allowlist_dir,
    resolve_suite_prefs_db,
    run_backup,
    run_restore,
    stage_backup,
)

REPO_ROOT = Path(__file__).resolve().parents[1]

ALL_CORE_APP_DIRS = (
    "study-studio",
    "travel-planner",
    "portfolio-planner",
    "spending-tracker",
    "health-tracker",
    "focus-lab",
    "language-lab",
    "giving-planner",
)


def _init_wal_db(db_path: Path, table: str, rows: list[str], *, leave_wal: bool = False) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, note TEXT);")
    for idx, val in enumerate(rows):
        if leave_wal and idx == len(rows) - 1:
            conn.execute("PRAGMA wal_autocheckpoint = 0;")
        conn.execute(f"INSERT INTO {table} (note) VALUES (?);", (val,))
        conn.commit()
    conn.close()


def _setup_backup_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch | None = None) -> Path:
    if monkeypatch is not None:
        fake_home = tmp_path / "home"
        fake_home.mkdir(exist_ok=True)
        monkeypatch.setenv("HOME", str(fake_home))

    root = tmp_path / "toolbox"
    root.mkdir()
    shutil.copy2(REPO_ROOT / "catalog.json", root / "catalog.json")
    for app_dir in ALL_CORE_APP_DIRS:
        (root / "apps" / app_dir / "data").mkdir(parents=True)

    # Spending Tracker: WAL DB with uncheckpointed write + custom_parsers + ephemeral workspace + .env
    _init_wal_db(
        root / "apps" / "spending-tracker" / "data" / "spending.db",
        "tx",
        ["coffee", "wal-only-row"],
        leave_wal=True,
    )
    (root / "apps" / "spending-tracker" / ".env").write_text(
        "GEMINI_API_KEY=AIzaSecretValue1234567890\n", encoding="utf-8"
    )
    (root / "apps" / "spending-tracker" / "data" / "custom_parsers.py").write_text(
        "# custom bank\n", encoding="utf-8"
    )
    (root / "apps" / "spending-tracker" / "data" / "users" / "u1" / "workspace").mkdir(parents=True)
    (
        root / "apps" / "spending-tracker" / "data" / "users" / "u1" / "workspace" / "scratch.csv"
    ).write_text("ephemeral\n", encoding="utf-8")

    # Health Tracker: WAL DB + lab PDFs + ephemeral parse-jobs + .env
    _init_wal_db(
        root / "apps" / "health-tracker" / "data" / "health.db",
        "logs",
        ["walk 30m"],
    )
    (root / "apps" / "health-tracker" / ".env").write_text("APP_SECRET_KEY=secret\n", encoding="utf-8")
    lab_dir = root / "apps" / "health-tracker" / "data" / "users" / "u1" / "lab-files"
    lab_dir.mkdir(parents=True)
    (lab_dir / "panel.pdf").write_bytes(b"%PDF-1.4 fake lab")
    parse_dir = root / "apps" / "health-tracker" / "data" / "users" / "u1" / "parse-jobs"
    parse_dir.mkdir(parents=True)
    (parse_dir / "tmp.png").write_bytes(b"ephemeral-img")

    # Language Lab: WAL DB + excluded tts/recordings + .env
    _init_wal_db(
        root / "apps" / "language-lab" / "data" / "language.db",
        "cards",
        ["hola"],
    )
    (root / "apps" / "language-lab" / ".env").write_text("APP_SECRET_KEY=lang-secret\n", encoding="utf-8")
    tts_dir = root / "apps" / "language-lab" / "data" / "users" / "u1" / "tts"
    tts_dir.mkdir(parents=True)
    (tts_dir / "clip.mp3").write_bytes(b"ephemeral-audio")

    # Giving Planner: WAL DB + custom_parsers + org-docs + excluded workspace + .env
    _init_wal_db(
        root / "apps" / "giving-planner" / "data" / "giving.db",
        "grants",
        ["food-bank"],
    )
    (root / "apps" / "giving-planner" / ".env").write_text("APP_SECRET_KEY=give-secret\n", encoding="utf-8")
    (root / "apps" / "giving-planner" / "data" / "custom_parsers.py").write_text(
        "# custom daf\n", encoding="utf-8"
    )
    org_docs = root / "apps" / "giving-planner" / "data" / "users" / "u1" / "org-docs"
    org_docs.mkdir(parents=True)
    (org_docs / "form990.pdf").write_bytes(b"%PDF-1.4 990")
    give_ws = root / "apps" / "giving-planner" / "data" / "users" / "u1" / "workspace"
    give_ws.mkdir(parents=True)
    (give_ws / "scratch.txt").write_text("ephemeral\n", encoding="utf-8")

    return root


def test_wal_safe_backup_excludes_ephemeral_and_secrets_and_restores_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_backup_fixture(tmp_path, monkeypatch)
    dest = tmp_path / "backup_dest"

    res = run_backup(root, backend="local", target=str(dest))
    assert res["ok"] is True
    assert res["status"] == "ok"
    assert set(res["apps"].keys()) == {"spending", "health", "language", "giving"}
    for app_key in ("spending", "health", "language", "giving"):
        assert res["apps"][app_key]["integrity"] == "ok"

    latest = dest / "latest"
    manifest = json.loads((latest / "manifest.json").read_text(encoding="utf-8"))
    assert "data/custom_parsers.py" in manifest["apps"]["spending"]["files"]
    assert "data/users/u1/lab-files/panel.pdf" in manifest["apps"]["health"]["files"]
    assert "data/custom_parsers.py" in manifest["apps"]["giving"]["files"]
    assert "data/users/u1/org-docs/form990.pdf" in manifest["apps"]["giving"]["files"]

    # Ephemeral dirs and .env secrets must NEVER be present in backup
    all_backed_paths = [p.as_posix() for p in latest.rglob("*")]
    assert not any(".env" in p for p in all_backed_paths)
    assert not any("workspace" in p for p in all_backed_paths)
    assert not any("parse-jobs" in p for p in all_backed_paths)
    assert not any("/tts/" in p for p in all_backed_paths)

    # Verify WAL-only row made it into the backed-up SQLite snapshot
    backed_db = latest / "apps" / "spending" / "spending.db"
    with contextlib.closing(sqlite3.connect(backed_db)) as chk:
        notes = [r[0] for r in chk.execute("SELECT note FROM tx ORDER BY id").fetchall()]
    assert notes == ["coffee", "wal-only-row"]

    # Second run with --if-changed skips cleanly
    res2 = run_backup(root, backend="local", target=str(dest), if_changed=True)
    assert res2["status"] == "unchanged"

    # Dry-run restore verifies checksums & integrity
    dry = run_restore(root, source=str(dest), dry_run=True, manage_systemd=False)
    assert dry["ok"] is True
    assert dry["status"] == "verified_dry_run"

    # Corrupt/mutate live DB & remove custom parser, then restore and confirm full fidelity
    live_db = root / "apps" / "spending-tracker" / "data" / "spending.db"
    with contextlib.closing(sqlite3.connect(live_db)) as mconn:
        mconn.execute("DELETE FROM tx;")
        mconn.commit()
    (root / "apps" / "spending-tracker" / "data" / "custom_parsers.py").unlink()

    restored = run_restore(root, source=str(dest), apps=["spending"], dry_run=False, manage_systemd=False)
    assert restored["ok"] is True
    assert restored["restored_apps"] == ["spending"]
    assert (root / "apps" / "spending-tracker" / "data" / "custom_parsers.py").is_file()
    assert list((root / "apps" / "spending-tracker" / "data").glob("spending.db.pre-restore-*"))
    with contextlib.closing(sqlite3.connect(live_db)) as after:
        notes_after = [r[0] for r in after.execute("SELECT note FROM tx ORDER BY id").fetchall()]
    assert notes_after == ["coffee", "wal-only-row"]


def test_backup_lock_uses_persistent_flock_and_blocks_concurrent_runs(tmp_path: Path) -> None:
    root = tmp_path / "toolbox"
    root.mkdir()

    with _backup_lock(root) as lock_path:
        assert lock_path == root / ".setup" / "backup.lock"
        assert lock_path.is_file()

        # In-process second acquisition on a separate fd must raise immediately
        with pytest.raises(RuntimeError, match="already running"), _backup_lock(root):
            pass

        # Cross-process acquisition must also fail immediately
        env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "from pathlib import Path; from suite.backup import _backup_lock; "
                    f"_backup_lock(Path({str(root)!r})).__enter__()"
                ),
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode != 0
        assert "already running" in (proc.stderr + proc.stdout)

    # Persistent lock file stays on disk (never unlinked), and re-acquiring succeeds cleanly
    assert (root / ".setup" / "backup.lock").is_file()
    with _backup_lock(root) as lock_path2:
        assert lock_path2 == root / ".setup" / "backup.lock"


def test_git_overlay_bundles_unpushed_commits_on_local_custom_branch_via_origin_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_backup_fixture(tmp_path, monkeypatch)
    remote = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)

    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }

    def _git(*args: str) -> None:
        subprocess.run(["git", "-C", str(root), *args], check=True, env=git_env, capture_output=True)

    _git("init", "-b", "main")
    _git("remote", "add", "origin", str(remote))
    (root / "README.md").write_text("# Toolbox\n", encoding="utf-8")
    _git("add", "README.md", "catalog.json")
    _git("commit", "-m", "initial")
    _git("push", "-u", "origin", "main")

    # Create a local custom/* branch with NO upstream tracking branch and make 2 local commits
    _git("checkout", "-b", "custom/my-banks")
    (root / "custom-note.txt").write_text("bank tuning v1\n", encoding="utf-8")
    _git("add", "custom-note.txt")
    _git("commit", "-m", "custom commit 1")
    (root / "custom-note.txt").write_text("bank tuning v2\n", encoding="utf-8")
    _git("add", "custom-note.txt")
    _git("commit", "-m", "custom commit 2")

    staging = tmp_path / "staging"
    manifest = stage_backup(root, staging, apps=["spending"])
    overlay_dir = staging / "toolbox-git-overlay"
    bundle = overlay_dir / "unpushed-commits.bundle"

    assert bundle.is_file()
    assert manifest["toolbox_overlay"]["git_branch"] == "custom/my-banks"
    assert manifest["toolbox_overlay"]["unpushed_commits"] == 2
    assert manifest["toolbox_overlay"]["unpushed_bundle_sha256"]

    # Verify git bundle is valid against the repo
    verify = subprocess.run(
        ["git", "-C", str(root), "bundle", "verify", str(bundle)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert verify.returncode == 0, verify.stderr


def test_overlay_captures_ops_generated_catalog_local_and_effective_allowlist_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_backup_fixture(tmp_path, monkeypatch)

    # Custom allowlist dir configured via .setup/answers.json
    custom_al_dir = tmp_path / "custom-allowlists"
    custom_al_dir.mkdir()
    (custom_al_dir / "spending.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["fam@example.com"]}),
        encoding="utf-8",
    )
    (custom_al_dir / ".etag").write_text("ignored-dotfile\n", encoding="utf-8")

    (root / ".setup").mkdir(parents=True)
    (root / ".setup" / "answers.json").write_text(
        json.dumps({"hosting_mode": "local", "allowlist_dir": str(custom_al_dir)}),
        encoding="utf-8",
    )

    # catalog.local.json at repo root (valid overlay overriding an existing app tagline)
    (root / "catalog.local.json").write_text(
        json.dumps({"apps": {"spending": {"tagline": "Custom local spending overlay"}}}),
        encoding="utf-8",
    )

    # ops/generated/ with safe units + accidental secret file that must be excluded
    ops_gen = root / "ops" / "generated"
    ops_gen.mkdir(parents=True)
    (ops_gen / "spending-tracker.service").write_text("[Unit]\nDescription=Spending\n", encoding="utf-8")
    (ops_gen / "cloudflared-config.yml").write_text("ingress:\n  - service: http_status:404\n", encoding="utf-8")
    (ops_gen / "accidental.env").write_text("SECRET=should-never-backup\n", encoding="utf-8")
    (ops_gen / "tunnel.key").write_text("PRIVATE KEY\n", encoding="utf-8")

    staging = tmp_path / "staging"
    manifest = stage_backup(root, staging, apps=["spending"])
    overlay = staging / "toolbox-git-overlay"

    assert (overlay / "answers.json").is_file()
    assert (overlay / "catalog.local.json").is_file()
    assert (overlay / "local-allowlists" / "spending.json").is_file()
    assert not (overlay / "local-allowlists" / ".etag").exists()
    assert (overlay / "ops-generated" / "spending-tracker.service").is_file()
    assert (overlay / "ops-generated" / "cloudflared-config.yml").is_file()
    assert not (overlay / "ops-generated" / "accidental.env").exists()
    assert not (overlay / "ops-generated" / "tunnel.key").exists()
    assert "catalog.local.json" in manifest["toolbox_overlay"]
    assert "spending-tracker.service" in manifest["toolbox_overlay"]["ops_generated"]
    assert "spending.json" in manifest["toolbox_overlay"]["allowlists"]

    # Also test ALLOWLIST_FILE parent fallback when answers.json has no allowlist_dir
    (root / ".setup" / "answers.json").unlink()
    env_al_dir = tmp_path / "env-allowlists"
    env_al_dir.mkdir()
    (root / "apps" / "spending-tracker" / ".env").write_text(
        f"ALLOWLIST_FILE={env_al_dir / 'spending.json'}\n",
        encoding="utf-8",
    )
    assert resolve_allowlist_dir(root) == env_al_dir.resolve()


def test_scoped_digests_do_not_clobber_full_suite_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_backup_fixture(tmp_path, monkeypatch)
    dest = tmp_path / "backup_dest"

    # 1. Full suite backup ("all")
    r_all = run_backup(root, backend="local", target=str(dest))
    assert r_all["status"] == "ok"
    assert r_all["scope"] == "all"

    # 2. Single-app backup ("spending")
    r_sp = run_backup(root, backend="local", target=str(dest), apps=["spending"], if_changed=True)
    assert r_sp["status"] == "ok"
    assert r_sp["scope"] == "spending"

    # 3. Full suite --if-changed must STILL see unchanged (not clobbered by --app spending!)
    r_all_again = run_backup(root, backend="local", target=str(dest), if_changed=True)
    assert r_all_again["status"] == "unchanged"
    assert r_all_again["scope"] == "all"

    # 4. Single-app --if-changed must ALSO see unchanged
    r_sp_again = run_backup(root, backend="local", target=str(dest), apps=["spending"], if_changed=True)
    assert r_sp_again["status"] == "unchanged"
    assert r_sp_again["scope"] == "spending"

    # Inspect last-backup.json stores both scopes
    last_doc = json.loads((root / ".setup" / "last-backup.json").read_text(encoding="utf-8"))
    assert "all" in last_doc["digests_by_scope"]
    assert "spending" in last_doc["digests_by_scope"]


def test_restore_sudo_n_failure_aborts_before_overwriting_db_and_supports_user_systemd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("suite.backup.probe_local_healthz", lambda port: True)
    root = _setup_backup_fixture(tmp_path, monkeypatch)
    dest = tmp_path / "backup_dest"
    run_backup(root, backend="local", target=str(dest), apps=["spending"])

    # Mutate live DB so we can prove restore did NOT overwrite it when sudo -n fails
    live_db = root / "apps" / "spending-tracker" / "data" / "spending.db"
    with contextlib.closing(sqlite3.connect(live_db)) as conn:
        conn.execute("DELETE FROM tx;")
        conn.execute("INSERT INTO tx (note) VALUES ('live-unmodified');")
        conn.commit()

    monkeypatch.setattr("suite.backup.shutil.which", lambda name: f"/usr/bin/{name}")

    # Case 1: Active system service where `sudo -n systemctl stop` fails -> needs_action, DB untouched
    calls_sys: list[list[str]] = []

    def _fake_run_sys(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls_sys.append(list(cmd))
        if cmd == ["systemctl", "--user", "is-active", "spending-tracker.service"]:
            return subprocess.CompletedProcess(cmd, 3, "", "inactive")
        if cmd == ["systemctl", "is-active", "spending-tracker.service"]:
            return subprocess.CompletedProcess(cmd, 0, "active\n", "")
        if cmd == ["sudo", "-n", "systemctl", "stop", "spending-tracker.service"]:
            return subprocess.CompletedProcess(cmd, 1, "", "sudo: a password is required")
        raise AssertionError(f"Unexpected subprocess command: {cmd}")

    monkeypatch.setattr("suite.backup.subprocess.run", _fake_run_sys)

    res_blocked = run_restore(root, source=str(dest), apps=["spending"], manage_systemd=True)
    assert res_blocked["ok"] is False
    assert res_blocked["status"] == "needs_action"
    assert "sudo systemctl stop spending-tracker.service" in res_blocked["command"]
    # Verify interactive `sudo` (without -n) was NEVER invoked
    assert not any(c[0] == "sudo" and "-n" not in c for c in calls_sys)
    # Verify live DB was NOT modified
    with contextlib.closing(sqlite3.connect(live_db)) as chk:
        assert [r[0] for r in chk.execute("SELECT note FROM tx").fetchall()] == ["live-unmodified"]

    # Case 2: Active systemd --user service -> stops & restarts via `systemctl --user` with ZERO sudo
    calls_user: list[list[str]] = []

    def _fake_run_user(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls_user.append(list(cmd))
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            return subprocess.CompletedProcess(cmd, 0, "active\n", "")
        if cmd[:3] in (["systemctl", "--user", "stop"], ["systemctl", "--user", "start"]):
            return subprocess.CompletedProcess(cmd, 0, "", "")
        raise AssertionError(f"Unexpected subprocess command: {cmd}")

    monkeypatch.setattr("suite.backup.subprocess.run", _fake_run_user)

    res_user = run_restore(root, source=str(dest), apps=["spending"], manage_systemd=True)
    assert res_user["ok"] is True
    assert res_user["status"] == "restored"
    assert ["systemctl", "--user", "stop", "spending-tracker.service"] in calls_user
    assert ["systemctl", "--user", "start", "spending-tracker.service"] in calls_user
    assert not any(c[0] == "sudo" for c in calls_user)
    with contextlib.closing(sqlite3.connect(live_db)) as chk:
        assert [r[0] for r in chk.execute("SELECT note FROM tx ORDER BY id").fetchall()] == [
            "coffee",
            "wal-only-row",
        ]


def test_restore_dispatches_rsync_and_rclone_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_backup_fixture(tmp_path, monkeypatch)
    local_backup = tmp_path / "seed_backup"
    run_backup(root, backend="local", target=str(local_backup), apps=["spending"])
    seeded_latest = local_backup / "latest"

    monkeypatch.setattr("suite.backup.shutil.which", lambda name: f"/usr/bin/{name}")

    # Test rsync dispatch
    rsync_cmds: list[list[str]] = []

    def _fake_rsync(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        rsync_cmds.append(list(cmd))
        assert cmd[0] == "rsync"
        dst = Path(cmd[-1].rstrip("/"))
        shutil.copytree(seeded_latest, dst, dirs_exist_ok=True)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr("suite.backup.subprocess.run", _fake_rsync)
    res_rsync = run_restore(
        root,
        source="backup@nas.local:/srv/toolbox-backups",
        apps=["spending"],
        dry_run=True,
        manage_systemd=False,
    )
    assert res_rsync["ok"] is True
    assert res_rsync["backend"] == "rsync"
    assert rsync_cmds[0][:2] == ["rsync", "-az"]
    assert rsync_cmds[0][2] == "backup@nas.local:/srv/toolbox-backups/latest/"

    # Test rclone dispatch
    rclone_cmds: list[list[str]] = []

    def _fake_rclone(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        rclone_cmds.append(list(cmd))
        if cmd[-2].endswith("/latest/manifest.json"):
            return subprocess.CompletedProcess(cmd, 4, "", "object not found")
        assert cmd[0] == "rclone"
        dst = Path(cmd[-1])
        shutil.copytree(seeded_latest, dst, dirs_exist_ok=True)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr("suite.backup.subprocess.run", _fake_rclone)
    res_rclone = run_restore(
        root,
        source="gdrive:toolbox-backups",
        apps=["spending"],
        dry_run=True,
        manage_systemd=False,
    )
    assert res_rclone["ok"] is True
    assert res_rclone["backend"] == "rclone"
    assert rclone_cmds[0][:3] == ["rclone", "copy", "gdrive:toolbox-backups/latest"]

    # Test .age archive download dispatch for rclone (copyto) and rsync
    age_rclone_cmds: list[list[str]] = []

    def _fake_rclone_age(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        age_rclone_cmds.append(list(cmd))
        if cmd[0] == "rclone":
            Path(cmd[-1]).write_bytes(b"fake-age")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[0] == "age":
            import tarfile

            out_tar = Path(cmd[cmd.index("-o") + 1])
            with tarfile.open(out_tar, "w:gz") as tf:
                tf.add(seeded_latest, arcname="toolbox-backup")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        raise AssertionError(f"Unexpected cmd: {cmd}")

    monkeypatch.setattr("suite.backup.subprocess.run", _fake_rclone_age)
    res_age = run_restore(
        root,
        source="gdrive:toolbox-backups/snapshots/backup.tar.gz.age",
        apps=["spending"],
        dry_run=True,
        age_identity=str(tmp_path / "key.txt"),
        manage_systemd=False,
    )
    assert res_age["ok"] is True
    assert res_age["backend"] == "rclone"
    assert age_rclone_cmds[0][:3] == [
        "rclone",
        "copyto",
        "gdrive:toolbox-backups/snapshots/backup.tar.gz.age",
    ]


def test_restore_overlay_opt_in_restores_answers_allowlists_and_catalog_local(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_backup_fixture(tmp_path, monkeypatch)
    al_dir = tmp_path / "my-allowlists"
    al_dir.mkdir()
    (al_dir / "spending.json").write_text(
        json.dumps({"admins": ["owner@example.com"], "members": ["fam@example.com"]}),
        encoding="utf-8",
    )
    (root / ".setup").mkdir(parents=True)
    (root / ".setup" / "answers.json").write_text(
        json.dumps({"hosting_mode": "local", "allowlist_dir": str(al_dir)}),
        encoding="utf-8",
    )
    (root / "catalog.local.json").write_text(
        json.dumps(
            {
                "apps": {
                    "my-custom": {
                        "name": "My Custom",
                        "tagline": "Custom overlay test app",
                        "category": "productivity",
                        "path": "apps/my-custom",
                        "group": "advisor",
                        "accent": {"name": "Slate", "light": "#334155", "dark": "#94a3b8"},
                        "ports": {"main": 8220},
                        "subdomains": {"main": "my-custom"},
                        "env_prefix": "MYCUSTOM",
                        "origin_env": "MYCUSTOM_ORIGIN",
                        "port_env": "MYCUSTOM_PORT",
                        "run_module": "app.run_server",
                        "service_name": "my-custom",
                        "runtime_dir": "my-custom",
                        "activity_env": "MYCUSTOM_ACTIVITY_FILE",
                        "dev_bypass_env": "MYCUSTOM_DEV_BYPASS_EMAIL",
                        "agent_image_env": "MYCUSTOM_AGENT_IMAGE",
                        "sandbox_network_env": "MYCUSTOM_SANDBOX_NETWORK",
                        "secrets_needed": ["GEMINI_API_KEY", "GOOGLE_OAUTH_CLIENT_ID"],
                        "optional_secrets": [],
                        "backup": {
                            "sqlite_db": "data/my_custom.db",
                            "include_globs": ["data/custom_*"],
                            "exclude_globs": [],
                        },
                        "customization_hooks": [],
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    dest = tmp_path / "backup_dest"
    run_backup(root, backend="local", target=str(dest), apps=["spending"])

    # Delete overlay files locally
    (root / ".setup" / "answers.json").unlink()
    (root / "catalog.local.json").unlink()
    (al_dir / "spending.json").unlink()

    # 1. Default restore (restore_overlay=False) must NOT recreate overlay files
    res_no_overlay = run_restore(
        root, source=str(dest), apps=["spending"], manage_systemd=False, restore_overlay=False
    )
    assert res_no_overlay["ok"] is True
    assert "restored_overlay" not in res_no_overlay
    assert not (root / ".setup" / "answers.json").exists()
    assert not (root / "catalog.local.json").exists()
    assert not (al_dir / "spending.json").exists()

    # 2. Dry-run with restore_overlay=True reports available overlay without mutating disk
    dry = run_restore(
        root, source=str(dest), apps=["spending"], dry_run=True, manage_systemd=False, restore_overlay=True
    )
    assert dry["overlay_available"]["answers_json"] is True
    assert dry["overlay_available"]["catalog_local_json"] is True
    assert "spending.json" in dry["overlay_available"]["allowlists"]
    assert not (root / ".setup" / "answers.json").exists()

    # 3. Restore with restore_overlay=True restores answers.json, catalog.local.json, and allowlists
    res_overlay = run_restore(
        root, source=str(dest), apps=["spending"], manage_systemd=False, restore_overlay=True
    )
    assert res_overlay["ok"] is True
    assert res_overlay["restored_overlay"]["answers_json"] is True
    assert res_overlay["restored_overlay"]["catalog_local_json"] is True
    assert res_overlay["restored_overlay"]["allowlists"] == ["spending.json"]
    assert json.loads((root / ".setup" / "answers.json").read_text(encoding="utf-8"))["allowlist_dir"] == str(al_dir)
    assert json.loads((root / "catalog.local.json").read_text(encoding="utf-8"))["apps"]["my-custom"]["name"] == "My Custom"
    assert json.loads((al_dir / "spending.json").read_text(encoding="utf-8"))["admins"] == ["owner@example.com"]


def test_custom_connector_dir_backed_up_while_excluding_secrets_and_caches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_backup_fixture(tmp_path, monkeypatch)
    custom_dir = root / "apps" / "health-tracker" / "data" / "custom_sync_connector"
    custom_dir.mkdir(parents=True)
    (custom_dir / "connector.py").write_text("# personal connector\n", encoding="utf-8")
    (custom_dir / "manifest.json").write_text('{"schema_version": 1}\n', encoding="utf-8")
    (custom_dir / "state.db").write_bytes(b"sqlite-state")
    # Secret files & bytecode caches that must NEVER enter backups
    (custom_dir / "api_key").write_text("sk-never-backup\n", encoding="utf-8")
    (custom_dir / "service.key").write_text("private-key\n", encoding="utf-8")
    (custom_dir / "oauth_token.json").write_text('{"token":"nope"}\n', encoding="utf-8")
    (custom_dir / "client_secret.json").write_text('{"secret":"nope"}\n', encoding="utf-8")
    (custom_dir / ".env").write_text("API_KEY=nope\n", encoding="utf-8")
    pycache = custom_dir / "__pycache__"
    pycache.mkdir()
    (pycache / "connector.cpython-312.pyc").write_bytes(b"\x00pyc")

    dest = tmp_path / "backup_dest"
    res = run_backup(root, backend="local", target=str(dest), apps=["health"])
    assert res["ok"] is True

    latest = dest / "latest"
    manifest = json.loads((latest / "manifest.json").read_text(encoding="utf-8"))
    backed_files = manifest["apps"]["health"]["files"]
    assert "data/custom_sync_connector/connector.py" in backed_files
    assert "data/custom_sync_connector/manifest.json" in backed_files
    assert "data/custom_sync_connector/state.db" in backed_files
    assert not any(
        bad in k
        for k in backed_files
        for bad in ("api_key", "service.key", "oauth_token", "client_secret", ".env", "__pycache__", ".pyc")
    )

    # Delete custom connector dir and verify restore brings back the non-secret files cleanly
    shutil.rmtree(custom_dir)
    restored = run_restore(root, source=str(dest), apps=["health"], manage_systemd=False)
    assert restored["ok"] is True
    assert (custom_dir / "connector.py").is_file()
    assert (custom_dir / "manifest.json").is_file()
    assert (custom_dir / "state.db").is_file()
    assert not (custom_dir / "api_key").exists()


def test_local_app_source_code_backed_up_sanitized_and_restored_on_fresh_vm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from suite.scaffold import scaffold_app

    root = _setup_backup_fixture(tmp_path, monkeypatch)
    sc = scaffold_app(root, "meals", "Meal Planner", tagline="Weekly menus")
    assert sc["path"] == "apps-local/meals"

    meals_dir = root / "apps-local" / "meals"
    (meals_dir / "data").mkdir(parents=True, exist_ok=True)
    # Populate DB, custom prompt, plus things that MUST be excluded from source backup
    _init_wal_db(meals_dir / "data" / "meals.db", "recipes", ["pasta", "tacos"], leave_wal=True)
    (meals_dir / "data" / "custom_prompt.md").write_text("Prefer 30-min recipes.\n", encoding="utf-8")
    (meals_dir / ".env").write_text("APP_SECRET_KEY=super-secret-never-backup\n", encoding="utf-8")
    (meals_dir / ".env.local").write_text("GEMINI_API_KEY=nope\n", encoding="utf-8")
    (meals_dir / "api_key.txt").write_text("sk-nope\n", encoding="utf-8")
    (meals_dir / "private.pem").write_text("PRIVATE\n", encoding="utf-8")
    (meals_dir / ".venv" / "bin").mkdir(parents=True)
    (meals_dir / ".venv" / "bin" / "python").write_text("#!/bin/sh\n", encoding="utf-8")
    (meals_dir / ".git" / "objects").mkdir(parents=True)
    (meals_dir / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (meals_dir / "app" / "__pycache__").mkdir(parents=True)
    (meals_dir / "app" / "__pycache__" / "main.cpython-312.pyc").write_bytes(b"\x00pyc")
    (meals_dir / "meals.egg-info").mkdir()
    (meals_dir / "meals.egg-info" / "PKG-INFO").write_text("Name: meals\n", encoding="utf-8")
    (meals_dir / ".gitignore").write_text(".env\ndata/\n", encoding="utf-8")

    dest = tmp_path / "backup_dest"
    res = run_backup(root, backend="local", target=str(dest))
    assert res["ok"] is True
    assert "meals" in res["apps"]
    assert res["local_apps"] == ["meals"]

    latest = dest / "latest"
    manifest = json.loads((latest / "manifest.json").read_text(encoding="utf-8"))
    local_meta = manifest["toolbox_overlay"]["local_apps"]["meals"]
    assert local_meta["path"] == "apps-local/meals"
    backed_src = local_meta["files"]
    assert "app/main.py" in backed_src
    assert "pyproject.toml" in backed_src
    assert ".env.example" in backed_src
    assert ".gitignore" in backed_src
    # Secrets, venvs, git dirs, caches, egg-info, and data/ must NEVER appear in local source backup
    for forbidden in (".env", ".env.local", "api_key.txt", "private.pem", ".venv/", ".git/", "__pycache__", "egg-info", "data/"):
        assert not any(
            (k == forbidden or k.startswith(forbidden) or f"/{forbidden}" in k)
            and k != ".env.example"
            for k in backed_src
        ), f"Unexpected forbidden file in local_apps backup: {forbidden} in {sorted(backed_src)}"

    # Second run with --if-changed skips cleanly when nothing changed
    res_same = run_backup(root, backend="local", target=str(dest), if_changed=True)
    assert res_same["status"] == "unchanged"

    # Editing a source file inside apps-local/meals changes content_digest so --if-changed captures it
    main_py = meals_dir / "app" / "main.py"
    main_py.write_text(main_py.read_text(encoding="utf-8") + "\n# edited local app\n", encoding="utf-8")
    res_changed = run_backup(root, backend="local", target=str(dest), if_changed=True)
    assert res_changed["status"] == "ok"
    assert res_changed["content_digest"] != res["content_digest"]

    # Disaster recovery onto a brand-new clone (only catalog.json present; no catalog.local.json or apps-local/)
    fresh_root = tmp_path / "fresh_vm"
    fresh_root.mkdir()
    shutil.copy2(REPO_ROOT / "catalog.json", fresh_root / "catalog.json")

    # Dry-run with restore_overlay=True reports local_apps without writing to disk
    dry = run_restore(fresh_root, source=str(dest), dry_run=True, manage_systemd=False, restore_overlay=True)
    assert dry["ok"] is True
    assert dry["overlay_available"]["local_apps"]["meals"]["path"] == "apps-local/meals"
    assert dry["overlay_available"]["local_apps"]["meals"]["file_count"] == len(backed_src)
    assert not (fresh_root / "apps-local").exists()

    # Without --restore-overlay, restoring an unknown local app gives a helpful KeyError hint
    with pytest.raises(KeyError, match="--restore-overlay"):
        run_restore(fresh_root, source=str(dest), apps=["meals"], manage_systemd=False, restore_overlay=False)

    # Full one-pass restore with --restore-overlay recreates catalog.local.json, source code, DB, and data/custom_*
    restored = run_restore(
        fresh_root, source=str(dest), apps=["meals"], manage_systemd=False, restore_overlay=True
    )
    assert restored["ok"] is True
    assert restored["restored_apps"] == ["meals"]
    assert restored["restored_overlay"]["catalog_local_json"] is True
    assert restored["restored_overlay"]["local_apps"]["meals"]["path"] == "apps-local/meals"
    assert (fresh_root / "apps-local" / ".gitignore").is_file()
    restored_main = fresh_root / "apps-local" / "meals" / "app" / "main.py"
    assert restored_main.is_file()
    assert "# edited local app" in restored_main.read_text(encoding="utf-8")
    assert (fresh_root / "apps-local" / "meals" / ".env.example").is_file()
    assert not (fresh_root / "apps-local" / "meals" / ".env").exists()
    assert (fresh_root / "apps-local" / "meals" / "data" / "custom_prompt.md").read_text(
        encoding="utf-8"
    ) == "Prefer 30-min recipes.\n"
    with contextlib.closing(sqlite3.connect(fresh_root / "apps-local" / "meals" / "data" / "meals.db")) as conn:
        rows = [r[0] for r in conn.execute("SELECT note FROM recipes ORDER BY id").fetchall()]
    assert rows == ["pasta", "tacos"]

    # Tampering with a backed-up local-app source file is caught by SHA-256 verification
    tampered = latest / "toolbox-git-overlay" / "local-apps" / "meals" / "app" / "main.py"
    tampered.write_text("# corrupted!\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256 mismatch for local app meals/app/main.py"):
        run_restore(fresh_root, source=str(dest), apps=["meals"], dry_run=True, manage_systemd=False)


def test_single_app_backup_preserves_siblings_and_destination_change_forces_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_backup_fixture(tmp_path, monkeypatch)
    dest1 = tmp_path / "dest1"
    dest2 = tmp_path / "dest2"

    # 1. Full suite backup to dest1
    r_full = run_backup(root, backend="local", target=str(dest1))
    assert r_full["status"] == "ok"
    latest1 = dest1 / "latest"
    assert (latest1 / "apps" / "spending" / "spending.db").is_file()
    assert (latest1 / "apps" / "health" / "health.db").is_file()
    assert (latest1 / "apps" / "language" / "language.db").is_file()
    assert (latest1 / "apps" / "giving" / "giving.db").is_file()

    # 2. Single-app backup of spending to dest1 must NOT wipe sibling apps or drop them from manifest.json
    r_single = run_backup(root, backend="local", target=str(dest1), apps=["spending"], if_changed=True)
    assert r_single["status"] == "ok"
    assert (latest1 / "apps" / "spending" / "spending.db").is_file()
    assert (latest1 / "apps" / "health" / "health.db").is_file()
    assert (latest1 / "apps" / "language" / "language.db").is_file()
    assert (latest1 / "apps" / "giving" / "giving.db").is_file()
    manifest1 = json.loads((latest1 / "manifest.json").read_text(encoding="utf-8"))
    assert {"spending", "health", "language", "giving"}.issubset(manifest1["apps"].keys())

    # Full-suite and single-app --if-changed against dest1 both stay unchanged
    assert run_backup(root, backend="local", target=str(dest1), if_changed=True)["status"] == "unchanged"
    assert (
        run_backup(root, backend="local", target=str(dest1), apps=["spending"], if_changed=True)["status"]
        == "unchanged"
    )

    # Restoring a sibling app (health) from dest1 still succeeds cleanly
    dry_health = run_restore(root, source=str(dest1), apps=["health"], dry_run=True, manage_systemd=False)
    assert dry_health["ok"] is True

    # 3. Switching destination target to dest2 must NOT falsely skip as unchanged
    r_dest2 = run_backup(root, backend="local", target=str(dest2), if_changed=True)
    assert r_dest2["status"] == "ok"
    assert (dest2 / "latest" / "manifest.json").is_file()
    # Second run to dest2 skips cleanly
    assert run_backup(root, backend="local", target=str(dest2), if_changed=True)["status"] == "unchanged"

    # 4. rclone:// prefix is stripped cleanly and the merged manifest is published last
    rclone_cmds: list[list[str]] = []
    monkeypatch.setattr("suite.backup.shutil.which", lambda name: f"/usr/bin/{name}")

    def _fake_rclone(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        rclone_cmds.append(list(cmd))
        if cmd[-2].endswith("/latest/manifest.json"):
            return subprocess.CompletedProcess(cmd, 4, "", "object not found")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr("suite.backup.subprocess.run", _fake_rclone)
    r_rc = run_backup(root, backend="rclone", target="rclone://gdrive:toolbox-backups", apps=["spending"])
    assert r_rc["ok"] is True
    assert rclone_cmds
    assert rclone_cmds[0][:2] == ["rclone", "copyto"]
    assert rclone_cmds[1][-1] == "gdrive:toolbox-backups/latest/apps/spending"
    assert rclone_cmds[2][-1] == "gdrive:toolbox-backups/latest/toolbox-git-overlay"
    assert rclone_cmds[3][-1] == "gdrive:toolbox-backups/latest/manifest.json"


def test_restore_rejects_path_traversal_and_takes_wal_safe_pre_restore_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_backup_fixture(tmp_path, monkeypatch)
    dest = tmp_path / "backup_dest"
    run_backup(root, backend="local", target=str(dest), apps=["spending"])

    latest = dest / "latest"
    manifest_path = latest / "manifest.json"
    orig_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    # 1. Path traversal in entry["files"] rejected
    bad_files_manifest = json.loads(json.dumps(orig_manifest))
    bad_files_manifest["apps"]["spending"]["files"]["../../evil.txt"] = {
        "bytes": 4,
        "sha256": "0" * 64,
    }
    manifest_path.write_text(json.dumps(bad_files_manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="Unsafe file path"):
        run_restore(root, source=str(dest), apps=["spending"], dry_run=True, manage_systemd=False)

    # 2. Path traversal in db["filename"] rejected
    bad_db_manifest = json.loads(json.dumps(orig_manifest))
    bad_db_manifest["apps"]["spending"]["db"]["filename"] = "../escape.db"
    manifest_path.write_text(json.dumps(bad_db_manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="Unsafe DB filename"):
        run_restore(root, source=str(dest), apps=["spending"], dry_run=True, manage_systemd=False)

    # Restore valid manifest
    manifest_path.write_text(json.dumps(orig_manifest), encoding="utf-8")

    # 3. Pre-restore snapshot captures uncheckpointed WAL row before unlinking -wal/-shm
    live_db = root / "apps" / "spending-tracker" / "data" / "spending.db"
    conn = sqlite3.connect(live_db)
    try:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA wal_autocheckpoint = 0;")
        conn.execute("INSERT INTO tx (note) VALUES ('pre-restore-wal-only');")
        conn.commit()
        wal_path = live_db.with_name(live_db.name + "-wal")
        assert wal_path.is_file() and wal_path.stat().st_size > 0

        res = run_restore(root, source=str(dest), apps=["spending"], manage_systemd=False)
        assert res["ok"] is True
    finally:
        conn.close()
    pre_snaps = list((root / "apps" / "spending-tracker" / "data").glob("spending.db.pre-restore-*"))
    assert len(pre_snaps) == 1
    with contextlib.closing(sqlite3.connect(pre_snaps[0])) as snap_conn:
        snap_notes = [r[0] for r in snap_conn.execute("SELECT note FROM tx ORDER BY id").fetchall()]
    assert "pre-restore-wal-only" in snap_notes
    with contextlib.closing(sqlite3.connect(live_db)) as restored_conn:
        restored_notes = [r[0] for r in restored_conn.execute("SELECT note FROM tx ORDER BY id").fetchall()]
    assert "pre-restore-wal-only" not in restored_notes


def test_restore_stops_and_restarts_local_pid_apps_and_preserves_user_retry_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("suite.backup.probe_local_healthz", lambda port: True)
    root = _setup_backup_fixture(tmp_path, monkeypatch)
    dest = tmp_path / "backup_dest"
    run_backup(root, backend="local", target=str(dest), apps=["spending"])

    # 1. Local PID-tracked app is stopped before restore and restarted after when manage_systemd=True
    events: list[str] = []
    monkeypatch.setattr("suite.backup.shutil.which", lambda name: None)
    monkeypatch.setattr("suite.backup._read_live_pid", lambda p: 99999 if p.name == "spending.pid" else None)

    def _fake_stop(r: Path, spec: Any, **kw: Any) -> dict[str, Any]:
        events.append(f"stop:{spec.key}")
        return {"ok": True, "scope": "local", "status": "stopped", "pid": 99999}

    def _fake_start(r: Path, spec: Any, env_map: dict[str, str]) -> dict[str, Any]:
        events.append(f"start:{spec.key}")
        return {"ok": True, "scope": "local", "status": "started", "pid": 100000}

    monkeypatch.setattr("suite.backup._stop_local_app", _fake_stop)
    monkeypatch.setattr("suite.backup._start_local_app", _fake_start)

    res_managed = run_restore(root, source=str(dest), apps=["spending"], manage_systemd=True)
    assert res_managed["ok"] is True
    assert events == ["stop:spending", "start:spending"]

    # When manage_systemd=False, local PID apps are untouched
    events.clear()
    res_unmanaged = run_restore(root, source=str(dest), apps=["spending"], manage_systemd=False)
    assert res_unmanaged["ok"] is True
    assert events == []

    # 2. stop_user_services failure retry command preserves --app and --restore-overlay
    monkeypatch.setattr("suite.backup.shutil.which", lambda name: f"/usr/bin/{name}")

    def _fake_user_fail(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd == ["systemctl", "--user", "is-active", "spending-tracker.service"]:
            return subprocess.CompletedProcess(cmd, 0, "active\n", "")
        if cmd == ["systemctl", "--user", "stop", "spending-tracker.service"]:
            return subprocess.CompletedProcess(cmd, 1, "", "Failed to connect to bus")
        return subprocess.CompletedProcess(cmd, 3, "", "inactive")

    monkeypatch.setattr("suite.backup.subprocess.run", _fake_user_fail)
    res_fail = run_restore(
        root,
        source=str(dest),
        apps=["spending"],
        manage_systemd=True,
        restore_overlay=True,
    )
    assert res_fail["ok"] is False
    assert res_fail["action"] == "stop_user_services"
    assert "--app spending" in res_fail["command"]
    assert "--restore-overlay" in res_fail["command"]


@pytest.mark.parametrize("backend", ["rsync", "gcs", "rclone"])
def test_remote_subset_generations(tmp_path, monkeypatch, backend):
    root = _setup_backup_fixture(tmp_path, monkeypatch)
    dest = tmp_path / "remote"
    dest.mkdir()
    if backend == "rsync" and not shutil.which("rsync"):
        pytest.skip("requires rsync")
    if backend != "rsync":
        monkeypatch.setattr("suite.backup.shutil.which", lambda name: name)

        def store(cmd, **kwargs):
            src, dst = map(Path, cmd[-2:])
            if not src.exists():
                error = "matched no objects" if backend == "gcs" else "object not found"
                return subprocess.CompletedProcess(cmd, 4, "", error)
            if src.is_dir():
                assert "sync" in cmd or "rsync" in cmd
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(src, dst)
            else:
                assert "copyto" in cmd or "cp" in cmd
                shutil.copy2(src, dst)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        monkeypatch.setattr("suite.backup.subprocess.run", store)

    def verify():
        return run_restore(root, source=str(dest), dry_run=True, manage_systemd=False)["verified_apps"]

    run_backup(root, backend=backend, target=str(dest), apps=["health"])
    assert set(verify()) == {"health"}
    run_backup(root, backend=backend, target=str(dest))
    db = root / "apps/spending-tracker/data/spending.db"
    for n in range(2):
        with contextlib.closing(sqlite3.connect(db)) as conn:
            conn.execute("INSERT INTO tx (note) VALUES (?)", (f"new {n}",))
            conn.commit()
        (root / ".setup/answers.json").write_text(json.dumps({"revision": n}))
        run_backup(root, backend=backend, target=str(dest), apps=["spending"])
        assert {"health", "spending"} <= set(verify())
        manifest = json.loads((dest / "latest/manifest.json").read_text())
        assert manifest["toolbox_overlay"]["answers.json"]
        db.unlink()
        run_restore(root, source=str(dest), apps=["spending"], manage_systemd=False)
        with contextlib.closing(sqlite3.connect(db)) as conn:
            assert conn.execute("SELECT note FROM tx ORDER BY id DESC").fetchone()[0] == f"new {n}"


@pytest.mark.parametrize("first,second", [(None, ["spending"]), (["spending"], None)])
@pytest.mark.parametrize("overlay", [True, False])
def test_overlapping_scope_reversion(tmp_path, monkeypatch, first, second, overlay):
    root = _setup_backup_fixture(tmp_path, monkeypatch)
    dest = tmp_path / "backups"
    file = root / (".setup/answers.json" if overlay else "apps/spending-tracker/data/custom_parsers.py")
    file.parent.mkdir(exist_ok=True)
    for revision, apps in [(1, first), (2, second), (1, first)]:
        file.write_text(json.dumps({"revision": revision}))
        assert run_backup(root, backend="local", target=str(dest), apps=apps, if_changed=True)["status"] == "ok"
    assert run_backup(root, backend="local", target=str(dest), apps=first, if_changed=True)["status"] == "unchanged"


@pytest.mark.parametrize("name", ["answers.json", "catalog.local.json", "local-allowlists/learn.json",
                                  "overlay-meta.json", "ops-generated/example.service", "extra.json"])
def test_restore_rejects_unverified_overlay(tmp_path, monkeypatch, name):
    root = _setup_backup_fixture(tmp_path, monkeypatch)
    (root / ".setup").mkdir()
    roles = tmp_path / "roles"
    roles.mkdir()
    (roles / "learn.json").write_text("{}")
    (root / ".setup/answers.json").write_text(json.dumps({"allowlist_dir": str(roles)}))
    (root / "catalog.local.json").write_text('{"apps":{}}')
    (root / "ops/generated").mkdir(parents=True)
    (root / "ops/generated/example.service").write_text("example")
    dest = tmp_path / "backup"
    run_backup(root, backend="local", target=str(dest))
    file = dest / "latest/toolbox-git-overlay" / name
    file.write_text('{"tampered": true}')
    for dry in (True, False):
        with pytest.raises(ValueError, match="overlay|SHA-256"):
            run_restore(root, source=str(dest), restore_overlay=True, dry_run=dry, manage_systemd=False)
    if name != "extra.json":
        file.unlink()
        with pytest.raises(ValueError):
            run_restore(root, source=str(dest), restore_overlay=True, dry_run=True)


def test_overridden_storage_round_trip_and_snapshot(tmp_path, monkeypatch):
    from suite.catalog import load_catalog
    from suite.update import _create_local_pre_update_snapshot

    root = _setup_backup_fixture(tmp_path, monkeypatch)
    live = tmp_path / "live"
    lesson = live / "users/u/lessons/one.txt"
    lesson.parent.mkdir(parents=True)
    lesson.write_text("current")
    dbs = {"learn": live / "learn.db", "picks": live / "different.sqlite"}
    for key, db in dbs.items():
        app = root / "apps" / key
        (app / "data").mkdir(parents=True)
        _init_wal_db(app / "data" / f"{key}.db", "items", ["stale"])
        _init_wal_db(db, "items", ["current"])
        (app / ".env").write_text(f"LEARN_DATA_DIR={live}" if key == "learn" else f"PICKS_DB_PATH={db}")
    snap = _create_local_pre_update_snapshot(root, load_catalog(root), list(dbs))
    dest = tmp_path / "backup"
    run_backup(root, backend="local", target=str(dest), apps=list(dbs))
    lesson.unlink()
    for db in dbs.values():
        db.unlink()
    run_restore(root, source=str(dest), manage_systemd=False)
    assert lesson.read_text() == "current"
    for key, db in dbs.items():
        for copy in [db, Path(snap["path"]) / key / db.name]:
            with contextlib.closing(sqlite3.connect(copy)) as conn:
                assert conn.execute("SELECT note FROM items").fetchone()[0] == "current"


def test_nonstandard_sqlite_sidecars_excluded_from_custom_files(tmp_path, monkeypatch):
    root = _setup_backup_fixture(tmp_path, monkeypatch)
    app = root / "apps/picks"
    db = app / "data/custom_storage/library.sqlite"
    db.parent.mkdir(parents=True)
    (app / ".env").write_text("PICKS_DB_PATH=data/custom_storage/library.sqlite")
    with contextlib.closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE sample (value TEXT)")
        conn.commit()
        assert Path(f"{db}-wal").exists()
        result = stage_backup(root, tmp_path / "staged", apps=["picks"])
        assert result["apps"]["picks"]["files"] == {}
        assert result["apps"]["picks"]["db"]["integrity"] == "ok"


@pytest.mark.parametrize("backend", ["local", "rsync"])
def test_interrupted_subset_leaves_published_generation_intact(tmp_path, monkeypatch, backend):
    if backend == "rsync" and not shutil.which("rsync"):
        pytest.skip("requires rsync")
    root = _setup_backup_fixture(tmp_path, monkeypatch)
    dest = tmp_path / "backup"
    dest.mkdir()
    run_backup(root, backend=backend, target=str(dest))
    manifest = (dest / "latest/manifest.json").read_bytes()
    (root / "apps/spending-tracker/data/custom_parsers.py").write_text("changed")
    replace, run = os.replace, subprocess.run

    def fail_swap(src, dst):
        if dst == dest / "latest" and ".tmp-" in str(src):
            raise OSError("simulated swap failure")
        return replace(src, dst)

    def fail_upload(cmd, **kw):
        if cmd[-1] == str(dest / "latest/manifest.json"):
            return subprocess.CompletedProcess(cmd, 1, "", "simulated upload failure")
        return run(cmd, **kw)

    with monkeypatch.context() as patch:
        patch.setattr("suite.backup.os.replace", fail_swap)
        patch.setattr("suite.backup.subprocess.run", fail_upload)
        with pytest.raises((OSError, RuntimeError), match="simulated"):
            run_backup(root, backend=backend, target=str(dest), apps=["spending"])
    assert (dest / "latest/manifest.json").read_bytes() == manifest
    assert run_restore(root, source=str(dest), dry_run=True)["ok"]


def test_tracked_scaffold_storage_paths(tmp_path, monkeypatch):
    from suite.scaffold import scaffold_app

    root = _setup_backup_fixture(tmp_path, monkeypatch)
    scaffold_app(root, "demo", "Demo", tracked=True)
    demo = root / "apps/demo"
    (demo / ".env").write_text("DEMO_DB_PATH=records.db\nDATA_DIR=files")
    (demo / "files").mkdir(exist_ok=True)
    (demo / "files/custom_prompt.md").write_text("prompt")
    _init_wal_db(demo / "records.db", "sample", ["new"])
    entry = stage_backup(root, tmp_path / "stage", apps=["demo"])["apps"]["demo"]
    assert entry["db"]["filename"] == "records.db"
    assert "data/custom_prompt.md" in entry["files"]


def test_live_restore_verifies_under_backup_lock(tmp_path, monkeypatch):
    from suite import backup

    root = _setup_backup_fixture(tmp_path, monkeypatch)
    dest = tmp_path / "backup"
    run_backup(root, backend="local", target=str(dest))
    verify = backup._verify_staged_manifest

    def interleave(*args):
        checked = verify(*args)
        with pytest.raises(RuntimeError, match="already running"):
            run_backup(root, backend="local", target=str(dest))
        return checked

    monkeypatch.setattr(backup, "_verify_staged_manifest", interleave)
    assert run_restore(root, source=str(dest), manage_systemd=False)["ok"]


def test_suite_prefs_db_resolution_wal_backup_integrity_and_restore_rules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_backup_fixture(tmp_path, monkeypatch)

    # 1. resolve_suite_prefs_db defaults to ~/.config/toolbox/suite_prefs.db and honors TOOLBOX_SUITE_PREFS_DB
    monkeypatch.delenv("TOOLBOX_SUITE_PREFS_DB", raising=False)
    default_sp = resolve_suite_prefs_db(root)
    assert default_sp == (tmp_path / "home" / ".config" / "toolbox" / "suite_prefs.db").resolve()

    custom_sp = tmp_path / "custom-prefs" / "suite_prefs.db"
    monkeypatch.setenv("TOOLBOX_SUITE_PREFS_DB", str(custom_sp))
    assert resolve_suite_prefs_db(root) == custom_sp.resolve()

    # 2. WAL-safe backup captures uncheckpointed WAL row and verifies integrity
    custom_sp.parent.mkdir(parents=True, exist_ok=True)
    _init_wal_db(custom_sp, "suite_user_prefs", ["tz:UTC"])
    dest = tmp_path / "backup_dest"
    live_conn = sqlite3.connect(custom_sp)
    try:
        live_conn.execute("PRAGMA journal_mode = WAL;")
        live_conn.execute("PRAGMA wal_autocheckpoint = 0;")
        live_conn.execute("INSERT INTO suite_user_prefs (note) VALUES ('wal-pref-row');")
        live_conn.commit()
        wal_path = custom_sp.with_name(custom_sp.name + "-wal")
        assert wal_path.is_file() and wal_path.stat().st_size > 0
        res = run_backup(root, backend="local", target=str(dest))
    finally:
        live_conn.close()
    assert res["ok"] is True
    assert res["suite_prefs"]["integrity"] == "ok"
    assert res["suite_prefs"]["db_bytes"] > 0

    latest = dest / "latest"
    manifest = json.loads((latest / "manifest.json").read_text(encoding="utf-8"))
    sp_meta = manifest["suite_prefs"]
    assert sp_meta["filename"] == "suite_prefs.db"
    assert sp_meta["integrity"] == "ok"
    assert sp_meta["bytes"] > 0
    assert len(sp_meta["sha256"]) == 64

    backed_sp = latest / "suite-prefs" / "suite_prefs.db"
    assert backed_sp.is_file()
    with contextlib.closing(sqlite3.connect(backed_sp)) as conn:
        rows = [r[0] for r in conn.execute("SELECT note FROM suite_user_prefs ORDER BY id").fetchall()]
    assert rows == ["tz:UTC", "wal-pref-row"]

    # --if-changed skips when unchanged, then detects suite_prefs.db mutations
    assert run_backup(root, backend="local", target=str(dest), if_changed=True)["status"] == "unchanged"
    with contextlib.closing(sqlite3.connect(custom_sp)) as conn:
        conn.execute("INSERT INTO suite_user_prefs (note) VALUES ('v2-pref');")
        conn.commit()
    res_v2 = run_backup(root, backend="local", target=str(dest), if_changed=True)
    assert res_v2["status"] == "ok"
    assert res_v2["content_digest"] != res["content_digest"]

    # Dry-run verifies suite_prefs integrity and catches tampering
    dry = run_restore(root, source=str(dest), dry_run=True, manage_systemd=False)
    assert dry["ok"] is True
    assert dry["verified_suite_prefs"] is True

    orig_bytes = backed_sp.read_bytes()
    backed_sp.write_bytes(b"corrupted-sqlite-bytes")
    with pytest.raises(ValueError, match="SHA-256 mismatch for suite_prefs"):
        run_restore(root, source=str(dest), dry_run=True, manage_systemd=False)
    backed_sp.write_bytes(orig_bytes)

    # 3. Single-app restore (apps=["spending"], restore_overlay=False) must NOT clobber suite_prefs.db
    with contextlib.closing(sqlite3.connect(custom_sp)) as conn:
        conn.execute("DELETE FROM suite_user_prefs;")
        conn.execute("INSERT INTO suite_user_prefs (note) VALUES ('live-only-pref');")
        conn.commit()

    single_res = run_restore(
        root, source=str(dest), apps=["spending"], manage_systemd=False, restore_overlay=False
    )
    assert single_res["ok"] is True
    assert "restored_suite_prefs" not in single_res
    with contextlib.closing(sqlite3.connect(custom_sp)) as conn:
        live_rows = [r[0] for r in conn.execute("SELECT note FROM suite_user_prefs").fetchall()]
    assert live_rows == ["live-only-pref"]

    # 4. Full restore (apps=None) stops ALL active configured app services, takes WAL pre-restore snapshot,
    #    replaces suite_prefs.db atomically (0600), unlinks WAL sidecars, and recovers all stopped services
    import stat

    monkeypatch.setattr("suite.backup.probe_local_healthz", lambda port: True)
    monkeypatch.setattr("suite.backup.shutil.which", lambda name: f"/usr/bin/{name}")

    # Create a backup that only includes ["spending"] + suite_prefs, while health/language/giving are also configured & active!
    subset_dest = tmp_path / "subset_dest"
    run_backup(root, backend="local", target=str(subset_dest), apps=["spending"])

    svc_calls: list[list[str]] = []

    def _fake_systemctl(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        svc_calls.append(list(cmd))
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            return subprocess.CompletedProcess(cmd, 0, "active\n", "")
        if cmd[:3] in (["systemctl", "--user", "stop"], ["systemctl", "--user", "start"]):
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.CompletedProcess(cmd, 3, "", "inactive")

    monkeypatch.setattr("suite.backup.subprocess.run", _fake_systemctl)

    # First verify single-app restore WITHOUT restore_overlay only stops spending (not health/language/giving)
    res_single_svc = run_restore(
        root, source=str(subset_dest), apps=["spending"], manage_systemd=True, restore_overlay=False
    )
    assert res_single_svc["ok"] is True
    stopped_single = [c[3] for c in svc_calls if c[:3] == ["systemctl", "--user", "stop"]]
    assert stopped_single == ["spending-tracker.service"]

    # Now run full restore (apps=None) with an uncheckpointed live WAL write:
    # must stop ALL configured apps (spending, health, language, giving)
    svc_calls.clear()
    wal_conn = sqlite3.connect(custom_sp)
    try:
        wal_conn.execute("PRAGMA journal_mode = WAL;")
        wal_conn.execute("PRAGMA wal_autocheckpoint = 0;")
        wal_conn.execute("INSERT INTO suite_user_prefs (note) VALUES ('pre-restore-live-wal');")
        wal_conn.commit()
        wal_file = custom_sp.with_name(custom_sp.name + "-wal")
        assert wal_file.is_file() and wal_file.stat().st_size > 0
        full_res = run_restore(root, source=str(subset_dest), apps=None, manage_systemd=True)
    finally:
        wal_conn.close()
    assert full_res["ok"] is True
    assert "restored_suite_prefs" in full_res
    stopped_full = [c[3] for c in svc_calls if c[:3] == ["systemctl", "--user", "stop"]]
    started_full = [c[3] for c in svc_calls if c[:3] == ["systemctl", "--user", "start"]]
    expected_svcs = {
        "spending-tracker.service",
        "health-tracker.service",
        "language-lab.service",
        "giving-planner.service",
    }
    assert set(stopped_full) == expected_svcs
    assert set(started_full) == expected_svcs
    assert stat.S_IMODE(custom_sp.stat().st_mode) == 0o600
    assert not custom_sp.with_name(custom_sp.name + "-wal").exists()
    assert not custom_sp.with_name(custom_sp.name + "-shm").exists()

    # Pre-restore snapshot captured the uncheckpointed live WAL row
    pre_snaps = list(custom_sp.parent.glob("suite_prefs.db.pre-restore-*"))
    assert len(pre_snaps) == 1
    with contextlib.closing(sqlite3.connect(pre_snaps[0])) as conn:
        snap_rows = [r[0] for r in conn.execute("SELECT note FROM suite_user_prefs ORDER BY id").fetchall()]
    assert "pre-restore-live-wal" in snap_rows

    # Live suite_prefs.db now has the restored backup contents
    with contextlib.closing(sqlite3.connect(custom_sp)) as conn:
        restored_rows = [
            r[0] for r in conn.execute("SELECT note FROM suite_user_prefs ORDER BY id").fetchall()
        ]
    assert restored_rows == ["live-only-pref"]

    # 5. Single-app restore WITH restore_overlay=True ALSO restores suite_prefs.db & stops all configured apps
    with contextlib.closing(sqlite3.connect(custom_sp)) as conn:
        conn.execute("DELETE FROM suite_user_prefs;")
        conn.commit()
    svc_calls.clear()
    overlay_res = run_restore(
        root, source=str(dest), apps=["spending"], manage_systemd=True, restore_overlay=True
    )
    assert overlay_res["ok"] is True
    assert "restored_suite_prefs" in overlay_res
    stopped_ov = [c[3] for c in svc_calls if c[:3] == ["systemctl", "--user", "stop"]]
    assert set(stopped_ov) == expected_svcs
    with contextlib.closing(sqlite3.connect(custom_sp)) as conn:
        ov_rows = [r[0] for r in conn.execute("SELECT note FROM suite_user_prefs ORDER BY id").fetchall()]
    assert ov_rows == ["tz:UTC", "wal-pref-row", "v2-pref"]


def test_suite_prefs_remote_subset_alternating_slots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_backup_fixture(tmp_path, monkeypatch)
    sp_path = tmp_path / "suite_prefs.db"
    monkeypatch.setenv("TOOLBOX_SUITE_PREFS_DB", str(sp_path))
    _init_wal_db(sp_path, "prefs", ["gen0"])

    dest = tmp_path / "remote"
    dest.mkdir()
    monkeypatch.setattr("suite.backup.shutil.which", lambda name: name)

    def _fake_rclone(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        src, dst = map(Path, cmd[-2:])
        if not src.exists():
            return subprocess.CompletedProcess(cmd, 4, "", "object not found")
        if src.is_dir():
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr("suite.backup.subprocess.run", _fake_rclone)

    # Gen 1 (alternate_overlay=False), Gen 2 (alternate_overlay=True), Gen 3 (alternate_overlay=False)
    for idx in range(3):
        with contextlib.closing(sqlite3.connect(sp_path)) as conn:
            conn.execute("INSERT INTO prefs (note) VALUES (?)", (f"rev-{idx}",))
            conn.commit()
        r = run_backup(root, backend="rclone", target=str(dest), apps=["spending"])
        assert r["ok"] is True
        manifest = json.loads((dest / "latest" / "manifest.json").read_text(encoding="utf-8"))
        assert bool(manifest.get("alternate_overlay")) == (idx % 2 == 1)
        assert manifest["suite_prefs"]["integrity"] == "ok"

        sp_path.unlink()
        res = run_restore(root, source=str(dest), apps=None, manage_systemd=False)
        assert res["ok"] is True
        assert "restored_suite_prefs" in res
        with contextlib.closing(sqlite3.connect(sp_path)) as conn:
            notes = [row[0] for row in conn.execute("SELECT note FROM prefs ORDER BY id").fetchall()]
        assert notes[-1] == f"rev-{idx}"
