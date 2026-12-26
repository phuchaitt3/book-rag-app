"""Which errors another try may clear. In a module of its own, so that the check of the vectors
does not load the PDF parser with it."""

import socket
from urllib.error import HTTPError, URLError

from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError

# What Postgres says about itself: connection lost (08), shutting down, crashed or starting (57P).
# SQLAlchemy reports these as a plain `DBAPIError`, or not at all while connecting.
_DATABASE_AWAY = ("08", "57P")


def is_transient(exc: BaseException) -> bool:
    """Connection errors, timeouts and server-side HTTP errors; bad input is not transient."""
    if isinstance(exc, HTTPError):
        return exc.code >= 500 or exc.code == 429
    from_database = exc.orig if isinstance(exc, DBAPIError) else exc
    if str(getattr(from_database, "sqlstate", None)).startswith(_DATABASE_AWAY):
        return True
    # A name that is not found (its container is down), or a plain error: asyncio raises that one
    # when a name has several addresses and all refuse. A missing file has a class of its own.
    if type(exc) in (socket.gaierror, OSError):
        return True
    return isinstance(
        exc, ConnectionError | TimeoutError | URLError | OperationalError | InterfaceError
    )
