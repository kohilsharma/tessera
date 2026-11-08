"""Session-token verification. Networkless: the public key is configuration, never fetched.

Clerk's own `verify_token` does the work (RS256, `exp`, `nbf`, `iat`, `azp` against the authorized
parties). A test key pair uses the same path, so tests exercise the code production runs.
"""

from dataclasses import dataclass
from typing import Protocol

from clerk_backend_api.security.types import TokenVerificationError, VerifyTokenOptions
from clerk_backend_api.security.machine import get_token_type
from clerk_backend_api.security.types import TokenType
from clerk_backend_api.security.verifytoken import verify_token


class InvalidSession(Exception):
    """The token is missing a valid signature, is expired, is for another origin, or has no subject."""


@dataclass(frozen=True)
class SessionClaims:
    clerk_user_id: str


class SessionVerifier(Protocol):
    def verify(self, token: str) -> SessionClaims: ...


class JwtKeyVerifier:
    def __init__(self, public_key_pem: str, authorized_parties: list[str], issuer: str = "") -> None:
        self._issuer = issuer.strip()
        self._options = VerifyTokenOptions(jwt_key=public_key_pem, authorized_parties=authorized_parties or None)

    def verify(self, token: str) -> SessionClaims:
        if get_token_type(token) != TokenType.SESSION_TOKEN:
            raise InvalidSession("Only session tokens are accepted")
        try:
            payload = verify_token(token, self._options)
        except TokenVerificationError as exc:
            raise InvalidSession(str(exc)) from exc
        except Exception as exc:  # a malformed token can fail inside the JWT library
            raise InvalidSession("Token could not be read") from exc
        # Clerk always sets these; PyJWT checks them only when present, so a token without them would never expire.
        if not all(isinstance(payload.get(name), (int, float)) for name in ("exp", "iat", "nbf")):
            raise InvalidSession("Token has no expiry")
        # Clerk's verify_token does not look at `iss`; a key shared across instances would otherwise accept either.
        if self._issuer and payload.get("iss") != self._issuer:
            raise InvalidSession("Token was issued by another instance")
        sub = payload.get("sub")
        if not isinstance(sub, str) or not sub:
            raise InvalidSession("Token has no subject")
        return SessionClaims(sub)
