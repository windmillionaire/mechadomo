"""Machine-readable catalog loader and live status inspector for Personal Toolbox."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests
from dotenv import dotenv_values

from suite.envfile import parse_env_file

APP_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_MERGEABLE_SUBDICTS = frozenset(
    {
        "ports",
        "subdomains",
        "accent",
        "backup",
        "extra_origin_envs",
        "extra_port_envs",
        "extra_subdomain_paths",
    }
)
_SUBDOMAIN_PATH_RE = re.compile(r"^/[a-zA-Z0-9][a-zA-Z0-9/_-]{0,63}$")


@dataclass(frozen=True)
class SandboxSpec:
    image: str
    image_aliases: tuple[str, ...]
    network: str
    dockerfile: str
    firewall_script: str


@dataclass(frozen=True)
class BridgeProvides:
    name: str
    token_env: str
    url_template: str


@dataclass(frozen=True)
class BridgeConsumes:
    from_app: str
    url_env: str
    token_env: str


@dataclass(frozen=True)
class BackupSpec:
    sqlite_db: str
    include_globs: tuple[str, ...] = ()
    exclude_globs: tuple[str, ...] = ()


@dataclass(frozen=True)
class AppSpec:
    key: str
    name: str
    tagline: str
    category: str
    path: str
    group: str
    accent_name: str
    accent_light: str
    accent_dark: str
    main_port: int
    extra_ports: dict[str, int]
    main_subdomain: str
    extra_subdomains: dict[str, str]
    env_prefix: str
    origin_env: str
    extra_origin_envs: dict[str, str]
    port_env: str
    run_module: str
    service_name: str
    runtime_dir: str
    activity_env: str
    dev_bypass_env: str
    agent_image_env: str
    sandbox_network_env: str
    secrets_needed: tuple[str, ...]
    optional_secrets: tuple[str, ...]
    backup: BackupSpec
    customization_hooks: tuple[str, ...]
    provides_bridge: BridgeProvides | None = None
    consumes_bridge: BridgeConsumes | None = None
    consumes_bridges: tuple[BridgeConsumes, ...] = ()
    extra_port_envs: dict[str, str] = field(default_factory=dict)
    extra_subdomain_paths: dict[str, str] = field(default_factory=dict)
    optional_envs: tuple[str, ...] = ()

    @property
    def ports(self) -> dict[str, int]:
        return {"main": self.main_port, **self.extra_ports}

    def all_consumed_bridges(self) -> tuple[BridgeConsumes, ...]:
        seen: set[str] = set()
        out: list[BridgeConsumes] = []
        for b in ([self.consumes_bridge] if self.consumes_bridge else []) + list(self.consumes_bridges):
            if b.from_app not in seen:
                seen.add(b.from_app)
                out.append(b)
        return tuple(out)

    def app_dir(self, root: Path) -> Path:
        return (root / self.path).resolve()

    def env_path(self, root: Path) -> Path:
        return self.app_dir(root) / ".env"

    def storage_paths(self, root: Path) -> tuple[Path, Path]:
        """Resolve paths as the app would with its own working directory and .env."""
        app = self.app_dir(root)
        env = {**dotenv_values(self.env_path(root)), **os.environ}
        # Both tracked and local scaffolds use generic overrides. The original
        # eight apps only read their own prefixed data directory.
        prefixed_only = self.key in {
            "study", "travel", "portfolio", "spending", "health", "focus", "language", "giving"
        }
        data = env.get(f"{self.env_prefix}_DATA_DIR")
        if not prefixed_only:
            data = data or env.get("DATA_DIR")
        data_dir = (app / Path(data or "data").expanduser()).resolve()
        if not prefixed_only and self.key not in {"learn", "schedule", "decisions"}:
            override = env.get(f"{self.env_prefix}_DB_PATH") or env.get("DB_PATH")
            if override:
                return data_dir, (app / Path(override).expanduser()).resolve()
        db = Path(self.backup.sqlite_db)
        if db.is_relative_to("data"):
            return data_dir, data_dir / db.relative_to("data")
        return data_dir, app / db

    def db_path(self, root: Path) -> Path:
        return self.storage_paths(root)[1]

    def local_origin(self) -> str:
        return f"http://127.0.0.1:{self.main_port}"

    def domain_origin(self, base_domain: str) -> str:
        return f"https://{self.main_subdomain}.{base_domain}"

    def extra_local_origins(self) -> dict[str, str]:
        return {k: f"http://127.0.0.1:{port}" for k, port in self.extra_ports.items()}

    def extra_domain_origins(self, base_domain: str) -> dict[str, str]:
        return {k: f"https://{sub}.{base_domain}" for k, sub in self.extra_subdomains.items()}

    def all_ports(self) -> list[int]:
        return [self.main_port, *self.extra_ports.values()]


@dataclass(frozen=True)
class Catalog:
    schema_version: int
    suite_name: str
    repo_url: str
    sandbox: SandboxSpec
    apps: dict[str, AppSpec] = field(default_factory=dict)

    def get(self, key: str) -> AppSpec:
        norm = key.strip().lower()
        if norm not in self.apps:
            raise KeyError(f"Unknown Toolbox app key: {key!r}. Valid keys: {', '.join(self.apps)}")
        return self.apps[norm]


def _merge_app_entry(base_entry: dict[str, Any], overlay_entry: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base_entry)
    # If an overlay replaces bridge consumption using singular or plural form alone,
    # drop the inherited alternate key so stale bridges are not silently retained.
    if "consumes_bridges" in overlay_entry and "consumes_bridge" not in overlay_entry:
        merged.pop("consumes_bridge", None)
    elif "consumes_bridge" in overlay_entry and "consumes_bridges" not in overlay_entry:
        merged.pop("consumes_bridges", None)

    for field_name, val in overlay_entry.items():
        if (
            field_name in _MERGEABLE_SUBDICTS
            and isinstance(merged.get(field_name), dict)
            and isinstance(val, dict)
        ):
            merged[field_name] = {**merged[field_name], **val}
        else:
            merged[field_name] = val
    return merged


def _merge_local_catalog(base_raw: dict[str, Any], local_path: Path) -> dict[str, Any]:
    if not local_path.is_file():
        return base_raw
    local_raw = json.loads(local_path.read_text(encoding="utf-8"))
    if not isinstance(local_raw, dict):
        raise TypeError("catalog.local.json must be a JSON object.")

    merged = dict(base_raw)
    if "suite_name" in local_raw and local_raw["suite_name"] is not None:
        merged["suite_name"] = local_raw["suite_name"]
    if "repo_url" in local_raw and local_raw["repo_url"] is not None:
        merged["repo_url"] = local_raw["repo_url"]
    if "sandbox" in local_raw and local_raw["sandbox"] is not None:
        if not isinstance(local_raw["sandbox"], dict):
            raise TypeError("catalog.local.json 'sandbox' must be a JSON object.")
        merged["sandbox"] = {**(base_raw.get("sandbox") or {}), **local_raw["sandbox"]}

    local_apps = local_raw.get("apps")
    if local_apps is not None:
        if not isinstance(local_apps, dict):
            raise TypeError("catalog.local.json 'apps' must be a JSON object mapping app keys to definitions.")
        merged_apps: dict[str, Any] = {k: dict(v) for k, v in base_raw["apps"].items()}
        for key, overlay_entry in local_apps.items():
            if not isinstance(overlay_entry, dict):
                raise TypeError(f"catalog.local.json app entry {key!r} must be a JSON object.")
            if key in merged_apps:
                merged_apps[key] = _merge_app_entry(merged_apps[key], overlay_entry)
            else:
                merged_apps[key] = dict(overlay_entry)
        merged["apps"] = merged_apps

    return merged


def _parse_port_int(raw: Any, *, context: str) -> int:
    try:
        port = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid port in {context}: {raw!r}") from exc
    if not (1 <= port <= 65535):
        raise ValueError(f"Port out of range (1-65535) in {context}: {port}")
    return port


def load_catalog(root_dir: Path | None = None) -> Catalog:
    """Load and validate root catalog.json merged with optional catalog.local.json overlay."""
    root = (root_dir or Path(__file__).resolve().parents[1]).resolve()
    cat_path = root / "catalog.json"
    if not cat_path.is_file():
        raise FileNotFoundError(f"Catalog file not found: {cat_path}")
    raw = json.loads(cat_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("apps"), dict):
        raise TypeError("catalog.json must be a JSON object with an 'apps' mapping.")

    raw = _merge_local_catalog(raw, root / "catalog.local.json")

    sb_raw = raw.get("sandbox") or {}
    sandbox = SandboxSpec(
        image=str(sb_raw.get("image") or "study-agent:latest"),
        image_aliases=tuple(str(x) for x in sb_raw.get("image_aliases", [])),
        network=str(sb_raw.get("network") or "study_sandbox_net"),
        dockerfile=str(sb_raw.get("dockerfile") or "docker/agent.Dockerfile"),
        firewall_script=str(sb_raw.get("firewall_script") or "host/setup-firewall.sh"),
    )

    apps: dict[str, AppSpec] = {}
    used_ports: dict[int, str] = {}
    used_main_subdomains: dict[str, str] = {}
    used_extra_subdomain_routes: dict[tuple[str, str], str] = {}
    used_extra_subdomains_any: dict[str, str] = {}
    used_service_names: dict[str, str] = {}
    used_runtime_dirs: dict[str, str] = {}
    used_env_prefixes: dict[str, str] = {}

    for key, entry in raw["apps"].items():
        if not APP_KEY_RE.match(key):
            raise ValueError(f"Invalid app key in catalog.json: {key!r}")
        ports_raw = entry["ports"]
        main_port = _parse_port_int(ports_raw["main"], context=f"{key}.ports.main")
        extra_ports = {
            str(k): _parse_port_int(v, context=f"{key}.ports.{k}")
            for k, v in ports_raw.items()
            if k != "main"
        }
        for port in [main_port, *extra_ports.values()]:
            if port in used_ports:
                raise ValueError(f"Duplicate port {port} between {used_ports[port]} and {key}")
            used_ports[port] = key

        subs_raw = entry["subdomains"]
        main_sub = str(subs_raw["main"]).strip().lower()
        extra_subs = {str(k): str(v).strip().lower() for k, v in subs_raw.items() if k != "main"}
        extra_sub_paths: dict[str, str] = {}
        for pk, pv in (entry.get("extra_subdomain_paths") or {}).items():
            raw_path = str(pv or "").strip()
            if not raw_path:
                continue
            norm_path = "/" + raw_path.strip("/")
            if not _SUBDOMAIN_PATH_RE.match(norm_path):
                raise ValueError(
                    f"Invalid extra_subdomain_paths entry for {key}.{pk}: {raw_path!r}"
                )
            extra_sub_paths[str(pk)] = norm_path

        if main_sub in used_main_subdomains:
            raise ValueError(
                f"Duplicate subdomain {main_sub!r} between {used_main_subdomains[main_sub]} and {key}"
            )
        if main_sub in used_extra_subdomains_any:
            raise ValueError(
                f"Duplicate subdomain {main_sub!r} between {used_extra_subdomains_any[main_sub]} and {key}"
            )
        used_main_subdomains[main_sub] = key

        for extra_key, sub in extra_subs.items():
            if sub in used_main_subdomains:
                raise ValueError(
                    f"Duplicate subdomain {sub!r} between {used_main_subdomains[sub]} and {key}"
                )
            path_prefix = extra_sub_paths.get(extra_key, "")
            route_key = (sub, path_prefix)
            if route_key in used_extra_subdomain_routes:
                raise ValueError(
                    f"Duplicate subdomain {sub!r} between {used_extra_subdomain_routes[route_key]} and {key}"
                )
            used_extra_subdomain_routes[route_key] = key
            used_extra_subdomains_any.setdefault(sub, key)

        service_name = str(entry["service_name"]).strip()
        if not service_name:
            raise ValueError(f"App {key!r} must define a non-empty service_name")
        svc_norm = service_name.lower()
        if svc_norm in used_service_names:
            raise ValueError(
                f"Duplicate service_name {service_name!r} between {used_service_names[svc_norm]} and {key}"
            )
        used_service_names[svc_norm] = key

        runtime_dir = str(entry.get("runtime_dir") or service_name).strip()
        if not runtime_dir:
            raise ValueError(f"App {key!r} must define a non-empty runtime_dir")
        rt_norm = runtime_dir.lower()
        if rt_norm in used_runtime_dirs:
            raise ValueError(
                f"Duplicate runtime_dir {runtime_dir!r} between {used_runtime_dirs[rt_norm]} and {key}"
            )
        used_runtime_dirs[rt_norm] = key

        env_prefix = str(entry["env_prefix"]).strip()
        if not env_prefix:
            raise ValueError(f"App {key!r} must define a non-empty env_prefix")
        pfx_norm = env_prefix.upper()
        if pfx_norm in used_env_prefixes:
            raise ValueError(
                f"Duplicate env_prefix {env_prefix!r} between {used_env_prefixes[pfx_norm]} and {key}"
            )
        used_env_prefixes[pfx_norm] = key

        accent = entry.get("accent") or {}
        bkp = entry.get("backup") or {}
        prov_raw = entry.get("provides_bridge")
        cons_raw = entry.get("consumes_bridge")
        cons_list_raw = entry.get("consumes_bridges") or []

        parsed_singular = (
            BridgeConsumes(
                from_app=str(cons_raw["from_app"]),
                url_env=str(cons_raw["url_env"]),
                token_env=str(cons_raw["token_env"]),
            )
            if isinstance(cons_raw, dict)
            else None
        )
        parsed_list = [
            BridgeConsumes(
                from_app=str(b["from_app"]),
                url_env=str(b["url_env"]),
                token_env=str(b["token_env"]),
            )
            for b in cons_list_raw
            if isinstance(b, dict)
        ]
        merged_consumed: list[BridgeConsumes] = []
        seen_from: set[str] = set()
        for bridge in ([parsed_singular] if parsed_singular else []) + parsed_list:
            if bridge.from_app not in seen_from:
                seen_from.add(bridge.from_app)
                merged_consumed.append(bridge)

        apps[key] = AppSpec(
            key=key,
            name=str(entry["name"]),
            tagline=str(entry["tagline"]),
            category=str(entry.get("category") or "general"),
            path=str(entry["path"]),
            group=str(entry.get("group") or "advisor"),
            accent_name=str(accent.get("name") or ""),
            accent_light=str(accent.get("light") or ""),
            accent_dark=str(accent.get("dark") or ""),
            main_port=main_port,
            extra_ports=extra_ports,
            main_subdomain=main_sub,
            extra_subdomains=extra_subs,
            env_prefix=env_prefix,
            origin_env=str(entry["origin_env"]),
            extra_origin_envs={
                str(k): str(v) for k, v in (entry.get("extra_origin_envs") or {}).items()
            },
            port_env=str(entry.get("port_env") or f"{env_prefix}_PORT"),
            run_module=str(entry.get("run_module") or "app.run_server"),
            service_name=service_name,
            runtime_dir=runtime_dir,
            activity_env=str(entry["activity_env"]),
            dev_bypass_env=str(entry["dev_bypass_env"]),
            agent_image_env=str(entry["agent_image_env"]),
            sandbox_network_env=str(entry["sandbox_network_env"]),
            secrets_needed=tuple(str(x) for x in entry.get("secrets_needed", [])),
            optional_secrets=tuple(str(x) for x in entry.get("optional_secrets", [])),
            backup=BackupSpec(
                sqlite_db=str(bkp["sqlite_db"]),
                include_globs=tuple(str(x) for x in bkp.get("include_globs", [])),
                exclude_globs=tuple(str(x) for x in bkp.get("exclude_globs", [])),
            ),
            customization_hooks=tuple(str(x) for x in entry.get("customization_hooks", [])),
            provides_bridge=(
                BridgeProvides(
                    name=str(prov_raw["name"]),
                    token_env=str(prov_raw["token_env"]),
                    url_template=str(prov_raw["url_template"]),
                )
                if isinstance(prov_raw, dict)
                else None
            ),
            consumes_bridge=(
                parsed_singular
                if parsed_singular is not None
                else (merged_consumed[0] if len(merged_consumed) == 1 else None)
            ),
            consumes_bridges=tuple(merged_consumed),
            extra_port_envs={
                str(k): str(v) for k, v in (entry.get("extra_port_envs") or {}).items()
            },
            extra_subdomain_paths=extra_sub_paths,
            optional_envs=tuple(str(x) for x in entry.get("optional_envs", [])),
        )

    for key, app in apps.items():
        for b in app.all_consumed_bridges():
            if b.from_app not in apps:
                raise ValueError(
                    f"App {key!r} consumes bridge from unknown app {b.from_app!r}"
                )
            if apps[b.from_app].provides_bridge is None:
                raise ValueError(
                    f"App {key!r} consumes bridge from {b.from_app!r}, which does not define provides_bridge"
                )

    return Catalog(
        schema_version=int(raw.get("schema_version") or 1),
        suite_name=str(raw.get("suite_name") or "Personal Toolbox"),
        repo_url=str(raw.get("repo_url") or ""),
        sandbox=sandbox,
        apps=apps,
    )


def _parse_env_port(raw: str | None, fallback: int) -> int:
    text = (raw or "").strip()
    if not text:
        return fallback
    try:
        port = int(text)
    except ValueError:
        return fallback
    if 1 <= port <= 65535:
        return port
    return fallback


def get_effective_ports(spec: AppSpec, root_dir: Path) -> dict[str, int]:
    """Return effective ports for ``spec``, overriding defaults from the app's ``.env`` when present."""
    root = root_dir.resolve()
    ports = dict(spec.ports)
    env_map = parse_env_file(spec.env_path(root))
    if not env_map:
        return ports

    ports["main"] = _parse_env_port(env_map.get(spec.port_env), spec.main_port)
    for extra_key, extra_env in spec.extra_port_envs.items():
        if extra_key in ports:
            ports[extra_key] = _parse_env_port(env_map.get(extra_env), ports[extra_key])
        else:
            raw_val = (env_map.get(extra_env) or "").strip()
            if raw_val:
                try:
                    parsed = int(raw_val)
                except ValueError:
                    continue
                if 1 <= parsed <= 65535:
                    ports[extra_key] = parsed
    return ports


def catalog_optional_secrets(
    catalog: Catalog,
    app_keys: Sequence[str] | None = None,
) -> list[str]:
    """Return deduplicated optional secret env keys supported by the selected apps."""
    keys = list(app_keys) if app_keys is not None else list(catalog.apps.keys())
    seen: set[str] = set()
    out: list[str] = []
    for key in keys:
        spec = catalog.get(key)
        for secret_key in spec.optional_secrets:
            norm = secret_key.strip()
            if norm and norm not in seen:
                seen.add(norm)
                out.append(norm)
    return out


def catalog_optional_secret_apps(
    catalog: Catalog,
    app_keys: Sequence[str] | None = None,
) -> dict[str, list[str]]:
    """Map each optional secret env key to the selected app keys that declare it."""
    keys = list(app_keys) if app_keys is not None else list(catalog.apps.keys())
    mapping: dict[str, list[str]] = {}
    for key in keys:
        spec = catalog.get(key)
        for secret_key in spec.optional_secrets:
            norm = secret_key.strip()
            if not norm:
                continue
            bucket = mapping.setdefault(norm, [])
            if spec.key not in bucket:
                bucket.append(spec.key)
    return mapping


def discover_configured_apps(root_dir: Path, catalog: Catalog | None = None) -> list[str]:
    """Return app keys that currently have a configured .env or SQLite DB on disk."""
    root = root_dir.resolve()
    cat = catalog or load_catalog(root)
    found: list[str] = []
    for key, spec in cat.apps.items():
        app_dir = spec.app_dir(root)
        if not app_dir.is_dir():
            continue
        if spec.env_path(root).is_file() or spec.db_path(root).is_file():
            found.append(key)
    return found


def probe_local_healthz(port: int, *, timeout: float = 1.0) -> bool:
    try:
        resp = requests.get(f"http://127.0.0.1:{port}/healthz", timeout=timeout)
        if resp.status_code == 200:
            data = resp.json()
            return bool(isinstance(data, dict) and data.get("ok"))
    except (requests.RequestException, ValueError):
        return False
    return False


def build_catalog_report(root_dir: Path, *, check_runtime: bool = False) -> dict[str, Any]:
    """Return a structured, secret-free catalog listing for humans and AI assistants."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    items: list[dict[str, Any]] = []
    for key, spec in cat.apps.items():
        app_dir = spec.app_dir(root)
        env_exists = spec.env_path(root).is_file()
        venv_exists = (app_dir / ".venv" / "bin" / "python").is_file()
        db_exists = spec.db_path(root).is_file()
        effective_ports = get_effective_ports(spec, root)
        entry: dict[str, Any] = {
            "key": key,
            "name": spec.name,
            "tagline": spec.tagline,
            "category": spec.category,
            "path": spec.path,
            "ports": effective_ports,
            "subdomains": {"main": spec.main_subdomain, **spec.extra_subdomains},
            "accent": spec.accent_name,
            "present": app_dir.is_dir(),
            "configured": env_exists,
            "venv_ready": venv_exists,
            "has_data": db_exists,
            "customization_hooks": list(spec.customization_hooks),
        }
        if spec.extra_subdomain_paths:
            entry["extra_subdomain_paths"] = dict(spec.extra_subdomain_paths)
        consumed = spec.all_consumed_bridges()
        if consumed:
            entry["optional_bridges_from"] = [b.from_app for b in consumed]
        if spec.optional_secrets:
            entry["optional_secrets"] = list(spec.optional_secrets)
        if spec.optional_envs:
            entry["optional_envs"] = list(spec.optional_envs)
        if check_runtime:
            entry["healthy"] = all(probe_local_healthz(p) for p in effective_ports.values())
        items.append(entry)

    return {
        "status": "ok",
        "suite_name": cat.suite_name,
        "repo_url": cat.repo_url,
        "apps": items,
        "optional_modules": [
            {
                "key": "cloudflare_tunnel",
                "name": "Cloudflare Tunnel HTTPS",
                "summary": "Free outbound HTTPS tunnel for custom domains with zero open inbound ports.",
            },
            {
                "key": "wake_portal",
                "name": "Wake Portal & Worker (Optional GCE Sleep/Wake)",
                "summary": "Cloud Run chooser/allowlist admin + Cloudflare Worker 530 redirect + 45-min idle auto-shutdown.",
            },
            {
                "key": "backups",
                "name": "Automated WAL-Safe Backups",
                "summary": "Online SQLite snapshots + persistent uploads + Toolbox config/git overlay to GCS, rclone, rsync, or local (optional age encryption).",
            },
        ],
    }


catalog_summary = build_catalog_report
