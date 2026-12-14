"""The Bill of Lading a company uploaded in settings (bill_of_lading_forms), used in place of the built one when the
company turns it on: its own PDF, kept as it looks, with each field's value from the move written in its box and the
customer's signatures drawn on its signature fields. Nothing here changes the built Bill of Lading (bill_of_lading_pdf)."""
import ctypes
import hashlib
import json
from io import BytesIO

# A form's fingerprint (bill_of_lading_signatures.content_hash) starts with this, so a signature tells which Bill of
# Lading it was made on: the built one's fingerprints are plain hex.
FINGERPRINT_PREFIX = 'form-'
# The customer's unsigned signature spots: links marked with this text and the spot's number, as on the built
# Bill of Lading (bill_of_lading_pdf.SIGN_HERE), so the same viewer finds them.
SIGN_HERE = 'sign-here'
INK = (0.08, 0.21, 0.29)


def form_for(lead, job, db):
    """The company's uploaded Bill of Lading form to use for this move, or None: turned on (Include), used in the Bill
    of Lading, for the move's type, and with at least one signature field."""
    from models import BillOfLadingForm, BillOfLadingFormField
    from move_types import normalize_move_type
    company_id = job.company_id or lead.company_id
    if not company_id:
        return None
    form = db.query(BillOfLadingForm).filter(
        BillOfLadingForm.company_id == company_id, BillOfLadingForm.enabled.is_(True),
        BillOfLadingForm.used_in == 'bill_of_lading',
        BillOfLadingForm.move_type.in_([normalize_move_type(lead.move_type), 'All'])).first()
    if form is None:
        return None
    signed = db.query(BillOfLadingFormField.id).filter_by(form_id=form.id, source='signature').first()
    return form if signed else None


def form_fields(db, form):
    from models import BillOfLadingFormField
    return db.query(BillOfLadingFormField).filter_by(form_id=form.id).order_by(
        BillOfLadingFormField.page, BillOfLadingFormField.top, BillOfLadingFormField.left).all()


def signature_numbers(fields):
    """The form's signatures, in order: spot 0 is the lowest numbered."""
    return sorted({field.signature_number for field in fields if field.source == 'signature' and field.signature_number})


def form_values(company, values):
    """Each detail a field can be filled with (bol_form_fields.SOURCES), from the move's values as the built Bill of
    Lading has them and the company as the estimate shows it."""
    from bill_of_lading_pdf import _split_address
    pickup_street, pickup_city = _split_address(values.get('pickup_address'))
    delivery_street, delivery_city = _split_address(values.get('delivery_address'))
    filled = {key: values.get(key) for key in (
        'order_number', 'pickup_date', 'first_available_delivery_date', 'customer_name', 'customer_phone', 'customer_email',
        'pickup_address', 'delivery_address', 'stops', 'total_estimate', 'minimum_cuft', 'minimum_charge', 'services_ordered',
        'mc_number')}
    filled.update(pickup_street=pickup_street, pickup_city_state_zip=pickup_city, delivery_street=delivery_street,
                  delivery_city_state_zip=delivery_city, company_name=company.get('name'), company_phone=company.get('phone'),
                  company_address=company.get('office_address'), dot_number=company.get('dot_number'))
    return {key: str(value or '').strip() for key, value in filled.items()}


def missing_values(fields, values):
    """The labels of the mandatory fields the move has no value for (signatures and their dates are filled at signing)."""
    from bol_form_fields import SOURCES
    return sorted({SOURCES[field.source][0] for field in fields
                   if field.mandatory and field.source not in ('signature', 'signature_date') and not values.get(field.source)})


def fingerprint(form, fields, values):
    """What the customer reads: the form's PDF, its fields and their values. A signature goes only on that version."""
    shown = {field.source: values.get(field.source, '') for field in fields}
    data = json.dumps([form.id, form.uploaded_at.isoformat(), [[field.page, field.source, field.signature_number, field.left,
                       field.top, field.width, field.height] for field in fields], shown], sort_keys=True, default=str)
    return FINGERPRINT_PREFIX + hashlib.sha256(data.encode()).hexdigest()[:64 - len(FINGERPRINT_PREFIX)]


def _to_page(rotation, crop):
    """The matrix from the page as shown (its rotation applied, origin at the shown page's bottom left) to the page's own
    coordinates, where its content and links are."""
    left, bottom, right, top = crop
    width, height = right - left, top - bottom
    a, b, c, d, e, f = {0: (1, 0, 0, 1, 0, 0), 90: (0, 1, -1, 0, width, 0), 180: (-1, 0, 0, -1, width, height),
                        270: (0, -1, 1, 0, 0, height)}[rotation % 360]
    return a, b, c, d, e + left, f + bottom


def _fit(canvas, value, width, height):
    """The font size that fits the value in the box: at most 10, as small as 5."""
    size = max(5.0, min(10.0, height * 0.72))
    while size > 5 and canvas.stringWidth(value, 'Helvetica', size) > width - 4:
        size -= 0.25
    return size


def _draw_signature(canvas, x, y, width, height, strokes):
    """The drawn signature in a box (y its bottom), its points given as shares of a box four times as wide as it is high."""
    box_h = height * 0.9
    box_w = min(width - 4, box_h * 4)
    canvas.setStrokeColorRGB(*INK)
    canvas.setLineWidth(1.1)
    for stroke in strokes:
        points = [(x + 2 + px * box_w, y + height - (height - box_h) / 2 - py * box_h) for px, py in stroke]
        if len(points) > 1:
            path = canvas.beginPath()
            path.moveTo(*points[0])
            for point in points[1:]:
                path.lineTo(*point)
            canvas.drawPath(path, stroke=1, fill=0)


def fill_form_pdf(form, fields, values, signatures=None):
    """The company's PDF with each field's value in its box, the signatures signed so far ({spot: signature with its
    'date'}) on their fields, and a sign-here link on each signature not signed yet."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw
    from reportlab.pdfgen import canvas as pdf_canvas
    signatures = signatures or {}
    spot_of = {number: spot for spot, number in enumerate(signature_numbers(fields))}
    document = pdfium.PdfDocument(form.pdf)
    shown = []
    for index in range(len(document)):
        page = document[index]
        crop = page.get_cropbox()
        rotation = page.get_rotation()
        width, height = crop[2] - crop[0], crop[3] - crop[1]
        if rotation % 180:
            width, height = height, width
        shown.append((rotation, crop, width, height))
    # The values, drawn on pages of the size each page is shown at.
    overlay = BytesIO()
    canvas = pdf_canvas.Canvas(overlay)
    links = []
    for index, (_, _, width, height) in enumerate(shown):
        canvas.setPageSize((width, height))
        for field in (field for field in fields if field.page == index):
            x, w, h = field.left * width, field.width * width, field.height * height
            y = height - (field.top + field.height) * height
            if field.source == 'signature':
                spot = spot_of[field.signature_number]
                if spot in signatures:
                    _draw_signature(canvas, x, y, w, h, signatures[spot]['strokes'])
                else:
                    links.append((index, spot, (x, y, x + w, y + h)))
                continue
            if field.source == 'signature_date':
                signature = signatures.get(spot_of.get(field.signature_number))
                value = signature['date'] if signature else ''
            else:
                value = values.get(field.source, '')
            if value:
                size = _fit(canvas, value, w, h)
                canvas.setFillColorRGB(*INK)
                canvas.setFont('Helvetica', size)
                canvas.drawString(x + 2, y + (h - size) / 2 + size * 0.22, value)
        canvas.showPage()
    canvas.save()
    drawn = pdfium.PdfDocument(overlay.getvalue())
    for index, (rotation, crop, _, _) in enumerate(shown):
        page = document[index]
        matrix = _to_page(rotation, crop)
        values_layer = drawn.page_as_xobject(index, document).as_pageobject()
        values_layer.transform(pdfium.PdfMatrix(*matrix))
        page.insert_obj(values_layer)
        page.gen_content()
        a, b, c, d, e, f = matrix
        for _, spot, (x1, y1, x2, y2) in (link for link in links if link[0] == index):
            corners = [(a * x + c * y + e, b * x + d * y + f) for x, y in ((x1, y1), (x2, y2))]
            annot = raw.FPDFPage_CreateAnnot(page, raw.FPDF_ANNOT_LINK)
            raw.FPDFAnnot_SetRect(annot, raw.FS_RECTF(min(p[0] for p in corners), max(p[1] for p in corners),
                                                      max(p[0] for p in corners), min(p[1] for p in corners)))
            text = (f'{SIGN_HERE} {spot}\x00').encode('utf-16-le')
            raw.FPDFAnnot_SetStringValue(annot, b'Contents', ctypes.cast(ctypes.c_char_p(text), ctypes.POINTER(raw.FPDF_WCHAR)))
            raw.FPDFAnnot_SetBorder(annot, 0, 0, 0)
            raw.FPDFPage_CloseAnnot(annot)
    output = BytesIO()
    document.save(output)
    return output.getvalue()
