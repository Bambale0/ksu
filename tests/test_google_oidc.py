"""Google login proof: reject invalid signature, audience, issuer and replay nonce."""
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from app.api.v1 import web_auth


@pytest.fixture
def signed_google_claims(monkeypatch):
    monkeypatch.setattr(web_auth.settings, "web_auth_google_client_id", "client-id")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
    public.update(kid="google-test", use="sig")
    claims = {
        "sub": "google-user", "iss": "https://accounts.google.com",
        "aud": "client-id", "iat": int(time.time()), "exp": int(time.time()) + 600,
        "nonce": "nonce-test", "email": "qa@example.test", "email_verified": True,
    }
    def sign(**changes):
        return jwt.encode({**claims, **changes}, key, algorithm="RS256",
                          headers={"kid": "google-test"})
    return sign, {"keys": [public]}


def test_google_accepts_signed_expected_claims(signed_google_claims):
    sign, jwks = signed_google_claims
    assert web_auth._verify_google_id_token(sign(), jwks, "nonce-test")["sub"] == "google-user"


@pytest.mark.parametrize("changes", [
    {"iss": "https://evil.example"}, {"aud": "other-client"}, {"nonce": "other-nonce"},
    {"exp": 1}, {"sub": ""}, {"azp": "other-client"},
    {"aud": ["client-id", "other-client"]},
])
def test_google_rejects_bad_claims(signed_google_claims, changes):
    sign, jwks = signed_google_claims
    with pytest.raises((jwt.PyJWTError, ValueError)):
        web_auth._verify_google_id_token(sign(**changes), jwks, "nonce-test")


def test_google_rejects_wrong_key(signed_google_claims):
    sign, jwks = signed_google_claims
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other_public = json.loads(RSAAlgorithm.to_jwk(other_key.public_key()))
    other_public.update(kid="google-test", use="sig")
    with pytest.raises(jwt.PyJWTError):
        web_auth._verify_google_id_token(sign(), {"keys": [other_public]}, "nonce-test")
