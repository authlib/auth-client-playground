from unittest.mock import patch

import pytest
from authlib.integrations.flask_client import FlaskOAuth2App
from joserfc.jwk import ECKey
from joserfc.jwk import KeySet

from auth_client_playground.oauth_client import PlaygroundOAuth2App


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
