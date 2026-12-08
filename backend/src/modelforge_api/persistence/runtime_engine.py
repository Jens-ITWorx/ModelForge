"""Identity registry for Engines constructed by the application process.

Alembic creates its own Engine and is intentionally absent. This registry is only a SQLite/test
and accidental-misuse defense; PostgreSQL permissions and triggers are the production boundary.
"""

from __future__ import annotations

from weakref import WeakSet

from sqlalchemy.engine import Connection, Engine

_APPLICATION_ENGINES: WeakSet[Engine] = WeakSet()


def register_application_engine(engine: Engine) -> Engine:
    _APPLICATION_ENGINES.add(engine)
    return engine


def is_application_connection(connection: Connection) -> bool:
    return connection.engine in _APPLICATION_ENGINES
