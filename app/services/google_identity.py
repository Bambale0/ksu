"""Google OpenID Connect transport and verified identity boundary."""
from dataclasses import dataclass
import hmac
from typing import Any

import httpx
import jwt

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"


@dataclass(frozen=True)
class GoogleIdentity:
    subject: str
    display_name: str
    display_email: str | None


class GoogleIdentityError(Exception):
    """Provider exchange or verification failed; never expose tokens."""


def verify_google_id_token(token: str, jwks: dict[str, Any], nonce: str, client_id: str) -> dict[str, Any]:
    header = jwt.get_unverified_header(token)
    kid = header.get("kid")
    if header.get("alg") != "RS256" or not isinstance(kid, str) or not kid:
        raise ValueError("Invalid Google signing header")
    keys = [key for key in jwks["keys"] if key.get("kid") == kid
            and key.get("kty") == "RSA" and key.get("use", "sig") == "sig"]
    if len(keys) != 1:
        raise ValueError("Unknown Google signing key")
    claims = jwt.decode(
        token, jwt.PyJWK.from_dict(keys[0], algorithm="RS256").key,
        algorithms=["RS256"], audience=client_id,
        issuer=["https://accounts.google.com", "accounts.google.com"],
        options={"require": ["iss", "aud", "exp", "iat", "sub", "nonce"]},
    )
    subject = claims.get("sub")
    if not isinstance(subject, str) or not 1 <= len(subject) <= 255:
        raise ValueError("Invalid Google subject")
    token_nonce = claims.get("nonce")
    if not isinstance(token_nonce, str) or not nonce or not hmac.compare_digest(token_nonce, nonce):
        raise ValueError("Invalid Google nonce")
    audience = claims["aud"]
    azp = claims.get("azp")
    if (azp is not None or (isinstance(audience, list) and len(audience) > 1)) and azp != client_id:
        raise ValueError("Invalid Google authorized party")
    return claims



async def exchange_google_identity(
    *, code: str, verifier: str, nonce: str, client_id: str,
    client_secret: str, redirect_uri: str,
) -> GoogleIdentity:
    try:
        async with httpx.AsyncClient(timeout=12, follow_redirects=False) as http:
            token = await http.post(GOOGLE_TOKEN_URL, data={
                "grant_type": "authorization_code", "code": code,
                "client_id": client_id, "client_secret": client_secret,
                "redirect_uri": redirect_uri, "code_verifier": verifier,
            })
            token.raise_for_status()
            id_token = token.json().get("id_token")
            if not isinstance(id_token, str) or not 1 <= len(id_token) <= 16384:
                raise ValueError("Missing or invalid ID token")
            jwks = await http.get(GOOGLE_JWKS_URL)
            jwks.raise_for_status()
            identity = verify_google_id_token(id_token, jwks.json(), nonce, client_id)
            return GoogleIdentity(
                subject=identity["sub"],
                display_name=str(identity.get("name") or "ROXY"),
                display_email=(str(identity.get("email") or "") or None)
                if identity.get("email_verified") is True else None,
            )
    except (httpx.HTTPError, jwt.PyJWTError, ValueError, TypeError, KeyError, AttributeError):
        raise GoogleIdentityError("Google identity verification failed") from None
