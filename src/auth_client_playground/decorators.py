from collections.abc import Callable
from functools import wraps
from typing import Any
from typing import overload

from flask import redirect
from flask import url_for
from flask.typing import ResponseReturnValue

import auth_client_playground

View = Callable[..., ResponseReturnValue]


@overload
def server_config_needed(f: View, *, client_needed: bool = True) -> View: ...


@overload
def server_config_needed(
    f: None = None, *, client_needed: bool = True
) -> Callable[[View], View]: ...


def server_config_needed(
    f: View | None = None, *, client_needed: bool = True
) -> View | Callable[[View], View]:
    """Ensure server is configured and metadata is loaded.

    If client_needed is True, also ensures OAuth client is configured.
    """

    def decorator(func: View) -> View:
        @wraps(func)
        def decorated_function(*args: Any, **kwargs: Any) -> ResponseReturnValue:
            from auth_client_playground.endpoints import load_server_metadata

            if not auth_client_playground.is_server_configured():
                return redirect(url_for("routes.configure_server"))

            load_server_metadata()

            if client_needed and not auth_client_playground.is_client_configured():
                return redirect(url_for("routes.configure_client"))

            return func(*args, **kwargs)

        return decorated_function

    if f is None:
        return decorator
    else:
        return decorator(f)
