"""Developer test runner, ephemeral dev server, and secret-safe Wake/Push setup helpers."""

from __future__ import annotations

import base64
import concurrent.futures
import contextlib
import json
import os
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import webbrowser
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from suite.catalog import AppSpec, Catalog, discover_configured_apps, load_catalog
from suite.deploy_config import (
    discover_deploy_config,
    format_portal_deploy_command,
    format_worker_deploy_command,
)
from suite.envfile import is_configured_value, parse_env_file

# ── Suite-Wide Test Runner ───────────────────────────────────────────────────


def _find_ruff_cmd(root: Path, python_exe: str) -> list[str] | None:
    for cand in (
        root / ".venv" / "bin" / "ruff",
        Path(python_exe).parent / "ruff",
    ):
        if cand.is_file():
            return [str(cand)]
    which = shutil.which("ruff")
    if which:
        return [which]
    chk = subprocess.run([python_exe, "-m", "ruff", "--version"], capture_output=True, check=False)
    if chk.returncode == 0:
        return [python_exe, "-m", "ruff"]
    return None


def _find_ty_cmd(root: Path, python_exe: str) -> list[str] | None:
    for cand in (
        root / ".venv" / "bin" / "ty",
        Path(python_exe).parent / "ty",
    ):
        if cand.is_file():
            return [str(cand)]
    which = shutil.which("ty")
    if which:
        return [which]
    uvx = shutil.which("uvx")
    if uvx:
        return [uvx, "ty"]
    return None


def _env_ci_strict() -> bool:
    return os.environ.get("TOOLBOX_CI_STRICT", "").strip().lower() in {"1", "true", "yes"}


def _missing_tool_check(name: str, *, strict: bool, detail: str = "") -> dict[str, Any]:
    reason = detail or f"{name} not installed"
    if strict:
        return {
            "name": name,
            "ok": False,
            "skipped": False,
            "returncode": 1,
            "reason": reason,
            "output": f"{reason} (required under --strict)",
        }
    return {"name": name, "ok": True, "skipped": True, "reason": reason}


def _run_ty_check(
    targets: Sequence[Path | str],
    *,
    root: Path,
    python_exe: str,
    extra_search_paths: Sequence[Path],
    cwd: Path,
    strict: bool = False,
) -> dict[str, Any] | None:
    if not targets:
        return None
    ty_cmd = _find_ty_cmd(root, python_exe)
    if not ty_cmd:
        return _missing_tool_check("ty", strict=strict)
    cmd = [*ty_cmd, "check", "--python", python_exe]
    for search_path in extra_search_paths:
        if search_path.is_dir():
            cmd.extend(["--extra-search-path", str(search_path)])
    cmd.extend(str(t) for t in targets)
    return _run_check("ty", cmd, cwd=cwd)


def _run_check(
    name: str,
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
    timeout: int = 180,
) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"name": name, "ok": False, "returncode": 1, "output": str(exc)[:600]}

    combined = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
    tail = "\n".join(combined.strip().splitlines()[-20:])
    if proc.returncode != 0 and name == "pytest" and "no module named pytest" in combined.lower():
        hint = "Hint: pytest is not installed in this environment. Run: uv pip install -e '.[dev]'"
        tail = f"{tail}\n{hint}" if tail else hint
    return {
        "name": name,
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "output": tail[:1200] if proc.returncode != 0 else "",
    }


def _find_oxlint_cmd(root: Path) -> list[str] | None:
    repo_fallback = Path(__file__).resolve().parents[1]
    for cand in (
        root / "node_modules" / ".bin" / "oxlint",
        root / "worker" / "node_modules" / ".bin" / "oxlint",
        repo_fallback / "node_modules" / ".bin" / "oxlint",
        repo_fallback / "worker" / "node_modules" / ".bin" / "oxlint",
    ):
        if cand.is_file():
            return [str(cand)]
    which = shutil.which("oxlint")
    if which:
        return [which]
    return None


def _find_tsc_cmd(root: Path) -> list[str] | None:
    repo_fallback = Path(__file__).resolve().parents[1]
    for cand in (
        root / "node_modules" / ".bin" / "tsc",
        root / "worker" / "node_modules" / ".bin" / "tsc",
        repo_fallback / "node_modules" / ".bin" / "tsc",
        repo_fallback / "worker" / "node_modules" / ".bin" / "tsc",
    ):
        if cand.is_file():
            return [str(cand)]
    which = shutil.which("tsc")
    if which:
        return [which]
    return None


def _find_oxlint_config(root: Path) -> Path | None:
    repo_fallback = Path(__file__).resolve().parents[1]
    for cand in (root / ".oxlintrc.json", repo_fallback / ".oxlintrc.json"):
        if cand.is_file():
            return cand
    return None


def _iter_js_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv"}
    seen: set[Path] = set()
    for pattern in ("*.js", "*.mjs"):
        for path in directory.rglob(pattern):
            if not path.is_file():
                continue
            rel_parts = path.relative_to(directory).parts
            if any(part in skip_dirs or part.startswith(".") for part in rel_parts[:-1]):
                continue
            seen.add(path)
    return sorted(seen)


def _lint_js_files(
    js_files: Sequence[Path],
    *,
    root: Path,
    cwd: Path,
    strict: bool = False,
) -> dict[str, Any] | None:
    if not js_files:
        return None
    oxlint_cmd = _find_oxlint_cmd(root)
    if not oxlint_cmd:
        return _missing_tool_check("oxlint", strict=strict)
    cmd = [*oxlint_cmd]
    cfg = _find_oxlint_config(root)
    if cfg is not None:
        cmd.extend(["-c", str(cfg)])
    for p in js_files:
        try:
            cmd.append(p.relative_to(cwd).as_posix())
        except ValueError:
            cmd.append(str(p))
    try:
        proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=180, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"name": "oxlint", "ok": False, "returncode": 1, "files_checked": len(js_files), "output": str(exc)[:600]}
    combined = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
    tail = "\n".join(combined.strip().splitlines()[-30:])
    return {
        "name": "oxlint",
        "ok": proc.returncode == 0,
        "files_checked": len(js_files),
        "output": tail[:1600] if proc.returncode != 0 else "",
    }


def _typecheck_js(root: Path, *, strict: bool = False) -> dict[str, Any] | None:
    configs = [p for p in (root / "tsconfig.json", root / "tsconfig.sw.json") if p.is_file()]
    if not configs:
        return None
    tsc_cmd = _find_tsc_cmd(root)
    if not tsc_cmd:
        return _missing_tool_check("tsc", strict=strict)
    failures: list[str] = []
    for cfg in configs:
        try:
            proc = subprocess.run(
                [*tsc_cmd, "-p", str(cfg)],
                cwd=str(root),
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            failures.append(f"[{cfg.name}] {str(exc)[:400]}")
            continue
        if proc.returncode != 0:
            combined = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
            tail = "\n".join(combined.strip().splitlines()[-25:])
            failures.append(f"[{cfg.name}]\n{tail}" if tail else f"[{cfg.name}] exit {proc.returncode}")
    return {
        "name": "tsc",
        "ok": not failures,
        "configs_checked": [c.name for c in configs],
        "returncode": 0 if not failures else 1,
        "output": "\n".join(failures)[:1600] if failures else "",
    }


def _check_js_files(
    js_files: Sequence[Path],
    *,
    cwd: Path,
    strict: bool = False,
) -> dict[str, Any] | None:
    if not js_files:
        return None
    node = shutil.which("node")
    if not node:
        return _missing_tool_check("node --check", strict=strict, detail="node not installed")
    failures: list[str] = []
    for js_file in js_files:
        proc = subprocess.run([node, "--check", str(js_file)], cwd=str(cwd), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            try:
                label = js_file.relative_to(cwd).as_posix()
            except ValueError:
                label = js_file.name
            failures.append(f"{label}: {(proc.stderr or proc.stdout).strip()[:200]}")
    return {
        "name": "node --check",
        "ok": not failures,
        "files_checked": len(js_files),
        "output": "\n".join(failures),
    }


def _env_with_pythonpath(paths: Sequence[Path], *, strict: bool = False) -> dict[str, str]:
    env = dict(os.environ)
    parts = [str(p) for p in paths if p.is_dir()]
    if env.get("PYTHONPATH"):
        parts.append(env["PYTHONPATH"])
    if parts:
        env["PYTHONPATH"] = os.pathsep.join(parts)
    if strict:
        env["TOOLBOX_CI_STRICT"] = "1"
    return env


def run_suite_tests(
    root_dir: Path,
    *,
    app_keys: Sequence[str] | None = None,
    include_root: bool = True,
    include_core: bool = True,
    max_workers: int | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    """Run ruff check, ty check, node --check, oxlint, tsc, and pytest in parallel across root, toolbox-core, and selected/all apps."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    effective_strict = bool(strict or _env_ci_strict())

    root_python = str(root / ".venv" / "bin" / "python") if (root / ".venv" / "bin" / "python").is_file() else sys.executable
    core_dir = root / "packages" / "toolbox-core"
    ruff_config = root / "ruff.toml"

    def _summarize_checks(checks: list[dict[str, Any]]) -> tuple[bool, int, int, int]:
        t_passed = 0
        t_failed = 0
        t_skipped = 0
        target_ok = True
        for c in checks:
            if c.get("skipped"):
                t_skipped += 1
            elif c.get("ok"):
                t_passed += 1
            else:
                t_failed += 1
                target_ok = False
        return target_ok, t_passed, t_failed, t_skipped

    def _run_root_target() -> tuple[dict[str, Any], int, int, int]:
        root_checks: list[dict[str, Any]] = []
        ruff_cmd = _find_ruff_cmd(root, root_python)
        lint_dirs = [d for d in ("suite", "portal", "host", "tests") if (root / d).is_dir()]
        if lint_dirs:
            if ruff_cmd:
                root_checks.append(_run_check("ruff", [*ruff_cmd, "check", *lint_dirs], cwd=root))
            else:
                root_checks.append(_missing_tool_check("ruff", strict=effective_strict))
        ty_dirs = [d for d in ("suite", "portal", "host") if (root / d).is_dir()]
        ty_res = _run_ty_check(
            ty_dirs,
            root=root,
            python_exe=root_python,
            extra_search_paths=[root, core_dir],
            cwd=root,
            strict=effective_strict,
        )
        if ty_res:
            root_checks.append(ty_res)
        root_js = [
            *_iter_js_files(root / "portal" / "static"),
            *_iter_js_files(root / "tests"),
        ]
        js_res = _check_js_files(root_js, cwd=root, strict=effective_strict)
        if js_res:
            root_checks.append(js_res)
        lint_res = _lint_js_files(root_js, root=root, cwd=root, strict=effective_strict)
        if lint_res:
            root_checks.append(lint_res)
        tsc_res = _typecheck_js(root, strict=effective_strict)
        if tsc_res:
            root_checks.append(tsc_res)
        if (root / "tests").is_dir():
            root_checks.append(
                _run_check(
                    "pytest",
                    [root_python, "-m", "pytest", "-q"],
                    cwd=root,
                    env=_env_with_pythonpath([root, core_dir], strict=effective_strict),
                )
            )
        ok, p, f, s = _summarize_checks(root_checks)
        return {"ok": ok, "checks": root_checks}, p, f, s

    def _run_core_target() -> tuple[dict[str, Any], int, int, int]:
        core_checks: list[dict[str, Any]] = []
        ruff_cmd = _find_ruff_cmd(root, root_python)
        if ruff_cmd:
            ruff_args = [*ruff_cmd, "check"]
            if ruff_config.is_file():
                ruff_args.extend(["--config", str(ruff_config)])
            ruff_args.append(str(core_dir))
            core_checks.append(_run_check("ruff", ruff_args, cwd=core_dir))
        else:
            core_checks.append(_missing_tool_check("ruff", strict=effective_strict))
        core_pkg = core_dir / "toolbox_core"
        if core_pkg.is_dir():
            ty_res = _run_ty_check(
                [core_pkg],
                root=root,
                python_exe=root_python,
                extra_search_paths=[core_dir],
                cwd=core_dir,
                strict=effective_strict,
            )
            if ty_res:
                core_checks.append(ty_res)
        core_ui_static = core_dir / "toolbox_core" / "ui" / "static"
        core_js = _iter_js_files(core_ui_static)
        core_js_res = _check_js_files(core_js, cwd=core_dir, strict=effective_strict)
        if core_js_res:
            core_checks.append(core_js_res)
        core_lint_res = _lint_js_files(core_js, root=root, cwd=core_dir, strict=effective_strict)
        if core_lint_res:
            core_checks.append(core_lint_res)
        if (core_dir / "tests").is_dir():
            core_checks.append(
                _run_check(
                    "pytest",
                    [root_python, "-m", "pytest", "-q", str(core_dir / "tests")],
                    cwd=core_dir,
                    env=_env_with_pythonpath([core_dir], strict=effective_strict),
                )
            )
        ok, p, f, s = _summarize_checks(core_checks)
        return {"ok": ok, "checks": core_checks}, p, f, s

    selected_keys = [cat.get(k).key for k in app_keys] if app_keys else list(cat.apps.keys())
    explicit_apps = bool(app_keys)

    def _run_app_target(key: str) -> tuple[dict[str, Any], int, int, int]:
        spec = cat.get(key)
        app_dir = spec.app_dir(root)
        if not app_dir.is_dir():
            if explicit_apps:
                return (
                    {
                        "ok": False,
                        "status": "error",
                        "checks": [{"name": "app_dir", "ok": False, "output": f"App directory missing: {app_dir}"}],
                    },
                    0,
                    1,
                    0,
                )
            return {"ok": True, "status": "skipped", "reason": "app directory absent", "checks": []}, 0, 0, 1

        app_checks: list[dict[str, Any]] = []
        venv_py = app_dir / ".venv" / "bin" / "python"
        app_py = str(venv_py) if venv_py.is_file() else root_python

        ruff_cmd = _find_ruff_cmd(root, app_py)
        app_lint_dirs = [d for d in ("app", "tests") if (app_dir / d).is_dir()]
        if app_lint_dirs:
            if ruff_cmd:
                app_checks.append(_run_check("ruff", [*ruff_cmd, "check", *app_lint_dirs], cwd=app_dir))
            else:
                app_checks.append(_missing_tool_check("ruff", strict=effective_strict))

        app_pkg = app_dir / "app"
        if app_pkg.is_dir():
            if venv_py.is_file() or explicit_apps:
                ty_res = _run_ty_check(
                    [app_pkg],
                    root=root,
                    python_exe=app_py,
                    extra_search_paths=[app_dir, core_dir],
                    cwd=app_dir,
                    strict=effective_strict,
                )
                if ty_res:
                    app_checks.append(ty_res)
            else:
                app_checks.append(
                    {"name": "ty", "ok": True, "skipped": True, "reason": "app .venv not installed"}
                )

        static_js = _iter_js_files(app_dir / "app" / "static")
        js_res = _check_js_files(static_js, cwd=app_dir, strict=effective_strict)
        if js_res:
            app_checks.append(js_res)
        lint_res = _lint_js_files(static_js, root=root, cwd=app_dir, strict=effective_strict)
        if lint_res:
            app_checks.append(lint_res)

        if (app_dir / "tests").is_dir():
            if venv_py.is_file() or explicit_apps:
                app_checks.append(
                    _run_check(
                        "pytest",
                        [app_py, "-m", "pytest", "-q"],
                        cwd=app_dir,
                        env=_env_with_pythonpath([app_dir, core_dir], strict=effective_strict),
                    )
                )
            else:
                app_checks.append(
                    {"name": "pytest", "ok": True, "skipped": True, "reason": "app .venv not installed"}
                )

        ok, p, f, s = _summarize_checks(app_checks)
        return {"ok": ok, "status": "ok" if ok else "error", "checks": app_checks}, p, f, s

    jobs: list[tuple[str, Callable[[], tuple[dict[str, Any], int, int, int]]]] = []
    if include_root:
        jobs.append(("__root__", _run_root_target))
    if include_core and core_dir.is_dir():
        jobs.append(("__core__", _run_core_target))
    for key in selected_keys:
        jobs.append((f"app:{key}", lambda k=key: _run_app_target(k)))

    workers = max_workers if max_workers is not None else min(8, max(2, os.cpu_count() or 4))
    workers = max(1, min(workers, len(jobs) or 1))

    results: dict[str, tuple[dict[str, Any], int, int, int]] = {}
    if workers <= 1 or len(jobs) <= 1:
        for job_id, fn in jobs:
            results[job_id] = fn()
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            future_map = {pool.submit(fn): job_id for job_id, fn in jobs}
            for fut in concurrent.futures.as_completed(future_map):
                results[future_map[fut]] = fut.result()

    targets: dict[str, Any] = {"apps": {}}
    passed = 0
    failed = 0
    skipped = 0

    if "__root__" in results:
        res, p, f, s = results["__root__"]
        targets["root"] = res
        passed += p
        failed += f
        skipped += s
    if "__core__" in results:
        res, p, f, s = results["__core__"]
        targets["toolbox-core"] = res
        passed += p
        failed += f
        skipped += s
    for key in selected_keys:
        res, p, f, s = results[f"app:{key}"]
        targets["apps"][key] = res
        passed += p
        failed += f
        skipped += s

    overall_ok = failed == 0
    return {
        "ok": overall_ok,
        "status": "ok" if overall_ok else "error",
        "strict": effective_strict,
        "summary": {"passed": passed, "failed": failed, "skipped": skipped},
        "targets": targets,
    }


# ── Ephemeral Dev Server Launcher ────────────────────────────────────────────


def _pick_free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _app_venv_python(app_dir: Path) -> Path:
    unix_py = app_dir / ".venv" / "bin" / "python"
    if unix_py.is_file():
        return unix_py
    win_py = app_dir / ".venv" / "Scripts" / "python.exe"
    if win_py.is_file():
        return win_py
    return win_py if sys.platform == "win32" else unix_py


def _read_python_version_pin(root_dir: Path) -> str:
    pin_file = root_dir / ".python-version"
    if not pin_file.is_file():
        return ""
    try:
        return pin_file.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _ensure_dev_app_venv(app_dir: Path, root_dir: Path) -> Path:
    """Create ``app_dir/.venv`` and install local ``toolbox-core`` + app deps when missing."""
    venv_dir = app_dir / ".venv"
    venv_py = _app_venv_python(app_dir)
    has_uv = shutil.which("uv") is not None
    announced = False

    def _announce() -> None:
        nonlocal announced
        if not announced:
            print(f"Preparing {app_dir.name} Python environment...", file=sys.stderr, flush=True)
            announced = True

    if not venv_py.is_file():
        _announce()
        if has_uv:
            py_pin = _read_python_version_pin(root_dir)
            venv_cmd = ["uv", "venv", *(["--python", py_pin] if py_pin else []), str(venv_dir)]
            proc = subprocess.run(venv_cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0 and py_pin:
                proc = subprocess.run(["uv", "venv", str(venv_dir)], capture_output=True, text=True, check=False)
        else:
            proc = subprocess.run(
                [sys.executable, "-m", "venv", str(venv_dir)], capture_output=True, text=True, check=False
            )
        if proc.returncode != 0:
            raise RuntimeError(f"Failed creating .venv for {app_dir.name}: {(proc.stderr or proc.stdout).strip()[:300]}")
        venv_py = _app_venv_python(app_dir)

    core_dir = (root_dir / "packages" / "toolbox-core").resolve()
    has_core = (core_dir / "pyproject.toml").is_file()

    chk = subprocess.run([str(venv_py), "-c", "import fastapi, uvicorn"], capture_output=True, check=False)
    if chk.returncode != 0:
        _announce()
        install_specs = ["-e", str(core_dir), "-e", "."] if has_core else ["-e", "."]
        cmd = (
            ["uv", "pip", "install", "--quiet", "--python", str(venv_py), *install_specs]
            if has_uv
            else [str(venv_py), "-m", "pip", "install", "--quiet", *install_specs]
        )
        proc = subprocess.run(cmd, cwd=app_dir, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(
                f"Failed installing dependencies for {app_dir.name}: {(proc.stderr or proc.stdout).strip()[:300]}"
            )

    if has_core:
        core_chk = subprocess.run(
            [
                str(venv_py),
                "-c",
                "import pathlib, toolbox_core; print(pathlib.Path(toolbox_core.__file__).resolve())",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        already_editable = core_chk.returncode == 0 and core_chk.stdout.strip().startswith(str(core_dir))
        if not already_editable:
            _announce()
            core_cmd = (
                ["uv", "pip", "install", "--quiet", "--python", str(venv_py), "--no-deps", "-e", str(core_dir)]
                if has_uv
                else [str(venv_py), "-m", "pip", "install", "--quiet", "--no-deps", "-e", str(core_dir)]
            )
            core_proc = subprocess.run(core_cmd, cwd=root_dir, capture_output=True, text=True, check=False)
            if core_proc.returncode != 0:
                raise RuntimeError(
                    f"Failed installing personal-toolbox-core into {app_dir.name} .venv: "
                    f"{(core_proc.stderr or core_proc.stdout).strip()[:300]}"
                )

    if announced:
        print(f"[OK] {app_dir.name} .venv ready.", file=sys.stderr, flush=True)
    return venv_py


def run_dev_server(
    root_dir: Path,
    app_key: str,
    *,
    port: int | None = None,
    ephemeral: bool = True,
    email: str = "dev@example.com",
    sample: str | None = None,
    sample_role: str = "member",
    bootstrap_venv: bool = True,
    dry_run: bool = False,
    runner: Callable[..., Any] | None = None,
    venv_bootstrapper: Callable[[Path, Path], Path] | None = None,
) -> dict[str, Any]:
    """Launch an app locally with dev-bypass auth without touching prod .env or SQLite DB."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    spec = cat.get(app_key)
    app_dir = spec.app_dir(root)
    if not app_dir.is_dir():
        raise FileNotFoundError(f"App directory not found: {app_dir}")

    norm_email = (email or "dev@example.com").strip().lower()
    if "@" not in norm_email:
        raise ValueError(f"Invalid dev bypass email: {email!r}")

    norm_sample: str | None = None
    norm_sample_role = (sample_role or "member").strip().lower() or "member"
    if sample is not None:
        norm_sample = sample.strip().lower() or "default"
        if norm_sample_role not in {"member", "admin"}:
            raise ValueError(f"Invalid sample role: {sample_role!r} (expected 'member' or 'admin')")

    if port is None:
        chosen_port = _pick_free_loopback_port()
    else:
        if not (1 <= int(port) <= 65535):
            raise ValueError(f"Invalid port: {port!r}")
        chosen_port = int(port)

    venv_py = _app_venv_python(app_dir)
    venv_existed = venv_py.is_file()
    has_pyproject = (app_dir / "pyproject.toml").is_file()
    venv_bootstrapped = False
    if not dry_run and bootstrap_venv:
        if venv_bootstrapper is not None:
            venv_py = venv_bootstrapper(app_dir, root)
            venv_bootstrapped = True
        elif runner is None and has_pyproject:
            venv_py = _ensure_dev_app_venv(app_dir, root)
            venv_bootstrapped = not venv_existed

    python_exe = str(venv_py) if venv_py.is_file() else sys.executable
    cmd = [python_exe, "-m", spec.run_module]
    origin = f"http://127.0.0.1:{chosen_port}"

    tmp_dir: Path | None = None
    if ephemeral:
        tmp_dir = Path(tempfile.mkdtemp(prefix=f"toolbox-dev-{spec.key}-"))
        data_dir = tmp_dir / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        db_filename = Path(spec.backup.sqlite_db).name
        db_path = data_dir / db_filename
        activity_path = data_dir / ".last-active"
    else:
        data_dir, db_path = spec.storage_paths(root)
        activity_path = data_dir / ".last-active"

    core_dir = root / "packages" / "toolbox-core"
    child_env = _env_with_pythonpath([app_dir, core_dir])
    env_overrides: dict[str, str] = {
        spec.port_env: str(chosen_port),
        spec.origin_env: origin,
        spec.dev_bypass_env: norm_email,
        "DEV_BYPASS_EMAIL": norm_email,
        "ADMIN_EMAILS": norm_email,
        "ALLOWLIST_FILE": "",
        "WAKE_ORIGIN": "",
        "BASE_DOMAIN": "",
        spec.activity_env: str(activity_path),
        "APP_SECRET_KEY": secrets.token_hex(32),
    }
    if norm_sample is not None:
        env_overrides["TOOLBOX_DEV_SAMPLE_SCENARIO"] = norm_sample
        env_overrides["TOOLBOX_DEV_SAMPLE_ROLE"] = norm_sample_role
    used_ports = {chosen_port}
    extra_ports_out: dict[str, int] = {}
    extra_origins_out: dict[str, str] = {}
    for extra_key in dict.fromkeys(
        [*spec.extra_ports.keys(), *spec.extra_port_envs.keys(), *spec.extra_origin_envs.keys()]
    ):
        ep = _pick_free_loopback_port()
        while ep in used_ports:
            ep = _pick_free_loopback_port()
        used_ports.add(ep)
        extra_origin = f"http://127.0.0.1:{ep}"
        extra_ports_out[extra_key] = ep
        extra_origins_out[extra_key] = extra_origin
        port_env_name = spec.extra_port_envs.get(extra_key, "")
        if port_env_name:
            env_overrides[port_env_name] = str(ep)
        origin_env_name = spec.extra_origin_envs.get(extra_key, "")
        if origin_env_name:
            env_overrides[origin_env_name] = extra_origin
    if ephemeral:
        env_overrides.update(
            {
                "DATA_DIR": str(data_dir),
                f"{spec.env_prefix}_DATA_DIR": str(data_dir),
                "DB_PATH": str(db_path),
                f"{spec.env_prefix}_DB_PATH": str(db_path),
            }
        )
    child_env.update(env_overrides)

    # Secret-free metadata (never expose APP_SECRET_KEY!)
    info: dict[str, Any] = {
        "ok": True,
        "status": "dry_run" if dry_run else "ok",
        "dry_run": dry_run,
        "app": spec.key,
        "name": spec.name,
        "port": chosen_port,
        "url": origin,
        "ephemeral": ephemeral,
        "data_dir": str(data_dir),
        "db_path": str(db_path),
        "email": norm_email,
        "venv_ready": venv_py.is_file(),
        "venv_bootstrapped": venv_bootstrapped,
        "bootstrap_venv": bootstrap_venv,
        "command": cmd,
        "env_keys_set": sorted(env_overrides.keys()),
    }
    if dry_run:
        info["will_bootstrap_venv"] = bool(bootstrap_venv and not venv_existed and has_pyproject)
    if norm_sample is not None:
        info["sample"] = norm_sample
        info["sample_role"] = norm_sample_role
    if extra_ports_out:
        info["extra_ports"] = extra_ports_out
        info["extra_origins"] = extra_origins_out

    if dry_run:
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        return info

    exec_fn = runner or subprocess.run
    try:
        proc = exec_fn(cmd, cwd=str(app_dir), env=child_env, check=False)
        rc = getattr(proc, "returncode", 0)
        info["returncode"] = rc
        if isinstance(rc, int) and rc not in {0, 130, -2}:
            info["ok"] = False
            info["status"] = "error"
    except KeyboardInterrupt:
        info["returncode"] = 0
    finally:
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    return info


# ── Living UI Component Lab Launcher (`./setup.sh ui-lab`) ───────────────────


def _has_desktop_display() -> bool:
    if sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def run_ui_lab(
    root_dir: Path,
    *,
    port: int = 8299,
    open_browser: bool = True,
    dry_run: bool = False,
    app_factory: Callable[[], Any] | None = None,
    uvicorn_runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Launch the live `/_toolbox/lab` Component Showcase via uvicorn on 127.0.0.1."""
    root = root_dir.resolve()
    chosen_port = int(port)
    if not (1 <= chosen_port <= 65535):
        raise ValueError(f"Invalid port: {port!r} (expected 1-65535).")

    core_dir = root / "packages" / "toolbox-core"
    if core_dir.is_dir() and str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))

    factory = app_factory
    if factory is None:
        try:
            from toolbox_core.ui import create_lab_app
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                f"Missing dependency ({exc.name}) for ui-lab. "
                "Install dev dependencies with: uv pip install -e '.[dev]'"
            ) from exc

        factory = create_lab_app

    url = f"http://127.0.0.1:{chosen_port}/_toolbox/lab"
    will_open_browser = bool(open_browser and not dry_run and _has_desktop_display())
    info: dict[str, Any] = {
        "ok": True,
        "status": "dry_run" if dry_run else "ok",
        "dry_run": dry_run,
        "host": "127.0.0.1",
        "port": chosen_port,
        "url": url,
        "open_browser": will_open_browser,
    }
    if dry_run:
        return info

    app = factory()
    timer: threading.Timer | None = None
    if will_open_browser:
        def _open() -> None:
            with contextlib.suppress(Exception):
                webbrowser.open(url)

        timer = threading.Timer(0.6, _open)
        timer.daemon = True
        timer.start()

    try:
        if uvicorn_runner is not None:
            uvicorn_runner(app, host="127.0.0.1", port=chosen_port)
        else:
            try:
                import uvicorn
            except ModuleNotFoundError as exc:
                raise RuntimeError(
                    "uvicorn is not installed in this environment. "
                    "Install dev dependencies with: uv pip install -e '.[dev]'"
                ) from exc

            uvicorn.run(app, host="127.0.0.1", port=chosen_port)
    except KeyboardInterrupt:
        pass
    finally:
        if timer is not None:
            timer.cancel()

    return info


# ── Secret-Safe Wake Portal & Web Push Setup Helpers ─────────────────────────

# NIST P-256 (secp256r1) curve constants (FIPS 186-4) for zero-dependency VAPID keygen fallback
_P256_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_P256_A = _P256_P - 3
_P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_P256_GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
_P256_GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5


def _p256_add(
    p1: tuple[int, int] | None, p2: tuple[int, int] | None
) -> tuple[int, int] | None:
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2:
        if (y1 + y2) % _P256_P == 0:
            return None
        lam = ((3 * x1 * x1 + _P256_A) * pow(2 * y1, -1, _P256_P)) % _P256_P
    else:
        lam = ((y2 - y1) * pow(x2 - x1, -1, _P256_P)) % _P256_P
    x3 = (lam * lam - x1 - x2) % _P256_P
    y3 = (lam * (x1 - x3) - y1) % _P256_P
    return (x3, y3)


def _p256_scalar_mul(k: int, point: tuple[int, int]) -> tuple[int, int]:
    result: tuple[int, int] | None = None
    addend: tuple[int, int] | None = point
    while k:
        if k & 1:
            result = _p256_add(result, addend)
        addend = _p256_add(addend, addend)
        k >>= 1
    assert result is not None
    return result


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def generate_vapid_keypair() -> dict[str, str]:
    """Generate RFC 8292 P-256 VAPID keypair + 32-byte hex PUSH_API_TOKEN (zero external deps required)."""
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        priv = ec.generate_private_key(ec.SECP256R1())
        pub_bytes = priv.public_key().public_bytes(
            encoding=serialization.Encoding.X962,
            format=serialization.PublicFormat.UncompressedPoint,
        )
        priv_bytes = priv.private_numbers().private_value.to_bytes(32, byteorder="big")
    except ImportError:
        d = secrets.randbelow(_P256_N - 1) + 1
        x, y = _p256_scalar_mul(d, (_P256_GX, _P256_GY))
        pub_bytes = b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big")
        priv_bytes = d.to_bytes(32, "big")

    return {
        "VAPID_PUBLIC_KEY": _b64url(pub_bytes),
        "VAPID_PRIVATE_KEY": _b64url(priv_bytes),
        "PUSH_API_TOKEN": secrets.token_hex(32),
    }


def _atomic_write_0600_env(path: Path, updates: dict[str, str], *, header_comment: str) -> Path:
    target = path.expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        if target.parent.name == ".setup":
            os.chmod(target.parent, 0o700)

    out_lines: list[str] = []
    seen: set[str] = set()
    if target.is_file():
        for line in target.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            replaced = False
            if stripped and not stripped.startswith("#") and "=" in stripped:
                k = stripped.split("=", 1)[0].strip()
                if k in updates:
                    out_lines.append(f"{k}={updates[k]}")
                    seen.add(k)
                    replaced = True
            if not replaced:
                out_lines.append(line)
    else:
        out_lines.append(header_comment)

    for k, v in updates.items():
        if k not in seen:
            out_lines.append(f"{k}={v}")

    payload = ("\n".join(out_lines) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        os.write(fd, payload)
        os.fchmod(fd, 0o600)
    except Exception:
        os.close(fd)
        Path(tmp_name).unlink(missing_ok=True)
        raise
    else:
        os.close(fd)
    os.replace(tmp_name, target)
    return target


def _infer_suite_routes(
    root: Path,
    cat: Catalog,
    *,
    deploy_cfg: Mapping[str, str] | None = None,
) -> tuple[str, str, list[str], dict[str, str]]:
    """Infer base_domain, wake_url, configured app keys, and merged APP_ROUTES across all configured apps."""
    configured = discover_configured_apps(root, cat)
    target_apps = configured if configured else list(cat.apps.keys())

    base_domain = str((deploy_cfg or {}).get("cloudflare_zone") or "").strip().lower().strip(".")
    wake_url = str((deploy_cfg or {}).get("wake_url") or "").strip().rstrip("/")

    answers_file = root / ".setup" / "answers.json"
    if answers_file.is_file():
        with contextlib.suppress(OSError, json.JSONDecodeError, TypeError):
            ans = json.loads(answers_file.read_text(encoding="utf-8"))
            if isinstance(ans, dict):
                if not base_domain:
                    base_domain = str(ans.get("base_domain") or "").strip().lower().strip(".")
                if not wake_url:
                    wake_url = str(ans.get("wake_origin") or "").strip().rstrip("/")

    for key in configured:
        spec = cat.get(key)
        env_map = parse_env_file(spec.env_path(root))
        if not base_domain and env_map.get("BASE_DOMAIN", "").strip():
            base_domain = env_map["BASE_DOMAIN"].strip().lower().strip(".")
        if not wake_url and env_map.get("WAKE_ORIGIN", "").strip():
            wake_url = env_map["WAKE_ORIGIN"].strip().rstrip("/")
        if not base_domain:
            origin = env_map.get(spec.origin_env, "").strip()
            if origin.startswith("https://"):
                host = (urlsplit(origin).hostname or "").lower()
                prefix = f"{spec.main_subdomain}."
                if host.startswith(prefix) and "." in host[len(prefix) :]:
                    base_domain = host[len(prefix) :]

    if not base_domain:
        base_domain = "example.com"
    if not wake_url:
        wake_url = f"https://wake.{base_domain}"

    routes: dict[str, str] = {}
    for key in target_apps:
        spec = cat.get(key)
        routes[f"{spec.main_subdomain}.{base_domain}"] = key
    return base_domain, wake_url.rstrip("/") + "/", target_apps, routes


def run_wake_setup(
    root_dir: Path,
    *,
    write_sync_env: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Generate a 0600 wake-sync env file (never printing SYNC_TOKEN) and merged APP_ROUTES commands."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    discovered = discover_deploy_config(root, probe_gce_metadata=False)
    deploy_cfg: dict[str, str] = discovered["config"]
    base_domain, wake_url, apps, app_routes = _infer_suite_routes(root, cat, deploy_cfg=deploy_cfg)
    sync_env_path = (
        write_sync_env.expanduser().resolve()
        if write_sync_env is not None
        else (root / ".setup" / "wake-sync.env").resolve()
    )

    existing = parse_env_file(sync_env_path) if sync_env_path.is_file() else {}
    existing_token = existing.get("SYNC_TOKEN", "").strip()
    reused = is_configured_value(existing_token)
    written = False

    if not dry_run:
        token = existing_token if reused else secrets.token_hex(32)
        _atomic_write_0600_env(
            sync_env_path,
            {
                "WAKE_HUB_URL": wake_url.rstrip("/"),
                "SYNC_TOKEN": token,
            },
            header_comment="# Generated by ./setup.sh wake-setup — keep mode 0600 and never commit!",
        )
        written = True

    routes_json = json.dumps(app_routes, separators=(",", ":"))
    quoted_env = shlex.quote(str(sync_env_path))

    gcp_project = deploy_cfg.get("gcp_project", "")
    cloud_run_service = deploy_cfg.get("cloud_run_service", "")
    cloud_run_region = deploy_cfg.get("cloud_run_region", "")
    sync_token_secret = deploy_cfg.get("sync_token_secret_name") or "wake-hub-sync-token"
    worker_name = deploy_cfg.get("cloudflare_worker_name", "")
    push_kv_id = deploy_cfg.get("push_kv_id", "")

    project_flag = f" --project={shlex.quote(gcp_project)}" if gcp_project else ""
    portal_deploy: str | None = (
        format_portal_deploy_command(
            root,
            gcp_project=gcp_project,
            cloud_run_service=cloud_run_service,
            cloud_run_region=cloud_run_region,
        )
        if (gcp_project and cloud_run_service and cloud_run_region)
        else None
    )

    commands = {
        "gcloud_secret_upload": (
            f"grep '^SYNC_TOKEN=' {quoted_env} | cut -d= -f2- | tr -d '\\n' | "
            f"gcloud secrets versions add {shlex.quote(sync_token_secret)}{project_flag} --data-file=-"
        ),
        "portal_deploy": portal_deploy,
        "host_sync_env_install": (
            'sudo install -d -m 0750 -g "$(id -gn)" /etc/wake-hub && '
            f'sudo install -m 0640 -g "$(id -gn)" {quoted_env} /etc/wake-hub/sync.env'
        ),
        "worker_deploy": format_worker_deploy_command(
            root,
            cloudflare_zone=base_domain,
            wake_url=wake_url,
            app_routes_json=routes_json,
            worker_name=worker_name,
            push_kv_id=push_kv_id,
            share_host=deploy_cfg.get("share_host", ""),
            share_kv_id=deploy_cfg.get("share_kv_id", ""),
        ),
    }

    return {
        "ok": True,
        "status": "dry_run" if dry_run else "ok",
        "dry_run": dry_run,
        "base_domain": base_domain,
        "wake_url": wake_url,
        "apps": apps,
        "app_routes": app_routes,
        "app_routes_json": routes_json,
        "sync_env_path": str(sync_env_path),
        "sync_token_written": written,
        "sync_token_reused": reused,
        "deploy_config": deploy_cfg,
        "missing_for_portal_deploy": discovered["missing_for_portal_deploy"],
        "missing_for_worker_deploy": discovered["missing_for_worker_deploy"],
        "commands": commands,
    }


def run_push_setup(
    root_dir: Path,
    *,
    write_env: Path | None = None,
    app_key: str | None = None,
    all_apps: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Generate RFC 8292 VAPID keys + PUSH_API_TOKEN into a 0600 file (never printing private secrets)."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    push_capable_specs = [
        s for s in cat.apps.values() if "PUSH_API_TOKEN" in s.optional_secrets
    ]
    norm_app_key = (app_key or "").strip().lower()
    if all_apps or not norm_app_key or norm_app_key == "all":
        if push_capable_specs:
            target_specs: list[AppSpec] = push_capable_specs
        elif "health" in cat.apps:
            target_specs = [cat.get("health")]
        else:
            target_specs = list(cat.apps.values())[:1]
    else:
        target_specs = [cat.get(norm_app_key)]

    if not target_specs:
        raise ValueError("No apps available in catalog for push setup.")

    primary_spec = target_specs[0]
    discovered = discover_deploy_config(root, probe_gce_metadata=False)
    deploy_cfg: dict[str, str] = discovered["config"]
    base_domain, wake_url, apps, app_routes = _infer_suite_routes(root, cat, deploy_cfg=deploy_cfg)
    env_path = (
        write_env.expanduser().resolve()
        if write_env is not None
        else (root / ".setup" / "push-secrets.env").resolve()
    )

    existing = parse_env_file(env_path) if env_path.is_file() else {}
    reused = all(
        is_configured_value(existing.get(k))
        for k in ("VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "PUSH_API_TOKEN")
    )

    vapid_public_key = existing.get("VAPID_PUBLIC_KEY", "").strip() if reused else ""
    written = False
    if not dry_run:
        creds = (
            {
                "VAPID_PUBLIC_KEY": existing["VAPID_PUBLIC_KEY"].strip(),
                "VAPID_PRIVATE_KEY": existing["VAPID_PRIVATE_KEY"].strip(),
                "PUSH_API_TOKEN": existing["PUSH_API_TOKEN"].strip(),
            }
            if reused
            else generate_vapid_keypair()
        )
        vapid_public_key = creds["VAPID_PUBLIC_KEY"]
        _atomic_write_0600_env(
            env_path,
            creds,
            header_comment="# Generated by ./setup.sh push-setup — keep mode 0600 and never commit!",
        )
        written = True

    routes_json = json.dumps(app_routes, separators=(",", ":"))
    quoted_env = shlex.quote(str(env_path))

    explicit_worker_name = deploy_cfg.get("cloudflare_worker_name", "")
    effective_worker_name = explicit_worker_name or "wake-hub-router"
    quoted_worker = shlex.quote(effective_worker_name)
    push_kv_id = deploy_cfg.get("push_kv_id", "")
    vapid_subject = (
        deploy_cfg.get("vapid_subject")
        or (
            f"https://{primary_spec.main_subdomain}.{base_domain}"
            if base_domain != "example.com"
            else "mailto:admin@example.com"
        )
    )

    def _format_app_env_hint(spec: AppSpec) -> str:
        origin_url = f"https://{spec.main_subdomain}.{base_domain}"
        return (
            f"Copy VAPID_PUBLIC_KEY and PUSH_API_TOKEN from {env_path} into {spec.env_path(root)}. "
            f"PUSH_WORKER_URL is optional and defaults to {spec.origin_env} ({origin_url}) "
            "to match the Worker's host-scoped app_key guard."
        )

    app_env_hints = {spec.key: _format_app_env_hint(spec) for spec in target_specs}
    if len(target_specs) == 1:
        app_env_hint = app_env_hints[primary_spec.key]
    else:
        targets_summary = ", ".join(f"{spec.key} ({spec.env_path(root)})" for spec in target_specs)
        app_env_hint = (
            f"Copy VAPID_PUBLIC_KEY and PUSH_API_TOKEN from {env_path} into each push-enabled app's .env: "
            f"{targets_summary}. PUSH_WORKER_URL is optional and defaults to each app's own ORIGIN "
            f"(https://<subdomain>.{base_domain}) to match the Worker's host-scoped app_key guard."
        )

    commands = {
        "worker_secrets_update": [
            f"grep '^PUSH_API_TOKEN=' {quoted_env} | cut -d= -f2- | tr -d '\\n' | "
            f"npx cf workers secrets update PUSH_API_TOKEN --worker {quoted_worker} --type secret_text",
            f"grep '^VAPID_PUBLIC_KEY=' {quoted_env} | cut -d= -f2- | tr -d '\\n' | "
            f"npx cf workers secrets update VAPID_PUBLIC_KEY --worker {quoted_worker} --type secret_text",
            f"grep '^VAPID_PRIVATE_KEY=' {quoted_env} | cut -d= -f2- | tr -d '\\n' | "
            f"npx cf workers secrets update VAPID_PRIVATE_KEY --worker {quoted_worker} --type secret_text",
            f"printf '%s' {shlex.quote(vapid_subject)} | "
            f"npx cf workers secrets update VAPID_SUBJECT --worker {quoted_worker} --type secret_text",
        ],
        "worker_deploy": format_worker_deploy_command(
            root,
            cloudflare_zone=base_domain,
            wake_url=wake_url,
            app_routes_json=routes_json,
            worker_name=explicit_worker_name,
            push_kv_id=push_kv_id,
            share_host=deploy_cfg.get("share_host", ""),
            share_kv_id=deploy_cfg.get("share_kv_id", ""),
        ),
        "app_env_hint": app_env_hint,
        "app_env_hints": app_env_hints,
    }

    return {
        "ok": True,
        "status": "dry_run" if dry_run else "ok",
        "dry_run": dry_run,
        "app": primary_spec.key if len(target_specs) == 1 else "all",
        "push_apps": [spec.key for spec in target_specs],
        "base_domain": base_domain,
        "wake_url": wake_url,
        "apps": apps,
        "app_routes": app_routes,
        "app_routes_json": routes_json,
        "env_path": str(env_path),
        "vapid_public_key": vapid_public_key,
        "secrets_written": written,
        "secrets_reused": reused,
        "deploy_config": deploy_cfg,
        "missing_for_worker_deploy": discovered["missing_for_worker_deploy"],
        "commands": commands,
    }


def run_share_setup(
    root_dir: Path,
    *,
    write_env: Path | None = None,
    app_key: str | None = None,
    all_apps: bool = False,
    share_host: str | None = None,
    apply_apps: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Generate a 32-byte hex SHARE_API_TOKEN into a 0600 file and emit Worker/app share setup commands."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    share_capable_specs = [
        s for s in cat.apps.values() if "SHARE_API_TOKEN" in s.optional_secrets
    ]
    norm_app_key = (app_key or "").strip().lower()
    if all_apps or not norm_app_key or norm_app_key == "all":
        if share_capable_specs:
            target_specs: list[AppSpec] = share_capable_specs
        else:
            target_specs = [cat.get(k) for k in ("picks", "radar") if k in cat.apps]
    else:
        keys = [k.strip().lower() for k in norm_app_key.split(",") if k.strip()]
        target_specs = [cat.get(k) for k in keys]

    if not target_specs:
        raise ValueError("No apps available in catalog for share setup.")

    discovered = discover_deploy_config(root, probe_gce_metadata=False)
    deploy_cfg: dict[str, str] = discovered["config"]
    base_domain, wake_url, apps, app_routes = _infer_suite_routes(root, cat, deploy_cfg=deploy_cfg)

    resolved_host = (
        (share_host or "").strip().lower().strip(".")
        or deploy_cfg.get("share_host", "").strip().lower().strip(".")
        or f"public.{base_domain}"
    )
    public_origin = f"https://{resolved_host}"
    default_host = f"public.{base_domain}"

    env_path = (
        write_env.expanduser().resolve()
        if write_env is not None
        else (root / ".setup" / "share-secrets.env").resolve()
    )

    existing = parse_env_file(env_path) if env_path.is_file() else {}
    existing_token = existing.get("SHARE_API_TOKEN", "").strip()
    reused = is_configured_value(existing_token)
    written = False
    applied_apps: list[str] = []
    skipped_apps: list[str] = []

    token = existing_token if reused else secrets.token_hex(32)
    if not dry_run:
        _atomic_write_0600_env(
            env_path,
            {
                "SHARE_API_TOKEN": token,
                "SHARE_PUBLIC_ORIGIN": public_origin,
                "SHARE_WORKER_URL": public_origin,
            },
            header_comment="# Generated by ./setup.sh share-setup — keep mode 0600 and never commit!",
        )
        written = True
        if apply_apps:
            for spec in target_specs:
                app_env = spec.env_path(root)
                if not app_env.is_file():
                    skipped_apps.append(spec.key)
                    continue
                updates = {"SHARE_API_TOKEN": token}
                if resolved_host != default_host:
                    updates["SHARE_PUBLIC_ORIGIN"] = public_origin
                    updates["SHARE_WORKER_URL"] = public_origin
                _atomic_write_0600_env(
                    app_env,
                    updates,
                    header_comment=f"# {spec.key} environment — mode 0600, never commit!",
                )
                applied_apps.append(spec.key)

    routes_json = json.dumps(app_routes, separators=(",", ":"))
    quoted_env = shlex.quote(str(env_path))
    explicit_worker_name = deploy_cfg.get("cloudflare_worker_name", "")
    effective_worker_name = explicit_worker_name or "wake-hub-router"
    quoted_worker = shlex.quote(effective_worker_name)
    push_kv_id = deploy_cfg.get("push_kv_id", "")
    share_kv_id = deploy_cfg.get("share_kv_id", "")

    def _format_app_env_hint(spec: AppSpec) -> str:
        extra = (
            f" (and SHARE_PUBLIC_ORIGIN={public_origin})"
            if resolved_host != default_host
            else f" (SHARE_PUBLIC_ORIGIN defaults automatically to {public_origin})"
        )
        return f"Copy SHARE_API_TOKEN from {env_path} into {spec.env_path(root)}{extra}."

    app_env_hints = {spec.key: _format_app_env_hint(spec) for spec in target_specs}
    targets_summary = ", ".join(f"{spec.key} ({spec.env_path(root)})" for spec in target_specs)
    app_env_hint = (
        app_env_hints[target_specs[0].key]
        if len(target_specs) == 1
        else (
            f"Copy SHARE_API_TOKEN from {env_path} into each share-enabled app's .env "
            f"(or pass --apply-apps): {targets_summary}."
        )
    )

    dns_name = resolved_host.split(".", 1)[0] if "." in resolved_host else "public"
    commands = {
        "cloudflare_dns_note": (
            f"In Cloudflare DNS for {base_domain}, add a proxied placeholder record: "
            f"Type=AAAA, Name={dns_name}, Content=100::, Proxy=Proxied (orange cloud)."
        ),
        "deploy_set_share_host": (
            f"./setup.sh deploy set --share-host {shlex.quote(resolved_host)} --json"
        ),
        "worker_secret_update": (
            f"grep '^SHARE_API_TOKEN=' {quoted_env} | cut -d= -f2- | tr -d '\\n' | "
            f"npx cf workers secrets update SHARE_API_TOKEN --worker {quoted_worker} --type secret_text"
        ),
        "worker_deploy": format_worker_deploy_command(
            root,
            cloudflare_zone=base_domain,
            wake_url=wake_url,
            app_routes_json=routes_json,
            worker_name=explicit_worker_name,
            push_kv_id=push_kv_id,
            share_host=resolved_host,
            share_kv_id=share_kv_id,
        ),
        "app_env_hint": app_env_hint,
        "app_env_hints": app_env_hints,
    }

    return {
        "ok": True,
        "status": "dry_run" if dry_run else "ok",
        "dry_run": dry_run,
        "app": target_specs[0].key if len(target_specs) == 1 else "all",
        "share_apps": [spec.key for spec in target_specs],
        "applied_apps": applied_apps,
        "skipped_apps": skipped_apps,
        "base_domain": base_domain,
        "share_host": resolved_host,
        "public_origin": public_origin,
        "wake_url": wake_url,
        "apps": apps,
        "app_routes": app_routes,
        "app_routes_json": routes_json,
        "env_path": str(env_path),
        "secrets_written": written,
        "secrets_reused": reused,
        "deploy_config": deploy_cfg,
        "missing_for_worker_deploy": discovered["missing_for_worker_deploy"],
        "commands": commands,
    }
