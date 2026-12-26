"""Generate RFC 8292 P-256 VAPID keys and a shared PUSH_API_TOKEN locally.

Usage (run directly in your own terminal — never paste generated secrets into chat):
    apps/health-tracker/.venv/bin/python -m app.push_keygen
"""

from __future__ import annotations

import base64
import secrets

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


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


def main() -> None:
    creds = generate_push_credentials()
    print("# Generated locally — keep VAPID_PRIVATE_KEY and PUSH_API_TOKEN secret!")
    print("# 1) Put these two lines into apps/health-tracker/.env (and apps/focus-lab/.env later):")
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


if __name__ == "__main__":
    main()
