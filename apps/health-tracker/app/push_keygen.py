"""Generate RFC 8292 P-256 VAPID keys and a shared PUSH_API_TOKEN locally.

Usage (preferred — writes a 0600 file and prints ONLY the public key):
    apps/health-tracker/.venv/bin/python -m app.push_keygen --write-env /path/to/push-secrets.env

To print secrets directly in a private local terminal (never paste into chat):
    apps/health-tracker/.venv/bin/python -m app.push_keygen --print-secrets
"""

from __future__ import annotations

import argparse
import base64
import os
import secrets
import sys
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

_SECRET_KEYS = ("VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "PUSH_API_TOKEN")


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def generate_push_credentials() -> dict[str, str]:
    """Generate an uncompressed P-256 VAPID keypair and a 32-byte hex PUSH_API_TOKEN."""
    priv = ec.generate_private_key(ec.SECP256R1())
    pub_bytes = priv.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    priv_num = priv.private_numbers().private_value
    priv_bytes = priv_num.to_bytes(32, byteorder="big")
    return {
        "VAPID_PUBLIC_KEY": _b64url(pub_bytes),
        "VAPID_PRIVATE_KEY": _b64url(priv_bytes),
        "PUSH_API_TOKEN": secrets.token_hex(32),
    }


def write_push_env_file(path: Path, creds: dict[str, str]) -> Path:
    """Atomically write/upsert push credentials to a 0600 env file without printing secrets."""
    target = path.expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    updates = {k: creds[k] for k in _SECRET_KEYS}
    out_lines: list[str] = []
    seen: set[str] = set()

    if target.is_file():
        existing = target.read_text(encoding="utf-8").splitlines()
        for line in existing:
            stripped = line.strip()
            replaced = False
            if stripped and not stripped.startswith("#") and "=" in stripped:
                key = stripped.split("=", 1)[0].strip()
                if key in updates:
                    out_lines.append(f"{key}={updates[key]}")
                    seen.add(key)
                    replaced = True
            if not replaced:
                out_lines.append(line)
    else:
        out_lines.append("# Generated locally by app.push_keygen — keep mode 0600 and never commit!")

    for key in _SECRET_KEYS:
        if key not in seen:
            out_lines.append(f"{key}={updates[key]}")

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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate RFC 8292 P-256 VAPID keys and a shared PUSH_API_TOKEN locally."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--write-env",
        metavar="PATH",
        help="Write credentials to a 0600 env file and print ONLY VAPID_PUBLIC_KEY to stdout.",
    )
    mode.add_argument(
        "--print-secrets",
        action="store_true",
        help="Print VAPID_PRIVATE_KEY and PUSH_API_TOKEN to stdout (interactive local terminal only).",
    )
    args = parser.parse_args(argv)

    if not args.write_env and not args.print_secrets:
        print(
            "Warning: refusing to print secret push credentials to stdout by default.\n"
            "Use --write-env <path> (recommended; writes a 0600 file and prints only VAPID_PUBLIC_KEY)\n"
            "or pass --print-secrets in a private local terminal (never paste secrets into chat).",
            file=sys.stderr,
        )
        return 2

    creds = generate_push_credentials()

    if args.write_env:
        written = write_push_env_file(Path(args.write_env), creds)
        print(f"Wrote push credentials (mode 0600) to {written}")
        print(f"VAPID_PUBLIC_KEY={creds['VAPID_PUBLIC_KEY']}")
        print("# VAPID_PRIVATE_KEY and PUSH_API_TOKEN were written only to the 0600 file (not printed).")
        return 0

    print(
        "Warning: printing secret credentials to stdout — keep terminal history private and never paste into chat.",
        file=sys.stderr,
    )
    print("# Generated locally — keep VAPID_PRIVATE_KEY and PUSH_API_TOKEN secret!")
    print("# 1) Put VAPID_PUBLIC_KEY and PUSH_API_TOKEN into apps/health-tracker/.env (and apps/focus-lab/.env):")
    print(f"VAPID_PUBLIC_KEY={creds['VAPID_PUBLIC_KEY']}")
    print(f"PUSH_API_TOKEN={creds['PUSH_API_TOKEN']}")
    print()
    print("# 2) Set all four secrets on your Cloudflare Worker (from worker/):")
    print("#   npx cf workers secrets update PUSH_API_TOKEN    --worker wake-hub-router --type secret_text")
    print("#   npx cf workers secrets update VAPID_PUBLIC_KEY  --worker wake-hub-router --type secret_text")
    print("#   npx cf workers secrets update VAPID_PRIVATE_KEY --worker wake-hub-router --type secret_text")
    print("#   npx cf workers secrets update VAPID_SUBJECT     --worker wake-hub-router --type secret_text  # e.g. mailto:you@example.com")
    print()
    print(f"VAPID_PRIVATE_KEY={creds['VAPID_PRIVATE_KEY']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
