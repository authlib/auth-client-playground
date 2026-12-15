import base64
from unittest.mock import patch

import pytest
from authlib.integrations.flask_client import FlaskOAuth2App
from joserfc import jwt
from joserfc.errors import InvalidKeyIdError
from joserfc.jwk import ECKey
from joserfc.jwk import KeySet
from joserfc.jwk import RSAKey

from auth_client_playground.oauth_client import PlaygroundOAuth2App
from auth_client_playground.oauth_client import TokenSession


def fetch_jwk_set(jwk_set):
    """Return the JWK set the playground keeps from the provider JWK set."""
    client = PlaygroundOAuth2App(None, name="test")
    with patch.object(FlaskOAuth2App, "fetch_jwk_set", return_value=jwk_set):
        return client.fetch_jwk_set()


def test_the_keys_joserfc_cannot_import_are_dropped():
    """Test a key with an unknown curve does not make the whole set fail."""
    valid = ECKey.generate_key("P-256").as_dict(private=False, kid="valid")
    unknown_crv = {**valid, "crv": "P-9999", "kid": "unknown-crv"}
    unknown_kty = {"kty": "UNKNOWN", "kid": "unknown-kty"}

    jwk_set = fetch_jwk_set({"keys": [valid, unknown_crv, unknown_kty]})

    assert [key["kid"] for key in jwk_set["keys"]] == ["valid"]
    assert KeySet.import_key_set(jwk_set).keys[0].kid == "valid"


@pytest.mark.parametrize("jwk_set", [[], {}, {"keys": "not a list"}])
def test_a_malformed_jwk_set_is_left_unchanged(jwk_set):
    """Test the JWK set is returned as is when it has no list of keys."""
    assert fetch_jwk_set(jwk_set) == jwk_set


def test_the_basic_credentials_are_percent_encoded():
    """Test the client ID and secret are percent-encoded in the Basic header."""
    session = TokenSession("client:id", "secret%:+ ")
    _uri, headers, _body = session.client_auth("client_secret_basic").prepare(
        "POST", "https://provider.test/token", {}, ""
    )
    encoded = headers["Authorization"].removeprefix("Basic ")
    assert base64.b64decode(encoded) == b"client%3Aid:secret%25%3A%2B%20"


def decode_jwt(token, jwk_set):
    """Decode ``token`` with the playground client and the provider ``jwk_set``."""
    client = PlaygroundOAuth2App(None, name="test")
    with patch.object(FlaskOAuth2App, "fetch_jwk_set", return_value=jwk_set):
        return client._decode_jwt(token, {}, ["RS256"])


def test_a_jwt_without_kid_uses_the_only_key_that_fits():
    """Test the only key that fits the algorithm verifies a JWT without kid."""
    key = RSAKey.generate_key(2048)
    token = jwt.encode({"alg": "RS256"}, {"sub": "user"}, key)
    public = key.as_dict(private=False)
    other_alg = RSAKey.generate_key(2048).as_dict(private=False, alg="RS384")
    other_type = ECKey.generate_key("P-256").as_dict(private=False)
    jwk_set = {"keys": [public, other_alg, other_type]}

    assert decode_jwt(token, jwk_set).claims == {"sub": "user"}


def test_a_jwt_without_kid_is_refused_when_several_keys_fit():
    """Test a JWT without kid is refused when several keys fit the algorithm."""
    key = RSAKey.generate_key(2048)
    token = jwt.encode({"alg": "RS256"}, {"sub": "user"}, key)
    other = RSAKey.generate_key(2048).as_dict(private=False)
    jwk_set = {"keys": [key.as_dict(private=False), other]}

    with pytest.raises(InvalidKeyIdError):
        decode_jwt(token, jwk_set)


def test_a_jwt_with_an_unknown_kid_is_refused():
    """Test a JWT whose kid is not in the JWK set is refused."""
    key = RSAKey.generate_key(2048)
    token = jwt.encode({"alg": "RS256", "kid": "unknown"}, {"sub": "user"}, key)
    jwk_set = {"keys": [key.as_dict(private=False, kid="known")]}

    with pytest.raises(InvalidKeyIdError):
        decode_jwt(token, jwk_set)
