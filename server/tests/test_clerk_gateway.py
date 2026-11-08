from unittest.mock import Mock

import httpx
import pytest
from clerk_backend_api.models import SDKError

from tessera.auth.clerk import ClerkApiGateway, ClerkError


@pytest.mark.parametrize("status,code,expected", [
    (422, "incorrect_password", False),
    (422, "form_password_incorrect", False),
    (401, "authorization_invalid", None),
    (429, "rate_limit_exceeded", None),
    (500, "internal_error", None),
])
def test_password_refusal_is_distinct_from_provider_failure(monkeypatch, status, code, expected):
    response = httpx.Response(status, json={"errors": [{"code": code}]})
    sdk = Mock()
    sdk.users.verify_password.side_effect = SDKError("refused", response)
    context = Mock()
    context.__enter__ = Mock(return_value=sdk)
    context.__exit__ = Mock(return_value=False)
    monkeypatch.setattr("tessera.auth.clerk.Clerk", Mock(return_value=context))
    gateway = ClerkApiGateway("sk_test_unused")
    if expected is None:
        with pytest.raises(ClerkError):
            gateway.verify_password("user_a", "password")
    else:
        assert gateway.verify_password("user_a", "password") is expected


def test_password_confirmation_and_update_use_the_mapped_clerk_user(monkeypatch):
    sdk = Mock()
    sdk.users.verify_password.return_value.verified = True
    context = Mock()
    context.__enter__ = Mock(return_value=sdk)
    context.__exit__ = Mock(return_value=False)
    monkeypatch.setattr("tessera.auth.clerk.Clerk", Mock(return_value=context))
    gateway = ClerkApiGateway("sk_test_unused")
    assert gateway.verify_password("user_a", "current-password")
    gateway.update_password("user_a", "new-password")
    sdk.users.verify_password.assert_called_once_with(user_id="user_a", password="current-password")
    sdk.users.update.assert_called_once_with(user_id="user_a", password="new-password")
