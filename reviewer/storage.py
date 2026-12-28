"""Relational storage shared by the web application and extraction worker."""

from sqlalchemy import (
    JSON, CheckConstraint, Column, ForeignKey, Integer, MetaData, String,
    Table, Text, create_engine, event,
)


metadata = MetaData()
users = Table(
    "users", metadata,
    Column("id", Integer, primary_key=True),
    Column("username", String(40), unique=True, nullable=False),
    Column("password_hash", String(255), nullable=False),
    Column("role", String(12), nullable=False),
    CheckConstraint("role IN ('admin', 'reader')"),
)
books = Table(
    "books", metadata,
    Column("id", Integer, primary_key=True),
    Column("title", String(160), nullable=False),
    Column("author", String(100), nullable=False),
    Column("description", String(500), nullable=False),
    Column("pages", JSON, nullable=False),
    Column("draft", JSON(none_as_null=True)),
    Column("published", JSON(none_as_null=True)),
    Column("revision", Integer, nullable=False, default=0),
    Column("status", String(12), nullable=False, index=True),
    Column("job_token", String(32)),
    Column("heartbeat", Integer),
    Column("completed_chunks", Integer, nullable=False, default=0),
    Column("total_chunks", Integer, nullable=False),
    Column("work", JSON, nullable=False),
    Column("error", Text),
    Column("created_at", Integer, nullable=False),
    Column("published_at", Integer),
    CheckConstraint("status IN ('queued', 'running', 'ready', 'failed')"),
)
reviews = Table(
    "reviews", metadata,
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("book_id", ForeignKey("books.id", ondelete="CASCADE"), primary_key=True),
    Column("node_id", String(48), primary_key=True),
    Column("level", String(12), nullable=False),
    Column("due_at", Integer, nullable=False, index=True),
    Column("updated_at", Integer, nullable=False),
    CheckConstraint("level IN ('new', 'forgot', 'unclear', 'known')"),
)


def open_engine(url):
    engine = create_engine(url, pool_pre_ping=True, hide_parameters=True)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def configure_sqlite(connection, _record):
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 5000")
    return engine
