from datetime import datetime

import requests
from requests import HTTPError, PreparedRequest, Session

from requestspro.auth import RecoverableAuth
from requestspro.token import TokenStore
from requestspro.utc import UTC

import pytest
from freezegun import freeze_time
from unittest.mock import patch


NOW = datetime(2021, 12, 4, 0, 0, 0, tzinfo=UTC)


class SampleAuth(RecoverableAuth):
    def renew(self):
        return "TOKEN", 60


class TestRecoverableAuth:
    """Tests the RecoverableAuth class behavior ensuring token renewal and a single retry for 401."""

    @pytest.fixture
    def auth(self):
        return SampleAuth(TokenStore.in_memory(), Session)

    def test_token_refreshed_on_first_acces(self, auth, responses):
        assert auth.token == "TOKEN"

    def test_auth_renew_when_token_empty(self, auth, responses):
        request = PreparedRequest()
        request.prepare("GET", "https://h/first", auth=auth)

        assert request.headers["Authorization"] == "Bearer TOKEN"

    @freeze_time(NOW)
    def test_auth_renew_when_token_expired(self, auth, responses):
        auth.token = ("EXPIRED", 0)

        request = PreparedRequest()
        request.prepare("GET", "https://h/first", auth=auth)

        assert request.headers["Authorization"] == "Bearer TOKEN"

    @freeze_time(NOW)
    def test_auth_recover_from_undetected_expired_token(self, auth, responses):
        auth.token = ("OLD", 60)
        responses.add("GET", "https://h/first", status=401)
        responses.add("GET", "https://h/first", status=200)

        with patch.object(auth, "renew", return_value=("NEW", 60)) as renew:
            r = requests.get("https://h/first", auth=auth)

        assert [c.request.headers["Authorization"] for c in responses.calls] == [
            "Bearer OLD",
            "Bearer NEW",
        ]
        renew.assert_called_once_with()
        assert auth.stored_token == "NEW"
        assert r.status_code == 200

    @freeze_time(NOW)
    def test_auth_dont_recover_twice(self, auth, responses):
        auth.token = ("OLD", 60)
        responses.add("GET", "https://h/first", status=401)
        responses.add("GET", "https://h/first", status=401, json={"Message": "No Token"})

        with (
            patch.object(auth, "renew", return_value=("NEW", 60)) as renew,
            pytest.raises(HTTPError, match="401"),
        ):
            requests.get("https://h/first", auth=auth)

        renew.assert_called_once_with()
        assert len(responses.calls) == 2

    @freeze_time(NOW)
    def test_auth_does_not_renew_on_403(self, auth, responses):
        auth.token = ("OLD", 60)
        responses.add("GET", "https://h/first", status=403)

        with patch.object(auth, "renew") as renew:
            r = requests.get("https://h/first", auth=auth)

        renew.assert_not_called()
        assert len(responses.calls) == 1
        assert r.status_code == 403

    @freeze_time(NOW)
    def test_recovery_uses_custom_authorization_even_with_zero_ttl(self, responses):
        class CustomAuth(SampleAuth):
            def authorize(self, req):
                req.headers["Token"] = self.token
                return req

        auth = CustomAuth(TokenStore.in_memory())
        auth.token = ("OLD", 60)
        responses.add("GET", "https://h/first", status=401)
        responses.add("GET", "https://h/first", status=200)

        with patch.object(auth, "renew", return_value=("NEW", 0)) as renew:
            requests.get("https://h/first", auth=auth)

        renew.assert_called_once_with()
        assert [c.request.headers["Token"] for c in responses.calls] == ["OLD", "NEW"]
        assert auth.stored_token is None
        assert auth.token == "TOKEN"
