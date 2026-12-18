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


def filtered_leads(db: Session, start: date, end: date, company_ids=(), referral_sources=(), statuses=(), priorities=(), *, rep_ids=(),
                   only_rep=None):
    """The leads created from start to end (days in New York), with the filters given. only_rep: a sales rep's own leads
    alone (a rep sees no one else's, whatever the filters)."""
    # The range's first and last moments, in UTC, as created_at is saved.
    since = datetime.combine(start, time.min, EASTERN).astimezone(timezone.utc)
    until = datetime.combine(end + timedelta(days=1), time.min, EASTERN).astimezone(timezone.utc)
    query = db.query(Lead).filter(Lead.created_at >= since, Lead.created_at < until)
    if only_rep:
        query = query.filter(Lead.assigned_to == only_rep)
    if company_ids:
        unassigned = '__unassigned__' in company_ids
        chosen = [company_id for company_id in company_ids if company_id != '__unassigned__']
        query = query.filter(Lead.company_id.in_(chosen) | Lead.company_id.is_(None) if unassigned else Lead.company_id.in_(chosen))
    if referral_sources:
        # Trimmed, as the lead page shows it: one saved as only spaces has no referral source.
        query = query.filter(func.coalesce(func.trim(Lead.referral_source), '').in_([source.strip() for source in referral_sources]))
    if statuses:
        query = query.filter(func.lower(func.coalesce(func.trim(Lead.status), '')).in_([status.strip().lower() for status in statuses]))
    if priorities:
        # 0 (or none saved) is no priority.
        query = query.filter(func.coalesce(Lead.priority, 0).in_([int(priority) for priority in priorities]))
    if rep_ids:
        # '__unassigned__': no rep.
        chosen = [rep_id for rep_id in rep_ids if rep_id != '__unassigned__']
        no_rep = func.coalesce(Lead.assigned_to, '') == ''
        query = query.filter(Lead.assigned_to.in_(chosen) | no_rep if '__unassigned__' in rep_ids else Lead.assigned_to.in_(chosen))
    return query


def leads_report(db: Session, start: date, end: date, company_ids=(), referral_sources=(), statuses=(), priorities=(), sort='created',
                 direction='desc', offset=0, *, rep_ids=(), only_rep=None):
    from lead_overview import TOTAL, amount
    query = filtered_leads(db, start, end, company_ids, referral_sources, statuses, priorities, rep_ids=rep_ids, only_rep=only_rep)
    # One read of the range's leads (only the columns needed) gives both the totals of everything filtered and what each
    # filter offers: the values of the leads the other filters' picks keep. A filter's own picks do not narrow its list,
    # so more of its values can still be added.
    unassigned = '__unassigned__' in company_ids
    chosen_companies = set(company_ids) - {'__unassigned__'}
    chosen_sources = {source.strip() for source in referral_sources}
    chosen_statuses = {status.strip().lower() for status in statuses}
    chosen_priorities = {int(priority) for priority in priorities}
    no_rep = '__unassigned__' in rep_ids
    chosen_reps = set(rep_ids) - {'__unassigned__'}
    offered = {'company_ids': set(), 'rep_ids': set(), 'referral_sources': set(), 'statuses': set(), 'priorities': set()}
    leads = sold_count = 0
    value = sold_value = Decimal(0)
    values = []
    columns = (Lead.id, Lead.company_id, Lead.assigned_to, Lead.referral_source, Lead.status, Lead.priority, *TOTAL)
    for row in filtered_leads(db, start, end, only_rep=only_rep).with_entities(*columns).yield_per(1000):
        # The same tests as filtered_leads makes in the database.
        status = (row.status or '').strip().lower()
        source = (row.referral_source or '').strip()
        rep_id = row.assigned_to or None
        keeps = {'company_ids': not company_ids or (row.company_id in chosen_companies if row.company_id is not None else unassigned),
                 'rep_ids': not rep_ids or (rep_id in chosen_reps if rep_id is not None else no_rep),
                 'referral_sources': not referral_sources or source in chosen_sources,
                 'statuses': not statuses or status in chosen_statuses,
                 'priorities': not priorities or (row.priority or 0) in chosen_priorities}
        for field, found in (('company_ids', row.company_id), ('rep_ids', rep_id), ('referral_sources', source),
                             ('statuses', status), ('priorities', row.priority or 0)):
            if all(kept for other, kept in keeps.items() if other != field):
                offered[field].add(found)
        if not all(keeps.values()):
            continue
        lead_value = amount(row)
        values.append((lead_value, row.id))
        leads += 1
        value += lead_value
        if (row.status or '').strip().lower() in SOLD_STATUSES:
            sold_count += 1
            sold_value += lead_value
    labels = _priority_labels(db)
    if sort == 'value':
        rows = [_row(found, labels) for found in _rows_by_value(db, query, _value_order(values, direction)[offset:offset + PAGE_SIZE])]
    else:
        rows = [_row(found, labels) for found in _sorted_rows(db, query, sort, direction).offset(offset).limit(PAGE_SIZE)]
    return {'totals': {'leads': leads, 'sold': sold_count, 'booking_percentage': round(sold_count * 100 / leads, 1) if leads else None,
                       'value': float(value), 'sold_value': float(sold_value),
                       # The average sold job: the sold value over the leads sold.
                       'average_job': round(float(sold_value) / sold_count, 2) if sold_count else None},
            'rows': rows, 'offset': offset, 'page_size': PAGE_SIZE, 'options': _options(db, offered, labels)}


def _value_order(values, direction):
    """The leads' ids by value (worked out in Python, as the value is added up from the lead's prices), ties by id."""
    ordered = sorted(values, key=lambda item: (item[0] if direction == 'asc' else -item[0], item[1]))
    return [lead_id for _, lead_id in ordered]


def _rows_by_value(db, query, lead_ids):
    """These leads' rows, in the order of lead_ids."""
    found = {row[0].id: row for row in _sorted_rows(db, query.filter(Lead.id.in_(lead_ids)), 'created', 'desc')} if lead_ids else {}
    return [found[lead_id] for lead_id in lead_ids if lead_id in found]


def _priority_labels(db):
    from models import LeadPriority
    return dict(db.query(LeadPriority.number, LeadPriority.label))


def _sorted_rows(db, query, sort, direction):
    """The filtered leads in the chosen order, each with its company's and rep's names and its pickup and delivery."""
    rep = aliased(User)
    pickup = _primary_job_value(db, LeadJob.pickup_zip, Lead.pickup_zip)
    delivery = _primary_job_value(db, LeadJob.delivery_zip, Lead.delivery_zip)
    columns = {'created': Lead.created_at, 'customer': Lead.full_name, 'company': Company.name,
               'referral_source': Lead.referral_source, 'rep': rep.name, 'status': Lead.status, 'priority': Lead.priority,
               'move_type': Lead.move_type, 'move_date': Lead.move_date, 'pickup': pickup, 'delivery': delivery}
    column = columns.get(sort, Lead.created_at)
    ordered = column.asc().nulls_last() if direction == 'asc' else column.desc().nulls_last()
    return (query.outerjoin(Company, Company.id == Lead.company_id).outerjoin(rep, rep.id == Lead.assigned_to)
            .add_columns(Company.name, rep.name, pickup, delivery).order_by(ordered, Lead.id))


def _row(found, labels):
    from lead_overview import amount
    lead, company, rep_name, origin, destination = found
    return {'id': lead.id, 'created_at': lead.created_at.isoformat() if lead.created_at else '', 'customer': lead.full_name or '',
            'company': company or '', 'referral_source': lead.referral_source or '',
            'rep': rep_name or '', 'status': lead.status or '',
            'priority': labels.get(lead.priority) or (str(lead.priority) if lead.priority else ''),
            'move_type': lead.move_type or '', 'move_date': lead.move_date or '', 'pickup': origin or '', 'delivery': destination or '',
            'value': float(amount(lead))}


# The Excel file's columns: heading, and the row's key.
EXCEL_COLUMNS = [('Created', 'created_at'), ('Customer', 'customer'), ('Company', 'company'),
                 ('Referral source', 'referral_source'), ('Rep', 'rep'), ('Status', 'status'), ('Priority', 'priority'),
                 ('Move type', 'move_type'), ('Pickup', 'pickup'), ('Delivery', 'delivery'),
                 ('Move date', 'move_date'), ('Value', 'value')]


def leads_report_excel(db: Session, start: date, end: date, company_ids=(), referral_sources=(), statuses=(), priorities=(),
                       sort='created', direction='desc', *, rep_ids=(), only_rep=None):
    """Every filtered lead (not one page), in the table's order and columns, as an Excel workbook's bytes."""
    from io import BytesIO
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font
    query = filtered_leads(db, start, end, company_ids, referral_sources, statuses, priorities, rep_ids=rep_ids, only_rep=only_rep)
    labels = _priority_labels(db)
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet('Leads')
    sheet.freeze_panes = 'A2'
    for index, width in enumerate((12, 26, 22, 30, 18, 12, 14, 14, 34, 34, 12, 14)):
        sheet.column_dimensions[chr(65 + index)].width = width
    bold = Font(bold=True)
    header = []
    for title, _ in EXCEL_COLUMNS:
        cell = WriteOnlyCell(sheet, value=title)
        cell.font = bold
        header.append(cell)
    sheet.append(header)
    if sort == 'value':
        from lead_overview import TOTAL, amount
        order = _value_order([(amount(row), row.id) for row in query.with_entities(Lead.id, *TOTAL).yield_per(1000)], direction)
        ordered = (found for start in range(0, len(order), 500) for found in _rows_by_value(db, query, order[start:start + 500]))
    else:
        ordered = _sorted_rows(db, query, sort, direction).yield_per(500)
    for found in ordered:
        row = _row(found, labels)
        values = []
        for _, key in EXCEL_COLUMNS:
            value = row[key]
            if key == 'created_at' and value:
                cell = WriteOnlyCell(sheet, value=datetime.fromisoformat(value).astimezone(EASTERN).date())
                cell.number_format = 'mm/dd/yyyy'
            elif key == 'move_date' and value:
                try:
                    cell = WriteOnlyCell(sheet, value=date.fromisoformat(value[:10]))
                    cell.number_format = 'mm/dd/yyyy'
                except ValueError:
                    cell = WriteOnlyCell(sheet, value=value)
            elif key == 'value':
                cell = WriteOnlyCell(sheet, value=value or None)
                cell.number_format = '"$"#,##0.00'
            else:
                cell = WriteOnlyCell(sheet, value=value)
            values.append(cell)
        sheet.append(values)
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def _options(db, offered, labels):
    """The filters' lists from the values found, with the companies', reps' and priorities' names."""
    found = offered['company_ids']
    named = found - {None}
    companies = [{'id': company_id, 'name': name} for company_id, name in
                 db.query(Company.id, Company.name).filter(Company.id.in_(named)).order_by(Company.name)] if named else []
    rep_ids = offered['rep_ids'] - {None}
    reps = sorted(({'id': rep_id, 'name': (name or '').strip() or 'Unnamed rep'} for rep_id, name in
                   db.query(User.id, User.name).filter(User.id.in_(rep_ids))) if rep_ids else [], key=lambda rep: rep['name'].lower())
    sources = sorted(offered['referral_sources'], key=lambda value: (value == '', value.lower()))
    priorities = offered['priorities']
    return {'companies': companies + ([{'id': '__unassigned__', 'name': 'No company'}] if None in found else []),
            'reps': reps + ([{'id': '__unassigned__', 'name': 'No rep'}] if None in offered['rep_ids'] else []),
            'referral_sources': [{'id': value, 'name': value or 'No referral source'} for value in sources],
            'statuses': [{'id': value, 'name': value.capitalize()} for value in sorted(offered['statuses'] - {''})],
            'priorities': [{'id': str(number), 'name': labels.get(number) or f'Priority {number}'} for number in sorted(priorities - {0})]
            + ([{'id': '0', 'name': 'No priority'}] if 0 in priorities else [])}
