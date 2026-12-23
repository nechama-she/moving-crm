import uuid
import json
import re
from datetime import datetime

from sqlalchemy import Column, String, Text, DateTime, Date, ForeignKey, ForeignKeyConstraint, Integer, BigInteger, Boolean, UniqueConstraint, LargeBinary, Numeric, Float, Index, exists, text
from sqlalchemy.orm import column_property, declarative_base, relationship, validates
from sqlalchemy import event
from sqlalchemy.orm.base import NO_VALUE

from company_colors import resolve_company_color


def luhn_digit(digits):
    """The Luhn check digit for a string of digits (as on card numbers): catches a mistyped digit or two swapped ones."""
    total = 0
    for index, digit in enumerate(reversed(digits)):
        value = int(digit) * (2 if index % 2 == 0 else 1)
        total += value - 9 if value > 9 else value
    return str((10 - total % 10) % 10)


def generate_lead_number():
    """A lead's number: 10 random digits (not counting up, so it tells nothing and cannot be guessed) and a check digit."""
    import secrets
    digits = str(secrets.randbelow(9_000_000_000) + 1_000_000_000)
    return digits + luhn_digit(digits)


# Confirmation numbers: letters and digits without the look-alikes 0, O, 1, I and L.
CONFIRMATION_CHARACTERS = '23456789ABCDEFGHJKMNPQRSTUVWXYZ'


def generate_confirmation_number():
    """A payment's confirmation number: 10 random letters and digits, such as K7Q3X9M2PA."""
    import secrets
    return ''.join(secrets.choice(CONFIRMATION_CHARACTERS) for _ in range(10))


def job_number(lead, job):
    """A job's number: its lead's number and the job's place among the lead's jobs, such as 48213075526-1."""
    return f"{lead.number}-{job.job_order}"
from move_types import normalize_move_type

Base = declarative_base()


class CompanyDocument(Base):
    __tablename__ = 'company_documents'
    company_id = Column(String(36), ForeignKey('companies.id', ondelete='CASCADE'), primary_key=True)
    key = Column(String(80), primary_key=True)
    title = Column(String(200), nullable=False)
    body_html = Column(Text, nullable=False)
    move_type = Column(String(30), nullable=False, default='Long Distance')
    # Which paperwork the text goes with: its built part (filled from the move) followed by this text.
    used_in = Column(String(30), nullable=False, default='estimate', server_default='estimate')
    enabled = Column(Boolean, nullable=False, default=True)
    revision = Column(Integer, nullable=False, default=1)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class BillOfLadingForm(Base):
    """The Bill of Lading PDF a company uses, uploaded in settings: kept as it looks, with the fields placed on it
    (bill_of_lading_form_fields). One per company; uploading another replaces it."""
    __tablename__ = 'bill_of_lading_forms'
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    company_id = Column(String(36), ForeignKey('companies.id', ondelete='CASCADE'), nullable=False, unique=True)
    file_name = Column(String(255), nullable=False)
    pdf = Column(LargeBinary, nullable=False)
    uploaded_by = Column(String(36), ForeignKey('users.id', ondelete='SET NULL'))
    uploaded_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    # As on every company document: its name, the paperwork it goes with, the moves it is for, and whether it is included.
    title = Column(String(200), nullable=False, default='Bill of Lading form', server_default='Bill of Lading form')
    used_in = Column(String(30), nullable=False, default='bill_of_lading', server_default='bill_of_lading')
    move_type = Column(String(30), nullable=False, default='Long Distance', server_default='Long Distance')
    enabled = Column(Boolean, nullable=False, default=False, server_default='false')


class BillOfLadingFormPage(Base):
    """One page of an uploaded Bill of Lading form, and how its words were read to find the fields: 'text' (the PDF's
    own text), 'ocr' (a scan, read from its picture) or 'unread' (no words found: its fields are placed by hand)."""
    __tablename__ = 'bill_of_lading_form_pages'
    form_id = Column(String(36), ForeignKey('bill_of_lading_forms.id', ondelete='CASCADE'), primary_key=True)
    page = Column(Integer, primary_key=True)
    read_by = Column(String(10), nullable=False)


class BillOfLadingFormField(Base):
    """A spot on the uploaded form filled from the move: which detail goes there, and whether it must have a value.
    Its place is in shares of the page as shown (0 to 1, from the top left), so it fits any size the page is drawn at."""
    __tablename__ = 'bill_of_lading_form_fields'
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    form_id = Column(String(36), ForeignKey('bill_of_lading_forms.id', ondelete='CASCADE'), nullable=False, index=True)
    page = Column(Integer, nullable=False)
    # A key of bol_form_fields.SOURCES.
    source = Column(String(40), nullable=False)
    # For a signature and its date: which of the customer's signatures, from 1.
    signature_number = Column(Integer)
    left = Column(Float, nullable=False)
    top = Column(Float, nullable=False)
    width = Column(Float, nullable=False)
    height = Column(Float, nullable=False)
    mandatory = Column(Boolean, nullable=False, default=False)
    # The label on the form the field was found next to; empty when placed by hand.
    found_label = Column(String(200), nullable=False, default='')


class BillOfLadingSignature(Base):
    """One signature spot of a Bill of Lading, signed: the PDF with every spot signed so far, for the signed estimate
    it was filled from."""
    __tablename__ = 'bill_of_lading_signatures'
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    lead_id = Column(String(36), ForeignKey('leads.id'), nullable=False, index=True)
    job_id = Column(String(36), ForeignKey('lead_jobs.id'), nullable=False, index=True)
    estimate_signature_id = Column(String(36), ForeignKey('estimate_signatures.id'), nullable=False, index=True)
    # A fingerprint of the filled text the customer saw, so a signature only goes on the version they read.
    content_hash = Column(String(64), nullable=False)
    # Which of the form's signature spots this signs, top to bottom.
    spot = Column(Integer, nullable=False, default=0, server_default='0')
    pdf = Column(LargeBinary, nullable=False)
    signer_name = Column(String(200), nullable=False)
    signature = Column(Text, nullable=False)
    signed_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class SignedPdfArchive(Base):
    """A copy of every signed PDF, kept in S3 for the record. Written when a PDF is signed (or before its signature is
    removed) and read only by the staff archive page: nothing on the customer page reads it."""
    __tablename__ = 'signed_pdf_archive'
    __table_args__ = (UniqueConstraint('kind', 'signature_id', 'signed_at', name='uq_signed_pdf_archive_signing'),)
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    lead_id = Column(String(36), ForeignKey('leads.id'), nullable=False, index=True)
    job_id = Column(String(36), ForeignKey('lead_jobs.id'), nullable=False, index=True)
    # 'estimate' or 'bill_of_lading'; signature_id is that signature's row id.
    kind = Column(String(30), nullable=False)
    signature_id = Column(String(36), nullable=False)
    spot = Column(Integer)
    signer_name = Column(String(200), nullable=False)
    signed_at = Column(DateTime, nullable=False)
    s3_key = Column(Text, nullable=False)
    archived_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class DetachedSmartMovingLead(Base):
    """A SmartMoving opportunity whose lead was signed on the customer page: the lead no longer carries its id, so
    SmartMoving's updates find no lead, and a new lead is never created from it."""
    __tablename__ = 'detached_smartmoving_leads'
    smartmoving_id = Column(String(100), primary_key=True)
    lead_id = Column(String(36), ForeignKey('leads.id', ondelete='CASCADE'), nullable=False, index=True)
    detached_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class EstimateSignature(Base):
    __tablename__ = 'estimate_signatures'
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    lead_id = Column(String(36), ForeignKey('leads.id'), nullable=False, index=True)
    job_id = Column(String(36), ForeignKey('lead_jobs.id'), nullable=False, index=True)
    snapshot = Column(Text, nullable=False)
    pdf = Column(LargeBinary, nullable=False)
    signer_name = Column(String(200))
    signature = Column(Text)
    # Inventory report used for this estimate (LeadLiveSwitch spark_history id).
    report_id = Column(Text)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    signed_at = Column(DateTime)
    # Set once, by the move of inventories into their tables, for an estimate that showed as signed then: the
    # fingerprint of the move as it stood after that move. It shows as signed while the move still matches it.
    migrated_state = Column(String(64))


class CustomerActivityKind(Base):
    """What a Customer Activity event can be, and how the work queue words it (customer_activity_log.KINDS)."""
    __tablename__ = 'customer_activity_kinds'
    id = Column(Integer, primary_key=True, autoincrement=False)
    label = Column(String(100), nullable=False)


class CustomerActivity(Base):
    """What happened on customer pages, for the work queue's Customer Activity: one row per event, added and never
    changed. spot: which Bill of Lading signature, from 1."""
    __tablename__ = 'customer_activity'
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    lead_id = Column(String(36), ForeignKey('leads.id', ondelete='CASCADE'), nullable=False, index=True)
    job_id = Column(String(36), ForeignKey('lead_jobs.id', ondelete='CASCADE'), nullable=False, index=True)
    kind_id = Column(Integer, ForeignKey('customer_activity_kinds.id'), nullable=False)
    spot = Column(Integer)
    # Who did it: the signer's name, or the customer or rep who made the change; by_rep when it was the rep.
    actor = Column(String(200), nullable=False, default='', server_default='')
    by_rep = Column(Boolean, nullable=False, default=False, server_default='false')
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)


class CustomerPageState(Base):
    """The work queue's Customer page and Customer chat cards: one row per lead, its customer's latest step on the
    page (customer_page_states: 1 opened, 2 verified, 3 chat) and when. A step only moves it forward; a text or call
    from the rep, or Ignore, deletes it."""
    __tablename__ = 'customer_page_states'
    lead_id = Column(String(36), ForeignKey('leads.id', ondelete='CASCADE'), primary_key=True)
    job_id = Column(String(36), ForeignKey('lead_jobs.id', ondelete='CASCADE'), nullable=False)
    state = Column(Integer, nullable=False)
    # An Opened row whose customer asked for a verification code: how it was sent, 'sms' or 'email'.
    code_channel = Column(String(10))
    at = Column(DateTime(timezone=True), nullable=False)


class Notice(Base):
    """The bell's notices (notice_store.py), kept 30 days: one row per subject and rep (key), its latest. It holds what the
    notice is about, and whose lead it was when the notice came."""
    __tablename__ = 'notices'
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    key = Column(String(120), nullable=False, unique=True)
    kind = Column(String(20), nullable=False)  # activity, customer_page, meeting, email, message, lead, assigned
    lead_id = Column(String(36), ForeignKey('leads.id', ondelete='CASCADE'), index=True)
    job_id = Column(String(36), ForeignKey('lead_jobs.id', ondelete='CASCADE'), index=True)
    activity_id = Column(String(36), ForeignKey('customer_activity.id', ondelete='CASCADE'), index=True)
    meeting_id = Column(String(36), ForeignKey('walkthrough_requests.id', ondelete='CASCADE'), index=True)
    email_id = Column(String(36), ForeignKey('emails.id', ondelete='CASCADE'), index=True)
    # The lead's rep when the notice came (none: unassigned); it stays when the lead goes to someone else. An assigned
    # lead's notice (kind assigned) is only for this user.
    rep_id = Column(String(36), ForeignKey('users.id', ondelete='CASCADE'), index=True)
    # A message's channel, or how a customer page's verification code was sent.
    channel = Column(String(20))
    # The customer page's step, or that a meeting was rescheduled.
    detail = Column(String(30))
    # The customer's message (its start): messages are not in this database.
    text = Column(Text)
    created_at = Column(DateTime, nullable=False, index=True)


class WorkQueueCardOrder(Base):
    """Each user's order of the Sales Work Queue cards: one row per card they placed. Cards without a row keep their
    default place."""
    __tablename__ = 'work_queue_card_order'
    user_id = Column(String(36), ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    card = Column(String(40), primary_key=True)
    position = Column(Integer, nullable=False)


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now()


# ---------------------------------------------------------------------------
# Companies
# ---------------------------------------------------------------------------
class Company(Base):
    __tablename__ = "companies"
    __table_args__ = (
        Index("uq_companies_default", "is_default_company", unique=True,
              postgresql_where=text("is_default_company = true"),
              sqlite_where=text("is_default_company = 1")),
    )

    id = Column(String(36), primary_key=True, default=_uuid)
    name = Column(String(255), nullable=False, unique=True)
    color = Column(String(7))
    logo = Column(Text, nullable=True)
    customer_questions = Column(Text, nullable=True)
    phone = Column(String(30))
    office_address = Column(Text, nullable=False, default="", server_default="")
    dot_number = Column(String(30), nullable=False, default="", server_default="")
    mc_number = Column(String(30), nullable=False, default="", server_default="")
    # Shown in message templates (@CompanyWebsite).
    website = Column(String(255), nullable=False, default="", server_default="")
    # The shipment's valuation, per lb, printed on work orders.
    valuation_per_lb = Column(Numeric(6, 2))
    # Customer emails (e.g. portal codes) are sent from this address via SES; its domain must be verified in SES.
    sender_email = Column(String(255))
    # "google": the sender mailbox is on Google Workspace and the CRM sends through its Gmail; empty: through SES.
    mail_provider = Column(String(20), nullable=False, default="", server_default="")
    # The Google codes the company's Gmail is connected with (Google Cloud > Clients). The secret is never sent back.
    gmail_client_id = Column(String(255))
    gmail_client_secret = Column(String(255))
    # Google's lasting token from the company's Connect Gmail sign-in; never sent back.
    gmail_refresh_token = Column(Text)
    # Gmail's new-mail notices: the company's Pub/Sub topic (projects/<project>/topics/<name>), the mailbox's place in
    # its changes (the last one read), and when Gmail stops the notices unless renewed (every day).
    gmail_pubsub_topic = Column(String(255))
    gmail_history_id = Column(String(30))
    gmail_watch_expires_at = Column(DateTime)
    facebook_page_id = Column(String(100), unique=True, index=True)
    aircall_number_id = Column(String(50))
    aircall_name = Column(String(255))
    dispatches_for_company_id = Column(String(36), ForeignKey("companies.id"), nullable=True, index=True)
    samrtmoving_branch_id = Column(String(100))
    granot_api_id = Column(String(100))
    granot_mover_ref = Column(String(100))
    timezone = Column(String(50), default="America/New_York")
    is_default_company = Column(Boolean, nullable=False, default=False, server_default="false")
    # "mover" moves the jobs; "broker" only quotes: its leads go to the movers set in broker_routes.
    company_type = Column(String(10), nullable=False, default="mover", server_default="mover")
    # Off: meta-webhook does not call the chat for the Messenger and Instagram messages to this company's page.
    messenger_chat_enabled = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    created_at = Column(DateTime(timezone=True), default=_now)

    users = relationship("UserCompany", back_populates="company")
    leads = relationship("Lead", back_populates="company")

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "color": resolve_company_color(self.name, self.color),
            "logo": self.logo or "",
            "phone": self.phone or "",
            "office_address": self.office_address or "",
            "dot_number": self.dot_number or "",
            "mc_number": self.mc_number or "",
            "website": self.website or "",
            "valuation_per_lb": float(self.valuation_per_lb) if self.valuation_per_lb is not None else None,
            "sender_email": self.sender_email or "",
            "mail_provider": self.mail_provider or "",
            "gmail_client_id": self.gmail_client_id or "",
            "has_gmail_client_secret": bool(self.gmail_client_secret),
            "gmail_connected": bool(self.gmail_refresh_token),
            "gmail_pubsub_topic": self.gmail_pubsub_topic or "",
            "facebook_page_id": self.facebook_page_id or "",
            "aircall_number_id": self.aircall_number_id or "",
            "aircall_name": self.aircall_name or "",
            "samrtmoving_branch_id": self.samrtmoving_branch_id or "",
            "dispatches_for_company_id": self.dispatches_for_company_id or "",
            "granot_api_id": self.granot_api_id or "",
            "granot_mover_ref": self.granot_mover_ref or "",
            "timezone": self.timezone or "America/New_York",
            "is_default_company": bool(self.is_default_company),
            "company_type": self.company_type or "mover",
            "messenger_chat_enabled": self.messenger_chat_enabled is not False,
            "created_at": self.created_at.isoformat() if self.created_at else "",
        }


class BrokerRoute(Base):
    """A broker's area: for moves of move_type picking up in its areas, the broker's lead goes to its movers."""
    __tablename__ = "broker_routes"

    id = Column(String(36), primary_key=True, default=_uuid)
    broker_company_id = Column(String(36), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    # Local, Long Distance or All.
    move_type = Column(String(20), nullable=False, default="All")
    sort_order = Column(Integer, nullable=False, default=0)

    areas = relationship("BrokerRouteArea", cascade="all, delete-orphan", lazy="selectin",
                         order_by="[BrokerRouteArea.state, BrokerRouteArea.zip_code]")
    movers = relationship("BrokerRouteMover", cascade="all, delete-orphan", lazy="selectin")


class BrokerRouteArea(Base):
    """One pickup state per row; a blank ZIP code covers the whole state (as pricing book pickup areas)."""
    __tablename__ = "broker_route_areas"

    route_id = Column(String(36), ForeignKey("broker_routes.id", ondelete="CASCADE"), primary_key=True)
    state = Column(String(2), primary_key=True)
    zip_code = Column(String(5), primary_key=True, default="", server_default="")


class BrokerRouteMover(Base):
    __tablename__ = "broker_route_movers"

    route_id = Column(String(36), ForeignKey("broker_routes.id", ondelete="CASCADE"), primary_key=True)
    mover_company_id = Column(String(36), ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True, index=True)


class LeadDuplicationRule(Base):
    __tablename__ = "lead_duplication_rules"
    __table_args__ = (
        UniqueConstraint("source_company_id", "source_referral_source", "target_company_id", "target_referral_source", name="uq_lead_duplication_rule_route"),
    )

    id = Column(String(36), primary_key=True, default=_uuid)
    source_company_id = Column(String(36), ForeignKey("companies.id"), nullable=False, index=True)
    source_referral_source = Column(String(255), nullable=False, index=True)
    target_company_id = Column(String(36), ForeignKey("companies.id"), nullable=False, index=True)
    target_referral_source = Column(String(255), nullable=False)
    delay_minutes = Column(Integer, nullable=False, default=480)
    active = Column(Boolean, nullable=False, default=True, index=True)
    created_at = Column(DateTime(timezone=True), default=_now)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)

    source_company = relationship("Company", foreign_keys=[source_company_id])
    target_company = relationship("Company", foreign_keys=[target_company_id])
    excluded_priorities = relationship("LeadDuplicationRuleExcludedPriority", cascade="all, delete-orphan",
                                       passive_deletes=True, lazy="selectin", order_by="LeadDuplicationRuleExcludedPriority.priority")


class LeadDuplicationRuleExcludedPriority(Base):
    """A lead priority a duplication rule does not copy (Settings > Duplication rules): its copy is skipped."""
    __tablename__ = "lead_duplication_rule_excluded_priorities"

    rule_id = Column(String(36), ForeignKey("lead_duplication_rules.id", ondelete="CASCADE"), primary_key=True)
    priority = Column(Integer, ForeignKey("lead_priorities.number", ondelete="CASCADE"), primary_key=True)


class SmartMovingReferralSource(Base):
    """Local cache of SmartMoving referral-source IDs."""

    __tablename__ = "smartmoving_referral_sources"

    id = Column(String(36), primary_key=True)
    name = Column(String(255), nullable=False)
    normalized_name = Column(String(255), nullable=False, unique=True, index=True)
    is_lead_provider = Column(Boolean, nullable=False, default=False)
    is_public = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------
class User(Base):
    __tablename__ = "users"

    id = Column(String(36), primary_key=True, default=_uuid)
    email = Column(String(255), nullable=False, unique=True, index=True)
    name = Column(String(255), nullable=False)
    phone = Column(String(30), nullable=False, default="")
    smartmoving_rep_id = Column(String(100), index=True)
    aircall_number_id = Column(String(50))
    password_hash = Column(String(255), nullable=False)
    role = Column(String(20), nullable=False, default="sales_rep")
    system_permissions = Column(Text, nullable=True)
    manager_dispatch_id = Column(String(36), ForeignKey("users.id"), nullable=True, index=True)
    must_change_password = Column(Boolean, nullable=False, default=False)
    # When set, this rep's leads keep CRM priority and follow-up tasks; SmartMoving updates skip both.
    crm_managed_followups = Column(Boolean, nullable=False, default=False)
    # Off: meta-webhook does not call the chat for the Messenger and Instagram messages of the leads assigned to this user. Each user
    # sets their own (Settings > Messenger & Instagram chat).
    messenger_chat_enabled = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    # roles: admin, sales_rep, dispatch, foreman, system_user
    created_at = Column(DateTime(timezone=True), default=_now)

    companies = relationship("UserCompany", back_populates="user")

    def to_dict(self):
        perms = None
        if self.system_permissions:
            try:
                perms = json.loads(self.system_permissions)
            except Exception:
                perms = None
        return {
            "id": self.id,
            "email": self.email,
            "name": self.name,
            "phone": self.phone or "",
            "smartmoving_rep_id": self.smartmoving_rep_id or "",
            "aircall_number_id": self.aircall_number_id or "",
            "role": self.role,
            "system_permissions": perms,
            "manager_dispatch_id": self.manager_dispatch_id or "",
            "must_change_password": bool(self.must_change_password),
            "companies": [uc.company.to_dict() for uc in self.companies],
            "created_at": self.created_at.isoformat() if self.created_at else "",
        }


# ---------------------------------------------------------------------------
# User ↔ Company (many-to-many)
# ---------------------------------------------------------------------------
class UserCompany(Base):
    __tablename__ = "user_companies"

    user_id = Column(String(36), ForeignKey("users.id"), primary_key=True)
    company_id = Column(String(36), ForeignKey("companies.id"), primary_key=True)

    user = relationship("User", back_populates="companies")
    company = relationship("Company", back_populates="users")


# ---------------------------------------------------------------------------
# Admin Unavailability Windows
# ---------------------------------------------------------------------------
class AdminUnavailability(Base):
    __tablename__ = "admin_unavailability"

    id = Column(String(36), primary_key=True, default=_uuid)
    admin_user_id = Column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    start_at = Column(DateTime(timezone=True), nullable=False, index=True)
    end_at = Column(DateTime(timezone=True), nullable=False, index=True)
    reason = Column(Text)
    created_by = Column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=_now, index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "admin_user_id": self.admin_user_id,
            "start_at": self.start_at.isoformat() if self.start_at else "",
            "end_at": self.end_at.isoformat() if self.end_at else "",
            "reason": self.reason or "",
            "created_by": self.created_by,
            "created_at": self.created_at.isoformat() if self.created_at else "",
        }


class AdminUnavailabilityRep(Base):
    __tablename__ = "admin_unavailability_reps"

    id = Column(String(36), primary_key=True, default=_uuid)
    window_id = Column(String(36), ForeignKey("admin_unavailability.id"), nullable=False, index=True)
    rep_user_id = Column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=_now)


class RepAvailabilityWindow(Base):
    __tablename__ = "rep_availability_windows"

    id = Column(String(36), primary_key=True, default=_uuid)
    rep_user_id = Column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    start_at = Column(DateTime(timezone=True), nullable=False, index=True)
    end_at = Column(DateTime(timezone=True), nullable=False, index=True)
    reason = Column(Text)
    created_by = Column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=_now, index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "rep_user_id": self.rep_user_id,
            "start_at": self.start_at.isoformat() if self.start_at else "",
            "end_at": self.end_at.isoformat() if self.end_at else "",
            "reason": self.reason or "",
            "created_by": self.created_by,
            "created_at": self.created_at.isoformat() if self.created_at else "",
        }


# ---------------------------------------------------------------------------
# Leads
# ---------------------------------------------------------------------------
class Lead(Base):
    __tablename__ = "leads"

    id = Column(String(36), primary_key=True, default=_uuid)
    company_id = Column(String(36), ForeignKey("companies.id"), nullable=True, index=True)
    assigned_to = Column(String(36), ForeignKey("users.id"), nullable=True, index=True)

    full_name = Column(String(255), nullable=False, index=True)
    email = Column(String(255), index=True)
    phone = Column(String(30), index=True)
    source = Column(String(50), default="facebook")
    # sources: facebook, website, referral, manual
    facebook_user_id = Column(String(100), index=True)
    # A lead with both a Messenger and an Instagram chat: the Instagram id (the Messenger one is facebook_user_id).
    instagram_user_id = Column(String(100))
    # Off: meta-webhook does not call the chat for this lead's Messenger and Instagram messages (the switch in the lead's chat).
    messenger_chat_enabled = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    leadgen_id = Column(String(100), index=True)
    quote_number = Column(String(100), nullable=True)
    # The lead's own number (generate_lead_number); its jobs are numbered from it (job_number).
    number = Column(String(11), unique=True, nullable=False, default=generate_lead_number)
    smartmoving_id = Column(String(100), index=True, unique=True)
    inbox_url = Column(Text)
    notes = Column(Text)

    # Move details
    pickup_zip = Column(Text)
    delivery_zip = Column(Text)
    move_size = Column(Text)
    volume = Column(Numeric(12, 2))
    weight = Column(Numeric(12, 2))
    move_date = Column(Text)
    booked_move_date = Column(Date)
    move_type = Column(Text)

    @validates("move_type")
    def normalize_move_category(self, key, value):
        return normalize_move_type(value)

    service_type = Column(String(50))
    referral_source = Column(String(100))
    estimated_total = Column(Text)
    # One third-party payout for the lead, deducted from its payments before the rep's commission.
    third_party_payout_to = Column(String(255))
    third_party_payout_amount = Column(Numeric(12, 2))
    third_party_payout_paid = Column(Boolean)
    third_party_payout_paid_at = Column(String(40))

    status = Column(String(30), nullable=False, default="new", index=True)
    # new → contacted → quoted → booked → scheduled → completed | lost | cancelled
    priority = Column(Integer, nullable=False, default=0, index=True)
    # 0=normal, 1=high, 2=urgent

    created_time = Column(Text)
    created_at = Column(DateTime(timezone=True), default=_now)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)

    company = relationship("Company", back_populates="leads")
    assignee = relationship("User", foreign_keys=[assigned_to])
    # Extra phones and emails; phone and email above stay the main ones (texts, calls, SmartMoving).
    contacts = relationship("LeadContact", order_by="LeadContact.sort_order", cascade="all, delete-orphan", passive_deletes=True)
    payments = relationship("LeadPayment", order_by="LeadPayment.sort_order", cascade="all, delete-orphan", passive_deletes=True)

    def third_party_payout(self):
        return {
            "thirdPartyCommissionTo": self.third_party_payout_to or "",
            "thirdPartyCommissionAmount": float(self.third_party_payout_amount or 0),
            "thirdPartyCommissionPaid": bool(self.third_party_payout_paid),
            "thirdPartyCommissionPaidAt": self.third_party_payout_paid_at or "",
        }

    def estimated_total_data(self):
        return lead_estimated_total(self.lines_total, self.lines_discount, self.lineless_prices, self.estimated_total)

    def to_dict(self):
        estimated_total_data = self.estimated_total_data()

        payments_data = [row.to_dict() for row in self.payments]

        return {
            "id": self.id,
            "company_id": self.company_id,
            "assigned_to": self.assigned_to or "",
            "assigned_to_name": self.assignee.name if self.assignee else "",
            "assigned_to_role": self.assignee.role if self.assignee else "",
            "assigned_rep_aircall_number_id": self.assignee.aircall_number_id if self.assignee else "",
            "assigned_rep_phone": self.assignee.phone if self.assignee else "",
            "company_name": self.company.name if self.company else "",
            "company_phone": self.company.phone if self.company else "",
            "aircall_number_id": self.company.aircall_number_id if self.company else "",
            "leadgen_id": self.leadgen_id or "",
            "quote_number": self.quote_number or "",
            "number": self.number or "",
            "smartmoving_id": self.smartmoving_id or "",
            "full_name": self.full_name or "",
            "email": self.email or "",
            "phone_number": self.phone or "",
            "pickup_zip": self.pickup_zip or "",
            "delivery_zip": self.delivery_zip or "",
            "move_size": self.move_size or "",
            "volume": float(self.volume) if self.volume is not None else None,
            "weight": float(self.weight) if self.weight is not None else None,
            "when_is_the_move?": self.move_date or "",
            "booked_move_date": self.booked_move_date.isoformat() if self.booked_move_date else "",
            "move_type": normalize_move_type(self.move_type),
            "are_you_moving_within_the_state_or_out_of_state?": normalize_move_type(self.move_type),
            "created_time": self.created_time or "",
            "created_at": self.created_at.isoformat() if self.created_at else "",
            "inbox_url": self.inbox_url or "",
            "user_id": self.facebook_user_id or "",
            "source": self.source or "",
            "referral_source": self.referral_source or "",
            "service_type": self.service_type or "",
            "status": self.status or "new",
            "priority": self.priority or 0,
            "notes": self.notes or "",
            "estimatedTotal": estimated_total_data,
            "payments": payments_data,
            "thirdPartyPayout": self.third_party_payout(),
        }


class FirstContactState(Base):
    __tablename__ = "first_contact_states"
    lead_id = Column(String(36), ForeignKey("leads.id", ondelete="CASCADE"), primary_key=True)
    waiting_since = Column(DateTime(timezone=True), nullable=False, index=True)


class FirstContactResolution(Base):
    __tablename__ = "first_contact_resolutions"
    lead_id = Column(String(36), ForeignKey("leads.id", ondelete="CASCADE"), primary_key=True)
    contacted_at = Column(DateTime(timezone=True), nullable=False)
    evidence = Column(Text, nullable=True)
    recorded_at = Column(DateTime(timezone=True), nullable=True)


class MessageState(Base):
    __tablename__ = "message_states"
    __table_args__ = (
        Index("ix_message_states_status_ended", "conversation_ended", "ended_at"),
        Index("ix_message_states_status_order", "conversation_ended", text("occurred_at DESC"), "channel", "message_id"),
    )

    channel = Column(String(20), primary_key=True)
    message_id = Column(String(255), primary_key=True)
    lead_id = Column(String(36), ForeignKey("leads.id"), nullable=True, index=True)
    client_identifier = Column(String(255), nullable=False, index=True)
    company_identifier = Column(String(255), nullable=False, index=True)
    direction = Column(String(20), nullable=False)
    conversation_ended = Column(Boolean, nullable=False, default=False)
    ended_at = Column(DateTime(timezone=True), nullable=True)
    occurred_at = Column(DateTime(timezone=True), nullable=False, index=True)

    lead = relationship("Lead")


class MissedCallState(Base):
    __tablename__ = "missed_call_states"

    client_identifier = Column(String(255), primary_key=True)
    company_identifier = Column(String(255), primary_key=True)
    call_id = Column(String(255), nullable=False)
    lead_id = Column(String(36), ForeignKey("leads.id"), nullable=True, index=True)
    missed_count = Column(Integer, nullable=False, default=1)
    first_missed_at = Column(DateTime(timezone=True), nullable=False, index=True)
    latest_missed_at = Column(DateTime(timezone=True), nullable=False, index=True)

    lead = relationship("Lead")


class CommunicationAssociation(Base):
    __tablename__ = "communication_associations"

    channel = Column(String(20), primary_key=True)
    client_identifier = Column(String(255), primary_key=True)
    company_identifier = Column(String(255), primary_key=True)
    lead_id = Column(String(36), ForeignKey("leads.id"), nullable=False, index=True)
    company_id = Column(String(36), ForeignKey("companies.id"), nullable=False, index=True)
    created_by = Column(String(36), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)

    lead = relationship("Lead")
    company = relationship("Company")


class LeadUpdateLog(Base):
    __tablename__ = "lead_update_logs"

    id = Column(String(36), primary_key=True, default=_uuid)
    lead_id = Column(String(36), nullable=False, index=True)
    actor_user_id = Column(String(36), nullable=True, index=True)
    actor_name = Column(String(255))
    source = Column(String(50), nullable=False, default="api", index=True)
    method = Column(String(10), nullable=False)
    endpoint = Column(Text, nullable=False)
    event_type = Column(String(100), nullable=False, default="lead_update")
    request_payload = Column(Text)
    external_response = Column(Text)
    response_status = Column(Integer)
    error = Column(Text)
    sql_statements = Column(Text)
    created_at = Column(DateTime(timezone=True), default=_now, index=True)

    def to_dict(self):
        def parsed(value):
            if not value:
                return None
            try:
                return json.loads(value)
            except Exception:
                return value

        return {
            "id": self.id,
            "lead_id": self.lead_id,
            "actor_user_id": self.actor_user_id or "",
            "actor_name": self.actor_name or "",
            "source": self.source or "api",
            "method": self.method or "",
            "endpoint": self.endpoint or "",
            "event_type": self.event_type or "lead_update",
            "request": parsed(self.request_payload),
            "response": parsed(self.external_response),
            "request_payload": parsed(self.request_payload),
            "external_response": parsed(self.external_response),
            "response_status": self.response_status,
            "error": self.error or "",
            "sql": parsed(self.sql_statements) or [],
            "created_at": self.created_at.isoformat() if self.created_at else "",
        }


class LeadAttachment(Base):
    __tablename__ = "lead_attachments"

    report_deleted_at = Column(DateTime, nullable=True)
    liveswitch_panel_visible = Column(Boolean, nullable=False, default=False, server_default='false')
    id = Column(String(36), primary_key=True, default=_uuid)
    lead_id = Column(String(36), ForeignKey("leads.id"), nullable=False, index=True)
    job_id = Column(String(36), ForeignKey("lead_jobs.id"), nullable=True, index=True)
    file_name = Column(String(255), nullable=False)
    content_type = Column(String(120), nullable=False, default="application/octet-stream")
    file_size = Column(BigInteger, nullable=False, default=0)
    file_blob = Column(LargeBinary, nullable=False)
    external_url = Column(Text)
    is_external_link = Column(Boolean, nullable=False, default=False)
    external_source = Column(String(50), index=True)
    source_external_id = Column(String(255), index=True)
    uploaded_by = Column(String(36), ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "lead_id": self.lead_id,
            "job_id": self.job_id or "",
            "file_name": self.file_name or "",
            "content_type": self.content_type or "application/octet-stream",
            "file_size": self.file_size or 0,
            "external_url": self.external_url or "",
            "is_external_link": bool(self.is_external_link),
            "external_source": self.external_source or "",
            "source_external_id": self.source_external_id or "",
            "uploaded_by": self.uploaded_by or "",
            "created_at": self.created_at.isoformat() if self.created_at else "",
        }


class LeadJob(Base):
    __tablename__ = "lead_jobs"

    id = Column(String(36), primary_key=True, default=_uuid)
    # The pricing plan and move type this job matched, and a fingerprint of what the match used
    # (company, addresses, the company's plans and local routes); matched again only when that changes.
    pricing_plan_id = Column(String(36))
    # When the job got that pricing book: its valid days count from here.
    pricing_plan_at = Column(DateTime)
    pricing_move_type = Column(String(50))
    pricing_match_key = Column(String(64))
    # The plan's minimum billable cu ft for this job, stored once per plan match.
    minimum_cuft = Column(Integer)
    # The estimate copy a rep approved for signing; any saved change to the estimate clears it (estimate_approval.py).
    estimate_approved_id = Column(String(36))
    estimate_approved_at = Column(DateTime)
    lead_id = Column(String(36), ForeignKey("leads.id"), nullable=False, index=True)
    company_id = Column(String(36), ForeignKey("companies.id"), nullable=True, index=True)
    dispatch_company_id = Column(String(36), ForeignKey("companies.id"), nullable=True, index=True)
    job_order = Column(Integer, nullable=False, default=1)
    pickup_zip = Column(Text)
    delivery_zip = Column(Text)
    move_date = Column(Text)
    # The last day of the pickup window that starts on move_date; empty: move_date alone. Any change of
    # move_date clears it (_clear_pickup_window_end).
    pickup_window_end = Column(Date)
    booked_move_date = Column(Date)
    smartmoving_job_id = Column(String(100), index=True)
    foreman_id = Column(String(36), ForeignKey("users.id"), nullable=True, index=True)
    notes = Column(Text)
    customer_notes = Column(Text)
    foreman_notes = Column(Text)
    # Crew and schedule for the work order.
    crew_size = Column(Integer)
    trucks = Column(Integer)
    start_time = Column(String(20))
    estimated_hours = Column(Numeric(5, 2))
    travel_hours = Column(Numeric(5, 2))
    estimated_materials = Column(Text)
    customer_packing = Column(Text)
    customer_packing_package = Column(Text)
    price_calculated_at = Column(DateTime)
    price_refresh_attempted_at = Column(DateTime)
    price_refresh_error = Column(Text)
    price = Column(Numeric(12, 2))
    # The browser's driving distance from the company's office address to the pickup, for the out-of-area fee, and the
    # route it was measured for (delivery_fees.route_revision): a changed address or office measures again.
    out_of_area_meters = Column(Integer)
    out_of_area_revision = Column(String(64))
    # SmartMoving's total for this job, as its sync last sent it. Shown on the lead page only; our price is `price`.
    smartmoving_price = Column(Numeric(12, 2))
    stop_types = Column(Text)
    created_at = Column(DateTime(timezone=True), default=_now, index=True)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, index=True)

    lead = relationship("Lead", foreign_keys=[lead_id])
    company = relationship("Company", foreign_keys=[company_id])
    dispatch_company = relationship("Company", foreign_keys=[dispatch_company_id])
    foreman = relationship("User", foreign_keys=[foreman_id])
    charges = relationship("LeadJobCharge", back_populates="job", cascade="all, delete-orphan", order_by="LeadJobCharge.sort_order.asc(), LeadJobCharge.created_at.asc()")
    section_discounts = relationship("JobSectionDiscount", cascade="all, delete-orphan", passive_deletes=True)
    # Whether the job has a signed estimate with us: part of the job's own query (no query of its own).
    has_signed_estimate = column_property(exists().where(EstimateSignature.job_id == id, EstimateSignature.signed_at.isnot(None)))

    __table_args__ = (
        UniqueConstraint("lead_id", "job_order", name="uq_lead_jobs_lead_order"),
    )

    def _estimated_materials_data(self):
        try:
            parsed = json.loads(self.estimated_materials or "[]")
            return parsed if isinstance(parsed, list) else []
        except (TypeError, ValueError):
            return []

    def to_dict(self):
        return {
            "id": self.id,
            "lead_id": self.lead_id,
            "smartmoving_job_id": self.smartmoving_job_id or "",
            "foreman_id": self.foreman_id or "",
            "foreman_name": self.foreman.name if self.foreman else "",
            "notes": self.notes or "",
            "customer_notes": self.customer_notes or "",
            "foreman_notes": self.foreman_notes or "",
            "crew_size": self.crew_size,
            "trucks": self.trucks,
            "start_time": self.start_time or "",
            "estimated_hours": float(self.estimated_hours) if self.estimated_hours is not None else None,
            "travel_hours": float(self.travel_hours) if self.travel_hours is not None else None,
            "estimated_materials": self._estimated_materials_data(),
            "company_id": self.company_id,
            "company_name": self.company.name if self.company else "",
            "job_order": self.job_order,
            "number": job_number(self.lead, self),
            "pickup_zip": self.pickup_zip or "",
            "delivery_zip": self.delivery_zip or "",
            "move_date": self.move_date or "",
            "booked_move_date": self.booked_move_date.isoformat() if self.booked_move_date else "",
            "pickup_window_end": self.pickup_window_end.isoformat() if self.pickup_window_end else "",
            "price": float(self.price) if self.price is not None else None,
            "smartmoving_price": float(self.smartmoving_price) if self.smartmoving_price is not None else None,
            "charges": [row.to_dict() for row in self.charges],
            "created_at": self.created_at.isoformat() if self.created_at else "",
            "updated_at": self.updated_at.isoformat() if self.updated_at else "",
        }


def contact_key(kind, value):
    """How a phone or email is matched: a phone by its last 10 digits, an email trimmed and in lowercase."""
    if kind == 'phone':
        return re.sub(r'\D', '', value or '')[-10:]
    return (value or '').strip().lower()


class LeadContact(Base):
    """An extra phone or email of a lead. Calls, texts, search and the duplicate check match it like the main one."""
    __tablename__ = "lead_contacts"
    __table_args__ = (UniqueConstraint("lead_id", "kind", "normalized", name="uq_lead_contacts_value"),)

    id = Column(String(36), primary_key=True, default=_uuid)
    lead_id = Column(String(36), ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(10), nullable=False)  # 'phone' or 'email'
    value = Column(String(255), nullable=False)
    normalized = Column(String(255), nullable=False, index=True)  # contact_key(kind, value)
    sort_order = Column(Integer, nullable=False, default=0)

    def to_dict(self):
        return {"id": self.id, "kind": self.kind, "value": self.value}


class Email(Base):
    """An email of a company's Gmail with one of its leads, saved once (email_leads links it to each lead it shows on).
    sent_by_crm: the CRM sent it from a lead; its thread then belongs to that lead only."""
    __tablename__ = "emails"
    __table_args__ = (UniqueConstraint("company_id", "gmail_message_id", name="uq_emails_message"),)

    id = Column(String(36), primary_key=True, default=_uuid)
    company_id = Column(String(36), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    gmail_message_id = Column(String(255), nullable=False)
    thread_id = Column(String(255), nullable=False, index=True)
    direction = Column(String(3), nullable=False)  # 'in' or 'out'
    sent_by_crm = Column(Boolean, nullable=False, default=False)
    from_address = Column(String(320), nullable=False, default="")
    to_addresses = Column(Text, nullable=False, default="")
    subject = Column(Text, nullable=False, default="")
    body_text = Column(Text, nullable=False, default="")
    sent_at = Column(DateTime, nullable=False)  # UTC


class TripLocation(Base):
    """An address's point on the map, for long distance trips (long_distance_trips.py): looked up once in the browser
    (Google), saved by the address as written (lowercase, single spaces)."""
    __tablename__ = "trip_locations"

    address = Column(String(500), primary_key=True)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class DispatchTrip(Base):
    """A long distance trip of one of the company's 26 ft trucks, out of its office and back."""
    __tablename__ = "dispatch_trips"

    id = Column(String(36), primary_key=True, default=_uuid)
    company_id = Column(String(36), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    number = Column(Integer, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class DispatchTripJob(Base):
    """Where a long distance move goes: on a trip, or the Semi list (semi, no trip). One row per job."""
    __tablename__ = "dispatch_trip_jobs"

    job_id = Column(String(36), ForeignKey("lead_jobs.id", ondelete="CASCADE"), primary_key=True)
    company_id = Column(String(36), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    trip_id = Column(String(36), ForeignKey("dispatch_trips.id", ondelete="CASCADE"), index=True)
    semi = Column(Boolean, nullable=False, default=False)


class EmailState(Base):
    """The Sales Work Queue's Unanswered Emails, as Unanswered Messages (message_states): one row per email thread
    whose latest email is the customer's (email_id), until someone replies (the row goes) or ends it (ended)."""
    __tablename__ = "email_states"

    company_id = Column(String(36), ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True)
    thread_id = Column(String(255), primary_key=True)
    email_id = Column(String(36), ForeignKey("emails.id", ondelete="CASCADE"), nullable=False)
    conversation_ended = Column(Boolean, nullable=False, default=False)
    ended_at = Column(DateTime(timezone=True))
    occurred_at = Column(DateTime(timezone=True), nullable=False, index=True)


class EmailLead(Base):
    """A lead an email shows on."""
    __tablename__ = "email_leads"

    email_id = Column(String(36), ForeignKey("emails.id", ondelete="CASCADE"), primary_key=True)
    lead_id = Column(String(36), ForeignKey("leads.id", ondelete="CASCADE"), primary_key=True, index=True)


class LeadPayment(Base):
    """A payment on a lead, with its rep payout. SmartMoving's are synced; the CRM's are entered here."""
    __tablename__ = "lead_payments"

    id = Column(String(36), primary_key=True, default=_uuid)
    lead_id = Column(String(36), ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    source = Column(String(20), nullable=False, default="crm")  # 'smartmoving' or 'crm'
    sort_order = Column(Integer, nullable=False, default=0)
    amount = Column(Numeric(12, 2), nullable=False, default=0)
    taken_by_user = Column(String(255), nullable=False, default="")
    paid_at = Column(Date)  # the day the payment was made
    method = Column(String(30))  # how it was paid, e.g. Credit card
    rep_paid = Column(Boolean, nullable=False, default=False)
    rep_paid_at = Column(String(40), nullable=False, default="")
    rep_commission_percent = Column(Numeric(6, 2))
    rep_commission_amount = Column(Numeric(12, 2))
    # Given to each payment entered in the CRM from now on; SmartMoving's and earlier ones have none.
    confirmation_number = Column(String(12), unique=True)

    def to_dict(self):
        return {
            "id": self.id,
            "source": self.source,
            "confirmationNumber": self.confirmation_number or "",
            "amount": float(self.amount or 0),
            "takenByUser": self.taken_by_user or "",
            "paidAt": self.paid_at.isoformat() if self.paid_at else "",
            "method": self.method or "",
            "repPaid": bool(self.rep_paid),
            "repPaidAt": self.rep_paid_at or "",
            "repCommissionPercent": float(self.rep_commission_percent) if self.rep_commission_percent is not None else None,
            "repCommissionAmount": float(self.rep_commission_amount) if self.rep_commission_amount is not None else None,
        }


class LeadJobCharge(Base):
    __tablename__ = "lead_job_charges"

    id = Column(String(36), primary_key=True, default=_uuid)
    job_id = Column(String(36), ForeignKey("lead_jobs.id"), nullable=False, index=True)
    name = Column(Text, nullable=False)
    description = Column(Text)
    sort_order = Column(Integer, nullable=False, default=0)
    subtotal = Column(Numeric(12, 2), nullable=False, default=0)
    discount_amount = Column(Numeric(12, 2), nullable=False, default=0)
    total_cost = Column(Numeric(12, 2), nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), default=_now, index=True)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, index=True)
    # 'smartmoving': synced from SmartMoving, shown only on the CRM lead. 'crm': our calculator and the customer's
    # answers. Empty: saved before this was recorded.
    source = Column(String(20), default='crm')

    job = relationship("LeadJob", back_populates="charges")

    def to_dict(self):
        return {
            "id": self.id,
            "job_id": self.job_id,
            "source": self.source or "",
            "name": self.name or "",
            "description": self.description or "",
            "sort_order": int(self.sort_order or 0),
            "subtotal": float(self.subtotal) if self.subtotal is not None else 0,
            "discount_amount": float(self.discount_amount) if self.discount_amount is not None else 0,
            "total_cost": float(self.total_cost) if self.total_cost is not None else 0,
            "created_at": self.created_at.isoformat() if self.created_at else "",
            "updated_at": self.updated_at.isoformat() if self.updated_at else "",
        }


class JobSectionDiscount(Base):
    """A rep's discount on one tab of a job's fees (fee_tabs: Elevator, Packing services - Item protection...), apart
    from its lines' own discounts: an amount or a percent off the tab's total, and the amount it takes off now (kept
    up to date with the job's price, like a line's discount, so every total counts it)."""
    __tablename__ = 'job_section_discounts'
    __table_args__ = (UniqueConstraint('job_id', 'tab', name='uq_job_section_discount'),)
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    # Deleted with its job, however the job is deleted.
    job_id = Column(String(36), ForeignKey('lead_jobs.id', ondelete='CASCADE'), nullable=False, index=True)
    tab = Column(String(40), nullable=False)
    title = Column(String(120), nullable=False)
    kind = Column(String(10), nullable=False)  # 'amount' or 'percent'
    value = Column(Numeric(12, 2), nullable=False)
    amount = Column(Numeric(12, 2), nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    def to_dict(self):
        return {'title': self.title, 'type': self.kind, 'value': float(self.value), 'amount': float(self.amount or 0)}


# The lead's total, added up from its jobs whenever a lead is read: each job's lines (as its Charges box shows them),
# or its saved price when it has no lines. Only the tax comes from the saved estimated_total (SmartMoving sends it).
def _lead_sums():
    from sqlalchemy import and_, exists, func, not_, or_, select
    from sqlalchemy.orm import aliased, column_property
    # Each job's price is ours or SmartMoving's (price_source.job_price_source); only that price's lines count.
    other = aliased(LeadJobCharge)
    def has_lines(ours):
        line_is_ours = func.coalesce(other.source, '') != 'smartmoving'
        return exists().where(other.job_id == LeadJob.id, line_is_ours if ours else not_(line_is_ours))
    signed = LeadJob.has_signed_estimate.expression
    booked = func.lower(func.trim(func.coalesce(Lead.status, ''))).in_(('booked', 'scheduled', 'completed'))
    job_is_ours = or_(signed, and_(booked, not_(has_lines(False))), and_(not_(booked), has_lines(True)))
    line_is_ours = func.coalesce(LeadJobCharge.source, '') != 'smartmoving'
    counted = or_(and_(line_is_ours, job_is_ours), and_(not_(line_is_ours), not_(job_is_ours)))
    lines = (select(func.sum(LeadJobCharge.total_cost)).join(LeadJob, LeadJob.id == LeadJobCharge.job_id)
             .where(LeadJob.lead_id == Lead.id, counted).correlate_except(LeadJob, LeadJobCharge).scalar_subquery())
    discounts = (select(func.sum(LeadJobCharge.discount_amount)).join(LeadJob, LeadJob.id == LeadJobCharge.job_id)
                 .where(LeadJob.lead_id == Lead.id, counted).correlate_except(LeadJob, LeadJobCharge).scalar_subquery())
    # Section discounts (ours) come off an ours price's total and count with its discounts.
    sections = func.coalesce(select(func.sum(JobSectionDiscount.amount)).join(LeadJob, LeadJob.id == JobSectionDiscount.job_id)
                             .where(LeadJob.lead_id == Lead.id, job_is_ours).correlate_except(LeadJob, JobSectionDiscount).scalar_subquery(), 0)
    lines = lines - sections
    discounts = func.coalesce(discounts, 0) + sections
    prices = (select(func.sum(LeadJob.price)).where(LeadJob.lead_id == Lead.id, ~exists().where(LeadJobCharge.job_id == LeadJob.id))
              .correlate_except(LeadJob).scalar_subquery())
    Lead.lines_total = column_property(lines)
    Lead.lines_discount = column_property(discounts)
    Lead.lineless_prices = column_property(prices)


_lead_sums()


def lead_estimated_total(lines, discounts, prices, saved):
    """The lead's total (subtotal, taxableAmount, tax, finalTotal) from its jobs' sums, with the saved tax; the saved
    total as is when no job has lines or a price."""
    try:
        parsed = json.loads(saved) if saved else None
    except ValueError:
        parsed = None
    parsed = parsed if isinstance(parsed, dict) else None
    if lines is None and prices is None:
        if parsed is None:
            return None
        return {key: float(parsed.get(key) or 0) for key in ("subtotal", "taxableAmount", "tax", "finalTotal")}
    final = float(lines or 0) + float(prices or 0)
    tax = float((parsed or {}).get("tax") or 0)
    return {"subtotal": round(final + float(discounts or 0), 2), "taxableAmount": float((parsed or {}).get("taxableAmount") or 0),
            "tax": tax, "finalTotal": round(final + tax, 2)}


class DispatchCalendarDay(Base):
    __tablename__ = "dispatch_calendar_days"

    id = Column(String(36), primary_key=True, default=_uuid)
    company_id = Column(String(36), ForeignKey("companies.id"), nullable=False, index=True)
    day_date = Column(Date, nullable=False, index=True)
    is_full = Column(Boolean, nullable=False, default=False)
    note = Column(Text)
    updated_by = Column(String(36), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, index=True)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, index=True)

    __table_args__ = (
        UniqueConstraint("company_id", "day_date", name="uq_dispatch_calendar_days_company_day"),
    )

    def to_dict(self):
        return {
            "id": self.id,
            "company_id": self.company_id,
            "day_date": self.day_date.isoformat() if self.day_date else "",
            "is_full": bool(self.is_full),
            "note": self.note or "",
            "updated_by": self.updated_by or "",
            "created_at": self.created_at.isoformat() if self.created_at else "",
            "updated_at": self.updated_at.isoformat() if self.updated_at else "",
        }


# ---------------------------------------------------------------------------
# Followups
# ---------------------------------------------------------------------------
class Followup(Base):
    __tablename__ = "followups"

    note_id = Column(String(36), primary_key=True)
    smartmoving_id = Column(String(36), nullable=False, index=True)
    type = Column(Integer)
    title = Column(Text)
    assigned_to_id = Column(String(36))
    due_date_time = Column(DateTime(timezone=True))
    completed_at_utc = Column(DateTime(timezone=True))
    notes = Column(Text)
    completed = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=_now)

    def to_dict(self):
        return {
            "note_id": self.note_id,
            "smartmoving_id": self.smartmoving_id,
            "type": self.type,
            "title": self.title or "",
            "assigned_to_id": self.assigned_to_id or "",
            "due_date_time": self.due_date_time.isoformat() if self.due_date_time else "",
            "completed_at_utc": self.completed_at_utc.isoformat() if self.completed_at_utc else "",
            "notes": self.notes or "",
            "completed": self.completed or False,
            "created_at": self.created_at.isoformat() if self.created_at else "",
        }


# ---------------------------------------------------------------------------
# Sales Reps (maps SmartMoving assignee name → Aircall number)
# ---------------------------------------------------------------------------
class SalesRep(Base):
    __tablename__ = "sales_reps"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False, unique=True)
    aircall_number_id = Column(String(50))
    created_at = Column(DateTime(timezone=True), default=_now)


# ---------------------------------------------------------------------------
# Sent Messages (deduplication log)
# ---------------------------------------------------------------------------
class SentMessage(Base):
    __tablename__ = "sent_messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    smartmoving_id = Column(String(36), nullable=False)
    message_type = Column(String(100), nullable=False)  # e.g. day_2, day_3, followup_{note_id}_{due}
    channel = Column(String(20), nullable=False)        # e.g. aircall, messenger, smartmoving_note
    sent_at = Column(DateTime(timezone=True), default=_now)

    __table_args__ = (
        UniqueConstraint("smartmoving_id", "message_type", "channel", name="uq_sent_messages_dedup"),
    )


# ---------------------------------------------------------------------------
# Outreach Events (frontend audit trail)
# ---------------------------------------------------------------------------
class OutreachEvent(Base):
    __tablename__ = "outreach_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    lead_id = Column(String(36), index=True)
    company_id = Column(String(36), index=True)
    smartmoving_id = Column(String(100), index=True)
    note_id = Column(String(36), index=True)
    outreach_type = Column(String(30), nullable=False, index=True)  # due, day_2, day_3, new_lead
    job_id = Column(String(100), index=True)
    qualified = Column(Boolean, nullable=False, default=False)
    qualification_reason = Column(String(100), nullable=False, default="")
    message = Column(Text)
    messenger = Column(Boolean, nullable=False, default=False)
    aircall = Column(Boolean, nullable=False, default=False)
    dry_run = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), default=_now, index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "lead_id": self.lead_id or "",
            "company_id": self.company_id or "",
            "smartmoving_id": self.smartmoving_id or "",
            "note_id": self.note_id or "",
            "outreach_type": self.outreach_type,
            "job_id": self.job_id or "",
            "qualified": bool(self.qualified),
            "qualification_reason": self.qualification_reason or "",
            "message": self.message or "",
            "messenger": bool(self.messenger),
            "aircall": bool(self.aircall),
            "dry_run": bool(self.dry_run),
            "created_at": self.created_at.isoformat() if self.created_at else "",
        }


# ---------------------------------------------------------------------------
# Auto Assignment Events (assignment audit trail)
# ---------------------------------------------------------------------------
class AutoAssignEvent(Base):
    __tablename__ = "auto_assign_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    lead_id = Column(String(36), index=True)
    company_id = Column(String(36), index=True)
    assigned_to = Column(String(36), index=True)
    assignment_mode = Column(String(30), nullable=False, index=True)  # auto, queued, manual
    assignment_reason = Column(String(120), nullable=False, default="", index=True)
    note = Column(Text)
    created_at = Column(DateTime(timezone=True), default=_now, index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "lead_id": self.lead_id or "",
            "company_id": self.company_id or "",
            "assigned_to": self.assigned_to or "",
            "assignment_mode": self.assignment_mode or "",
            "assignment_reason": self.assignment_reason or "",
            "note": self.note or "",
            "created_at": self.created_at.isoformat() if self.created_at else "",
        }


# ---------------------------------------------------------------------------
# Tasks (linked to a lead, visible to anyone who can see the lead)
# ---------------------------------------------------------------------------
class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        Index('uq_tasks_followup', 'lead_id', 'automatic_key', unique=True),
        Index('uq_tasks_smartmoving_followup', 'lead_id', 'smartmoving_followup_id', unique=True),
        Index('ix_tasks_pending_followup', 'due_at', 'lead_id',
              postgresql_where=text("automatic_key IS NOT NULL AND status <> 'done'")),
    )

    id = Column(String(36), primary_key=True, default=_uuid)
    lead_id = Column(String(36), ForeignKey("leads.id"), nullable=False, index=True)
    title = Column(String(500), nullable=False)
    due_date = Column(String(10))          # YYYY-MM-DD, nullable
    due_at = Column(DateTime(timezone=True))
    scheduled_start = Column(DateTime(timezone=True))
    automatic_key = Column(String(40))
    smartmoving_followup_id = Column(String(36))
    smartmoving_followup_type = Column(Integer)
    smartmoving_assigned_to_id = Column(String(36))
    completed_at = Column(DateTime(timezone=True))
    completion_reason = Column(String(100))
    status = Column(String(20), nullable=False, default="open", index=True)
    # statuses: open, in_progress, done
    task_type = Column(String(20), nullable=False, default="other", index=True)
    # types: call, email, text, messenger, instagram, other
    notes = Column(Text, nullable=False, default="")
    created_by = Column(String(36), ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)

    def to_dict(self):
        return {
            "id": self.id,
            "lead_id": self.lead_id,
            "title": self.title,
            "due_date": self.due_date or "",
            "due_at": self.due_at.isoformat() if self.due_at else "",
            "scheduled_start": self.scheduled_start.isoformat() if self.scheduled_start else "",
            "automatic_key": self.automatic_key or "",
            "completed_at": self.completed_at.isoformat() if self.completed_at else "",
            "completion_reason": self.completion_reason or "",
            "status": self.status,
            "task_type": self.task_type or "other",
            "notes": self.notes or "",
            "created_by": self.created_by or "",
            "created_at": self.created_at.isoformat() if self.created_at else "",
            "updated_at": self.updated_at.isoformat() if self.updated_at else "",
        }


# ---------------------------------------------------------------------------
# Lead priorities: the numbers a lead's priority can be, each with what it means (Settings > Priorities)
# ---------------------------------------------------------------------------
class CustomerPageEmbedSite(Base):
    """A website allowed to show the customer page in a frame (Settings > Customer page embedding), such as
    https://site.com: the customer page's frame-ancestors (public_moves.embed_policy)."""
    __tablename__ = "customer_page_embed_sites"

    origin = Column(String(255), primary_key=True)
    created_at = Column(DateTime(timezone=True), default=_now)


class LeadPriority(Base):
    __tablename__ = "lead_priorities"

    number = Column(Integer, primary_key=True, autoincrement=False)
    label = Column(String(255), nullable=False)


# ---------------------------------------------------------------------------
# App Settings (simple key/value runtime settings)
# ---------------------------------------------------------------------------
class AppSetting(Base):
    __tablename__ = "app_settings"

    key = Column(String(120), primary_key=True)
    value = Column(Text, nullable=False, default="")
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)

    def to_dict(self):
        return {
            "key": self.key,
            "value": self.value or "",
            "updated_at": self.updated_at.isoformat() if self.updated_at else "",
        }


# ---------------------------------------------------------------------------
# Message templates a user picks when writing to a lead (not the automatic messages below)
# ---------------------------------------------------------------------------
class MessageTemplate(Base):
    """A message a user can pick when writing to a lead: a text (channel sms) or an email (channel email: a subject and
    an HTML body). With no company it is for every company, and a company can have its own text for it
    (MessageTemplateOverride); with a company it is that company's only."""
    __tablename__ = "message_templates"

    id = Column(String(36), primary_key=True, default=_uuid)
    channel = Column(String(10), nullable=False, default="sms", server_default="sms", index=True)
    company_id = Column(String(36), ForeignKey("companies.id", ondelete="CASCADE"), nullable=True, index=True)
    name = Column(String(120), nullable=False)
    subject = Column(String(998), nullable=False, default="", server_default="")
    body = Column(Text, nullable=False)
    sort_order = Column(Integer, nullable=False, default=0)
    updated_by = Column(String(36), ForeignKey("users.id"))
    created_at = Column(DateTime(timezone=True), default=_now)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)


class MessageTemplateOverride(Base):
    """One company's own text for a message template, used instead of the default for that company's leads."""
    __tablename__ = "message_template_overrides"

    template_id = Column(String(36), ForeignKey("message_templates.id", ondelete="CASCADE"), primary_key=True)
    company_id = Column(String(36), ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True)
    # An email template's subject for the company (blank: the default subject).
    subject = Column(String(998), nullable=False, default="", server_default="")
    body = Column(Text, nullable=False)
    updated_by = Column(String(36), ForeignKey("users.id"))
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)


class MessageTemplateField(Base):
    """Whether a template field (@Token, template_fields.py) is offered in the @ list. A field with no row, such as a
    column added later, is not offered until it is turned on."""
    __tablename__ = "message_template_fields"

    token = Column(String(80), primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    updated_by = Column(String(36), ForeignKey("users.id"))
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)


# ---------------------------------------------------------------------------
# Per-Company Message Templates (SMS bodies the system sends)
# ---------------------------------------------------------------------------
class CompanyMessageTemplate(Base):
    __tablename__ = "company_message_templates"

    company_id = Column(String(36), ForeignKey("companies.id"), primary_key=True)
    welcome_sms = Column(Text, nullable=False, default="")
    rep_assignment_sms = Column(Text, nullable=False, default="")
    day2_followup_sms = Column(Text, nullable=False, default="")
    day3_followup_sms = Column(Text, nullable=False, default="")
    # The automated emails' templates, as the SMS ones.
    welcome_email_subject = Column(Text, nullable=False, default="")
    welcome_email_body = Column(Text, nullable=False, default="")
    # The automated messages on Messenger or Instagram, as the SMS ones.
    welcome_meta = Column(Text, nullable=False, default="")
    rep_assignment_meta = Column(Text, nullable=False, default="")
    day2_followup_meta = Column(Text, nullable=False, default="")
    day3_followup_meta = Column(Text, nullable=False, default="")
    updated_by = Column(String(36), ForeignKey("users.id"))
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)

    def to_dict(self):
        return {
            "company_id": self.company_id,
            "welcome_sms": self.welcome_sms or "",
            "rep_assignment_sms": self.rep_assignment_sms or "",
            "day2_followup_sms": self.day2_followup_sms or "",
            "day3_followup_sms": self.day3_followup_sms or "",
            "updated_by": self.updated_by or "",
            "updated_at": self.updated_at.isoformat() if self.updated_at else "",
        }


# ---------------------------------------------------------------------------
# Company pricing books
# ---------------------------------------------------------------------------
class PricingPlan(Base):
    __tablename__ = "pricing_plans"

    id = Column(String(36), primary_key=True, default=_uuid)
    company_id = Column(String(36), ForeignKey("companies.id"), nullable=True, index=True)
    company_name = Column(String(255), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    source_key = Column(String(500), nullable=False, unique=True)
    source_file = Column(String(255), nullable=False, default="")
    source_sheet = Column(String(255), nullable=False, default="")
    fuel_percent = Column(Numeric(7, 3))
    # Origin destination & administration Fee, added to every job priced with this plan.
    admin_fee = Column(Numeric(12, 2))
    # Out-of-area fee: a pickup more than out_of_area_miles driving miles from the company's office address pays
    # out_of_area_fee. Either one blank: the book has no such fee.
    out_of_area_miles = Column(Integer)
    out_of_area_fee = Column(Numeric(12, 2))
    price_valid_days = Column(Integer, nullable=False, default=7, server_default='7')
    item_materials = Column(Text, nullable=True)
    item_selectors = Column(Text, nullable=True)
    active = Column(Boolean, nullable=False, default=True)
    # A default book (such as "Default North East"): new books start as a copy of one; no company, never prices a job.
    is_default = Column(Boolean, nullable=False, default=False, server_default='false')
    # An earlier version of a book: saving a book that jobs still keep (signed, or within its valid days) leaves those
    # jobs this version, unchanged, and saves the edit as a new version that replaces it for everything else.
    retired_at = Column(DateTime)
    replaced_by_id = Column(String(36), ForeignKey("pricing_plans.id"), nullable=True, index=True)
    sort_order = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), default=_now)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)

    company = relationship("Company", foreign_keys=[company_id])
    rules = relationship(
        "PricingRule", cascade="all, delete-orphan", order_by="PricingRule.sort_order"
    )
    rates = relationship(
        "PricingRate", cascade="all, delete-orphan", order_by="PricingRate.sort_order"
    )
    services = relationship(
        "PricingService", cascade="all, delete-orphan", order_by="PricingService.sort_order"
    )
    pickup_rows = relationship(
        "PricingPickupArea", cascade="all, delete-orphan", lazy="selectin",
        order_by="[PricingPickupArea.state, PricingPickupArea.zip_code]",
    )
    extra_stops = relationship("PricingExtraStops", uselist=False, cascade="all, delete-orphan", lazy="selectin")
    elevator = relationship("PricingElevator", uselist=False, cascade="all, delete-orphan", lazy="selectin")
    long_carry = relationship("PricingLongCarry", uselist=False, cascade="all, delete-orphan", lazy="selectin")
    stairs = relationship("PricingStairs", uselist=False, cascade="all, delete-orphan", lazy="selectin")
    storage = relationship("PricingStorage", uselist=False, cascade="all, delete-orphan", lazy="selectin")
    shuttle = relationship("PricingShuttle", uselist=False, cascade="all, delete-orphan", lazy="selectin")
    mileage_fees = relationship("PricingMileageFee", cascade="all, delete-orphan", lazy="selectin")
    bulky_items = relationship("PricingBulkyItem", cascade="all, delete-orphan", lazy="selectin",
                               order_by="PricingBulkyItem.sort_order")
    packing = relationship("PricingPacking", uselist=False, cascade="all, delete-orphan", lazy="selectin")

    def summary_dict(self):
        from pickup_areas import pickup_areas, pickup_summary
        return {
            "id": self.id,
            "company_id": self.company_id or "",
            "company_name": self.company_name,
            "name": self.name,
            "source_file": self.source_file,
            "source_sheet": self.source_sheet,
            "pickup_regions": pickup_summary(pickup_areas(self)),
            "pickup_areas": pickup_areas(self),
            "fuel_percent": float(self.fuel_percent) if self.fuel_percent is not None else None,
            "admin_fee": float(self.admin_fee) if self.admin_fee is not None else None,
            "out_of_area_miles": self.out_of_area_miles,
            "out_of_area_fee": float(self.out_of_area_fee) if self.out_of_area_fee is not None else None,
            "price_valid_days": self.price_valid_days,
            "active": bool(self.active),
            # An earlier version, kept by the jobs priced or signed with it: when, and its replacement.
            "retired_at": self.retired_at.isoformat() + "Z" if self.retired_at else "",
            "replaced_by_id": self.replaced_by_id or "",
            "rate_count": len(self.rates),
            "rule_count": len(self.rules),
            "service_count": len(self.services) + len(self.bulky_items) + len(self._card_rows()),
            "updated_at": self.updated_at.isoformat() if self.updated_at else "",
        }

    def to_dict(self):
        return {
            **self.summary_dict(),
            "rules": [row.to_dict() for row in self.rules],
            "rates": [row.to_dict() for row in self.rates],
            "services": self._service_rows() + self._card_rows(),
        }

    def _service_rows(self):
        # Bulky items live in their own table and are presented among the services, in their saved order.
        from bulky_items import bulky_service_rows
        return sorted([row.to_dict() for row in self.services] + bulky_service_rows(self), key=lambda row: row["sort_order"])

    def _card_rows(self):
        # Pricing cards kept in their own tables are presented as service rows, as the API always has.
        from extra_stops import stops_service_row
        from elevator_pricing import elevator_service_row
        from long_carry_pricing import long_carry_service_row
        from stairs_pricing import stairs_service_row
        from storage_pricing import storage_service_row
        from shuttle import shuttle_service_row
        from delivery_fees import ORIGIN_FEE_PREFIX, DELIVERY_FEE_PREFIX, fee_service_row
        from long_distance_packing import packing_service_row
        return [row for row in [stops_service_row(self), elevator_service_row(self), long_carry_service_row(self),
                                stairs_service_row(self), storage_service_row(self), shuttle_service_row(self),
                                fee_service_row(self, ORIGIN_FEE_PREFIX), fee_service_row(self, DELIVERY_FEE_PREFIX),
                                packing_service_row(self)] if row]


class PricingExtraStops(Base):
    """Additional stop pricing: one row per plan."""
    __tablename__ = "pricing_extra_stops"

    plan_id = Column(String(36), ForeignKey("pricing_plans.id", ondelete="CASCADE"), primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    pickup_free_miles = Column(Numeric(10, 2), nullable=False)
    pickup_stop_fee = Column(Numeric(10, 2), nullable=False)
    pickup_per_mile = Column(Numeric(10, 2), nullable=False)
    delivery_free_miles = Column(Numeric(10, 2), nullable=False)
    delivery_stop_fee = Column(Numeric(10, 2), nullable=False)
    delivery_per_mile = Column(Numeric(10, 2), nullable=False)


class PricingElevator(Base):
    """Elevator pricing: one row per plan; its fees are in pricing_elevator_tiers."""
    __tablename__ = "pricing_elevator"

    plan_id = Column(String(36), ForeignKey("pricing_plans.id", ondelete="CASCADE"), primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    pickup_discount_percent = Column(Numeric(5, 2), nullable=False, default=0)
    delivery_discount_percent = Column(Numeric(5, 2), nullable=False, default=0)
    tiers = relationship("PricingElevatorTier", cascade="all, delete-orphan", lazy="selectin")


class PricingElevatorTier(Base):
    """One elevator fee by volume; a blank up_to_cuft covers all volume above the other tiers."""
    __tablename__ = "pricing_elevator_tiers"
    __table_args__ = (
        UniqueConstraint("plan_id", "up_to_cuft", name="uq_pricing_elevator_tiers_plan_volume"),
    )

    id = Column(String(36), primary_key=True, default=_uuid)
    # The unique (plan_id, up_to_cuft) index also serves lookups by plan_id.
    plan_id = Column(String(36), ForeignKey("pricing_elevator.plan_id", ondelete="CASCADE"), primary_key=True)
    up_to_cuft = Column(Integer)
    fee = Column(Numeric(10, 2), nullable=False)


class PricingLongCarry(Base):
    """Long carry pricing: one row per plan."""
    __tablename__ = "pricing_long_carry"

    plan_id = Column(String(36), ForeignKey("pricing_plans.id", ondelete="CASCADE"), primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    included_feet = Column(Integer, nullable=False)
    increment_feet = Column(Integer, nullable=False)
    rate_per_cuft = Column(Numeric(10, 2), nullable=False)
    # Blank uses the move's minimum billable volume.
    minimum_cubic_feet = Column(Integer)
    pickup_discount_percent = Column(Numeric(5, 2), nullable=False, default=0)
    delivery_discount_percent = Column(Numeric(5, 2), nullable=False, default=0)


class PricingStairs(Base):
    """Outdoor and building stairs pricing: one row per plan."""
    __tablename__ = "pricing_stairs"

    plan_id = Column(String(36), ForeignKey("pricing_plans.id", ondelete="CASCADE"), primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    steps_per_flight = Column(Integer, nullable=False)
    free_flights = Column(Integer, nullable=False)
    rate_per_cuft = Column(Numeric(10, 2), nullable=False)
    # Blank uses the move's minimum billable volume.
    minimum_cubic_feet = Column(Integer)
    pickup_discount_percent = Column(Numeric(5, 2), nullable=False, default=0)
    delivery_discount_percent = Column(Numeric(5, 2), nullable=False, default=0)


class PricingStorage(Base):
    """Storage pricing: one row per plan."""
    __tablename__ = "pricing_storage"

    plan_id = Column(String(36), ForeignKey("pricing_plans.id", ondelete="CASCADE"), primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    free_days = Column(Integer, nullable=False)
    period_days = Column(Integer, nullable=False)
    rate_per_cuft = Column(Numeric(10, 2), nullable=False)
    # Blank uses the move's minimum billable volume.
    minimum_cubic_feet = Column(Integer)


class PricingShuttle(Base):
    """Delivery shuttle pricing: one row per plan; its areas are in pricing_shuttle_areas."""
    __tablename__ = "pricing_shuttle"

    plan_id = Column(String(36), ForeignKey("pricing_plans.id", ondelete="CASCADE"), primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    rate = Column(Numeric(10, 2), nullable=False)
    access_distance_ft = Column(Integer, nullable=False)
    # Blank uses the move's minimum billable volume.
    minimum_cubic_feet = Column(Integer)
    areas = relationship("PricingShuttleArea", cascade="all, delete-orphan", lazy="selectin")


class PricingShuttleArea(Base):
    """One state, or one ZIP code or range in it, that always needs a shuttle; a blank ZIP covers the whole state."""
    __tablename__ = "pricing_shuttle_areas"
    __table_args__ = (
        UniqueConstraint("plan_id", "state", "zip_code", name="uq_pricing_shuttle_areas"),
    )

    id = Column(String(36), primary_key=True, default=_uuid)
    # The unique (plan_id, state, zip_code) index also serves lookups by plan_id.
    plan_id = Column(String(36), ForeignKey("pricing_shuttle.plan_id", ondelete="CASCADE"), primary_key=True)
    state = Column(String(2), nullable=False)
    zip_code = Column(String(20), nullable=False, default="", server_default="")


class PricingMileageFee(Base):
    """Origin or destination mileage fees for a plan; kind is 'origin' or 'delivery'."""
    __tablename__ = "pricing_mileage_fees"

    plan_id = Column(String(36), ForeignKey("pricing_plans.id", ondelete="CASCADE"), primary_key=True)
    kind = Column(String(10), primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    rules = relationship("PricingMileageFeeRule", cascade="all, delete-orphan", lazy="selectin",
                         order_by="PricingMileageFeeRule.position")


class PricingMileageFeeRule(Base):
    """One fee area; position keeps the configured order, which breaks ties between equal areas."""
    __tablename__ = "pricing_mileage_fee_rules"
    __table_args__ = (
        ForeignKeyConstraint(["plan_id", "kind"], ["pricing_mileage_fees.plan_id", "pricing_mileage_fees.kind"],
                             ondelete="CASCADE"),
    )

    plan_id = Column(String(36), primary_key=True)
    kind = Column(String(10), primary_key=True)
    position = Column(Integer, primary_key=True)
    state = Column(String(2), nullable=False)
    origin_zip = Column(String(5), nullable=False)
    rate_per_mile = Column(Numeric(10, 2), nullable=False)
    zips = relationship("PricingMileageFeeZip", cascade="all, delete-orphan", lazy="selectin")


class PricingMileageFeeZip(Base):
    """A ZIP code or range, as entered, that a fee area covers; an area without any covers its whole state."""
    __tablename__ = "pricing_mileage_fee_zips"
    __table_args__ = (
        ForeignKeyConstraint(["plan_id", "kind", "position"],
                             ["pricing_mileage_fee_rules.plan_id", "pricing_mileage_fee_rules.kind",
                              "pricing_mileage_fee_rules.position"], ondelete="CASCADE"),
    )

    plan_id = Column(String(36), primary_key=True)
    kind = Column(String(10), primary_key=True)
    position = Column(Integer, primary_key=True)
    zip_code = Column(String(20), primary_key=True)


class PricingBulkyItem(Base):
    """Bulky item rates: one row per item; a blank price means that service is not offered."""
    __tablename__ = "pricing_bulky_items"

    id = Column(String(36), primary_key=True, default=_uuid)
    plan_id = Column(String(36), ForeignKey("pricing_plans.id", ondelete="CASCADE"), primary_key=True, index=True)
    name = Column(String(500), nullable=False)
    handling = Column(Numeric(10, 2))
    packing = Column(Numeric(10, 2))
    crating = Column(Numeric(10, 2))
    sort_order = Column(Integer, nullable=False, default=0)


class PricingPacking(Base):
    """Packing rates per cubic foot: one row per plan; its materials are in pricing_materials."""
    __tablename__ = "pricing_packing"

    plan_id = Column(String(36), ForeignKey("pricing_plans.id", ondelete="CASCADE"), primary_key=True)
    full = Column(Numeric(10, 2))
    partial = Column(Numeric(10, 2))
    unpacking = Column(Numeric(10, 2))
    materials = relationship("PricingMaterial", cascade="all, delete-orphan", lazy="selectin",
                             order_by="PricingMaterial.sort_order")


class PricingMaterial(Base):
    """One packing material; material_id is the id other settings and customer choices refer to.

    The rule_* columns say which inventory items the material packs; a blank rule_protection means none.
    """
    __tablename__ = "pricing_materials"

    plan_id = Column(String(36), ForeignKey("pricing_packing.plan_id", ondelete="CASCADE"), primary_key=True)
    material_id = Column(String(100), primary_key=True)
    name = Column(String(200), nullable=False)
    material_price = Column(Numeric(10, 2), nullable=False)
    packing_price = Column(Numeric(10, 2), nullable=False)
    unpacking_price = Column(Numeric(10, 2), nullable=False)
    capacity = Column(Numeric(14, 4))
    capacity_unit = Column(String(20), nullable=False, default="cuft")
    capacity_kind = Column(String(10), nullable=False, default="up_to")
    mattress_size = Column(String(10))
    box_capacity_cuft = Column(Numeric(14, 4))
    rule_protection = Column(String(10))
    rule_item_type = Column(String(100))
    rule_variant = Column(String(100))
    rule_measure = Column(String(20))
    rule_minimum = Column(Numeric(14, 4))
    rule_maximum = Column(Numeric(14, 4))
    rule_minimum_inclusive = Column(Boolean)
    rule_maximum_inclusive = Column(Boolean)
    rule_unit = Column(String(10))
    rule_units_per_item = Column(Numeric(10, 2))
    sort_order = Column(Integer, nullable=False, default=0)


class PricingPickupArea(Base):
    """One pickup state per row; a blank ZIP code covers the whole state."""
    __tablename__ = "pricing_plan_pickup_areas"
    __table_args__ = (
        UniqueConstraint("plan_id", "state", "zip_code", name="uq_pricing_plan_pickup_areas"),
    )

    id = Column(String(36), primary_key=True, default=_uuid)
    # The unique (plan_id, state, zip_code) index also serves lookups by plan_id.
    plan_id = Column(String(36), ForeignKey("pricing_plans.id", ondelete="CASCADE"), primary_key=True)
    state = Column(String(2), nullable=False)
    zip_code = Column(String(5), nullable=False, default="", server_default="")


class PricingRule(Base):
    __tablename__ = "pricing_rules"

    id = Column(String(36), primary_key=True, default=_uuid)
    plan_id = Column(String(36), ForeignKey("pricing_plans.id", ondelete="CASCADE"), primary_key=True, index=True)
    category = Column(String(50), nullable=False, default="general")
    title = Column(String(255), nullable=False, default="Pricing rule")
    description = Column(Text, nullable=False, default="")
    sort_order = Column(Integer, nullable=False, default=0)

    def to_dict(self):
        return {
            "id": self.id,
            "category": self.category,
            "title": self.title,
            "description": self.description,
            "sort_order": self.sort_order,
        }


class PricingRate(Base):
    __tablename__ = "pricing_rates"
    __table_args__ = (
        UniqueConstraint("plan_id", "destination", "band_label", name="uq_pricing_rates_plan_destination_band"),
    )

    id = Column(String(36), primary_key=True, default=_uuid)
    # The unique (plan_id, destination, band_label) index also serves lookups by plan_id.
    plan_id = Column(String(36), ForeignKey("pricing_plans.id", ondelete="CASCADE"), primary_key=True)
    destination = Column(String(255), nullable=False, index=True)
    destination_group = Column(String(100), nullable=False, default="")
    minimum_price = Column(Numeric(12, 2))
    minimum_text = Column(String(100), nullable=False, default="")
    band_label = Column(String(100), nullable=False)
    cubic_feet_min = Column(Integer)
    cubic_feet_max = Column(Integer)
    rate = Column(Numeric(12, 4))
    rate_text = Column(String(100), nullable=False, default="")
    sort_order = Column(Integer, nullable=False, default=0)

    def to_dict(self):
        return {
            "id": self.id,
            "destination": self.destination,
            "destination_group": self.destination_group,
            "minimum_price": float(self.minimum_price) if self.minimum_price is not None else None,
            "minimum_text": self.minimum_text,
            "band_label": self.band_label,
            "cubic_feet_min": self.cubic_feet_min,
            "cubic_feet_max": self.cubic_feet_max,
            "rate": float(self.rate) if self.rate is not None else None,
            "rate_text": self.rate_text,
            "sort_order": self.sort_order,
        }


class PricingService(Base):
    __tablename__ = "pricing_services"

    id = Column(String(36), primary_key=True, default=_uuid)
    plan_id = Column(String(36), ForeignKey("pricing_plans.id", ondelete="CASCADE"), primary_key=True, index=True)
    name = Column(String(500), nullable=False)
    rate_text = Column(String(255), nullable=False, default="")
    comments = Column(Text, nullable=False, default="")
    sort_order = Column(Integer, nullable=False, default=0)

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "rate_text": self.rate_text,
            "comments": self.comments,
            "sort_order": self.sort_order,
        }


class LocalPricingRoute(Base):
    __tablename__ = "local_pricing_routes"
    __table_args__ = (
        UniqueConstraint("company_id", "pickup", "delivery", name="uq_local_pricing_routes_company_pair"),
    )

    id = Column(String(36), primary_key=True, default=_uuid)
    company_id = Column(String(36), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    pickup = Column(String(64), nullable=False)
    delivery = Column(String(64), nullable=False)
    sort_order = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), default=_now)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)

    def to_dict(self):
        return {
            "id": self.id,
            "company_id": self.company_id,
            "pickup": self.pickup,
            "delivery": self.delivery,
            "sort_order": int(self.sort_order or 0),
        }

class LeadLiveSwitch(Base):
    __tablename__ = "lead_liveswitch"
    lead_id = Column(String(36), ForeignKey("leads.id", ondelete="CASCADE"), primary_key=True)
    details = Column(Text, nullable=False)


class PublicMoveAccess(Base):
    __tablename__ = 'public_move_access'
    id = Column(String(36), primary_key=True, default=_uuid)
    lead_id = Column(String(36), ForeignKey('leads.id', ondelete='CASCADE'), nullable=False, unique=True)
    job_id = Column(String(36), ForeignKey('lead_jobs.id', ondelete='CASCADE'), nullable=False)
    key_hash = Column(String(64), nullable=False, unique=True)
    request_hash = Column(String(64), nullable=False)
    token_hash = Column(String(64), nullable=False)
    expires_at = Column(DateTime, nullable=False)
    revoked = Column(Boolean, nullable=False, default=False)
    otp_hash = Column(String(64))
    otp_expires = Column(DateTime)
    otp_attempts = Column(Integer, nullable=False, default=0)
    otp_sent_at = Column(DateTime)
    otp_hour = Column(DateTime)
    otp_sends = Column(Integer, nullable=False, default=0)
    contact_hash = Column(String(64))
    published_price = Column(Numeric(12, 2))
    published_cuft = Column(Numeric(12, 2))
    published_at = Column(DateTime)
    link_sms_sent_at = Column(DateTime)
    link_sms_phone_last4 = Column(String(4))
    link_email_sent_at = Column(DateTime)
    link_email_hint = Column(String(255))  # The address it went to, masked: n***@gmail.com
    # The short link's code (/move/s/<code>), made the first time the link is sent; it opens the page as the full
    # link does, so it is random and long enough not to be guessed.
    short_code = Column(String(16), unique=True)
    created_at = Column(DateTime, default=_now)


class PublicMoveRepVerification(Base):
    __tablename__ = 'public_move_rep_verification'
    id = Column(String(36), ForeignKey('public_move_access.id', ondelete='CASCADE'), primary_key=True)
    otp_hash = Column(String(64))
    otp_expires = Column(DateTime)
    otp_attempts = Column(Integer, nullable=False, default=0)
    otp_sent_at = Column(DateTime)
    otp_hour = Column(DateTime)
    otp_sends = Column(Integer, nullable=False, default=0)
    contact_hash = Column(String(64))


class PublicMoveSession(Base):
    __tablename__ = 'public_move_sessions'
    token_hash = Column(String(64), primary_key=True)
    access_id = Column(String(36), ForeignKey('public_move_access.id', ondelete='CASCADE'), nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False)
    contact_hash = Column(String(64), nullable=False)


class AccessAuditLog(Base):
    __tablename__ = "access_audit_logs"

    id = Column(String(36), primary_key=True, default=_uuid)
    created_at = Column(DateTime(timezone=True), default=_now, index=True)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    user_name = Column(String(255), nullable=False, default="Anonymous")
    user_email = Column(String(255), nullable=True)
    user_role = Column(String(50), nullable=False, default="anonymous")
    ip_address = Column(String(100), nullable=False, index=True)
    method = Column(String(10), nullable=False, index=True)
    path = Column(String(1000), nullable=False, index=True)
    query_params = Column(Text, nullable=True)
    status_code = Column(Integer, nullable=False, index=True)
    error_message = Column(Text, nullable=True)
    request_body = Column(Text, nullable=True)
    response_body = Column(Text, nullable=True)
    duration_ms = Column(Integer, nullable=False, default=0)
    user_agent = Column(Text, nullable=True)
    referer = Column(Text, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "created_at": self.created_at.isoformat() if self.created_at else "",
            "user_id": self.user_id,
            "user_name": self.user_name,
            "user_email": self.user_email,
            "user_role": self.user_role,
            "ip_address": self.ip_address,
            "method": self.method,
            "path": self.path,
            "query_params": self.query_params or "",
            "status_code": self.status_code,
            "error_message": self.error_message or "",
            "request_body": self.request_body,
            "response_body": self.response_body,
            "duration_ms": self.duration_ms,
            "user_agent": self.user_agent or "",
            "referer": self.referer or "",
        }


class WalkthroughRequest(Base):
    __tablename__ = 'walkthrough_requests'
    id = Column(String(36), primary_key=True, default=_uuid)
    lead_id = Column(String(36), ForeignKey('leads.id', ondelete='CASCADE'), nullable=False, index=True)
    job_id = Column(String(36), ForeignKey('lead_jobs.id', ondelete='CASCADE'), nullable=False)
    status = Column(String(20), nullable=False, default='requested')
    availability = Column(Text)
    timezone = Column(String(80), nullable=False, default='America/New_York')
    scheduled_at = Column(DateTime)
    assigned_to = Column(String(36), ForeignKey('users.id'))
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class PublicMoveUpload(Base):
    __tablename__ = 'public_move_uploads'
    attachment_id = Column(String(36), ForeignKey('lead_attachments.id', ondelete='CASCADE'), primary_key=True)
    access_id = Column(String(36), ForeignKey('public_move_access.id', ondelete='CASCADE'), nullable=False, index=True)
    request_id = Column(String(64), nullable=False)
    synced_at = Column(DateTime)
    sync_status = Column(String(20), nullable=False, default='pending', server_default='pending')
    sync_token = Column(String(36))
    sync_error = Column(Text)
    sync_upload_url = Column(Text)
    __table_args__ = (UniqueConstraint('access_id', 'request_id'),)


class PublicMoveRate(Base):
    __tablename__ = 'public_move_rates'
    key = Column(String(64), primary_key=True)
    window = Column(Integer, nullable=False)
    count = Column(Integer, nullable=False)

class PublicMovePendingUpload(Base):
    __tablename__ = 'public_move_pending_uploads'
    id = Column(String(36), primary_key=True, default=_uuid)
    access_id = Column(String(36), ForeignKey('public_move_access.id', ondelete='CASCADE'), nullable=False, index=True)
    request_id = Column(String(64), nullable=False)
    object_key = Column(Text, nullable=False)
    file_name = Column(String(255), nullable=False)
    content_type = Column(String(120), nullable=False)
    file_size = Column(BigInteger, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    __table_args__ = (UniqueConstraint('access_id', 'request_id'),)


class InventoryRoomType(Base):
    __tablename__ = 'inventory_room_types'
    id = Column(String(36), primary_key=True)
    name = Column(String(100), nullable=False, unique=True)
    sort_order = Column(Integer, nullable=False, default=0)


class InventoryCatalogItem(Base):
    __tablename__ = 'inventory_catalog_items'
    id = Column(String(36), primary_key=True)
    name = Column(String(255), nullable=False, index=True)
    description = Column(Text, nullable=False, default='')
    cuft = Column(Numeric(12, 2), nullable=False)
    weight = Column(Numeric(12, 2), nullable=False)
    active = Column(Boolean, nullable=False, default=True)
    deleted = Column(Boolean, nullable=False, default=False, server_default='false')
    packing_materials = Column(Text, nullable=False, default='[]')


class InventoryCatalogSet(Base):
    __tablename__ = 'inventory_catalog_sets'
    id = Column(String(36), primary_key=True)
    name = Column(String(200), nullable=False)
    components = Column(Text, nullable=False, default='[]')


class InventoryEditState(Base):
    __tablename__ = 'inventory_edit_states'
    job_id = Column(String(36), ForeignKey('lead_jobs.id', ondelete='CASCADE'), primary_key=True)
    source_hash = Column(String(64), nullable=False)
    revision = Column(String(36), nullable=False)
    report_id = Column(String(100))
    receipts = Column(Text, nullable=False, default='{}')


class InventoryEditRoom(Base):
    __tablename__ = 'inventory_edit_rooms'
    id = Column(String(36), primary_key=True)
    job_id = Column(String(36), ForeignKey('lead_jobs.id', ondelete='CASCADE'), nullable=False, index=True)
    room_type_id = Column(String(100), ForeignKey('inventory_room_types.id'))
    name = Column(String(100), nullable=False)
    sort_order = Column(Integer, nullable=False, default=0)


class InventoryEditItem(Base):
    __tablename__ = 'inventory_edit_items'
    id = Column(String(36), primary_key=True)
    job_id = Column(String(36), ForeignKey('lead_jobs.id', ondelete='CASCADE'), nullable=False, index=True)
    room_id = Column(String(36), ForeignKey('inventory_edit_rooms.id', ondelete='CASCADE'), nullable=False, index=True)
    catalog_item_id = Column(String(100), ForeignKey('inventory_catalog_items.id'))
    # Only custom names or explicit overrides; default catalog names come from a JOIN.
    name = Column(String(200))
    quantity = Column(Integer, nullable=False)
    unit_cuft = Column(Numeric(18, 8), nullable=False)
    unit_weight = Column(Numeric(18, 8), nullable=False, default=0)
    going = Column(Boolean, nullable=False, default=True)
    # Older rows marked a whole row CP (True) or PBO (False); mover_pack_count replaces that.
    mover_pack = Column(Boolean)
    # How many of this row's units the movers pack.
    mover_pack_count = Column(Integer)
    # True for a row from the customer's list or edited by hand: a new report keeps it.
    # False for a row from a LiveSwitch report: the next report replaces it. None: saved before this was recorded.
    manual = Column(Boolean)
    # Units of this row an item answer took off the move (not shipping); quantity stays what the customer has.
    excluded_quantity = Column(Integer, nullable=False, default=0, server_default='0')
    # A report item's name as the report gave it (its photos are found by it), when the catalog's name replaced it.
    reference_name = Column(String(200))
    # What this row's item questions are identified by: kept as the row moves, so its answers stay with it.
    question_key = Column(String(200))
    selections = Column(Text, nullable=False, default='{}')
    sort_order = Column(Integer, nullable=False, default=0)
    inventory_record_id = Column(String(36))
    set_id = Column(String(36))
    set_name = Column(String(200))


@event.listens_for(LeadJob.move_date, "set", active_history=True)
def _clear_pickup_window_end(job, value, old, initiator):
    """A move date change (the job tab, the customer page, the chat, SmartMoving) clears the pickup window's end: the
    window is the new move date alone, until an end is set again."""
    if old is not NO_VALUE and old is not None and str(old)[:10] != str(value or "")[:10]:
        job.pickup_window_end = None
