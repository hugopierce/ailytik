"""Talks to customers' PostgreSQL databases."""

import psycopg

from ..errors import AppError


def connect(credentials: dict) -> psycopg.Connection:
    return psycopg.connect(
        host=credentials["host"],
        port=credentials["port"],
        dbname=credentials["database"],
        user=credentials["user"],
        password=credentials["password"],
        sslmode=credentials["sslmode"],
        connect_timeout=8,
        application_name="ailytik",
        options="-c default_transaction_read_only=on -c statement_timeout=15000",
    )


def test_connection(credentials: dict) -> None:
    try:
        with connect(credentials) as conn:
            conn.execute("SELECT 1")
    except psycopg.Error as e:
        detail = str(e).strip()
        if credentials["password"]:
            detail = detail.replace(credentials["password"], "***")
        raise AppError(422, "connection_failed", "Could not connect to the database.", detail=detail[:500]) from None
