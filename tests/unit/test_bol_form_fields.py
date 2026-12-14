"""A company's own Bill of Lading, uploaded in settings: the fields the Bill of Lading fills today are found on it, each in
its box, whether the PDF has text or is a scan; and the settings routes keep the form and its fields."""
import importlib.util
import io
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

BACKEND = Path(__file__).resolve().parents[2] / 'backend'
sys.path.insert(0, str(BACKEND))
import bol_form_fields
import models

WIDTH, HEIGHT = 612, 792


def form_pdf():
    """A Bill of Lading front, laid out as the printed ones are: (the PDF, {name: the box a field belongs in, as shares
    of the page from the top left})."""
    from reportlab.pdfgen.canvas import Canvas
    output = io.BytesIO()
    canvas = Canvas(output, pagesize=(WIDTH, HEIGHT))
    boxes = {}

    def box(name, x, top, width, height):
        canvas.rect(x, HEIGHT - top - height, width, height)
        if name:
            boxes[name] = (x / WIDTH, top / HEIGHT, (x + width) / WIDTH, (top + height) / HEIGHT)

    def label(x, top, text, size=6):
        canvas.setFont('Helvetica', size)
        canvas.drawString(x, HEIGHT - top - size, text)

    canvas.setFont('Helvetica-Bold', 10)
    canvas.drawString(40, HEIGHT - 40, 'Gorilla Haulers LLC   ICC/MC No.: 1654219')
    for name, text, top in (('order', 'Order No.:', 30), ('pickup_date', 'Pickup Date:', 52)):
        box(name, 430, top, 140, 22)
        label(432, top + 2, text)
    # Origin and destination, side by side, each line a box with its label at the left.
    for x, heading in ((40, 'ORIGIN'), (310, 'DESTINATION')):
        canvas.setFont('Helvetica-Bold', 9)
        canvas.drawString(x + 100, HEIGHT - 100, heading)
        for index, text in enumerate(('NAME:', 'ADDRESS:', 'CITY/STATE/ZIP', 'PHONE:')):
            top = 104 + index * 18
            box(f'{heading.lower()} {text}', x, top, 262, 18)
            label(x + 2, top + 2, text)
    # The estimate's totals: a big label, then a box (with a $ in it).
    for index, (name, text) in enumerate((('total', 'TOTAL ESTIMATED CHARGES:'), ('cuft', 'MINIMUM Cu.Ft. / lbs.:'),
                                          ('minimum', 'TOTAL MINIMUM CHARGE:'))):
        top = 200 + index * 24
        label(40, top + 6, text, 11)
        box(name, 220, top, 90, 22)
        if name != 'cuft':
            label(223, top + 6, '$', 11)
    # Signature lines: the label at the top left of its box, the date in a box after it.
    for name, text, top in (('signature 1', "Customer's signature", 300), ('signature 2', "Customer's signature:", 600)):
        box(name, 40, top, 200, 26)
        label(42, top + 2, text)
        box(f'date {name[-1]}', 240, top, 60, 26)
        label(242, top + 2, 'Date')
    # Signed at delivery: filled on moving day, not by the customer page.
    canvas.setFont('Helvetica-Bold', 9)
    canvas.drawString(330, HEIGHT - 580, 'DELIVERY ACKNOWLEDGEMENT:')
    box(None, 330, 600, 200, 26)
    label(332, 602, "Customer's signature at delivery")
    canvas.showPage()
    canvas.setFont('Helvetica', 8)
    canvas.drawString(40, HEIGHT - 60, 'SECTION 1: Liability of the carrier is subject to the terms on this page.')
    canvas.save()
    return output.getvalue(), boxes


def scan_of(pdf):
    """The PDF as a scanned paper: a picture of each page, a little blurred, without text."""
    import pypdfium2 as pdfium
    from PIL import ImageFilter
    document = pdfium.PdfDocument(pdf)
    pictures = [page.render(scale=200 / 72).to_pil().convert('L').filter(ImageFilter.GaussianBlur(1)) for page in document]
    output = io.BytesIO()
    pictures[0].save(output, 'PDF', resolution=200, save_all=True, append_images=pictures[1:])
    return output.getvalue()


def fields_by_name(fields):
    return {(field['source'] + (f" {field['signature_number']}" if field['signature_number'] else '')): field for field in fields}


EXPECTED = {'order_number': 'order', 'pickup_date': 'pickup_date', 'customer_name': 'origin NAME:', 'pickup_street': 'origin ADDRESS:',
            'pickup_city_state_zip': 'origin CITY/STATE/ZIP', 'customer_phone': 'origin PHONE:', 'total_estimate': 'total',
            'minimum_cuft': 'cuft', 'minimum_charge': 'minimum', 'signature 1': 'signature 1', 'signature_date 1': 'date 1',
            'signature 2': 'signature 2', 'signature_date 2': 'date 2'}


def assert_found_in_boxes(fields, boxes):
    found = fields_by_name(fields)
    assert set(found) == set(EXPECTED)
    for name, box_name in EXPECTED.items():
        field = found[name]
        left, top, right, bottom = boxes[box_name]
        slack = .004
        assert field['page'] == 0 and field['mandatory'], name
        assert left - slack <= field['left'] and field['left'] + field['width'] <= right + slack, name
        assert top - slack <= field['top'] and field['top'] + field['height'] <= bottom + slack, name
        # Big enough to write in: a good part of the box.
        assert field['width'] >= .3 * (right - left) and field['height'] >= .4 * (bottom - top), name


def test_fields_the_bill_of_lading_fills_are_found_each_in_its_box():
    pdf, boxes = form_pdf()
    read_by, fields = bol_form_fields.read_form(pdf)
    assert read_by == ['text', 'text']
    assert_found_in_boxes(fields, boxes)
    found = fields_by_name(fields)
    assert found['customer_name']['found_label'] == 'NAME:'
    # A field goes after its label, never over it: the $ in the totals' boxes stays clear too.
    assert found['customer_name']['left'] > (40 + 20) / WIDTH
    assert found['total_estimate']['left'] > 230 / WIDTH


def test_a_scanned_form_is_read_from_its_picture():
    pdf, boxes = form_pdf()
    import pypdfium2 as pdfium
    # Textract reads the scan's words; here, the words the PDF had before it was scanned.
    words = [bol_form_fields.text_words(page) for page in pdfium.PdfDocument(pdf)]
    pictures = []

    def read(picture):
        pictures.append(picture)
        return words[len(pictures) - 1]
    with patch.object(bol_form_fields, 'ocr_words', side_effect=read):
        read_by, fields = bol_form_fields.read_form(scan_of(pdf))
    assert read_by == ['ocr', 'ocr'] and all(picture[:2] == b'\xff\xd8' for picture in pictures)
    assert_found_in_boxes(fields, boxes)


def test_a_page_that_cannot_be_read_is_left_for_placing_by_hand():
    pdf, _ = form_pdf()
    with patch.object(bol_form_fields, 'ocr_words', side_effect=RuntimeError('Textract is down')):
        read_by, fields = bol_form_fields.read_form(scan_of(pdf))
    assert read_by == ['unread', 'unread'] and fields == []


def test_labels_already_filled_or_signed_at_delivery_get_no_field():
    assert not bol_form_fields.reads_as('iccmcno1654219', ('iccmcno',))
    assert bol_form_fields.reads_as('ordernumber', ('order',)) is False  # 6 letters after it: another label.
    assert bol_form_fields.reads_as('orderno', ('order',))
    assert bol_form_fields.reads_as('totalminimumcharge', ('totalminimumcharge',))
    assert not bol_form_fields.reads_as('totalestimatedchargesandminimumcharges', ('totalestimatedcharges',))
    pdf, _ = form_pdf()
    _, fields = bol_form_fields.read_form(pdf)
    assert not any('delivery' in field['found_label'] for field in fields)
    # The destination is left empty, as on the Bill of Lading today.
    assert not any(field['source'].startswith('delivery') for field in fields)


def test_a_label_with_a_letter_wrong_is_still_found():
    # A scan's misread letter, or a typo on the form (the CRM's own form says Signatrue).
    assert bol_form_fields.reads_as('customerssignatrue', bol_form_fields.SIGNATURE_LABELS)
    assert bol_form_fields.reads_as('citystatezlp', ('citystatezip',))
    # A short label must match exactly: GAME is not NAME.
    assert not bol_form_fields.reads_as('game', ('name',))


def test_the_bill_of_lading_the_crm_prints_gets_the_same_fields():
    """The CRM's built form, uploaded as a company's own: signature labels at the bottom of their boxes, dates at the top
    of the next, and the minimum cu ft right-aligned in its own box before the value's box."""
    from bill_of_lading_pdf import build_bill_of_lading_pdf
    from test_bill_of_lading import COMPANY, terms
    _, fields = bol_form_fields.read_form(build_bill_of_lading_pdf(COMPANY, {}, terms()))
    found = fields_by_name(fields)
    assert set(found) == set(EXPECTED)
    assert found['signature 1']['found_label'] == "Customer's Signatrue"
    assert found['signature 2']['found_label'] == 'Shipper/Agent/Representative:'
    # The value's box starts after the label's: past its border, not in the gap before it.
    assert found['minimum_cuft']['left'] > found['total_estimate']['left'] - .02


def test_not_a_pdf_or_too_many_pages_is_refused_in_plain_words():
    with pytest.raises(ValueError, match='could not be opened as a PDF'):
        bol_form_fields.read_form(b'not a pdf')
    from reportlab.pdfgen.canvas import Canvas
    output = io.BytesIO()
    canvas = Canvas(output)
    for _ in range(bol_form_fields.MAX_PAGES + 1):
        canvas.showPage()
    canvas.save()
    with pytest.raises(ValueError, match='pages'):
        bol_form_fields.read_form(output.getvalue())


# ----- Settings routes -----

@pytest.fixture
def api():
    spec = importlib.util.spec_from_file_location('bill_of_lading_forms_test', BACKEND / 'routes/bill_of_lading_forms.py')
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'auth': SimpleNamespace(require_admin=lambda: None), 'database': SimpleNamespace(get_db=lambda: None)}):
        spec.loader.exec_module(module)
    engine = create_engine('sqlite://')
    models.Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(models.Company(id='co', name='Gorilla Haulers LLC'))
        db.commit()
        yield module, db
    engine.dispose()


def upload(api, db, data, name='Our BOL.pdf'):
    return api.upload_bill_of_lading_form('co', UploadFile(io.BytesIO(data), filename=name), SimpleNamespace(id=None), db)


def test_upload_keeps_the_pdf_and_its_found_fields(api):
    module, db = api
    assert module.bill_of_lading_form('co', None, db)['form'] is None
    pdf, _ = form_pdf()
    result = upload(module, db, pdf)
    assert result['form']['file_name'] == 'Our BOL.pdf'
    assert result['pages'] == [{'page': 0, 'read_by': 'text'}, {'page': 1, 'read_by': 'text'}]
    assert len(result['fields']) == len(EXPECTED) and all(field['id'] for field in result['fields'])
    assert {'key': 'signature', 'label': 'Customer signature', 'numbered': True} in result['sources']
    assert module.bill_of_lading_form_pdf('co', None, db).body == pdf
    assert module.bill_of_lading_form('co', None, db) == result


def test_fields_are_changed_added_and_removed_one_at_a_time(api):
    module, db = api
    pdf, _ = form_pdf()
    fields = {field['source']: field for field in upload(module, db, pdf)['fields']}
    name, phone = fields['customer_name'], fields['customer_phone']
    moved = module.change_bill_of_lading_form_field('co', name['id'], module.FieldChange(left=.2, top=.3), None, db)
    assert (moved['left'], moved['top'], moved['width'], moved['source']) == (.2, .3, name['width'], 'customer_name')
    # Another detail: a signature takes its number, and leaves it when it is something else again.
    changed = module.change_bill_of_lading_form_field('co', phone['id'], module.FieldChange(source='signature', signature_number=3), None, db)
    assert (changed['source'], changed['signature_number']) == ('signature', 3)
    changed = module.change_bill_of_lading_form_field('co', phone['id'], module.FieldChange(source='customer_email', mandatory=False), None, db)
    assert (changed['source'], changed['signature_number'], changed['mandatory']) == ('customer_email', None, False)
    added = module.add_bill_of_lading_form_field('co', module.FieldPlace(page=1, source='delivery_address', left=.1, top=.1, width=.3, height=.02), None, db)
    assert added['found_label'] == '' and not added['mandatory']
    module.remove_bill_of_lading_form_field('co', name['id'], None, db)
    sources = sorted(field['source'] for field in module.bill_of_lading_form('co', None, db)['fields'])
    assert 'customer_name' not in sources and 'delivery_address' in sources and 'customer_email' in sources
    with pytest.raises(HTTPException) as gone:
        module.change_bill_of_lading_form_field('co', name['id'], module.FieldChange(left=.1), None, db)
    assert gone.value.status_code == 404


@pytest.mark.parametrize('place, message', [
    ({'source': 'favorite_color'}, 'Choose what the field is filled with'),
    ({'source': 'signature'}, 'which signature'),
    ({'page': 5}, 'no such page'),
    ({'left': .9, 'width': .3}, 'on the page'),
])
def test_a_field_must_be_a_known_detail_on_the_page(api, place, message):
    module, db = api
    pdf, _ = form_pdf()
    upload(module, db, pdf)
    body = module.FieldPlace(**{'page': 0, 'source': 'customer_name', 'left': .1, 'top': .1, 'width': .2, 'height': .02, **place})
    with pytest.raises(HTTPException, match=message):
        module.add_bill_of_lading_form_field('co', body, None, db)


def test_another_upload_replaces_the_form_and_its_fields(api):
    module, db = api
    pdf, _ = form_pdf()
    first = upload(module, db, pdf)
    module.add_bill_of_lading_form_field('co', module.FieldPlace(page=0, source='stops', left=.1, top=.1, width=.2, height=.02), None, db)
    second = upload(module, db, pdf, 'New BOL.pdf')
    assert second['form']['file_name'] == 'New BOL.pdf'
    assert len(second['fields']) == len(first['fields']) and not {f['id'] for f in first['fields']} & {f['id'] for f in second['fields']}
    assert db.query(models.BillOfLadingForm).count() == 1
    assert db.query(models.BillOfLadingFormField).count() == len(EXPECTED)
    assert db.query(models.BillOfLadingFormPage).count() == 2


def test_a_file_that_is_not_a_usable_pdf_keeps_the_form_before_it(api):
    module, db = api
    pdf, _ = form_pdf()
    upload(module, db, pdf)
    for data, message in ((b'', 'empty'), (b'hello', 'could not be opened'), (b'%PDF' + b'0' * module.MAX_FILE_BYTES, 'too large')):
        with pytest.raises(HTTPException, match=message):
            upload(module, db, data, 'Other.pdf')
    assert module.bill_of_lading_form('co', None, db)['form']['file_name'] == 'Our BOL.pdf'


def test_the_form_has_a_name_use_moves_and_include_switch_like_every_document(api):
    module, db = api
    pdf, _ = form_pdf()
    form = upload(module, db, pdf)['form']
    # Not included until the company turns it on.
    assert (form['title'], form['used_in'], form['move_type'], form['enabled']) == ('Bill of Lading form', 'bill_of_lading', 'Long Distance', False)
    saved = module.change_bill_of_lading_form('co', module.FormSettings(title='  Our BOL  ', enabled=True), None, db)
    assert saved == {'title': 'Our BOL', 'used_in': 'bill_of_lading', 'move_type': 'Long Distance', 'enabled': True}
    module.change_bill_of_lading_form('co', module.FormSettings(used_in='work_order', move_type='All'), None, db)
    # Kept when another PDF is uploaded.
    form = upload(module, db, pdf, 'New BOL.pdf')['form']
    assert (form['title'], form['used_in'], form['move_type'], form['enabled']) == ('Our BOL', 'work_order', 'All', True)
    with pytest.raises(HTTPException, match='name'):
        module.change_bill_of_lading_form('co', module.FormSettings(title='   '), None, db)
    with pytest.raises(ValueError):
        module.FormSettings(used_in='invoice')
