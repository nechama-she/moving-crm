"""Pending schema changes for the existing production database.

Every deploy runs this. Each change here runs once: after a deploy has applied it, it is removed, so with nothing
pending a deploy does not touch the database.
"""
import logging

from sqlalchemy import text

from database import engine

logger = logging.getLogger("migrate")


def add_column(connection, table, column, kind):
    """Adds the column only when it is missing: the ALTER locks the whole table even when the column exists,
    which on a live database waits on (or deadlocks with) the requests using it."""
    if not connection.execute(text("SELECT 1 FROM information_schema.columns WHERE table_name = :table AND column_name = :column"),
                              {'table': table, 'column': column}).first():
        connection.execute(text(f'ALTER TABLE {table} ADD COLUMN {column} {kind}'))


def migrate() -> None:
    # The automated Messenger/Instagram messages' templates, per company (new, empty columns). Remove after a deploy
    # ran it.
    with engine.begin() as connection:
        for column in ('welcome_meta', 'rep_assignment_meta', 'day2_followup_meta', 'day3_followup_meta'):
            add_column(connection, 'company_message_templates', column, "TEXT NOT NULL DEFAULT ''")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    migrate()
