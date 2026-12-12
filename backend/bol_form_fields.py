"""Finding the fields on a company's own Bill of Lading PDF, uploaded in settings.

Each page's words are read from the PDF's own text or, on a scanned page, from its picture (Amazon Textract). Words
that sit close together on a line make a phrase, and a phrase that reads as one of the labels the Bill of Lading fills
today (Order No., Pickup Date, the origin's name, address and phone, the estimate's totals, the customer's signature
lines with their dates) gets a field in the empty space after it, or under it when there is no room after it. The
company then moves, resizes, adds or removes fields by hand. Places are shares of the page as shown: 0 to 1, from the
top left."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field as dataclass_field
from io import BytesIO
import logging
import re

logger = logging.getLogger('moving-crm')

# What a field can be filled with: key -> (label, numbered). A numbered one (a signature and its date) says which of the
# customer's signatures it is.
SOURCES = {
    'order_number': ('Order number', False),
    'pickup_date': ('Pickup date', False),
    'first_available_delivery_date': ('First available delivery date', False),
    'customer_name': ('Customer name', False),
    'customer_phone': ('Customer phone', False),
    'customer_email': ('Customer email', False),
    'pickup_address': ('Pickup address (full)', False),
    'pickup_street': ('Pickup street', False),
    'pickup_city_state_zip': ('Pickup city, state, ZIP', False),
    'delivery_address': ('Delivery address (full)', False),
    'delivery_street': ('Delivery street', False),
    'delivery_city_state_zip': ('Delivery city, state, ZIP', False),
    'stops': ('Additional stops', False),
    'total_estimate': ('Total estimated charges', False),
    'minimum_cuft': ('Minimum cu ft', False),
    'minimum_charge': ('Total minimum charge', False),
    'services_ordered': ('Services ordered', False),
    'company_name': ('Company name', False),
    'company_phone': ('Company phone', False),
    'company_address': ('Company address', False),
    'dot_number': ('USDOT number', False),
    'mc_number': ('MC number', False),
    'signature': ('Customer signature', True),
    'signature_date': ('Customer signature date', True),
}

MAX_PAGES = 10
# A page with fewer letters and digits than this in its own text is read as a scan.
TEXT_PAGE_MIN_CHARACTERS = 20
# The picture of a scanned page sent to be read: 200 dots per inch.
OCR_SCALE = 200 / 72


@dataclass
class Word:
    text: str
    left: float
    top: float
    right: float
    bottom: float

    @property
    def height(self):
        return self.bottom - self.top


@dataclass
class Phrase:
    """Words close together on one line, such as a label: key is its letters and digits, lowercase."""
    page: int
    words: list = dataclass_field(default_factory=list)

    @property
    def text(self):
        return ' '.join(word.text for word in self.words)

    @property
    def key(self):
        # A leading list marker (A. or 1)) is not part of the label.
        return re.sub(r'[^a-z0-9]', '', re.sub(r'^\(?([a-h]|\d{1,2})[.)]\s+', '', self.text.lower()))

    left = property(lambda self: min(word.left for word in self.words))
    top = property(lambda self: min(word.top for word in self.words))
    right = property(lambda self: max(word.right for word in self.words))
    bottom = property(lambda self: max(word.bottom for word in self.words))
    height = property(lambda self: self.bottom - self.top)
    center = property(lambda self: (self.top + self.bottom) / 2)

    @property
    def end(self):
        """Where the label's own text ends: blanks (underscores) after it are the field's space, not the label."""
        written = [word for word in self.words if word.text.strip('_')]
        return max(word.right for word in written) if written else self.left


# ----- Reading the words -----

def text_words(page):
    """The page's words from the PDF's own text, as shown (its rotation and crop applied)."""
    import ctypes
    import pypdfium2.raw as raw
    textpage = page.get_textpage()
    size = 10000

    def shown(x, y):
        device_x, device_y = ctypes.c_int(), ctypes.c_int()
        raw.FPDF_PageToDevice(page.raw, 0, 0, size, size, 0, x, y, ctypes.byref(device_x), ctypes.byref(device_y))
        return device_x.value / size, device_y.value / size

    words, current = [], None
    for index in range(textpage.count_chars()):
        character = chr(raw.FPDFText_GetUnicode(textpage.raw, index) or 32)
        if character.isspace() or raw.FPDFText_IsGenerated(textpage.raw, index) == 1:
            current = None
            continue
        left, bottom, right, top = textpage.get_charbox(index, loose=True)
        (x1, y1), (x2, y2) = shown(left, bottom), shown(right, top)
        box = Word(character, min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
        if box.right - box.left <= 0 or box.height <= 0:
            current = None
            continue
        # A new word after a gap, or on another line.
        if current and (box.left - current.right > .3 * box.height or box.left < current.left
                        or abs((box.top + box.bottom) - (current.top + current.bottom)) / 2 > .5 * box.height):
            current = None
        if current is None:
            current = box
            words.append(current)
        else:
            current.text += character
            current.right, current.top, current.bottom = max(current.right, box.right), min(current.top, box.top), max(current.bottom, box.bottom)
    return words


def ocr_words(image):
    """The words Amazon Textract reads on a page's picture (JPEG bytes)."""
    import boto3
    blocks = boto3.client('textract').detect_document_text(Document={'Bytes': image})['Blocks']
    return [Word(block['Text'], box['Left'], box['Top'], box['Left'] + box['Width'], box['Top'] + box['Height'])
            for block in blocks if block['BlockType'] == 'WORD' for box in [block['Geometry']['BoundingBox']]]


def page_picture(page):
    output = BytesIO()
    page.render(scale=OCR_SCALE).to_pil().convert('RGB').save(output, format='JPEG', quality=85)
    return output.getvalue()


def open_pdf(data):
    """The PDF, or ValueError with what is wrong with it, in plain words."""
    import pypdfium2 as pdfium
    try:
        document = pdfium.PdfDocument(data)
    except pdfium.PdfiumError:
        raise ValueError('This file could not be opened as a PDF. If it has a password, save a copy without one and upload that.')
    if not len(document):
        raise ValueError('This PDF has no pages.')
    if len(document) > MAX_PAGES:
        raise ValueError(f'This PDF has {len(document)} pages. Upload the Bill of Lading only, at most {MAX_PAGES} pages.')
    return document


def read_form(data):
    """(how each page was read: 'text', 'ocr' or 'unread'; the fields found on the form)."""
    document = open_pdf(data)
    pages = read_pages(document)
    lines = {number: page_lines(document[number]) for number, (words, _) in enumerate(pages) if words}
    return [read_by for _, read_by in pages], find_fields(pages, lines)


def read_pages(document):
    """Each page's words, and how they were read: 'text', 'ocr' or 'unread'."""
    pages, scans = [], {}
    for number in range(len(document)):
        page = document[number]
        words = text_words(page)
        if sum(len(re.sub(r'[^A-Za-z0-9]', '', word.text)) for word in words) >= TEXT_PAGE_MIN_CHARACTERS:
            pages.append([words, 'text'])
        else:
            pages.append([[], 'unread'])
            scans[number] = page_picture(page)
    if scans:
        def read(number):
            try:
                return number, ocr_words(scans[number])
            except Exception:
                logger.exception('Bill of Lading form: page %s could not be read', number + 1)
                return number, []
        with ThreadPoolExecutor(max_workers=min(4, len(scans))) as pool:
            for number, words in pool.map(read, scans):
                if words:
                    pages[number] = [words, 'ocr']
    return pages


def phrases(words, page):
    """The words grouped by line, then into phrases where they sit close together."""
    rows = []
    for word in sorted(words, key=lambda word: (word.top + word.bottom) / 2):
        center = (word.top + word.bottom) / 2
        if rows and rows[-1][0] <= center <= rows[-1][1]:
            rows[-1][2].append(word)
        else:
            rows.append([word.top, word.bottom, [word]])
    result = []
    for _, _, row in rows:
        phrase = None
        for word in sorted(row, key=lambda word: word.left):
            previous = phrase.words[-1] if phrase else None
            if previous is None or word.left - previous.right > .8 * max(word.height, previous.height):
                phrase = Phrase(page)
                result.append(phrase)
            phrase.words.append(word)
    return result


# ----- Finding the labels -----

ORIGIN_HEADINGS = {'origin', 'pickup', 'pickuplocation', 'pickupinformation', 'origininformation', 'shipperorigin', 'from', 'loading'}
DESTINATION_HEADINGS = {'destination', 'delivery', 'deliverylocation', 'deliveryinformation', 'destinationinformation', 'to',
                        'consignee', 'unloading'}
# source: (labels anywhere on the form, labels inside the origin box (or anywhere, on a form without one)).
LABELS = {
    'order_number': (('orderno', 'ordernumber', 'order', 'jobno', 'jobnumber'), ()),
    'pickup_date': (('pickupdate', 'loaddate', 'loadingdate', 'movedate', 'movingdate', 'dateofpickup'), ()),
    'customer_name': (('shippername', 'customername', 'nameofshipper', 'nameofcustomer'), ('name', 'fullname')),
    'pickup_street': ((), ('address', 'streetaddress', 'street')),
    'pickup_city_state_zip': ((), ('citystatezip', 'citystzip', 'citystate', 'cityzip')),
    'pickup_address': (('pickupaddress', 'originaddress'), ()),
    'customer_phone': (('shipperphone', 'customerphone'), ('phone', 'phoneno', 'phonenumber', 'tel', 'telephone', 'cell', 'cellphone', 'mobile')),
    'total_estimate': (('totalestimatedcharges', 'totalestimatedcharge', 'totalestimate', 'estimatedtotal', 'totalestimatedcost'), ()),
    'minimum_cuft': (('minimumcuft', 'minimumcubicfeet', 'mincuft', 'minimumvolume'), ()),
    'minimum_charge': (('totalminimumcharge', 'minimumcharge', 'totalminimum'), ()),
}
SIGNATURE_LABELS = ('customerssignature', 'customersignature', 'shipperssignature', 'shippersignature', 'signatureofcustomer',
                    'signatureofshipper', 'shipperagentrepresentative')


def reads_as(key, labels):
    """The phrase is one of the labels, give or take a few letters after it (a plural, No, #), and no number: a
    label already followed by its value (MC No. 1092858) has nothing to fill. A long label may have a letter or two
    wrong, as a scan read or a typo makes it (Signatrue)."""
    for label in labels:
        allowed = 2 if len(label) >= 14 else 1 if len(label) >= 8 else 0
        for size in {len(label), len(label) - 1, len(label) + 1} if allowed else {len(label)}:
            rest = key[size:]
            if 0 < size <= len(key) and len(rest) <= 4 and not re.search(r'\d', rest) and _differences(key[:size], label) <= allowed:
                return True
    return False


def _differences(a, b):
    """How many letters to change, add or remove to make a into b."""
    previous = list(range(len(b) + 1))
    for i, letter in enumerate(a, start=1):
        current = [i]
        for j, other in enumerate(b, start=1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (letter != other)))
        previous = current
    return previous[-1]


def section(phrase, headings):
    """'origin' or 'destination': the box heading the phrase is under, the nearest above it."""
    best = None
    for heading, name in headings:
        if heading.page != phrase.page or heading.top > phrase.top + .002 or phrase.top - heading.top > .25:
            continue
        distance = (phrase.top - heading.top) + abs((phrase.left + phrase.right) / 2 - (heading.left + heading.right) / 2)
        if best is None or distance < best[0]:
            best = (distance, name)
    return best[1] if best else None


# ----- The form's ruled lines -----

# The page's picture the lines are found on: 100 dots per inch, gray.
LINES_SCALE = 100 / 72


class Lines:
    """The ruled lines on a page's picture (box borders, underlines), found where a field's box needs them: a run of
    dark dots longer than a letter is."""
    def __init__(self, picture):
        self.width, self.height = picture.size
        self.dots = picture.load()

    def dark(self, x, y):
        return 0 <= x < self.width and 0 <= y < self.height and self.dots[x, y] < 160

    def run(self, x, y, step):
        """How far the dark line through (x, y) goes, both ways, along step ((0, 1): down; (1, 0): right). It may
        drift a dot sideways, as a scan's lines do."""
        length = 1
        for sign in (-1, 1):
            cx, cy = x, y
            while True:
                nx, ny = cx + sign * step[0], cy + sign * step[1]
                side = (0, 1) if step[0] else (1, 0)
                found = next(((nx + d * side[0], ny + d * side[1]) for d in (0, -1, 1) if self.dark(nx + d * side[0], ny + d * side[1])), None)
                if found is None:
                    break
                cx, cy = found
                length += 1
        return length

    def across(self, x_from, x_to, y, min_length):
        """The first upright line met going from x_from to x_to (shares of the page) on line y, or None."""
        row, need, step = int(y * self.height), min_length * self.height, 1 if x_to >= x_from else -1
        for x in range(int(x_from * self.width), int(x_to * self.width), step):
            if self.dark(x, row) and self.run(x, row, (0, 1)) >= need:
                return x / self.width
        return None

    def along(self, x, y_from, y_to, min_length=.03):
        """The first level line met going from y_from to y_to (up or down) at x, or None."""
        column, need, step = int(x * self.width), min_length * self.width, 1 if y_to > y_from else -1
        for y in range(int(y_from * self.height), int(y_to * self.height), step):
            if self.dark(column, y) and self.run(column, y, (1, 0)) >= need:
                return y / self.height
        return None


def page_lines(page):
    return Lines(page.render(scale=LINES_SCALE, grayscale=True).to_pil().convert('L'))


# ----- Where a field goes -----

GAP = .006
MIN_WIDTH = .05


def overlaps_row(a, b):
    return min(a.bottom, b.bottom) - max(a.top, b.top) > .3 * min(a.height, b.height)


def space_after(label, page_phrases, page_right, stop_at=None):
    """(start, end) of the empty space after the label on its line: past a $, up to the next writing (or stop_at),
    or to the end of the blank (underscores) the form leaves for it."""
    start, end = label.end, page_right if stop_at is None else stop_at
    blank_end = label.right if label.right > label.end + 1e-4 else None
    for phrase in sorted(page_phrases, key=lambda phrase: phrase.left):
        if phrase is label or phrase.left < label.end - 1e-4 or phrase.left >= end or not overlaps_row(phrase, label):
            continue
        text = phrase.text.replace(' ', '')
        if not phrase.key:
            if text.startswith('$'):
                start = max(start, phrase.left + (phrase.right - phrase.left) / len(text))
            if '_' in text:
                blank_end = phrase.right
            continue
        end = phrase.left
        break
    if blank_end is not None:
        end = min(end, blank_end + GAP)
    return start, end


def space_below(left, right, below, page_phrases, cap):
    """The bottom of the empty space under `below` (a y) between left and right, at most cap further down."""
    bottom = below + cap
    for phrase in page_phrases:
        if phrase.key and phrase.top > below + 1e-4 and phrase.left < right and phrase.right > left:
            bottom = min(bottom, phrase.top - GAP)
    return bottom


def _boxed(lines, x, label):
    """There is a ruled line just above and just below the label's line at x: x is inside a box."""
    reach = 1.5 * label.height + .01
    return lines.along(x, label.top, label.top - reach) is not None and lines.along(x, label.bottom, label.bottom + reach) is not None


def field_box(label, page_phrases, page_right, lines, stop_at=None, signature=False):
    """(left, top, width, height) of the field for the label: in the space after it, up to the box's border; or,
    when there is no room after it, under it."""
    start, end = space_after(label, page_phrases, page_right, stop_at)
    if lines:
        border = lines.across(start + GAP / 2, end, label.center, max(.012, label.height))
        # A border right after the label is the left side of the box the value goes in: the space is past it.
        if border is not None and border - start < MIN_WIDTH:
            start = border + GAP / 2
            border = lines.across(start + GAP, end, label.center, max(.012, label.height))
        # A box after the label's own: the value goes in it when the label's box is open space, or when the label
        # sits at the right of its own box (TOTAL CHARGE: | $ ...).
        elif border is not None:
            after = lines.across(border + GAP, end, label.center, max(.012, label.height))
            if after is not None and after - border >= MIN_WIDTH and _boxed(lines, (border + after) / 2, label):
                wall = lines.across(label.left - GAP / 2, max(0, label.left - .3), label.center, max(.012, label.height))
                if not _boxed(lines, (start + border) / 2, label) or (wall is not None and label.left - wall > border - label.end):
                    start, border = border + GAP / 2, after
        end = border if border is not None else end
    # Room for a signature, or for a few words.
    tall, reach = (.02, .045) if signature else (.012, .02)
    if end - start - 2 * GAP >= (.12 if signature else MIN_WIDTH):
        left, right = start + GAP, end - GAP
        top = label.top - .25 * label.height
        bottom = max(label.bottom + .25 * label.height, top + tall)
        if lines:
            middle = (left + right) / 2
            above = lines.along(middle, label.top, label.top - 1.5 * label.height - .01)
            below = lines.along(middle, label.bottom, label.bottom + 1.5 * label.height + reach)
            top = above + GAP / 2 if above is not None else top
            bottom = below - GAP / 2 if below is not None else bottom
    else:
        left, top = label.left, label.bottom + GAP / 2
        right = min(page_right, label.left + .3) if stop_at is None else stop_at - GAP
        if lines:
            border = lines.across(label.left + GAP, right, label.bottom + .005, .012)
            right = border - GAP if border is not None else right
        bottom = space_below(left, right, label.bottom, page_phrases, reach)
        if lines:
            below = lines.along((left + right) / 2, label.bottom + .002, label.bottom + reach)
            bottom = below - GAP / 2 if below is not None else bottom
    return left, top, right - left, max(bottom - top, tall)


# ----- Finding the fields -----

def find_fields(pages, lines=None):
    """The fields on the form, from each page's words (read_pages) and ruled lines ({page: Lines}, to fit each field
    in its box): those the Bill of Lading fills today, each one mandatory and filled with its detail."""
    lines = lines or {}
    all_phrases = [phrase for number, (words, _) in enumerate(pages) for phrase in phrases(words, number)]
    order = sorted(all_phrases, key=lambda phrase: (phrase.page, round(phrase.center, 3), phrase.left))
    headings = [(phrase, 'origin' if phrase.key in ORIGIN_HEADINGS else 'destination') for phrase in order
                if phrase.key in ORIGIN_HEADINGS | DESTINATION_HEADINGS]
    by_page = {}
    for phrase in all_phrases:
        by_page.setdefault(phrase.page, []).append(phrase)
    page_right = {number: min(.98, max(phrase.right for phrase in rows) + .005) for number, rows in by_page.items()}

    found, used = {}, set()
    for phrase in order:
        key = phrase.key
        if not key or id(phrase) in used:
            continue
        place = section(phrase, headings) if headings else 'origin'
        for source, (anywhere, in_origin) in LABELS.items():
            if source in found:
                continue
            if reads_as(key, anywhere) or (place == 'origin' and reads_as(key, in_origin)):
                found[source] = phrase
                used.add(id(phrase))
                break
    # A single address line in the origin box takes the whole address.
    if 'pickup_street' in found and 'pickup_city_state_zip' not in found and 'pickup_address' not in found:
        found['pickup_address'] = found.pop('pickup_street')

    fields = []
    for source, phrase in found.items():
        box = field_box(phrase, by_page[phrase.page], page_right[phrase.page], lines.get(phrase.page))
        fields.append(_field(phrase, source, None, *box))

    # The customer's signature lines, top to bottom; one signed at delivery is filled on moving day, not now.
    signatures = [phrase for phrase in order if reads_as(phrase.key, SIGNATURE_LABELS) and 'deliver' not in phrase.key
                  and not _under_delivery_heading(phrase, by_page[phrase.page])]
    for number, label in enumerate(signatures, start=1):
        rows = by_page[label.page]
        # Its date: on its line, or at the top of the box beside it when the signature's label is at the bottom.
        dates = [phrase for phrase in rows if phrase.key in ('date', 'dated', 'datesigned') and phrase.left > label.end - 1e-4
                 and (overlaps_row(phrase, label) or label.top - .035 < phrase.top < label.top)]
        date = min(dates, key=lambda phrase: (not overlaps_row(phrase, label), phrase.left)) if dates else None
        ruled = lines.get(label.page)
        box = field_box(label, rows, page_right[label.page], ruled, date.left if date else None, signature=True)
        fields.append(_field(label, 'signature', number, *box))
        if date:
            fields.append(_field(date, 'signature_date', number, *field_box(date, rows, page_right[label.page], ruled)))
    return fields


def _under_delivery_heading(label, rows):
    """The signature line is in the delivery acknowledgement box, signed when the goods arrive."""
    return any('deliveryacknowledg' in phrase.key and phrase.top < label.top and label.top - phrase.top < .15
               and phrase.left < label.right and phrase.right > label.left for phrase in rows)


def _field(label, source, number, left, top, width, height):
    left, top = max(0., min(left, .99)), max(0., min(top, .99))
    return {'page': label.page, 'source': source, 'signature_number': number, 'left': round(left, 4), 'top': round(top, 4),
            'width': round(max(.005, min(width, 1 - left)), 4), 'height': round(max(.005, min(height, 1 - top)), 4),
            'mandatory': True, 'found_label': label.text[:200]}
