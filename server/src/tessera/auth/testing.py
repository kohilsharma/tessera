"""Test sessions: a local RS256 key pair and tokens shaped like Clerk session tokens.

Used by the pytest suite and the parity harness. The server only trusts the public key when
`TEST_SESSION_PUBLIC_KEY` is set, and `Settings` refuses that beside a real Clerk key.
"""

import time

import jwt
from clerk_backend_api.security.types import TokenCategory
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

TEST_PARTY = "http://localhost:3000"
# Clerk marks a session token with this header, and its verifier refuses a token without it.
SESSION_HEADER = {"cat": TokenCategory.SESSION_TOKEN.value}


def make_key_pair() -> tuple[str, str]:
    """(private PEM, public PEM)."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()
    return private, public


def sign_session(private_pem: str, sub: str, *, azp: str = TEST_PARTY, ttl: int = 60, **extra) -> str:
    now = int(time.time())
    claims = {"sub": sub, "sid": f"sess_{sub}", "azp": azp, "iat": now, "nbf": now, "exp": now + ttl, **extra}
    return jwt.encode(claims, private_pem, algorithm="RS256", headers=SESSION_HEADER)
