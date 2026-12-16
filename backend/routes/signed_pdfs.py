"""The staff archive of signed PDFs, shown with each job's files. It only lists and opens the copies (and gives one to
an email's attachments); nothing else reads them."""
import os

import boto3
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from auth import get_current_user
from database import get_db
from models import SignedPdfArchive, User

router = APIRouter(prefix='/api/leads', tags=['Signed PDF archive'])

KIND_TITLES = {'estimate': 'Estimate', 'bill_of_lading': 'Bill of Lading'}


@router.get('/{lead_id}/signed-pdfs')
def list_signed_pdfs(lead_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from routes.leads import _get_visible_lead_or_404
    lead = _get_visible_lead_or_404(lead_id, user, db)
    # The signing history is for the office: dispatch and foremen see the current documents only.
    if user.role in ('dispatch', 'foreman'):
        return {'items': []}
    rows = (db.query(SignedPdfArchive).filter(SignedPdfArchive.lead_id == lead.id)
            .order_by(SignedPdfArchive.signed_at.desc()).all())
    return {'items': [{'id': row.id, 'job_id': row.job_id, 'kind': row.kind, 'title': KIND_TITLES.get(row.kind, row.kind),
                       'spot': row.spot, 'signer_name': row.signer_name, 'signed_at': row.signed_at.isoformat() + 'Z'}
                      for row in rows]}


def signed_pdf_file(db: Session, lead, archive_id: str):
    """(file name, PDF bytes) of one of the lead's archived signed PDFs (an email attaches it), or None."""
    row = db.query(SignedPdfArchive).filter_by(id=archive_id, lead_id=lead.id).first()
    if row is None:
        return None
    bucket = (os.getenv('ATTACHMENTS_BUCKET') or '').strip()
    if not bucket:
        raise HTTPException(500, 'Attachment storage is not configured')
    title = KIND_TITLES.get(row.kind, row.kind)
    name = f'Signed {title} - {row.signer_name}.pdf' if row.signer_name else f'Signed {title}.pdf'
    return name, boto3.client('s3').get_object(Bucket=bucket, Key=row.s3_key)['Body'].read()


@router.get('/{lead_id}/signed-pdfs/{archive_id}/url')
def signed_pdf_url(lead_id: str, archive_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from routes.leads import _get_visible_lead_or_404
    lead = _get_visible_lead_or_404(lead_id, user, db)
    if user.role in ('dispatch', 'foreman'):
        raise HTTPException(403, 'Signed PDF history is not available')
    row = db.query(SignedPdfArchive).filter_by(id=archive_id, lead_id=lead.id).first()
    if row is None:
        raise HTTPException(404, 'Signed PDF not found')
    bucket = (os.getenv('ATTACHMENTS_BUCKET') or '').strip()
    if not bucket:
        raise HTTPException(500, 'Attachment storage is not configured')
    url = boto3.client('s3').generate_presigned_url(
        'get_object', ExpiresIn=300,
        Params={'Bucket': bucket, 'Key': row.s3_key, 'ResponseContentType': 'application/pdf', 'ResponseContentDisposition': 'inline'})
    return {'url': url}
