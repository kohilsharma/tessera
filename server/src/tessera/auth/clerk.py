"""The Clerk Backend API calls Tessera makes, behind one small interface so tests can inject a fake."""

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from clerk_backend_api import Clerk
from clerk_backend_api.models import ClerkBaseError, EmailAddressIdentificationStatus, GetUserListRequest


class ClerkError(Exception):
    """A Clerk Backend API call failed."""


class IncorrectPassword(ClerkError):
    """Clerk refused the supplied current password."""


class ClerkNotFound(ClerkError):
    """The Clerk user does not exist."""


class ClerkRejected(ClerkError):
    """Clerk refused this one request (HTTP 400 or 422: a taken or malformed email, a taken external id, a bad digest). Others may still succeed."""


@dataclass(frozen=True)
class ClerkUser:
    id: str
    verified_primary_email: str | None


@dataclass(frozen=True)
class ClerkAccount:
    """A Clerk user as the import and reconciliation commands see it: every email, lowercased."""

    id: str
    external_id: str | None
    emails: tuple[str, ...]


LIST_PAGE_SIZE = 500  # users per list request


class Throttle:
    """At most `calls` calls per `per` seconds; Clerk's development instances allow 100 per 10 s."""

    def __init__(self, calls: int = 80, per: float = 10.0, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> None:
        self._calls, self._per, self._clock, self._sleep = calls, per, clock, sleep
        self._times: deque[float] = deque()

    def wait(self) -> None:
        now = self._clock()
        while self._times and now - self._times[0] >= self._per:
            self._times.popleft()
        if len(self._times) >= self._calls:
            self._sleep(self._per - (now - self._times[0]))
            self._times.popleft()
        self._times.append(self._clock())


class ClerkGateway(Protocol):
    def get_user(self, clerk_user_id: str) -> ClerkUser: ...
    def set_external_id(self, clerk_user_id: str, external_id: str) -> None: ...
    def delete_user(self, clerk_user_id: str) -> None: ...
    def verify_password(self, clerk_user_id: str, password: str) -> bool: ...
    def update_password(self, clerk_user_id: str, password: str) -> None: ...
    def list_accounts(self) -> list[ClerkAccount]: ...
    def create_imported_user(self, email: str, bcrypt_digest: str, external_id: str) -> str: ...


def _status(verification) -> str | None:
    status = getattr(verification, "status", None)
    return getattr(status, "value", status)


class ClerkApiGateway:
    def __init__(self, secret_key: str, throttle: Callable[[], None] | None = None) -> None:
        self._secret_key = secret_key
        self._throttle = throttle

    def _call(self, action):
        if self._throttle:
            self._throttle()
        try:
            with Clerk(bearer_auth=self._secret_key) as clerk:
                return action(clerk)
        except ClerkBaseError as exc:  # SDKError and the typed ClerkErrors a 4xx raises
            try:
                errors = exc.raw_response.json().get("errors", [])
                incorrect = any(error.get("code") in ("incorrect_password", "form_password_incorrect") for error in errors)
            except (ValueError, AttributeError, TypeError):
                incorrect = False
            if incorrect:
                raise IncorrectPassword("Current password is incorrect") from exc
            if exc.status_code == 404:
                raise ClerkNotFound(str(exc)) from exc
            if exc.status_code in (400, 422):
                raise ClerkRejected(str(exc)) from exc
            raise ClerkError(str(exc)) from exc
        except Exception as exc:
            raise ClerkError(str(exc)) from exc

    def get_user(self, clerk_user_id: str) -> ClerkUser:
        user = self._call(lambda clerk: clerk.users.get(user_id=clerk_user_id))
        email = None
        for address in user.email_addresses:
            if address.id == user.primary_email_address_id and _status(address.verification) == "verified":
                email = address.email_address
        return ClerkUser(user.id, email)

    def set_external_id(self, clerk_user_id: str, external_id: str) -> None:
        self._call(lambda clerk: clerk.users.update(user_id=clerk_user_id, external_id=external_id))

    def delete_user(self, clerk_user_id: str) -> None:
        self._call(lambda clerk: clerk.users.delete(user_id=clerk_user_id))

    def verify_password(self, clerk_user_id: str, password: str) -> bool:
        try:
            return self._call(lambda clerk: clerk.users.verify_password(user_id=clerk_user_id, password=password)).verified is True
        except IncorrectPassword:
            return False

    def update_password(self, clerk_user_id: str, password: str) -> None:
        self._call(lambda clerk: clerk.users.update(user_id=clerk_user_id, password=password))

    def list_accounts(self) -> list[ClerkAccount]:
        accounts: list[ClerkAccount] = []
        while True:
            request = GetUserListRequest(limit=LIST_PAGE_SIZE, offset=len(accounts), order_by="+created_at")
            page = self._call(lambda clerk: clerk.users.list(request=request))
            accounts += [
                ClerkAccount(u.id, u.external_id, tuple(a.email_address.lower() for a in u.email_addresses)) for u in page
            ]
            if len(page) < LIST_PAGE_SIZE:
                return accounts

    def create_imported_user(self, email: str, bcrypt_digest: str, external_id: str) -> str:
        # Reserved: unverified but usable for sign-in, and nobody else can claim the address.
        return self._call(
            lambda clerk: clerk.users.create(
                email_address=[email],
                email_address_identification_status=[EmailAddressIdentificationStatus.RESERVED],
                password_digest=bcrypt_digest,
                password_hasher="bcrypt",
                external_id=external_id,
            )
        ).id


@dataclass
class InMemoryClerk:
    """Stands in for Clerk when test sessions are on. Unknown ids get `<id>@clerk.test`, verified."""

    emails: dict[str, str | None] = field(default_factory=dict)
    external_ids: dict[str, str] = field(default_factory=dict)
    deleted: list[str] = field(default_factory=list)
    fail: bool = False
    passwords: dict[str, str] = field(default_factory=dict)
    # Import and reconciliation: Clerk's users, what was imported, and injectable refusals.
    accounts: dict[str, ClerkAccount] = field(default_factory=dict)
    digests: dict[str, str] = field(default_factory=dict)
    reserved: set[str] = field(default_factory=set)
    reject_emails: set[str] = field(default_factory=set)
    fail_after: int | None = None  # creates allowed before every later create raises ClerkError

    def get_user(self, clerk_user_id: str) -> ClerkUser:
        return ClerkUser(clerk_user_id, self.emails.get(clerk_user_id, f"{clerk_user_id}@clerk.test"))

    def set_external_id(self, clerk_user_id: str, external_id: str) -> None:
        if self.fail:
            raise ClerkError("injected failure")
        self.external_ids[clerk_user_id] = external_id

    def delete_user(self, clerk_user_id: str) -> None:
        if self.fail:
            raise ClerkError("injected failure")
        self.deleted.append(clerk_user_id)
        self.accounts.pop(clerk_user_id, None)

    def verify_password(self, clerk_user_id: str, password: str) -> bool:
        return self.passwords.get(clerk_user_id) == password

    def update_password(self, clerk_user_id: str, password: str) -> None:
        if self.fail:
            raise ClerkError("injected failure")
        self.passwords[clerk_user_id] = password

    def list_accounts(self) -> list[ClerkAccount]:
        return list(self.accounts.values())

    def create_imported_user(self, email: str, bcrypt_digest: str, external_id: str) -> str:
        if self.fail or (self.fail_after is not None and len(self.digests) >= self.fail_after):
            raise ClerkError("injected failure")
        taken = any(email.lower() in a.emails or external_id == a.external_id for a in self.accounts.values())
        if taken or email.lower() in self.reject_emails:
            raise ClerkRejected("form_identifier_exists")
        clerk_id = f"user_{len(self.accounts) + 1}_{external_id[:8]}"
        self.accounts[clerk_id] = ClerkAccount(clerk_id, external_id, (email.lower(),))
        self.digests[clerk_id] = bcrypt_digest
        self.reserved.add(clerk_id)
        return clerk_id
