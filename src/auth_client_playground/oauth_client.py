"""Authlib client classes used by the playground."""

from collections.abc import Mapping
from collections.abc import MutableMapping
from typing import Any

from authlib.common.encoding import to_bytes
from authlib.common.urls import url_decode
from authlib.integrations.flask_client import FlaskOAuth2App
from authlib.integrations.flask_client import OAuth
from authlib.integrations.requests_client import OAuth2Session
from authlib.oauth2.rfc6749 import OAuth2Token
from joserfc import jws
from joserfc import jwt
from joserfc.errors import InvalidKeyIdError
from joserfc.errors import JoseError
from joserfc.jwk import JWKRegistry
from joserfc.jwk import Key
from joserfc.jwk import KeySet
from joserfc.jwk import KeySetSerialization
from joserfc.jws import JWSRegistry


class TokenSession(OAuth2Session):
    """Send every value of a repeated token request parameter.

    Authlib keeps only the last one (authlib issue #524).
    """

    def _fetch_token(
        self,
        url: str,
        body: str = "",
        headers: MutableMapping[str, str] | None = None,
        auth: Any = None,
        method: str = "POST",
        **kwargs: Any,
    ) -> OAuth2Token:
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


def importable(key: dict[str, Any]) -> bool:
    """Tell whether joserfc can import a JWK."""
    try:
        JWKRegistry.import_key(key)
    except (JoseError, KeyError, ValueError, TypeError):
        return False
    return True


def only_signing_key(key_set: KeySet, algorithm: str) -> Key:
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

    def _decode_jwt(
        self, value: str, metadata: Mapping[str, Any], algorithms: list[str] | None
    ) -> jwt.Token:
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

    def fetch_jwk_set(self, force: bool = False) -> KeySetSerialization:
        """Drop the provider keys that joserfc cannot import.

        Per RFC 7517 §5, a client should ignore them. joserfc rejects the whole
        set instead (joserfc issue #117, pull request #124).
        """
        jwk_set = super().fetch_jwk_set(force=force)
        if not isinstance(jwk_set, dict) or not isinstance(jwk_set.get("keys"), list):
            return jwk_set
        return {**jwk_set, "keys": [key for key in jwk_set["keys"] if importable(key)]}


class PlaygroundOAuth(OAuth[PlaygroundOAuth2App]):
    oauth2_client_cls = PlaygroundOAuth2App
