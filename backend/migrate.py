"""Pending schema changes for the existing production database.

Every deploy runs this. Each change here runs once: after a deploy has applied it, it is removed, so with nothing
pending a deploy does not touch the database.
"""
import logging
import os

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
    # The websites allowed to show the customer page in a frame, edited in Settings (customer_page_embed_sites). On dev
    # it starts with the list the infra settings had, and the website that embeds it. Remove after a deploy ran it.
    with engine.begin() as connection:
        from models import CustomerPageEmbedSite
        CustomerPageEmbedSite.__table__.create(connection, checkfirst=True)
        if os.getenv("ENVIRONMENT", "dev") == "dev":
            for origin in ("http://127.0.0.1:4321", "http://localhost:4321", "https://d106rx0ot8ijyc.cloudfront.net",
                           "https://d2m0y6bhjo68uz.cloudfront.net"):
                connection.execute(text("INSERT INTO customer_page_embed_sites (origin) VALUES (:origin) ON CONFLICT DO NOTHING"),
                                   {"origin": origin})
    # Mover or broker on each company (every existing company is a mover), and the broker areas tables. Remove after a
    # deploy ran it.
    with engine.begin() as connection:
        add_column(connection, 'companies', 'company_type', "VARCHAR(10) NOT NULL DEFAULT 'mover'")
        from models import BrokerRoute, BrokerRouteArea, BrokerRouteMover
        for model in (BrokerRoute, BrokerRouteArea, BrokerRouteMover):
            model.__table__.create(connection, checkfirst=True)
    # The pickup window's last day on each job (empty: the move date alone). Remove after a deploy ran it.
    with engine.begin() as connection:
        add_column(connection, 'lead_jobs', 'pickup_window_end', "DATE")
    # Who hosts each company's sender mailbox (empty: SES, as before). Remove after a deploy ran it.
    with engine.begin() as connection:
        add_column(connection, 'companies', 'mail_provider', "VARCHAR(20) NOT NULL DEFAULT ''")
    # The Google codes on each company using Gmail. Remove after a deploy ran it.
    with engine.begin() as connection:
        add_column(connection, 'companies', 'gmail_client_id', "VARCHAR(255)")
        add_column(connection, 'companies', 'gmail_client_secret', "VARCHAR(255)")
        add_column(connection, 'companies', 'gmail_refresh_token', "TEXT")
    # Emails from the companies' Gmail, saved once and linked to each of their leads. Remove after a deploy ran it.
    with engine.begin() as connection:
        add_column(connection, 'companies', 'gmail_pubsub_topic', "VARCHAR(255)")
        add_column(connection, 'companies', 'gmail_history_id', "VARCHAR(30)")
        add_column(connection, 'companies', 'gmail_watch_expires_at', "TIMESTAMP")
        from models import Email, EmailLead
        for model in (Email, EmailLead):
            model.__table__.create(connection, checkfirst=True)
    # The work queue's Unanswered Emails. Remove after a deploy ran it.
    with engine.begin() as connection:
        from models import EmailState
        EmailState.__table__.create(connection, checkfirst=True)
    # Long distance trips (their own tables; leads and jobs are only read). Remove after a deploy ran it.
    with engine.begin() as connection:
        from models import DispatchTrip, DispatchTripJob, TripLocation
        for model in (TripLocation, DispatchTrip, DispatchTripJob):
            model.__table__.create(connection, checkfirst=True)
    # The Messenger chat switch on each lead (every existing lead starts on). Remove after a deploy ran it.
    with engine.begin() as connection:
        add_column(connection, 'leads', 'messenger_chat_enabled', "BOOLEAN NOT NULL DEFAULT TRUE")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    migrate()
