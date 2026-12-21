"""Optional error reporting to Sentry."""

import importlib.metadata
import os
from typing import TYPE_CHECKING

try:
    import sentry_sdk
except ImportError:
    sentry_sdk = None

if TYPE_CHECKING:
    from sentry_sdk._types import DataCollectionUserOptions

# The playground handles secrets by design: client secrets, codes, verifiers,
# tokens and keys. Request bodies, query strings, cookies and frame variables
# can hold them. The sentry-sdk denylist does not catch names such as code or
# code_verifier, so these categories are not collected at all. Only a few
# headers are kept: Referer, for example, holds a URL with its query string.
DATA_COLLECTION: "DataCollectionUserOptions" = {
    "user_info": False,
    "cookies": {"mode": "off"},
    "http_headers": {
        "request": {
            "mode": "allowlist",
            "terms": ["accept", "content-type", "host", "user-agent"],
        }
    },
    "http_bodies": [],
    "url_query_params": {"mode": "off"},
    "stack_frame_variables": False,
}


def setup_sentry() -> None:
    """Report the errors to Sentry when SENTRY_DSN is set."""
    if not os.environ.get("SENTRY_DSN"):
        return
    if sentry_sdk is None:
        raise RuntimeError(
            "SENTRY_DSN is set, but sentry-sdk is not installed. "
            "Install the sentry extra."
        )

    version = importlib.metadata.version("auth-client-playground")
    sentry_sdk.init(
        release=os.environ.get("SENTRY_RELEASE") or f"auth-client-playground@{version}",
        data_collection=DATA_COLLECTION,
        # Without it, the SDK adds sentry-trace and baggage headers to the
        # requests sent to the provider, even when tracing is off.
        trace_propagation_targets=[],
        # Only the errors are sent. Without a sampler, a visitor could turn
        # tracing on with a sentry-trace header.
        traces_sampler=lambda context: 0,
        auto_session_tracking=False,
    )
