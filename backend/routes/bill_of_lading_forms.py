"""Settings: the Bill of Lading form a company uploads (the PDF it uses today, kept as it looks) and the fields placed
on it. Nothing else reads it yet: the customer page's Bill of Lading is still the built one (bill_of_lading_pdf)."""
from datetime import datetime

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth import require_admin
from database import get_db

router = APIRouter(prefix='/api/companies', tags=['Companies'])

MAX_FILE_BYTES = 5 * 1024 * 1024


class FieldPlace(BaseModel):
    page: int = Field(ge=0)
    source: str = Field(max_length=40)
    signature_number: int | None = Field(default=None, ge=1, le=20)
    left: float = Field(ge=0, le=1)
    top: float = Field(ge=0, le=1)
    width: float = Field(gt=0, le=1)
    height: float = Field(gt=0, le=1)
    mandatory: bool = False


class FieldChange(BaseModel):
    """Only what changed: a moved field sends its place, a field given another detail sends its source."""
    page: int | None = Field(default=None, ge=0)
    source: str | None = Field(default=None, max_length=40)
    signature_number: int | None = Field(default=None, ge=1, le=20)
    left: float | None = Field(default=None, ge=0, le=1)
    top: float | None = Field(default=None, ge=0, le=1)
    width: float | None = Field(default=None, gt=0, le=1)
    height: float | None = Field(default=None, gt=0, le=1)
    mandatory: bool | None = None


class FormSettings(BaseModel):
    """The form's name, use, moves and include switch, checked as on every company document; only what changed."""
    title: str | None = Field(default=None, min_length=1, max_length=200)
    used_in: str | None = Field(default=None, pattern=r'^(estimate|work_order|bill_of_lading)$')
    move_type: str | None = Field(default=None, pattern=r'^(Long Distance|Local|All)$')
    enabled: bool | None = None


def _sources():
    from bol_form_fields import SOURCES
    return [{'key': key, 'label': label, 'numbered': numbered} for key, (label, numbered) in SOURCES.items()]


def _field(row):
    return {key: getattr(row, key) for key in ('id', 'page', 'source', 'signature_number', 'left', 'top', 'width', 'height',
                                               'mandatory', 'found_label')}


def _form(db, company_id):
    from models import BillOfLadingForm
    form = db.query(BillOfLadingForm).filter_by(company_id=company_id).first()
    if form is None:
        raise HTTPException(404, 'This company has no Bill of Lading form uploaded.')
    return form


def _payload(db, form):
    from models import BillOfLadingFormField, BillOfLadingFormPage
    if form is None:
        return {'form': None, 'pages': [], 'fields': [], 'sources': _sources()}
    pages = db.query(BillOfLadingFormPage).filter_by(form_id=form.id).order_by(BillOfLadingFormPage.page).all()
    fields = db.query(BillOfLadingFormField).filter_by(form_id=form.id).order_by(
        BillOfLadingFormField.page, BillOfLadingFormField.top, BillOfLadingFormField.left).all()
    return {'form': {'file_name': form.file_name, 'uploaded_at': form.uploaded_at.isoformat() + 'Z', 'size': len(form.pdf),
                     **_settings(form)},
            'pages': [{'page': page.page, 'read_by': page.read_by} for page in pages],
            'fields': [_field(field) for field in fields], 'sources': _sources()}


def _settings(form):
    return {'title': form.title, 'used_in': form.used_in, 'move_type': form.move_type, 'enabled': form.enabled}


def _check(db, form, values):
    """The field's values, checked: a page of the form, a known detail (a signature with its number), on the page."""
    from bol_form_fields import SOURCES
    from models import BillOfLadingFormPage
    if values['source'] not in SOURCES:
        raise HTTPException(422, 'Choose what the field is filled with.')
    if SOURCES[values['source']][1]:
        if values['signature_number'] is None:
            raise HTTPException(422, 'Choose which signature this is.')
    else:
        values['signature_number'] = None
    if not db.query(BillOfLadingFormPage).filter_by(form_id=form.id, page=values['page']).first():
        raise HTTPException(422, 'The form has no such page.')
    if values['left'] + values['width'] > 1.0001 or values['top'] + values['height'] > 1.0001:
        raise HTTPException(422, 'The field must be on the page.')
    return values


@router.get('/{company_id}/bill-of-lading-form')
def bill_of_lading_form(company_id: str, _=Depends(require_admin), db: Session = Depends(get_db)):
    from models import BillOfLadingForm, Company
    if db.get(Company, company_id) is None:
        raise HTTPException(404, 'Company not found')
    return _payload(db, db.query(BillOfLadingForm).filter_by(company_id=company_id).first())


@router.put('/{company_id}/bill-of-lading-form')
def upload_bill_of_lading_form(company_id: str, file: UploadFile = File(...), user=Depends(require_admin), db: Session = Depends(get_db)):
    """Uploads the company's Bill of Lading PDF, replacing the one before it and its fields, and finds the fields on it."""
    from bol_form_fields import read_form
    from models import BillOfLadingForm, BillOfLadingFormField, BillOfLadingFormPage, Company
    data = file.file.read(MAX_FILE_BYTES + 1)
    if not data:
        raise HTTPException(422, 'The file is empty.')
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(422, 'The PDF is too large: upload one of at most 5 MB.')
    try:
        read_by, fields = read_form(data)
    except ValueError as error:
        raise HTTPException(422, str(error))
    # One upload at a time per company.
    if db.query(Company).filter_by(id=company_id).with_for_update().first() is None:
        raise HTTPException(404, 'Company not found')
    form = db.query(BillOfLadingForm).filter_by(company_id=company_id).first()
    if form is None:
        form = BillOfLadingForm(company_id=company_id)
        db.add(form)
    else:
        db.query(BillOfLadingFormField).filter_by(form_id=form.id).delete()
        db.query(BillOfLadingFormPage).filter_by(form_id=form.id).delete()
    form.file_name = ((file.filename or '').strip() or 'Bill of Lading.pdf')[:255]
    form.pdf, form.uploaded_by, form.uploaded_at = data, getattr(user, 'id', None), datetime.utcnow()
    db.flush()
    db.add_all([BillOfLadingFormPage(form_id=form.id, page=number, read_by=how) for number, how in enumerate(read_by)])
    db.add_all([BillOfLadingFormField(form_id=form.id, **field) for field in fields])
    db.commit()
    return _payload(db, form)


@router.patch('/{company_id}/bill-of-lading-form')
def change_bill_of_lading_form(company_id: str, body: FormSettings, _=Depends(require_admin), db: Session = Depends(get_db)):
    """Saves the form's name, use, moves or include switch: only those sent."""
    form = _form(db, company_id)
    changes = body.model_dump(exclude_unset=True)
    if 'title' in changes:
        changes['title'] = (changes['title'] or '').strip()
        if not changes['title']:
            raise HTTPException(422, 'Give the form a name.')
    for key, value in changes.items():
        if value is None:
            raise HTTPException(422, f'Choose a value for {key}.')
        setattr(form, key, value)
    db.commit()
    return _settings(form)


@router.get('/{company_id}/bill-of-lading-form/pdf')
def bill_of_lading_form_pdf(company_id: str, _=Depends(require_admin), db: Session = Depends(get_db)):
    form = _form(db, company_id)
    return Response(form.pdf, media_type='application/pdf', headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff',
                                                                      'Content-Disposition': 'inline; filename="bill-of-lading-form.pdf"'})


@router.post('/{company_id}/bill-of-lading-form/fields')
def add_bill_of_lading_form_field(company_id: str, body: FieldPlace, _=Depends(require_admin), db: Session = Depends(get_db)):
    from models import BillOfLadingFormField
    form = _form(db, company_id)
    row = BillOfLadingFormField(form_id=form.id, found_label='', **_check(db, form, body.model_dump()))
    db.add(row)
    db.commit()
    return _field(row)


@router.patch('/{company_id}/bill-of-lading-form/fields/{field_id}')
def change_bill_of_lading_form_field(company_id: str, field_id: str, body: FieldChange, _=Depends(require_admin), db: Session = Depends(get_db)):
    from models import BillOfLadingFormField
    form = _form(db, company_id)
    row = db.query(BillOfLadingFormField).filter_by(id=field_id, form_id=form.id).first()
    if row is None:
        raise HTTPException(404, 'This field is no longer on the form. Reload the page.')
    changes = body.model_dump(exclude_unset=True)
    values = _check(db, form, {**{key: getattr(row, key) for key in FieldPlace.model_fields}, **changes})
    for key, value in values.items():
        setattr(row, key, value)
    db.commit()
    return _field(row)


@router.delete('/{company_id}/bill-of-lading-form/fields/{field_id}')
def remove_bill_of_lading_form_field(company_id: str, field_id: str, _=Depends(require_admin), db: Session = Depends(get_db)):
    from models import BillOfLadingFormField
    form = _form(db, company_id)
    if not db.query(BillOfLadingFormField).filter_by(id=field_id, form_id=form.id).delete():
        raise HTTPException(404, 'This field is no longer on the form. Reload the page.')
    db.commit()
    return {'ok': True}
