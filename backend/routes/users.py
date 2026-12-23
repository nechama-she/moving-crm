import json
import logging
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth import hash_password, require_admin, get_current_user
from database import get_db
from phone_push import forget_phones
from models import User, Company, UserCompany, AdminUnavailability, AdminUnavailabilityRep, RepAvailabilityWindow, Lead, LeadJob, AppSetting
from routes.auth import validate_password_strength

logger = logging.getLogger("moving-crm")

router = APIRouter(prefix="/api/users", tags=["Users"])

COMMISSION_SETTING_KEY_PREFIX = "sales_rep_commission_percent:"
DEFAULT_REP_COMMISSION_PERCENT = ((1 - 0.035) / 3) * 100


class UserCreate(BaseModel):
    email: str
    name: str
    phone: str = ""
    smartmoving_rep_id: str = ""
    aircall_number_id: str = ""
    password: str
    role: str = "sales_rep"  # admin, sales_rep, dispatch, foreman, system_user
    system_permissions: Optional[List[dict]] = None


class ForemanCreate(BaseModel):
    email: str
    name: str
    phone: str = ""
    password: str
    company_ids: List[str] = Field(default_factory=list)
    dispatcher_id: str = ""


class ForemanCompaniesUpdate(BaseModel):
    company_ids: List[str] = Field(default_factory=list)


class ForemanManagerUpdate(BaseModel):
    dispatcher_id: str


class ManagedUserUpdate(BaseModel):
    name: str
    email: str
    phone: str = ""


class UserUpdate(BaseModel):
    name: Optional[str] = None
    phone: Optional[str] = None
    smartmoving_rep_id: Optional[str] = None
    aircall_number_id: Optional[str] = None
    system_permissions: Optional[List[dict]] = None


class AssignCompany(BaseModel):
    company_id: str


class SalesRepCommissionUpdate(BaseModel):
    percent: Optional[float] = None


class AdminUnavailabilityCreate(BaseModel):
    admin_user_id: str
    start_at: str
    end_at: str
    reason: str = ""
    rep_user_ids: List[str] = []


class RepAvailabilityCreate(BaseModel):
    rep_user_id: str
    start_at: str
    end_at: str
    reason: str = ""


class AdminUnavailabilityUpdate(BaseModel):
    start_at: str
    end_at: str
    reason: str = ""
    rep_user_ids: List[str] = []


class RepAvailabilityUpdate(BaseModel):
    rep_user_id: str
    start_at: str
    end_at: str
    reason: str = ""


def _parse_iso_datetime(value: str) -> datetime:
    # Accepts either 2026-04-29T12:00:00 or 2026-04-29T12:00:00Z
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _sales_rep_commission_key(user_id: str) -> str:
    return f"{COMMISSION_SETTING_KEY_PREFIX}{user_id}"


def _read_sales_rep_commission_percent(db: Session, user_id: str) -> Optional[float]:
    key = _sales_rep_commission_key(user_id)
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if not row:
        return None
    try:
        value = float((row.value or "").strip())
        if 0 <= value <= 100:
            return value
    except Exception:
        pass
    return None


@router.get("/sales-rep-commission-settings")
def list_sales_rep_commission_settings(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role not in ("admin", "sales_rep"):
        raise HTTPException(status_code=403, detail="Access denied")

    reps_query = db.query(User).filter(User.role == "sales_rep")
    if user.role == "sales_rep":
        reps_query = reps_query.filter(User.id == user.id)
    reps = reps_query.order_by(User.name.asc()).all()
    items = []
    for rep in reps:
        configured_percent = _read_sales_rep_commission_percent(db, rep.id)
        effective_percent = configured_percent if configured_percent is not None else DEFAULT_REP_COMMISSION_PERCENT
        items.append({
            "user_id": rep.id,
            "percent": configured_percent,
            "effective_percent": effective_percent,
        })
    return {
        "default_percent": DEFAULT_REP_COMMISSION_PERCENT,
        "items": items,
    }


@router.put("/sales-rep-commission-settings/{user_id}")
def upsert_sales_rep_commission_setting(
    user_id: str,
    body: SalesRepCommissionUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    rep = db.query(User).filter(User.id == user_id).first()
    if not rep:
        raise HTTPException(status_code=404, detail="User not found")
    if rep.role != "sales_rep":
        raise HTTPException(status_code=400, detail="Commission setting is only supported for sales reps")

    key = _sales_rep_commission_key(user_id)
    existing = db.query(AppSetting).filter(AppSetting.key == key).first()

    if body.percent is None:
        if existing:
            db.delete(existing)
            db.commit()
        return {
            "user_id": user_id,
            "percent": None,
            "effective_percent": DEFAULT_REP_COMMISSION_PERCENT,
        }

    value = float(body.percent)
    if value < 0 or value > 100:
        raise HTTPException(status_code=400, detail="percent must be between 0 and 100")

    text_value = str(value)
    if existing:
        existing.value = text_value
    else:
        db.add(AppSetting(key=key, value=text_value))
    db.commit()

    return {
        "user_id": user_id,
        "percent": value,
        "effective_percent": value,
    }


@router.get("/mine-reps")
def list_my_reps(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The people leads can be assigned to, in the current user's companies: sales reps and admins (an admin with no
    companies of their own works with every company)."""
    if user.role == "admin":
        admin_rows = db.query(UserCompany.company_id).filter(UserCompany.user_id == user.id).all()
        if admin_rows:
            company_ids = [r[0] for r in admin_rows]
        else:
            company_ids = [r[0] for r in db.query(Company.id).all()]
    else:
        company_ids = [r[0] for r in db.query(UserCompany.company_id).filter(UserCompany.user_id == user.id).all()]
    rep_ids = (
        db.query(UserCompany.user_id)
        .filter(UserCompany.company_id.in_(company_ids))
        .distinct()
        .subquery()
    )
    from sqlalchemy import and_, exists, or_
    all_company_admin = and_(User.role == "admin", ~exists().where(UserCompany.user_id == User.id))
    reps = (
        db.query(User)
        .filter(or_(and_(User.id.in_(rep_ids), User.role.in_(("sales_rep", "admin"))), all_company_admin))
        .order_by(User.name)
        .all()
    )
    return [{"id": r.id, "name": r.name} for r in reps]


def _manageable_company_ids(actor: User, db: Session) -> set[str]:
    rows = db.query(UserCompany.company_id).filter(UserCompany.user_id == actor.id).all()
    if actor.role == "admin" and not rows:
        return {row[0] for row in db.query(Company.id).all()}
    return {row[0] for row in rows}


def _require_foreman_manager(actor: User) -> None:
    if actor.role not in ("admin", "dispatch"):
        raise HTTPException(status_code=403, detail="Only admin or dispatch can manage foremen")


@router.get("/foremen")
def list_foremen(
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_foreman_manager(actor)
    company_ids = _manageable_company_ids(actor, db)
    query = db.query(User).filter(User.role == "foreman")
    if actor.role == "dispatch":
        query = query.filter(User.manager_dispatch_id == actor.id)
    rows = query.order_by(User.name).all()
    items = []
    for row in rows:
        item = row.to_dict()
        item["companies"] = [company for company in item.get("companies", []) if company.get("id") in company_ids]
        items.append(item)
    return items


@router.post("/foremen")
def create_foreman(
    body: ForemanCreate,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_foreman_manager(actor)
    manager_dispatch_id = actor.id
    if actor.role == "admin":
        manager_dispatch_id = body.dispatcher_id.strip()
        manager = db.query(User).filter(User.id == manager_dispatch_id, User.role == "dispatch").first()
        if not manager:
            raise HTTPException(status_code=400, detail="Select a valid dispatcher")
    allowed = _manageable_company_ids(actor, db)
    requested = {company_id.strip() for company_id in body.company_ids if company_id.strip()}
    if not requested:
        raise HTTPException(status_code=400, detail="Select at least one company")
    if not requested.issubset(allowed):
        raise HTTPException(status_code=403, detail="You can only assign companies you can access")
    manager_company_ids = {row[0] for row in db.query(UserCompany.company_id).filter(UserCompany.user_id == manager_dispatch_id).all()}
    if not requested.issubset(manager_company_ids):
        raise HTTPException(status_code=400, detail="Foreman companies must be within the dispatcher's company access")
    validate_password_strength(body.password)
    if db.query(User).filter(User.email == body.email.strip()).first():
        raise HTTPException(status_code=409, detail="Email already registered")
    foreman = User(
        email=body.email.strip(),
        name=body.name.strip(),
        phone=body.phone.strip(),
        password_hash=hash_password(body.password),
        role="foreman",
        manager_dispatch_id=manager_dispatch_id,
        must_change_password=True,
    )
    db.add(foreman)
    db.flush()
    for company_id in requested:
        db.add(UserCompany(user_id=foreman.id, company_id=company_id))
    db.commit()
    db.refresh(foreman)
    return foreman.to_dict()


@router.put("/foremen/{foreman_id}/manager")
def replace_foreman_manager(
    foreman_id: str,
    body: ForemanManagerUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    foreman = db.query(User).filter(User.id == foreman_id, User.role == "foreman").first()
    manager = db.query(User).filter(User.id == body.dispatcher_id.strip(), User.role == "dispatch").first()
    if not foreman or not manager:
        raise HTTPException(status_code=404, detail="Foreman or dispatcher not found")
    foreman_companies = {row[0] for row in db.query(UserCompany.company_id).filter(UserCompany.user_id == foreman.id).all()}
    manager_companies = {row[0] for row in db.query(UserCompany.company_id).filter(UserCompany.user_id == manager.id).all()}
    if not foreman_companies.issubset(manager_companies):
        raise HTTPException(status_code=400, detail="Dispatcher does not have access to all of this foreman's companies")
    foreman.manager_dispatch_id = manager.id
    db.commit()
    db.refresh(foreman)
    return foreman.to_dict()


@router.put("/foremen/{foreman_id}/companies")
def replace_foreman_companies(
    foreman_id: str,
    body: ForemanCompaniesUpdate,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_foreman_manager(actor)
    allowed = _manageable_company_ids(actor, db)
    foreman = db.query(User).filter(User.id == foreman_id, User.role == "foreman").first()
    if not foreman:
        raise HTTPException(status_code=404, detail="Foreman not found")
    existing = {row[0] for row in db.query(UserCompany.company_id).filter(UserCompany.user_id == foreman.id).all()}
    if actor.role == "dispatch" and foreman.manager_dispatch_id != actor.id:
        raise HTTPException(status_code=403, detail="This foreman belongs to another dispatcher")
    requested = {company_id.strip() for company_id in body.company_ids if company_id.strip()}
    if not requested:
        raise HTTPException(status_code=400, detail="Select at least one company")
    if not requested.issubset(allowed):
        raise HTTPException(status_code=403, detail="You can only assign companies you can access")
    if foreman.manager_dispatch_id:
        manager_companies = {row[0] for row in db.query(UserCompany.company_id).filter(UserCompany.user_id == foreman.manager_dispatch_id).all()}
        if not requested.issubset(manager_companies):
            raise HTTPException(status_code=400, detail="Foreman companies must be within the dispatcher's company access")
    removed_company_ids = (existing.intersection(allowed) if actor.role == "dispatch" else existing) - requested
    if removed_company_ids:
        db.query(LeadJob).filter(
            LeadJob.foreman_id == foreman.id,
            LeadJob.company_id.in_(removed_company_ids),
        ).update({LeadJob.foreman_id: None}, synchronize_session=False)
    delete_query = db.query(UserCompany).filter(UserCompany.user_id == foreman.id)
    if actor.role == "dispatch":
        delete_query = delete_query.filter(UserCompany.company_id.in_(allowed))
    delete_query.delete(synchronize_session=False)
    for company_id in requested:
        db.add(UserCompany(user_id=foreman.id, company_id=company_id))
    db.commit()
    db.refresh(foreman)
    return foreman.to_dict()


def _apply_managed_user_update(row: User, body: ManagedUserUpdate, db: Session) -> None:
    name = body.name.strip()
    email = body.email.strip().lower()
    if not name or not email:
        raise HTTPException(status_code=400, detail="Name and email are required")
    duplicate = db.query(User.id).filter(User.email == email, User.id != row.id).first()
    if duplicate:
        raise HTTPException(status_code=409, detail="Email already registered")
    row.name = name
    row.email = email
    row.phone = body.phone.strip()


@router.put("/dispatchers/{dispatcher_id}")
def update_dispatcher(
    dispatcher_id: str,
    body: ManagedUserUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.query(User).filter(User.id == dispatcher_id, User.role == "dispatch").first()
    if not row:
        raise HTTPException(status_code=404, detail="Dispatcher not found")
    _apply_managed_user_update(row, body, db)
    db.commit()
    db.refresh(row)
    return row.to_dict()


@router.delete("/dispatchers/{dispatcher_id}")
def delete_dispatcher(
    dispatcher_id: str,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.query(User).filter(User.id == dispatcher_id, User.role == "dispatch").first()
    if not row:
        raise HTTPException(status_code=404, detail="Dispatcher not found")
    if db.query(User.id).filter(User.manager_dispatch_id == row.id, User.role == "foreman").first():
        raise HTTPException(status_code=409, detail="Reassign this dispatcher's foremen before deleting the dispatcher")
    db.query(UserCompany).filter(UserCompany.user_id == row.id).delete(synchronize_session=False)
    db.query(Lead).filter(Lead.assigned_to == row.id).update({Lead.assigned_to: None}, synchronize_session=False)
    db.delete(row)
    db.commit()
    return {"ok": True}


@router.put("/foremen/{foreman_id}")
def update_foreman(
    foreman_id: str,
    body: ManagedUserUpdate,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_foreman_manager(actor)
    row = db.query(User).filter(User.id == foreman_id, User.role == "foreman").first()
    if not row:
        raise HTTPException(status_code=404, detail="Foreman not found")
    if actor.role == "dispatch" and row.manager_dispatch_id != actor.id:
        raise HTTPException(status_code=403, detail="This foreman belongs to another dispatcher")
    _apply_managed_user_update(row, body, db)
    db.commit()
    db.refresh(row)
    return row.to_dict()


@router.delete("/foremen/{foreman_id}")
def delete_foreman(
    foreman_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_foreman_manager(actor)
    row = db.query(User).filter(User.id == foreman_id, User.role == "foreman").first()
    if not row:
        raise HTTPException(status_code=404, detail="Foreman not found")
    if actor.role == "dispatch" and row.manager_dispatch_id != actor.id:
        raise HTTPException(status_code=403, detail="This foreman belongs to another dispatcher")
    db.query(LeadJob).filter(LeadJob.foreman_id == row.id).update({LeadJob.foreman_id: None}, synchronize_session=False)
    db.query(UserCompany).filter(UserCompany.user_id == row.id).delete(synchronize_session=False)
    db.delete(row)
    db.commit()
    return {"ok": True}


@router.get("/system-endpoints")
def get_system_endpoints(admin: User = Depends(require_admin)):
    import main
    endpoints = []
    for r in main.app.routes:
        if isinstance(r, APIRoute):
            methods = sorted(r.methods - {"HEAD", "OPTIONS"})
            if not methods:
                continue
            endpoints.append({
                "path": r.path,
                "methods": methods,
                "tag": r.tags[0] if r.tags else "Other",
                "summary": r.summary or r.name or "",
            })
    endpoints.sort(key=lambda x: (x["tag"], x["path"]))
    return endpoints


@router.get("")
def list_users(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    users = db.query(User).order_by(User.name).all()
    return [u.to_dict() for u in users]


@router.post("")
def create_user(body: UserCreate, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    if body.role not in ("admin", "sales_rep", "dispatch", "system_user"):
        raise HTTPException(status_code=400, detail="Invalid role")

    if body.role == "sales_rep" and not (body.phone or "").strip():
        raise HTTPException(status_code=400, detail="Phone is required for sales reps")

    validate_password_strength(body.password)

    existing = db.query(User).filter(User.email == body.email).first()
    if existing:
        raise HTTPException(status_code=409, detail="Email already registered")

    system_perms_json = json.dumps(body.system_permissions) if body.system_permissions is not None else None

    user = User(
        email=body.email,
        name=body.name,
        phone=(body.phone or "").strip(),
        smartmoving_rep_id=(body.smartmoving_rep_id or "").strip() or None,
        aircall_number_id=(body.aircall_number_id or "").strip() or None,
        password_hash=hash_password(body.password),
        role=body.role,
        system_permissions=system_perms_json,
        must_change_password=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user.to_dict()


@router.put("/{user_id}")
def update_user(
    user_id: str,
    body: UserUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if body.name is not None:
        user.name = body.name.strip()
    if body.phone is not None:
        user.phone = body.phone.strip()
    if body.smartmoving_rep_id is not None:
        user.smartmoving_rep_id = body.smartmoving_rep_id.strip() or None
    if body.aircall_number_id is not None:
        user.aircall_number_id = body.aircall_number_id.strip() or None
    if body.system_permissions is not None:
        user.system_permissions = json.dumps(body.system_permissions)

    db.commit()
    db.refresh(user)
    return user.to_dict()


class PasswordReset(BaseModel):
    password: str = Field(max_length=200)


@router.put("/{user_id}/password")
def reset_user_password(
    user_id: str,
    body: PasswordReset,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """An admin sets a new temporary password for any user who doesn't know theirs: they choose their own at their next
    login, as after being created."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    validate_password_strength(body.password)
    user.password_hash = hash_password(body.password)
    user.must_change_password = True
    db.commit()
    return {"ok": True}


@router.post("/{user_id}/companies")
def assign_company(
    user_id: str,
    body: AssignCompany,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    company = db.query(Company).filter(Company.id == body.company_id).first()
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")

    existing = db.query(UserCompany).filter(
        UserCompany.user_id == user_id, UserCompany.company_id == body.company_id
    ).first()
    if existing:
        raise HTTPException(status_code=409, detail="Already assigned")

    db.add(UserCompany(user_id=user_id, company_id=body.company_id))
    db.commit()
    db.refresh(user)
    return user.to_dict()


@router.delete("/{user_id}/companies/{company_id}")
def remove_company(
    user_id: str,
    company_id: str,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    uc = db.query(UserCompany).filter(
        UserCompany.user_id == user_id, UserCompany.company_id == company_id
    ).first()
    if not uc:
        raise HTTPException(status_code=404, detail="Assignment not found")
    db.delete(uc)
    db.commit()
    return {"ok": True}


@router.delete("/{user_id}")
def delete_user(
    user_id: str,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if user.role != "sales_rep":
        raise HTTPException(status_code=400, detail="Only sales reps can be deleted here")

    # Leave historical leads intact but clear current assignee before deleting rep.
    db.query(Lead).filter(Lead.assigned_to == user.id).update({Lead.assigned_to: None}, synchronize_session=False)

    # Remove rep-linked availability rows first to satisfy FK constraints.
    db.query(AdminUnavailabilityRep).filter(AdminUnavailabilityRep.rep_user_id == user.id).delete(synchronize_session=False)
    db.query(RepAvailabilityWindow).filter(RepAvailabilityWindow.rep_user_id == user.id).delete(synchronize_session=False)

    db.query(UserCompany).filter(UserCompany.user_id == user.id).delete(synchronize_session=False)
    forget_phones(user.id)
    db.delete(user)
    db.commit()
    return {"ok": True}


@router.get("/admin-unavailability")
def list_admin_unavailability(
    admin_id: str = "",
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    query = db.query(AdminUnavailability)
    if admin_id:
        query = query.filter(AdminUnavailability.admin_user_id == admin_id)
    rows = query.order_by(AdminUnavailability.start_at.asc()).all()
    window_ids = [r.id for r in rows]
    rep_rows = []
    if window_ids:
        rep_rows = (
            db.query(AdminUnavailabilityRep.window_id, User.id, User.name, User.email, User.phone)
            .join(User, User.id == AdminUnavailabilityRep.rep_user_id)
            .filter(AdminUnavailabilityRep.window_id.in_(window_ids))
            .all()
        )

    reps_by_window = {}
    for window_id, rep_id, rep_name, rep_email, rep_phone in rep_rows:
        reps_by_window.setdefault(window_id, []).append({
            "id": rep_id,
            "name": rep_name or "",
            "email": rep_email or "",
            "phone": rep_phone or "",
        })

    out = []
    for row in rows:
        item = row.to_dict()
        reps = reps_by_window.get(row.id, [])
        item["available_reps"] = reps
        item["available_rep_ids"] = [r["id"] for r in reps]
        out.append(item)
    return out


@router.post("/admin-unavailability")
def create_admin_unavailability(
    body: AdminUnavailabilityCreate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    target_admin = db.query(User).filter(User.id == body.admin_user_id).first()
    if not target_admin or target_admin.role != "admin":
        raise HTTPException(status_code=400, detail="Target user must be an admin")

    try:
        start_at = _parse_iso_datetime(body.start_at)
        end_at = _parse_iso_datetime(body.end_at)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid datetime format")

    if end_at <= start_at:
        raise HTTPException(status_code=400, detail="end_at must be after start_at")

    rep_user_ids = [r for r in (body.rep_user_ids or []) if r]
    if rep_user_ids:
        rep_count = (
            db.query(User)
            .filter(User.id.in_(rep_user_ids), User.role == "sales_rep")
            .count()
        )
        if rep_count != len(set(rep_user_ids)):
            raise HTTPException(status_code=400, detail="All rep_user_ids must belong to sales reps")

    window = AdminUnavailability(
        admin_user_id=body.admin_user_id,
        start_at=start_at,
        end_at=end_at,
        reason=(body.reason or "").strip() or None,
        created_by=admin.id,
    )
    db.add(window)
    db.commit()
    db.refresh(window)

    for rep_id in sorted(set(rep_user_ids)):
        db.add(AdminUnavailabilityRep(window_id=window.id, rep_user_id=rep_id))
    db.commit()

    window_data = window.to_dict()
    if rep_user_ids:
        reps = db.query(User).filter(User.id.in_(rep_user_ids)).order_by(User.name.asc()).all()
        window_data["available_reps"] = [
            {"id": r.id, "name": r.name, "email": r.email or "", "phone": r.phone or ""}
            for r in reps
        ]
        window_data["available_rep_ids"] = [r.id for r in reps]
    else:
        window_data["available_reps"] = []
        window_data["available_rep_ids"] = []
    return window_data


@router.delete("/admin-unavailability/{window_id}")
def delete_admin_unavailability(
    window_id: str,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.query(AdminUnavailability).filter(AdminUnavailability.id == window_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Window not found")
    db.query(AdminUnavailabilityRep).filter(AdminUnavailabilityRep.window_id == row.id).delete(synchronize_session=False)
    db.delete(row)
    db.commit()
    return {"ok": True}


@router.put("/admin-unavailability/{window_id}")
def update_admin_unavailability(
    window_id: str,
    body: AdminUnavailabilityUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.query(AdminUnavailability).filter(AdminUnavailability.id == window_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Window not found")

    try:
        start_at = _parse_iso_datetime(body.start_at)
        end_at = _parse_iso_datetime(body.end_at)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid datetime format")

    if end_at <= start_at:
        raise HTTPException(status_code=400, detail="end_at must be after start_at")

    rep_user_ids = [r for r in (body.rep_user_ids or []) if r]
    if rep_user_ids:
        rep_count = (
            db.query(User)
            .filter(User.id.in_(rep_user_ids), User.role == "sales_rep")
            .count()
        )
        if rep_count != len(set(rep_user_ids)):
            raise HTTPException(status_code=400, detail="All rep_user_ids must belong to sales reps")

    row.start_at = start_at
    row.end_at = end_at
    row.reason = (body.reason or "").strip() or None

    db.query(AdminUnavailabilityRep).filter(AdminUnavailabilityRep.window_id == row.id).delete(synchronize_session=False)
    for rep_id in sorted(set(rep_user_ids)):
        db.add(AdminUnavailabilityRep(window_id=row.id, rep_user_id=rep_id))

    db.commit()
    db.refresh(row)

    window_data = row.to_dict()
    if rep_user_ids:
        reps = db.query(User).filter(User.id.in_(rep_user_ids)).order_by(User.name.asc()).all()
        window_data["available_reps"] = [
            {"id": r.id, "name": r.name, "email": r.email or "", "phone": r.phone or ""}
            for r in reps
        ]
        window_data["available_rep_ids"] = [r.id for r in reps]
    else:
        window_data["available_reps"] = []
        window_data["available_rep_ids"] = []
    return window_data


@router.get("/rep-availability")
def list_rep_availability(
    rep_id: str = "",
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    query = db.query(RepAvailabilityWindow)
    if rep_id:
        query = query.filter(RepAvailabilityWindow.rep_user_id == rep_id)
    rows = query.order_by(RepAvailabilityWindow.start_at.asc()).all()
    return [row.to_dict() for row in rows]


@router.post("/rep-availability")
def create_rep_availability(
    body: RepAvailabilityCreate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    rep = db.query(User).filter(User.id == body.rep_user_id).first()
    if not rep or rep.role != "sales_rep":
        raise HTTPException(status_code=400, detail="Target user must be a sales rep")

    try:
        start_at = _parse_iso_datetime(body.start_at)
        end_at = _parse_iso_datetime(body.end_at)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid datetime format")

    if end_at <= start_at:
        raise HTTPException(status_code=400, detail="end_at must be after start_at")

    window = RepAvailabilityWindow(
        rep_user_id=body.rep_user_id,
        start_at=start_at,
        end_at=end_at,
        reason=(body.reason or "").strip() or None,
        created_by=admin.id,
    )
    db.add(window)
    db.commit()
    db.refresh(window)
    return window.to_dict()


@router.delete("/rep-availability/{window_id}")
def delete_rep_availability(
    window_id: str,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.query(RepAvailabilityWindow).filter(RepAvailabilityWindow.id == window_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Window not found")
    db.delete(row)
    db.commit()
    return {"ok": True}


@router.put("/rep-availability/{window_id}")
def update_rep_availability(
    window_id: str,
    body: RepAvailabilityUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.query(RepAvailabilityWindow).filter(RepAvailabilityWindow.id == window_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Window not found")

    rep = db.query(User).filter(User.id == body.rep_user_id).first()
    if not rep or rep.role != "sales_rep":
        raise HTTPException(status_code=400, detail="Target user must be a sales rep")

    try:
        start_at = _parse_iso_datetime(body.start_at)
        end_at = _parse_iso_datetime(body.end_at)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid datetime format")

    if end_at <= start_at:
        raise HTTPException(status_code=400, detail="end_at must be after start_at")

    row.rep_user_id = body.rep_user_id
    row.start_at = start_at
    row.end_at = end_at
    row.reason = (body.reason or "").strip() or None
    db.commit()
    db.refresh(row)
    return row.to_dict()
