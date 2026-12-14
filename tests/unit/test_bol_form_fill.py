"""The Bill of Lading a company uploaded, used when it is turned on: its PDF with the move's values in the fields' boxes and
the customer's signatures on its signature fields; and the built Bill of Lading, as before, when it is not."""
import json
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND = Path(__file__).resolve().parents[2] / 'backend'
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bol_form_fields
import bol_form_fill
import models
from test_bol_form_fields import HEIGHT, WIDTH, form_pdf
from test_public_moves import portal  # noqa: F401  (fixture)

COMPANY = {'name': 'Gorilla Haulers LLC', 'office_address': '19960 Wild Cherry Ln, Germantown, MD 20874', 'phone': '(301) 747-5811',
           'dot_number': '3467429'}
VALUES = {'order_number': '28288-1', 'pickup_date': '2026-10-31', 'customer_name': 'Pat Customer', 'customer_phone': '2405550100',
          'pickup_address': '1 Origin St, Clarksville, MD 21029', 'total_estimate': '$5,561.79', 'minimum_cuft': '286 cu ft',
          'minimum_charge': '$1,875.00'}
SIGNATURE = {'name': 'Pat Customer', 'signed_at': '2026-11-06T15:00:00Z', 'date': '11/06/2026', 'strokes': [[[0.1, 0.5], [0.9, 0.6]]]}


def make_form(pdf=None):
    pdf = pdf or form_pdf()[0]
    _, found = bol_form_fields.read_form(pdf)
    form = SimpleNamespace(id='form-1', pdf=pdf, uploaded_at=datetime(2026, 12, 12))
    fields = [SimpleNamespace(**field) for field in found]
    return form, fields


def test_the_form_keeps_its_look_with_the_values_in_their_boxes():
    form, fields = make_form()
    values = bol_form_fill.form_values(COMPANY, VALUES)
    assert (values['pickup_street'], values['pickup_city_state_zip']) == ('1 Origin St', 'Clarksville, MD 21029')
    pdf = bol_form_fill.fill_form_pdf(form, fields, values)
    import pymupdf
    page = pymupdf.open(stream=pdf, filetype='pdf')[0]
    text = ' '.join(page.get_text().split())
    # The form's own wording is still there, with the values added.
    for value in ('ORIGIN', 'TOTAL ESTIMATED CHARGES:', '28288-1', '2026-10-31', 'Pat Customer', '1 Origin St', 'Clarksville, MD 21029',
                  '2405550100', '$5,561.79', '286 cu ft', '$1,875.00'):
        assert value in text, value
    # Each value inside its field's box.
    for field in fields:
        value = values.get(field.source)
        if not value:
            continue
        [hit] = [hit for hit in page.search_for(value) if hit.x0 >= field.left * WIDTH - 1 and hit.y0 >= field.top * HEIGHT - 1][:1]
        assert hit.x1 <= (field.left + field.width) * WIDTH + 1 and hit.y1 <= (field.top + field.height) * HEIGHT + 1, field.source


def test_each_signature_not_signed_yet_is_a_sign_here_spot_and_a_signed_one_shows_with_its_date():
    import pymupdf
    form, fields = make_form()
    values = bol_form_fill.form_values(COMPANY, VALUES)

    unsigned = bol_form_fill.fill_form_pdf(form, fields, values)
    assert pdf_link_contents(unsigned) == ['sign-here 0', 'sign-here 1']
    one = bol_form_fill.fill_form_pdf(form, fields, values, {0: SIGNATURE})
    assert pdf_link_contents(one) == ['sign-here 1']
    page = pymupdf.open(stream=one, filetype='pdf')[0]
    assert '11/06/2026' in page.get_text()
    both = bol_form_fill.fill_form_pdf(form, fields, values, {0: SIGNATURE, 1: dict(SIGNATURE, date='11/07/2026')})
    assert pdf_link_contents(both) == []
    assert '11/07/2026' in pymupdf.open(stream=both, filetype='pdf')[0].get_text()


def pdf_link_contents(pdf):
    """The Contents of every Link annotation, as the customer page's viewer reads them."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw
    import ctypes
    found = []
    document = pdfium.PdfDocument(pdf)
    for page in document:
        for index in range(raw.FPDFPage_GetAnnotCount(page)):
            annot = raw.FPDFPage_GetAnnot(page, index)
            if raw.FPDFAnnot_GetSubtype(annot) == raw.FPDF_ANNOT_LINK:
                size = raw.FPDFAnnot_GetStringValue(annot, b'Contents', None, 0)
                buffer = ctypes.create_string_buffer(size)
                raw.FPDFAnnot_GetStringValue(annot, b'Contents', ctypes.cast(buffer, ctypes.POINTER(raw.FPDF_WCHAR)), size)
                found.append(buffer.raw.decode('utf-16-le').rstrip('\x00'))
            raw.FPDFPage_CloseAnnot(annot)
    return sorted(found)


def test_a_turned_page_gets_its_values_where_the_page_shows_the_field():
    import pypdfium2 as pdfium
    from reportlab.pdfgen.canvas import Canvas
    import io
    # A page stored sideways and shown upright (Rotate 90): the field is at the shown page's top left.
    output = io.BytesIO()
    canvas = Canvas(output, pagesize=(792, 612))
    canvas.drawString(40, 40, 'form')
    canvas.showPage()
    canvas.save()
    document = pdfium.PdfDocument(output.getvalue())
    document[0].set_rotation(90)
    turned = io.BytesIO()
    document.save(turned)
    form = SimpleNamespace(id='f', pdf=turned.getvalue(), uploaded_at=datetime(2026, 12, 12))
    field = SimpleNamespace(page=0, source='customer_name', signature_number=None, left=.05, top=.05, width=.5, height=.04, mandatory=True)
    pdf = bol_form_fill.fill_form_pdf(form, [field], {'customer_name': 'PAT CUSTOMER'})
    before = pdfium.PdfDocument(form.pdf)[0].render(scale=1).to_pil().convert('L')
    after = pdfium.PdfDocument(pdf)[0].render(scale=1).to_pil().convert('L')
    width, height = after.size
    assert (width, height) == (612, 792)
    # What filling added: all of it in the field's box, at the shown page's top left.
    added = [(x, y) for x in range(width) for y in range(height) if after.getpixel((x, y)) < 128 <= before.getpixel((x, y))]
    assert added and all(.05 * width - 2 <= x <= .55 * width + 2 and .05 * height - 2 <= y <= .09 * height + 2 for x, y in added)


def test_a_value_the_move_does_not_have_leaves_its_box_empty():
    import pymupdf
    form, fields = make_form()
    # No street (only a city): all of it on the city, state and ZIP line, the street box left empty.
    values = bol_form_fill.form_values(COMPANY, dict(VALUES, pickup_address='Potomac, Maryland 20854, USA', pickup_date=''))
    assert (values['pickup_street'], values['pickup_city_state_zip']) == ('', 'Potomac, Maryland 20854')
    text = pymupdf.open(stream=bol_form_fill.fill_form_pdf(form, fields, values), filetype='pdf')[0].get_text()
    assert 'Potomac, Maryland 20854' in text and '2026-10-31' not in text and 'Pat Customer' in text


# ----- On the customer page -----

def signed_move(db, lead, access, move_type='Long Distance'):
    from models import Company, EstimateSignature, LeadJob
    db.add(Company(id='co', name='Gorilla Haulers LLC', phone='(301) 747-5811'))
    lead.company_id, lead.move_type = 'co', move_type
    db.get(LeadJob, access.job_id).company_id = 'co'
    data = {'name': 'Pat Customer', 'phone': '2405550100', 'email': 'pat@example.com', 'pickup': '1 Origin St, Clarksville, MD 21029',
            'delivery': '2 Destination Ave, San Antonio, TX 78253', 'move_date': '2026-10-31', 'company_details': COMPANY,
            'estimate': {'price': 5561.79, 'cuft': 286, 'charges': []}}
    db.add(EstimateSignature(id='estimate-1', lead_id=lead.id, job_id=access.job_id, report_id='report-1',
                             snapshot=json.dumps({'data': data}), pdf=b'%PDF', signer_name='Pat', signed_at=datetime(2026, 11, 6, 15)))
    db.commit()


def add_form(db, enabled=True, move_type='Long Distance'):
    from models import BillOfLadingForm, BillOfLadingFormField
    pdf, _ = form_pdf()
    _, found = bol_form_fields.read_form(pdf)
    form = BillOfLadingForm(id='form-1', company_id='co', file_name='Our BOL.pdf', pdf=pdf, enabled=enabled, move_type=move_type)
    db.add(form)
    db.flush()
    db.add_all([BillOfLadingFormField(form_id=form.id, **field) for field in found
                if field['source'] not in ('minimum_charge',)])
    db.commit()
    return form


def sign(mod, access, db, spot, revision):
    body = SimpleNamespace(name='Pat Customer', strokes=[[[0.1, 0.5], [0.9, 0.6]]])
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(mod, '_archive_signed_pdf', lambda *args, **kwargs: None)
        patched.setattr(mod, 'is_rep_request', lambda *args, **kwargs: False)
        import customer_activity_log
        patched.setattr(customer_activity_log, 'publish', lambda *args, **kwargs: None)
        return mod.sign_bill_of_lading(spot, revision, body, access, db, None)


def test_turned_on_the_customer_signs_the_companys_own_form(portal):
    import pymupdf
    mod, db, lead, access = portal
    signed_move(db, lead, access)
    add_form(db)
    assert mod._bill_of_lading_status(access, db, True) == {'signed': False}
    response = mod.bill_of_lading_pdf(access, db)
    revision = response.headers['X-Revision']
    assert revision.startswith(bol_form_fill.FINGERPRINT_PREFIX) and response.headers['X-Signed'] == '0'
    text = ' '.join(pymupdf.open(stream=response.body, filetype='pdf')[0].get_text().split())
    assert 'Pat Customer' in text and '$5,561.79' in text and '1 Origin St' in text
    assert pdf_link_contents(response.body) == ['sign-here 0', 'sign-here 1']
    sign(mod, access, db, 0, revision)
    after = mod.bill_of_lading_pdf(access, db)
    assert pdf_link_contents(after.body) == ['sign-here 1'] and after.headers['X-Signed'] == '0'
    sign(mod, access, db, 1, revision)
    done = mod.bill_of_lading_pdf(access, db)
    assert done.headers['X-Signed'] == '1' and pdf_link_contents(done.body) == []
    assert mod._bill_of_lading_status(access, db, True) == {'signed': True}
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as no_spot:
        sign(mod, access, db, 2, revision)
    assert no_spot.value.status_code == 404


def test_turned_off_or_for_other_moves_the_bill_of_lading_is_the_built_one_as_before(portal):
    mod, db, lead, access = portal
    signed_move(db, lead, access)
    # No Bill of Lading documents and the form off: no Bill of Lading, as before.
    add_form(db, enabled=False)
    assert mod._bill_of_lading_status(access, db, True) is None
    assert mod._bill_of_lading(access, db) is None
    # On, but for local moves only.
    form = db.get(models.BillOfLadingForm, 'form-1')
    form.enabled, form.move_type = True, 'Local'
    db.commit()
    assert mod._bill_of_lading(access, db) is None
    # For all moves: used.
    form.move_type = 'All'
    db.commit()
    assert mod._bill_of_lading(access, db)[4].startswith(bol_form_fill.FINGERPRINT_PREFIX)


def test_a_bill_of_lading_being_signed_stays_the_one_it_was_signed_on(portal):
    from models import BillOfLadingSignature, CompanyDocument
    mod, db, lead, access = portal
    signed_move(db, lead, access)
    db.add(CompanyDocument(company_id='co', key='bol', title='Interstate Bill of Lading Contract', body_html='<p>Terms</p>',
                           move_type='All', used_in='bill_of_lading', enabled=True))
    db.commit()
    built = mod._bill_of_lading(access, db)
    assert not built[4].startswith(bol_form_fill.FINGERPRINT_PREFIX) and built[5] == 2
    db.add(BillOfLadingSignature(lead_id=lead.id, job_id=access.job_id, estimate_signature_id='estimate-1', content_hash=built[4],
                                 spot=0, pdf=b'%PDF', signer_name='Pat', signature='{}', signed_at=datetime(2026, 11, 6, 16)))
    db.commit()
    # The company turns its form on in the middle: this move finishes on the built one.
    add_form(db)
    assert mod._bill_of_lading(access, db)[4] == built[4]


def test_a_value_missing_still_opens_the_form_to_sign(portal):
    from models import BillOfLadingFormField
    mod, db, lead, access = portal
    signed_move(db, lead, access)
    add_form(db)
    db.add(BillOfLadingFormField(form_id='form-1', page=0, source='first_available_delivery_date', left=.1, top=.9, width=.2,
                                 height=.02, mandatory=True, found_label=''))
    db.commit()
    assert pdf_link_contents(mod.bill_of_lading_pdf(access, db).body) == ['sign-here 0', 'sign-here 1']
