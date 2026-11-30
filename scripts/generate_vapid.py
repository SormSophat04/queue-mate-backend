"""Generate VAPID EC P-256 public/private key pair for Web Push notifications.

Usage:
    uv run python scripts/generate_vapid.py
"""

from __future__ import annotations

import base64

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


def main() -> None:
    private_key = ec.generate_private_key(ec.SECP256R1())
    public_key = private_key.public_key()

    private_value = private_key.private_numbers().private_value.to_bytes(32, byteorder="big")
    public_bytes = public_key.public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )

    vapid_private = base64.urlsafe_b64encode(private_value).rstrip(b"=").decode("ascii")
    vapid_public = base64.urlsafe_b64encode(public_bytes).rstrip(b"=").decode("ascii")

    print("Add these values to your .env or FastAPI Cloud secret environment variables:\n")
    print(f"VAPID_PUBLIC_KEY={vapid_public}")
    print(f"VAPID_PRIVATE_KEY={vapid_private}")
    print("VAPID_SUBJECT=mailto:support@queuemate.app")


if __name__ == "__main__":
    main()
