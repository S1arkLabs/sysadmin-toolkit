"""Small storage boundary: SQLite for demo, PostgreSQL for server deployments."""
from contextlib import contextmanager
import sqlite3


class StorageError(RuntimeError):
    """Database failure without DSN, query parameters or private data."""


class StorageIntegrityError(StorageError):
    """Constraint violation."""


class PostgresConnection:
    """Static application queries use qmark placeholders, binding all values."""
    def __init__(self, connection):
        self.connection = connection

    def execute(self, query, parameters=()):
        return self.connection.execute(query.replace("?", "%s"), parameters)

    def executemany(self, query, parameters):
        with self.connection.cursor() as cursor:
            cursor.executemany(query.replace("?", "%s"), parameters)


@contextmanager
def postgres_connection(dsn):
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:
        raise StorageError("Install PostgreSQL support using .[postgres]") from exc
    try:
        with psycopg.connect(dsn, connect_timeout=5, row_factory=dict_row) as conn:
            if conn.info.encoding.lower() not in ("utf-8", "utf8"):
                raise StorageError("PostgreSQL database must use UTF-8 encoding")
            yield PostgresConnection(conn)
    except psycopg.IntegrityError as exc:
        raise StorageIntegrityError("Database constraint violation") from exc
    except psycopg.Error as exc:
        raise StorageError("PostgreSQL connection or query failed") from exc


@contextmanager
def sqlite_connection(path):
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()
