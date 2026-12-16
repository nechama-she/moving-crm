"""Message templates a user picks when writing to a lead: texts (SMS, Messenger) and emails (a subject and an HTML body,
for the lead's Email tab). A template is for every company, where a company can have its own text for it, or for one
company only. Not the automatic messages (routes/templates.py)."""
import html
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import or_
from sqlalchemy.orm import Session

from auth import get_current_user, require_admin
from database import get_db
from models import Company, LeadJob, MessageTemplate, MessageTemplateField, MessageTemplateOverride, User

router = APIRouter(prefix="/api", tags=["Message Templates"])

# An @ starting a word, as the editor inserts it; one inside a word (an email address) is not a field.
_TOKEN = re.compile(r"(?<![A-Za-z0-9])@([A-Za-z]+)")


def fill(text, values, as_html=False):
    """Each @Token replaced by its value (escaped in an email's HTML, except an HTML field such as the logo, which a
    text leaves out); any other @word (an email address, a handle) is left as written."""
    from template_fields import HTML_FIELDS

    def value(token):
        if token in HTML_FIELDS:
            return values[token] if as_html else ""
        return html.escape(values[token]) if as_html else values[token]
    return _TOKEN.sub(lambda match: value(match.group(1)) if match.group(1) in values else match.group(0), text)


# A text's length, and an email's HTML (as the lead's Email tab sends it).
BODY_LIMIT = {"sms": 5000, "email": 500_000}
Channel = Literal["sms", "email"]


class TemplateInput(BaseModel):
    channel: Channel = "sms"
    # A new template for this company only; blank: for every company. A template keeps its company.
    company_id: str = ""
    name: str = Field(min_length=1, max_length=120)
    subject: str = Field(default="", max_length=998)
    body: str = Field(min_length=1, max_length=500_000)

    @field_validator("name", "body")
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError("must not be blank")
        return value

    @model_validator(mode="after")
    def fits(self):
        if len(self.body) > BODY_LIMIT[self.channel]:
            raise ValueError(f"the message is longer than {BODY_LIMIT[self.channel]} characters")
        if self.channel == "email" and not self.subject.strip():
            raise ValueError("an email template needs a subject")
        return self


class FieldInput(BaseModel):
    enabled: bool


class OverrideInput(BaseModel):
    # Blank: the company uses the default text again (an email's blank subject: the default subject).
    subject: str = Field(default="", max_length=998)
    body: str = Field(default="", max_length=500_000)


def _item(template, override=None):
    return {"id": template.id, "channel": template.channel, "company_id": template.company_id, "name": template.name,
            "subject": template.subject,
            "body": template.body, "override": override.body if override else None,
            "override_subject": override.subject if override else None, "sort_order": template.sort_order}


def _template_or_404(template_id, db):
    template = db.get(MessageTemplate, template_id)
    if not template:
        raise HTTPException(404, "Template not found")
    return template


def _templates(db, channel, company_id=None):
    """The channel's templates for every company, and the company's own when a company is given."""
    company = MessageTemplate.company_id.is_(None)
    if company_id:
        company = or_(company, MessageTemplate.company_id == company_id)
    return (db.query(MessageTemplate).filter(MessageTemplate.channel == channel, company)
            .order_by(MessageTemplate.sort_order, MessageTemplate.name).all())


@router.get("/message-templates")
def list_templates(company_id: str = "", user: User = Depends(get_current_user), db: Session = Depends(get_db),
                   channel: Channel = "sms"):
    """The channel's templates (texts or emails) for every company with their default text; when a company is chosen,
    its own text for them and the company's own templates too. And the fields the @ list offers."""
    overrides = {}
    if company_id:
        overrides = {row.template_id: row for row in db.query(MessageTemplateOverride).filter_by(company_id=company_id)}
    templates = _templates(db, channel, company_id)
    from template_fields import HTML_FIELDS, offered
    return {"placeholders": [{"token": token, "label": label, "group": group} for token, label, group in offered(db)
                             if channel == "email" or token not in HTML_FIELDS],
            "templates": [_item(template, overrides.get(template.id)) for template in templates]}


@router.get("/message-templates/fields")
def list_fields(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Every field there is, by group, and whether the @ list offers it."""
    from template_fields import enabled_tokens, fields
    enabled = enabled_tokens(db)
    return {"fields": [{"token": token, "label": label, "group": group, "enabled": token in enabled} for token, label, group in fields()]}


@router.put("/message-templates/fields/{token}")
def set_field(token: str, body: FieldInput, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Turns a field on or off in the @ list. Templates already using a field still fill it in."""
    from template_fields import fields
    if token not in {known for known, _, _ in fields()}:
        raise HTTPException(404, "Field not found")
    row = db.get(MessageTemplateField, token)
    if row is None:
        row = MessageTemplateField(token=token)
        db.add(row)
    row.enabled, row.updated_by = body.enabled, user.id
    db.commit()
    return {"token": token, "enabled": row.enabled}


@router.post("/message-templates")
def create_template(body: TemplateInput, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    from sqlalchemy import func
    if body.company_id and not db.get(Company, body.company_id):
        raise HTTPException(404, "Company not found")
    last = db.query(func.max(MessageTemplate.sort_order)).scalar()
    template = MessageTemplate(channel=body.channel, company_id=body.company_id or None, name=body.name.strip(),
                               subject=body.subject.strip(), body=body.body, sort_order=(last or 0) + 1, updated_by=user.id)
    db.add(template)
    db.commit()
    return _item(template)


@router.put("/message-templates/{template_id}")
def update_template(template_id: str, body: TemplateInput, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    template = _template_or_404(template_id, db)
    if body.channel != template.channel:
        raise HTTPException(400, "A template stays a text or an email")
    template.name, template.subject, template.body, template.updated_by = body.name.strip(), body.subject.strip(), body.body, user.id
    db.commit()
    return _item(template)


@router.delete("/message-templates/{template_id}")
def delete_template(template_id: str, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    template = _template_or_404(template_id, db)
    db.query(MessageTemplateOverride).filter_by(template_id=template.id).delete()
    db.delete(template)
    db.commit()
    return {"ok": True}


@router.put("/message-templates/{template_id}/companies/{company_id}")
def save_company_text(template_id: str, company_id: str, body: OverrideInput, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """The company's own text for the template (an email's: its subject too); blank returns the company to the default."""
    template = _template_or_404(template_id, db)
    if template.company_id:
        raise HTTPException(400, "This template is the company's own: edit the template itself")
    if not db.get(Company, company_id):
        raise HTTPException(404, "Company not found")
    if len(body.body) > BODY_LIMIT[template.channel]:
        raise HTTPException(422, f"The message is longer than {BODY_LIMIT[template.channel]} characters")
    subject = body.subject.strip() if template.channel == "email" else ""
    override = db.get(MessageTemplateOverride, (template.id, company_id))
    if not body.body.strip():
        if override:
            db.delete(override)
        override = None
    elif override:
        override.subject, override.body, override.updated_by = subject, body.body, user.id
    else:
        override = MessageTemplateOverride(template_id=template.id, company_id=company_id, subject=subject, body=body.body,
                                           updated_by=user.id)
        db.add(override)
    db.commit()
    return _item(template, override)


@router.get("/leads/{lead_id}/message-templates")
def lead_templates(lead_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db),
                   channel: Channel = "sms"):
    """The channel's templates for this lead's company (its own text where it has one), filled in with the lead's
    details: an email's subject too, and its HTML with the details escaped."""
    from routes.leads import _get_visible_lead_or_404, _read_job_route
    from template_fields import customer_links, values as field_values
    lead = _get_visible_lead_or_404(lead_id, user, db)
    # The lead's first job: its route, dates and number.
    job = db.query(LeadJob).filter(LeadJob.lead_id == lead.id).order_by(LeadJob.job_order).first()
    route = _read_job_route(db, job) if job else ("", [], "")
    company = db.get(Company, lead.company_id) if lead.company_id else None
    rep = db.get(User, lead.assigned_to) if lead.assigned_to else None
    overrides = {}
    if lead.company_id:
        overrides = {row.template_id: row for row in db.query(MessageTemplateOverride).filter_by(company_id=lead.company_id)}
    rows = []
    for template in _templates(db, channel, lead.company_id):
        own = overrides.get(template.id)
        rows.append((template, (own.subject if own else "") or template.subject, own.body if own else template.body))
    # The customer page link is made only when a template uses it.
    uses_link = any("CustomerLink" in _TOKEN.findall(subject + body) for _, subject, body in rows)
    values = field_values(lead, job, route, company, rep, customer_links(db, lead, customer_page=uses_link))
    if uses_link:
        db.commit()
    email = channel == "email"
    return {"items": [{"id": template.id, "name": template.name, "text": fill(body, values, as_html=email),
                       **({"subject": fill(subject, values)} if email else {})} for template, subject, body in rows]}
