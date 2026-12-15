"""Authlib client classes used by the playground."""

import base64
from urllib.parse import quote

from authlib.common.encoding import to_bytes
from authlib.common.urls import url_decode
from authlib.integrations.flask_client import FlaskOAuth2App
from authlib.integrations.flask_client import OAuth
from authlib.integrations.requests_client import OAuth2Session
from joserfc import jws
from joserfc import jwt
from joserfc.errors import InvalidKeyIdError
from joserfc.errors import JoseError
from joserfc.jwk import JWKRegistry
from joserfc.jwk import KeySet
from joserfc.jws import JWSRegistry


def encode_client_secret_basic(client, method, uri, headers, body):
    """Send the client ID and secret percent-encoded in the Basic header.

    Per RFC 6749 §2.3.1, they are form-urlencoded before the Basic encoding.
    Authlib sends them as they are (authlib issue #629). A space is sent as
    %20 rather than +, as the servers that decode with unquote expect.
    """
    client_id = quote(client.client_id, safe="")
    secret = quote(client.client_secret or "", safe="")
    text = f"{client_id}:{secret}"
    headers["Authorization"] = f"Basic {base64.b64encode(text.encode()).decode()}"
    return uri, headers, body


class TokenSession(OAuth2Session):
    """Send every value of a repeated token request parameter.

    Authlib keeps only the last one (authlib issue #524).
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.register_client_auth_method(
            ("client_secret_basic", encode_client_secret_basic)
        )

    def _fetch_token(
        self, url, body="", headers=None, auth=None, method="POST", **kwargs
    ):
        if method.upper() != "POST":
            return super()._fetch_token(
                url, body=body, headers=headers, auth=auth, method=method, **kwargs
            )

        resp = self.session.post(
            url, data=url_decode(body), headers=headers, auth=auth, **kwargs
        )
        for hook in self.compliance_hook["access_token_response"]:
            resp = hook(resp)
        return self.parse_response_token(resp)


def importable(key):
    """Tell whether joserfc can import a JWK."""
    try:
        JWKRegistry.import_key(key)
    except (JoseError, KeyError, ValueError, TypeError):
        return False
    return True


def only_signing_key(key_set, algorithm):
    """Return the only key of ``key_set`` that can verify a JWS of ``algorithm``."""
    key_types = KeySet.algorithm_keys.get(algorithm) or []
    keys = [
        key
        for key in key_set.keys
        if key.key_type in key_types
        and key.get("alg") in (None, algorithm)
        and key.get("use") in (None, "sig")
    ]
    if len(keys) != 1:
        raise InvalidKeyIdError("No key for kid: 'None'")
    return keys[0]


class PlaygroundOAuth2App(FlaskOAuth2App):
    client_cls = TokenSession

    def _decode_jwt(self, value, metadata, algorithms):
        """Use the only key that fits the algorithm when the JWT has no kid.

        Per OIDC Core §10.1, a kid is only needed when several keys can be
        used. joserfc only finds the key when the JWK set has a single key
        (joserfc issue #116).
        """
        try:
            return super()._decode_jwt(value, metadata, algorithms)
        except InvalidKeyIdError:
            if "kid" in jws.extract_compact(to_bytes(value)).protected:
                raise

        key_set = KeySet.import_key_set(self.fetch_jwk_set())
        registry = JWSRegistry(algorithms=algorithms, strict_check_header=False)
        return jwt.decode(
            value,
            key=lambda token: only_signing_key(key_set, token.headers()["alg"]),
            registry=registry,
        )

    def fetch_jwk_set(self, force=False):
        """Drop the provider keys that joserfc cannot import.

        Per RFC 7517 §5, a client should ignore them. joserfc rejects the whole
        set instead (joserfc issue #117, pull request #124).
        """
        jwk_set = super().fetch_jwk_set(force=force)
        if not isinstance(jwk_set, dict) or not isinstance(jwk_set.get("keys"), list):
            return jwk_set
        return {**jwk_set, "keys": [key for key in jwk_set["keys"] if importable(key)]}


class PlaygroundOAuth(OAuth):
    oauth2_client_cls = PlaygroundOAuth2App
