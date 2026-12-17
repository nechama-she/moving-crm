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
    # The Messenger chat switch on each lead, company and user (all start on). Remove after a deploy ran it.
    with engine.begin() as connection:
        for table in ('leads', 'companies', 'users'):
            add_column(connection, table, 'messenger_chat_enabled', "BOOLEAN NOT NULL DEFAULT TRUE")
    # Messenger and Instagram chats connected in the CRM: their customer ids go on the lead. Remove after a deploy ran it.
    with engine.begin() as connection:
        add_column(connection, 'leads', 'instagram_user_id', "VARCHAR(100)")
        connected_chat_ids_to_leads(connection)
    # The Bill of Lading form each company uploads in settings: its PDF, pages and fields. Remove after a deploy ran it.
    with engine.begin() as connection:
        from models import BillOfLadingForm, BillOfLadingFormField, BillOfLadingFormPage
        for model in (BillOfLadingForm, BillOfLadingFormPage, BillOfLadingFormField):
            model.__table__.create(connection, checkfirst=True)
    # The Bill of Lading form's name, use, moves and include switch, as on every company document. Remove after a deploy
    # ran it.
    with engine.begin() as connection:
        add_column(connection, 'bill_of_lading_forms', 'title', "VARCHAR(200) NOT NULL DEFAULT 'Bill of Lading form'")
        add_column(connection, 'bill_of_lading_forms', 'used_in', "VARCHAR(30) NOT NULL DEFAULT 'bill_of_lading'")
        add_column(connection, 'bill_of_lading_forms', 'move_type', "VARCHAR(30) NOT NULL DEFAULT 'Long Distance'")
        add_column(connection, 'bill_of_lading_forms', 'enabled', "BOOLEAN NOT NULL DEFAULT FALSE")
    # Email templates beside the text ones: each template's channel (every existing one is a text) and subject, and the
    # company's own subject. Remove after a deploy ran it.
    with engine.begin() as connection:
        add_column(connection, 'message_templates', 'channel', "VARCHAR(10) NOT NULL DEFAULT 'sms'")
        add_column(connection, 'message_templates', 'subject', "VARCHAR(998) NOT NULL DEFAULT ''")
        add_column(connection, 'message_template_overrides', 'subject', "VARCHAR(998) NOT NULL DEFAULT ''")
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_message_templates_channel ON message_templates (channel)"))
    # A template for one company only (blank: every company, as every existing one). Remove after a deploy ran it.
    with engine.begin() as connection:
        add_column(connection, 'message_templates', 'company_id', "VARCHAR(36) REFERENCES companies(id) ON DELETE CASCADE")
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_message_templates_company_id ON message_templates (company_id)"))
    # The lead priorities each duplication rule does not copy. Remove after a deploy ran it.
    with engine.begin() as connection:
        from models import LeadDuplicationRuleExcludedPriority
        LeadDuplicationRuleExcludedPriority.__table__.create(connection, checkfirst=True)
    # admin@gorillamove.com was locked out: a temporary password (given to them; they choose their own at their next
    # login). Only the existing account's password changes. Once ever per database, kept by its app_settings row, so a
    # later deploy never undoes the password they chose. Remove after a deploy ran it.
    with engine.begin() as connection:
        first_time = connection.execute(text(
            "INSERT INTO app_settings (key, value) VALUES ('migration.admin_password_reset_2026_12_15', 'done')"
            " ON CONFLICT DO NOTHING RETURNING key")).first()
        if first_time:
            unlocked = connection.execute(text(
                "UPDATE users SET must_change_password = TRUE,"
                " password_hash = '$2b$12$iSGIO80FzII7YYbnuSFkOeNAxHiJqESWwg.lcRIof6fnDHCpSpcBS'"
                " WHERE LOWER(email) = 'admin@gorillamove.com' RETURNING id")).first()
            logger.info("admin@gorillamove.com password reset" if unlocked else "admin@gorillamove.com not found: nothing changed")


# Per lead, its Messenger and Instagram chats connected in the CRM (communication_associations).
CONNECTED_CHATS = (
    "SELECT a.lead_id,"
    " COUNT(DISTINCT a.client_identifier) AS ids, MIN(a.client_identifier) AS client_id,"
    " COUNT(DISTINCT a.client_identifier) FILTER (WHERE a.channel = 'messenger') AS messenger_ids,"
    " MIN(a.client_identifier) FILTER (WHERE a.channel = 'messenger') AS messenger_id,"
    " COUNT(DISTINCT a.client_identifier) FILTER (WHERE a.channel = 'instagram') AS instagram_ids,"
    " MIN(a.client_identifier) FILTER (WHERE a.channel = 'instagram') AS instagram_id"
    " FROM communication_associations a WHERE a.channel IN ('messenger', 'instagram') GROUP BY a.lead_id"
)
ONE_CHAT = "chats.ids = 1"
BOTH_CHATS = "chats.ids = 2 AND chats.messenger_ids = 1 AND chats.instagram_ids = 1"


def _free(value: str) -> str:
    """The id fits the column and belongs to this lead alone: no other lead has it, nor is it connected to another."""
    return (f"({value} <> '' AND LENGTH({value}) <= 100"
            f" AND NOT EXISTS (SELECT 1 FROM leads other WHERE other.id <> leads.id"
            f" AND (other.facebook_user_id = {value} OR other.instagram_user_id = {value}))"
            f" AND NOT EXISTS (SELECT 1 FROM communication_associations link WHERE link.client_identifier = {value}"
            f" AND link.channel IN ('messenger', 'instagram') AND link.lead_id <> leads.id))")


def connected_chat_ids_to_leads(connection) -> None:
    """Each lead's Messenger or Instagram chat connected in the CRM: its customer id goes on the lead, as on a lead that
    came with it. One chat: its id in facebook_user_id. One Messenger and one Instagram chat: the Messenger id in
    facebook_user_id, the Instagram id in instagram_user_id. Only empty fields are filled (an id already on a lead never
    changes), and only with an id that is this lead's alone. Every other lead with connected chats is left as it is and
    listed in the log. The lead's last-updated time stays. Running it again changes nothing already done."""
    one = connection.execute(text(
        f"UPDATE leads SET facebook_user_id = chats.client_id FROM ({CONNECTED_CHATS}) chats"
        f" WHERE leads.id = chats.lead_id AND {ONE_CHAT} AND COALESCE(leads.facebook_user_id, '') = ''"
        f" AND {_free('chats.client_id')}"
        " RETURNING leads.id")).scalars().all()
    both = connection.execute(text(
        f"UPDATE leads SET facebook_user_id = chats.messenger_id, instagram_user_id = chats.instagram_id"
        f" FROM ({CONNECTED_CHATS}) chats WHERE leads.id = chats.lead_id AND {BOTH_CHATS}"
        " AND COALESCE(leads.facebook_user_id, '') IN ('', chats.messenger_id)"
        " AND COALESCE(leads.instagram_user_id, '') = ''"
        f" AND {_free('chats.messenger_id')} AND {_free('chats.instagram_id')}"
        " RETURNING leads.id")).scalars().all()
    logger.info("Connected chat ids put on %s leads with one chat and %s leads with a Messenger and an Instagram chat",
                len(one), len(both))
    left = connection.execute(text(
        "SELECT leads.id, leads.facebook_user_id, leads.instagram_user_id,"
        " (SELECT STRING_AGG(link.channel || ' ' || link.client_identifier, ', ') FROM communication_associations link"
        " WHERE link.lead_id = leads.id AND link.channel IN ('messenger', 'instagram'))"
        f" FROM leads JOIN ({CONNECTED_CHATS}) chats ON chats.lead_id = leads.id"
        f" WHERE NOT ({ONE_CHAT} AND COALESCE(leads.facebook_user_id, '') = chats.client_id)"
        f" AND NOT ({BOTH_CHATS} AND COALESCE(leads.facebook_user_id, '') = chats.messenger_id"
        " AND COALESCE(leads.instagram_user_id, '') = chats.instagram_id)")).all()
    for lead_id, facebook_id, instagram_id, connected in left:
        logger.warning("Lead %s left as it is: Facebook id %r, Instagram id %r, connected chats %s",
                       lead_id, facebook_id or "", instagram_id or "", connected)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    migrate()
