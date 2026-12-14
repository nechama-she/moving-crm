"""The Leads report (Reports > Leads): the leads created in a date range, one row each, filtered, sorted and paged by the
database, with the totals of everything filtered (leads, sold, booking percentage, value)."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func
from sqlalchemy.orm import Session, aliased

from models import Company, Lead, LeadJob, User

EASTERN = ZoneInfo('America/New_York')
# Sold: the lead's move is booked, as everywhere in the CRM (price_validity.BOOKED_STATUSES).
SOLD_STATUSES = ('booked', 'scheduled', 'completed')
PAGE_SIZE = 50


def _primary_job_value(db, column, fallback):
    """The lead's first job's value of column (as the leads list shows pickup and delivery), else the lead's own."""
    primary = (db.query(column).filter(LeadJob.lead_id == Lead.id).order_by(LeadJob.job_order, LeadJob.created_at, LeadJob.id)
               .limit(1).correlate(Lead).scalar_subquery())
    return func.coalesce(func.nullif(func.trim(primary), ''), fallback)


def filtered_leads(db: Session, start: date, end: date, company_ids=(), sources=(), sold=''):
    """The leads created from start to end (days in New York), with the filters given."""
    # The range's first and last moments, in UTC, as created_at is saved.
    since = datetime.combine(start, time.min, EASTERN).astimezone(timezone.utc)
    until = datetime.combine(end + timedelta(days=1), time.min, EASTERN).astimezone(timezone.utc)
    query = db.query(Lead).filter(Lead.created_at >= since, Lead.created_at < until)
    if company_ids:
        unassigned = '__unassigned__' in company_ids
        chosen = [company_id for company_id in company_ids if company_id != '__unassigned__']
        query = query.filter(Lead.company_id.in_(chosen) | Lead.company_id.is_(None) if unassigned else Lead.company_id.in_(chosen))
    if sources:
        query = query.filter(func.coalesce(Lead.source, '').in_(sources))
    if sold == 'yes':
        query = query.filter(func.lower(Lead.status).in_(SOLD_STATUSES))
    elif sold == 'no':
        query = query.filter(func.lower(func.coalesce(Lead.status, '')).notin_(SOLD_STATUSES))
    return query


def leads_report(db: Session, start: date, end: date, company_ids=(), sources=(), sold='', sort='created', direction='desc', offset=0):
    from lead_overview import TOTAL, amount
    query = filtered_leads(db, start, end, company_ids, sources, sold)
    # Totals of everything filtered: only the columns they need.
    leads = sold_count = 0
    value = sold_value = Decimal(0)
    for row in query.with_entities(Lead.status, *TOTAL).yield_per(1000):
        lead_value = amount(row)
        leads += 1
        value += lead_value
        if (row.status or '').strip().lower() in SOLD_STATUSES:
            sold_count += 1
            sold_value += lead_value
    rep = aliased(User)
    pickup = _primary_job_value(db, LeadJob.pickup_zip, Lead.pickup_zip)
    delivery = _primary_job_value(db, LeadJob.delivery_zip, Lead.delivery_zip)
    columns = {'created': Lead.created_at, 'customer': Lead.full_name, 'company': Company.name, 'source': Lead.source,
               'referral_source': Lead.referral_source, 'rep': rep.name, 'status': Lead.status, 'move_type': Lead.move_type,
               'move_date': Lead.move_date, 'pickup': pickup, 'delivery': delivery}
    column = columns.get(sort, Lead.created_at)
    ordered = column.asc().nulls_last() if direction == 'asc' else column.desc().nulls_last()
    page = (query.outerjoin(Company, Company.id == Lead.company_id).outerjoin(rep, rep.id == Lead.assigned_to)
            .add_columns(Company.name, rep.name, pickup, delivery).order_by(ordered, Lead.id).offset(offset).limit(PAGE_SIZE).all())
    rows = [{'id': lead.id, 'created_at': lead.created_at.isoformat() if lead.created_at else '', 'customer': lead.full_name or '',
             'company': company or '', 'source': lead.source or '', 'referral_source': lead.referral_source or '',
             'rep': rep_name or '', 'status': lead.status or '', 'sold': (lead.status or '').strip().lower() in SOLD_STATUSES,
             'move_type': lead.move_type or '', 'move_date': lead.move_date or '', 'pickup': origin or '', 'delivery': destination or '',
             'value': float(amount(lead))}
            for lead, company, rep_name, origin, destination in page]
    return {'totals': {'leads': leads, 'sold': sold_count, 'booking_percentage': round(sold_count * 100 / leads, 1) if leads else None,
                       'value': float(value), 'sold_value': float(sold_value)},
            'rows': rows, 'offset': offset, 'page_size': PAGE_SIZE}


def report_options(db: Session):
    """What the filters offer: every company, and every source a lead has."""
    companies = [{'id': company_id, 'name': name} for company_id, name in db.query(Company.id, Company.name).order_by(Company.name)]
    sources = sorted({source or '' for (source,) in db.query(Lead.source).distinct()}, key=lambda value: (value == '', value.lower()))
    return {'companies': companies + [{'id': '__unassigned__', 'name': 'No company'}],
            'sources': [{'id': source, 'name': source or 'No source'} for source in sources]}
