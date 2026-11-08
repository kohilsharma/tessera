"""The Clerk Backend API calls Tessera makes, behind one small interface so tests can inject a fake."""

from dataclasses import dataclass, field
from typing import Protocol

from clerk_backend_api import Clerk
from clerk_backend_api.models import SDKError


class ClerkError(Exception):
    """A Clerk Backend API call failed."""


class IncorrectPassword(ClerkError):
    """Clerk refused the supplied current password."""


@dataclass(frozen=True)
class ClerkUser:
    id: str
    verified_primary_email: str | None


class ClerkGateway(Protocol):
    def get_user(self, clerk_user_id: str) -> ClerkUser: ...
    def set_external_id(self, clerk_user_id: str, external_id: str) -> None: ...
    def delete_user(self, clerk_user_id: str) -> None: ...
    def verify_password(self, clerk_user_id: str, password: str) -> bool: ...
    def update_password(self, clerk_user_id: str, password: str) -> None: ...


def _status(verification) -> str | None:
    status = getattr(verification, "status", None)
    return getattr(status, "value", status)


class ClerkApiGateway:
    def __init__(self, secret_key: str) -> None:
        self._secret_key = secret_key

    def _call(self, action):
        try:
            with Clerk(bearer_auth=self._secret_key) as clerk:
                return action(clerk)
        except SDKError as exc:
            try:
                errors = exc.raw_response.json().get("errors", [])
                incorrect = any(error.get("code") in ("incorrect_password", "form_password_incorrect") for error in errors)
            except (ValueError, AttributeError, TypeError):
                incorrect = False
            if incorrect:
                raise IncorrectPassword("Current password is incorrect") from exc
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


@dataclass
class InMemoryClerk:
    """Stands in for Clerk when test sessions are on. Unknown ids get `<id>@clerk.test`, verified."""

    emails: dict[str, str | None] = field(default_factory=dict)
    external_ids: dict[str, str] = field(default_factory=dict)
    deleted: list[str] = field(default_factory=list)
    fail: bool = False
    passwords: dict[str, str] = field(default_factory=dict)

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

    def verify_password(self, clerk_user_id: str, password: str) -> bool:
        return self.passwords.get(clerk_user_id) == password

    def update_password(self, clerk_user_id: str, password: str) -> None:
        if self.fail:
            raise ClerkError("injected failure")
        self.passwords[clerk_user_id] = password
