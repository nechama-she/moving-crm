"""Reports > Leads: the leads created in a range, filtered, sorted and paged, with the totals of everything filtered."""
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
import models
from leads_report import PAGE_SIZE, leads_report, leads_report_excel


@pytest.fixture
def db():
    engine = create_engine('sqlite://')
    models.Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all([models.Company(id='gorilla', name='Gorilla Haulers'), models.Company(id='top', name='Top Tier Van Lines'),
                         models.User(id='rep', email='rep@example.com', name='Dana Rep', password_hash='x', role='sales_rep')])

        session.add(models.LeadPriority(number=1, label='Hot'))

        def lead(id, created, company='gorilla', source='facebook', status='new', total=None, priority=0):
            session.add(models.Lead(id=id, full_name=f'Customer {id}', company_id=company, referral_source=source, status=status, priority=priority,
                                    assigned_to='rep', created_at=created, pickup_zip='Rockville, MD 20850',
                                    estimated_total=None if total is None else f'{{"finalTotal": {total}}}'))
        # December 2026, in New York: the 1st at 00:30 there is still November 30 in nothing but UTC.
        lead('a', datetime(2026, 12, 1, 5, 30, tzinfo=timezone.utc), status='booked', total=1000, priority=1)
        lead('b', datetime(2026, 12, 5, tzinfo=timezone.utc), source='google', total=500)
        lead('c', datetime(2026, 12, 9, tzinfo=timezone.utc), company='top', status='Scheduled', total=2000)
        lead('d', datetime(2026, 12, 9, tzinfo=timezone.utc), company=None, source='')
        # Outside the range: November 30 in New York, and January.
        lead('early', datetime(2026, 12, 1, 4, 30, tzinfo=timezone.utc), status='booked', total=9)
        lead('late', datetime(2027, 1, 1, 6, tzinfo=timezone.utc))
        session.commit()
        yield session
    engine.dispose()


DECEMBER = (date(2026, 12, 1), date(2026, 12, 31))


def ids(report):
    return [row['id'] for row in report['rows']]


def test_the_month_with_its_totals(db):
    report = leads_report(db, *DECEMBER)
    assert sorted(ids(report)) == ['a', 'b', 'c', 'd']
    assert report['totals'] == {'leads': 4, 'sold': 2, 'booking_percentage': 50.0, 'value': 3500.0, 'sold_value': 3000.0, 'average_job': 1500.0}
    assert leads_report(db, *DECEMBER, statuses=['new'])['totals']['average_job'] is None
    row = next(row for row in report['rows'] if row['id'] == 'c')
    assert (row['company'], row['rep'], row['value'], row['pickup']) == ('Top Tier Van Lines', 'Dana Rep', 2000.0, 'Rockville, MD 20850')
    assert next(row for row in report['rows'] if row['id'] == 'a')['priority'] == 'Hot' and row['priority'] == ''


def test_filters_combine(db):
    assert sorted(ids(leads_report(db, *DECEMBER, company_ids=['gorilla']))) == ['a', 'b']
    assert sorted(ids(leads_report(db, *DECEMBER, company_ids=['top', '__unassigned__']))) == ['c', 'd']
    assert sorted(ids(leads_report(db, *DECEMBER, referral_sources=['facebook']))) == ['a', 'c']
    assert ids(leads_report(db, *DECEMBER, referral_sources=[''])) == ['d']
    assert sorted(ids(leads_report(db, *DECEMBER, statuses=['booked', 'scheduled']))) == ['a', 'c']
    assert sorted(ids(leads_report(db, *DECEMBER, statuses=['new']))) == ['b', 'd']
    assert ids(leads_report(db, *DECEMBER, priorities=[1])) == ['a']
    assert sorted(ids(leads_report(db, *DECEMBER, priorities=[0]))) == ['b', 'c', 'd']
    only = leads_report(db, *DECEMBER, company_ids=['gorilla'], referral_sources=['facebook'], statuses=['booked'], priorities=[1])
    assert ids(only) == ['a'] and only['totals']['leads'] == 1


def test_a_referral_source_or_status_of_only_spaces_is_found(db):
    # The lead page shows a referral source of only spaces as none: No referral source finds it, and the lists agree.
    db.add(models.Lead(id='e', full_name='Customer e', company_id='top', referral_source='  ', status=' Lost ', priority=0,
                       created_at=datetime(2026, 12, 10, tzinfo=timezone.utc)))
    db.commit()
    assert sorted(ids(leads_report(db, *DECEMBER, referral_sources=['']))) == ['d', 'e']
    assert ids(leads_report(db, *DECEMBER, statuses=['lost'])) == ['e']
    options = leads_report(db, *DECEMBER)['options']
    assert [source['id'] for source in options['referral_sources']] == ['facebook', 'google', '']
    assert 'lost' in [status['id'] for status in options['statuses']]


def test_sorted_by_any_column(db):
    assert ids(leads_report(db, *DECEMBER, sort='created', direction='asc'))[:2] == ['a', 'b']
    assert ids(leads_report(db, *DECEMBER, sort='company', direction='asc'))[-1] == 'd'  # No company last.
    assert ids(leads_report(db, *DECEMBER, sort='customer', direction='desc'))[0] == 'd'
    by_value = leads_report(db, *DECEMBER, sort='value', direction='desc')['rows']
    assert [row['value'] for row in by_value] == sorted((row['value'] for row in by_value), reverse=True)
    by_value = leads_report(db, *DECEMBER, sort='value', direction='asc')['rows']
    assert [row['value'] for row in by_value] == sorted(row['value'] for row in by_value)


def test_one_page_at_a_time(db):
    from datetime import timedelta
    for index in range(PAGE_SIZE + 5):
        db.add(models.Lead(id=f'many-{index:03}', full_name='Many', company_id='gorilla', status='new',
                           created_at=datetime(2026, 12, 20, tzinfo=timezone.utc) + timedelta(minutes=index)))
    db.commit()
    first = leads_report(db, *DECEMBER)
    second = leads_report(db, *DECEMBER, offset=PAGE_SIZE)
    assert len(first['rows']) == PAGE_SIZE and len(second['rows']) == 9 and first['totals']['leads'] == PAGE_SIZE + 9
    assert not set(ids(first)) & set(ids(second))


def test_options(db):
    options = leads_report(db, *DECEMBER)['options']
    assert [company['name'] for company in options['companies']] == ['Gorilla Haulers', 'Top Tier Van Lines', 'No company']
    assert [source['id'] for source in options['referral_sources']] == ['facebook', 'google', '']
    assert [status['id'] for status in options['statuses']] == ['booked', 'new', 'scheduled']
    assert options['priorities'] == [{'id': '1', 'name': 'Hot'}, {'id': '0', 'name': 'No priority'}]


def test_each_filter_offers_only_what_the_other_picks_leave(db):
    def options(field, **picked):
        return [option['id'] for option in leads_report(db, *DECEMBER, **picked)['options'][field]]
    # Gorilla Haulers' leads: only their statuses, sources and priorities.
    assert options('statuses', company_ids=['gorilla']) == ['booked', 'new']
    assert options('referral_sources', company_ids=['gorilla']) == ['facebook', 'google']
    assert options('priorities', company_ids=['gorilla']) == ['1', '0']
    # Booked: only the companies with a booked lead; new: also the lead with no company.
    assert options('companies', statuses=['booked']) == ['gorilla']
    assert options('companies', statuses=['new']) == ['gorilla', '__unassigned__']
    # A filter's own picks do not narrow its own list.
    assert options('companies', company_ids=['gorilla']) == ['gorilla', 'top', '__unassigned__']
    # The range counts: the booked lead before December adds nothing.
    assert options('statuses', company_ids=['gorilla'], referral_sources=['facebook']) == ['booked']
    # The totals still count only the filtered leads.
    assert leads_report(db, *DECEMBER, company_ids=['gorilla'], statuses=['booked'])['totals']['leads'] == 1


def test_the_rep_filter(db):
    db.add(models.User(id='rep2', email='rep2@example.com', name='Avi Rep', password_hash='x', role='sales_rep'))
    db.get(models.Lead, 'b').assigned_to = 'rep2'
    db.get(models.Lead, 'c').assigned_to = None
    db.commit()
    assert ids(leads_report(db, *DECEMBER, rep_ids=['rep2'])) == ['b']
    assert sorted(ids(leads_report(db, *DECEMBER, rep_ids=['rep', '__unassigned__']))) == ['a', 'c', 'd']
    # The list: the reps of the leads the other picks keep, by name, then No rep.
    assert [rep['id'] for rep in leads_report(db, *DECEMBER)['options']['reps']] == ['rep2', 'rep', '__unassigned__']
    assert [rep['id'] for rep in leads_report(db, *DECEMBER, company_ids=['gorilla'])['options']['reps']] == ['rep2', 'rep']
    # Picking a rep narrows the other lists.
    assert [c['id'] for c in leads_report(db, *DECEMBER, rep_ids=['rep2'])['options']['companies']] == ['gorilla']
    import io
    from openpyxl import load_workbook
    sheet = load_workbook(io.BytesIO(leads_report_excel(db, *DECEMBER, rep_ids=['rep2']))).active
    assert [row[1] for row in list(sheet.iter_rows(values_only=True))[1:]] == ['Customer b']


def test_a_rep_sees_only_their_own_leads(db):
    db.add(models.User(id='rep2', email='rep2@example.com', name='Avi Rep', password_hash='x', role='sales_rep'))
    db.get(models.Lead, 'b').assigned_to = 'rep2'
    db.commit()
    mine = leads_report(db, *DECEMBER, only_rep='rep2')
    assert ids(mine) == ['b'] and mine['totals']['leads'] == 1
    # Filters cannot reach past it, and the lists offer only what their leads have.
    assert ids(leads_report(db, *DECEMBER, only_rep='rep2', rep_ids=['rep'])) == []
    assert [rep['id'] for rep in mine['options']['reps']] == ['rep2']
    assert [source['id'] for source in mine['options']['referral_sources']] == ['google']
    import io
    from openpyxl import load_workbook
    sheet = load_workbook(io.BytesIO(leads_report_excel(db, *DECEMBER, only_rep='rep2'))).active
    assert [row[1] for row in list(sheet.iter_rows(values_only=True))[1:]] == ['Customer b']


def test_the_excel_file_has_every_filtered_lead_in_the_tables_order(db):
    import io
    from openpyxl import load_workbook
    sheet = load_workbook(io.BytesIO(leads_report_excel(db, *DECEMBER, sort='created', direction='asc'))).active
    rows = list(sheet.iter_rows(values_only=True))
    assert rows[0][:3] == ('Created', 'Customer', 'Company') and rows[0][-1] == 'Value'
    assert [row[1] for row in rows[1:]] == ['Customer a', 'Customer b', 'Customer c', 'Customer d']
    first = dict(zip(rows[0], rows[1]))
    assert (first['Created'].date(), first['Priority'], first['Value']) == (date(2026, 12, 1), 'Hot', 1000)
    assert 'Sold' not in first
    only = load_workbook(io.BytesIO(leads_report_excel(db, *DECEMBER, statuses=['new']))).active
    by_value = list(load_workbook(io.BytesIO(leads_report_excel(db, *DECEMBER, sort='value', direction='desc'))).active.iter_rows(values_only=True))[1:]
    assert [row[-1] or 0 for row in by_value] == sorted((row[-1] or 0 for row in by_value), reverse=True)
    assert sorted(row[1] for row in list(only.iter_rows(values_only=True))[1:]) == ['Customer b', 'Customer d']
