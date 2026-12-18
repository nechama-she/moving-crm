import logging
import os
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query, Header, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from auth import get_current_user
from assignment_conflicts import find_assignment_conflicts
from assignment_webhook import send_assignment_webhook
from config import get_config
from database import get_db
from libs.smartmoving.client import update_opportunity_salesperson
from models import AutoAssignEvent, Company, Lead, User, UserCompany, AdminUnavailability, AdminUnavailabilityRep, RepAvailabilityWindow, AppSetting
from referral_assignment_rules import configured_rep_ids_for_referral, load_referral_assignment_rules

logger = logging.getLogger("moving-crm")
DRY_RUN_BACKLOG_REASON = "dry_run_queued_backlog_round_robin"
AUTO_ASSIGN_MODE_SETTING_KEY = "auto_assign_default_mode"
QUEUE_REASONS_MANAGED_BY_BACKLOG = {
    "all_admins_unavailable_no_available_reps",
    "all_admins_unavailable_no_available_rep_for_the_company",
}

router = APIRouter(prefix="/api", tags=["Assignment"])


def _auto_assign_dry_run_only() -> bool:
    return os.getenv("AUTO_ASSIGN_DRY_RUN_ONLY", "false").strip().lower() == "true"


def _get_user_company_ids(user: User, db: Session) -> list[str]:
    if user.role == "admin":
        admin_rows = db.query(UserCompany.company_id).filter(UserCompany.user_id == user.id).all()
        if admin_rows:
            return [r[0] for r in admin_rows]
        return [row[0] for row in db.query(Company.id).all()]
    rows = db.query(UserCompany.company_id).filter(UserCompany.user_id == user.id).all()
    return [r[0] for r in rows]


def _parse_iso_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _get_default_run_mode(db: Session) -> str:
    row = db.query(AppSetting).filter(AppSetting.key == AUTO_ASSIGN_MODE_SETTING_KEY).first()
    if not row or not row.value:
        return "dry"
    value = row.value.strip().lower()
    return "live" if value == "live" else "dry"


def _set_default_run_mode(mode: str, db: Session) -> None:
    row = db.query(AppSetting).filter(AppSetting.key == AUTO_ASSIGN_MODE_SETTING_KEY).first()
    if row:
        row.value = mode
    else:
        db.add(AppSetting(key=AUTO_ASSIGN_MODE_SETTING_KEY, value=mode))
    db.commit()


def _is_admin_unavailable_now(admin_user_id: str, db: Session, now: datetime | None = None) -> bool:
    ts = now or _utcnow()
    return (
        db.query(AdminUnavailability)
        .filter(
            AdminUnavailability.admin_user_id == admin_user_id,
            AdminUnavailability.start_at <= ts,
            AdminUnavailability.end_at > ts,
        )
        .first()
        is not None
    )


def _any_admin_available_now(db: Session, now: datetime | None = None) -> bool:
    ts = now or _utcnow()
    admins = db.query(User).filter(User.role == "admin").all()
    if not admins:
        return False
    for admin in admins:
        if not _is_admin_unavailable_now(admin.id, db, ts):
            return True
    return False


def _active_available_rep_ids(db: Session, now: datetime | None = None) -> set[str]:
    ts = now or _utcnow()
    window_ids = [
        row[0]
        for row in (
            db.query(AdminUnavailability.id)
            .filter(AdminUnavailability.start_at <= ts, AdminUnavailability.end_at > ts)
            .all()
        )
    ]
    if not window_ids:
        return set()
    rep_rows = db.query(AdminUnavailabilityRep.rep_user_id).filter(AdminUnavailabilityRep.window_id.in_(window_ids)).all()
    return {r[0] for r in rep_rows if r[0]}


def _filter_by_rep_availability(rep_ids: list[str], db: Session, now: datetime | None = None) -> set[str]:
    if not rep_ids:
        return set()

    ts = now or _utcnow()
    configured_rows = (
        db.query(RepAvailabilityWindow.rep_user_id)
        .filter(RepAvailabilityWindow.rep_user_id.in_(rep_ids))
        .distinct()
        .all()
    )
    configured_rep_ids = {r[0] for r in configured_rows if r[0]}

    active_rows = (
        db.query(RepAvailabilityWindow.rep_user_id)
        .filter(
            RepAvailabilityWindow.rep_user_id.in_(rep_ids),
            RepAvailabilityWindow.start_at <= ts,
            RepAvailabilityWindow.end_at > ts,
        )
        .distinct()
        .all()
    )
    active_rep_ids = {r[0] for r in active_rows if r[0]}
    return {rid for rid in rep_ids if (rid not in configured_rep_ids or rid in active_rep_ids)}


def _active_reps_for_company(company_id: str, db: Session, allowed_rep_ids: set[str], now: datetime | None = None) -> list[User]:
    reps = (
        db.query(User)
        .join(UserCompany, UserCompany.user_id == User.id)
        .filter(User.role == "sales_rep", UserCompany.company_id == company_id)
        .order_by(User.name.asc())
        .all()
    )
    reps = [r for r in reps if r.id in allowed_rep_ids]
    active_ids = _filter_by_rep_availability([r.id for r in reps], db, now=now)
    return [r for r in reps if r.id in active_ids]


def _next_round_robin_start_index(company_id: str, rep_ids: list[str], db: Session) -> int:
    if not rep_ids:
        return 0
    last_event = (
        db.query(AutoAssignEvent)
        .filter(
            AutoAssignEvent.company_id == company_id,
            AutoAssignEvent.assignment_mode == "auto",
            AutoAssignEvent.assigned_to.in_(rep_ids),
        )
        .order_by(AutoAssignEvent.created_at.desc(), AutoAssignEvent.id.desc())
        .first()
    )
    if not last_event or not last_event.assigned_to:
        return 0
    try:
        last_idx = rep_ids.index(last_event.assigned_to)
    except ValueError:
        return 0
    return (last_idx + 1) % len(rep_ids)


def _latest_assignment_event_by_lead(lead_ids: list[str], db: Session) -> dict[str, AutoAssignEvent]:
    if not lead_ids:
        return {}

    rows = (
        db.query(AutoAssignEvent)
        .filter(AutoAssignEvent.lead_id.in_(lead_ids))
        .order_by(AutoAssignEvent.lead_id.asc(), AutoAssignEvent.created_at.desc(), AutoAssignEvent.id.desc())
        .all()
    )

    latest_by_lead: dict[str, AutoAssignEvent] = {}
    for row in rows:
        if row.lead_id and row.lead_id not in latest_by_lead:
            latest_by_lead[row.lead_id] = row
    return latest_by_lead


def _lead_ids_with_any_queued_event(lead_ids: list[str], db: Session) -> set[str]:
    if not lead_ids:
        return set()
    rows = (
        db.query(AutoAssignEvent.lead_id)
        .filter(
            AutoAssignEvent.lead_id.in_(lead_ids),
            AutoAssignEvent.assignment_mode == "queued",
        )
        .all()
    )
    return {row[0] for row in rows if row and row[0]}


def _queue_backlog_leads(
    leads: list[Lead],
    assignment_reason: str,
    note: str,
    latest_events_by_lead: dict[str, AutoAssignEvent],
    lead_ids_with_queued_event: set[str],
    db: Session,
) -> int:
    queued_count = 0
    for lead in leads:
        if lead.id in lead_ids_with_queued_event:
            logger.info(
                "Backlog lead queue skipped (already queued at least once): lead_id=%s company_id=%s requested_reason=%s",
                lead.id,
                lead.company_id,
                assignment_reason,
            )
            continue
        latest_event = latest_events_by_lead.get(lead.id)
        if latest_event and latest_event.assignment_mode == "queued":
            logger.info(
                "Backlog lead queued (unchanged): lead_id=%s company_id=%s requested_reason=%s existing_reason=%s",
                lead.id,
                lead.company_id,
                assignment_reason,
                latest_event.assignment_reason,
            )
            continue
        if latest_event and latest_event.assignment_mode == "auto" and latest_event.assignment_reason == DRY_RUN_BACKLOG_REASON:
            logger.info(
                "Backlog lead queue skipped (already dry-run simulated): lead_id=%s company_id=%s",
                lead.id,
                lead.company_id,
            )
            continue
        new_event = AutoAssignEvent(
            lead_id=lead.id,
            company_id=lead.company_id,
            assigned_to=None,
            assignment_mode="queued",
            assignment_reason=assignment_reason,
            note=note,
        )
        db.add(new_event)
        latest_events_by_lead[lead.id] = new_event
        lead_ids_with_queued_event.add(lead.id)
        logger.info(
            "Backlog lead queued: lead_id=%s company_id=%s reason=%s",
            lead.id,
            lead.company_id,
            assignment_reason,
        )
        queued_count += 1
    return queued_count


def _clear_stale_queued_events_for_window(active_window_start: datetime, db: Session) -> int:
    stale_ids = [
        row[0]
        for row in (
            db.query(AutoAssignEvent.id)
            .join(Lead, Lead.id == AutoAssignEvent.lead_id)
            .filter(
                AutoAssignEvent.assignment_mode == "queued",
                AutoAssignEvent.assignment_reason.in_(QUEUE_REASONS_MANAGED_BY_BACKLOG),
                Lead.assigned_to.is_(None),
                Lead.created_at < active_window_start,
            )
            .all()
        )
    ]
    if not stale_ids:
        return 0

    db.query(AutoAssignEvent).filter(AutoAssignEvent.id.in_(stale_ids)).delete(synchronize_session=False)
    return len(stale_ids)


def _clear_queued_events_for_leads(lead_ids: list[str], db: Session) -> int:
    if not lead_ids:
        return 0

    queued_ids = [
        row[0]
        for row in (
            db.query(AutoAssignEvent.id)
            .filter(
                AutoAssignEvent.lead_id.in_(lead_ids),
                AutoAssignEvent.assignment_mode == "queued",
            )
            .all()
        )
    ]
    if not queued_ids:
        return 0

    db.query(AutoAssignEvent).filter(AutoAssignEvent.id.in_(queued_ids)).delete(synchronize_session=False)
    return len(queued_ids)


def _sync_assignment_to_smartmoving(lead: Lead, rep: User | None) -> dict:
    if not rep:
        return {"ok": False, "error": "no_rep"}
    if not lead.smartmoving_id:
        # A lead without a SmartMoving id is a standalone CRM lead: there is nothing to sync, and that is not a failure.
        logger.info("Assignment sync skipped: lead %s is a standalone lead (no smartmoving_id)", lead.id)
        return {"ok": True, "skipped": "standalone_lead", "status": "n/a", "body": "Standalone lead: nothing to sync to SmartMoving"}
    if not rep.smartmoving_rep_id:
        logger.info("Assignment sync skipped: rep %s has no smartmoving_rep_id", rep.id)
        return {"ok": False, "error": "rep_missing_smartmoving_rep_id"}
    result = update_opportunity_salesperson(lead.smartmoving_id, rep.smartmoving_rep_id)
    if not result.get("ok"):
        logger.error(
            "SmartMoving assignment sync failed: lead=%s opportunity=%s rep=%s error=%s",
            lead.id,
            lead.smartmoving_id,
            rep.id,
            result.get("error", "unknown"),
        )
        return {
            "ok": False,
            "error": result.get("error", "unknown"),
            "status": result.get("status", "n/a"),
            "body": result.get("body", "(empty)"),
        }
    return {"ok": True, "status": result.get("status", "n/a"), "body": result.get("body", "(empty)")}


@router.get("/auto-assign-filters")
def get_auto_assign_filters(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    company_ids = _get_user_company_ids(user, db)
    if not company_ids:
        return {"companies": [], "sales_reps": []}

    company_rows = db.query(Company).filter(Company.id.in_(company_ids)).order_by(Company.name.asc()).all()
    companies = [{"id": c.id, "name": c.name or ""} for c in company_rows]

    rep_rows = (
        db.query(User)
        .join(UserCompany, UserCompany.user_id == User.id)
        .filter(User.role == "sales_rep", UserCompany.company_id.in_(company_ids))
        .order_by(User.name.asc())
        .all()
    )
    seen = set()
    reps = []
    for rep in rep_rows:
        if rep.id in seen:
            continue
        seen.add(rep.id)
        reps.append({"id": rep.id, "name": rep.name or "", "email": rep.email or ""})

    return {"companies": companies, "sales_reps": reps}


@router.get("/auto-assign-events")
def get_auto_assign_events(
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    company_id: str = Query(default=""),
    rep_user_id: str = Query(default=""),
    assignment_mode: str = Query(default=""),
    start_at: str = Query(default=""),
    end_at: str = Query(default=""),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    company_ids = _get_user_company_ids(user, db)
    if not company_ids:
        return {"items": [], "total": 0, "has_more": False, "stats": {"total": 0, "queued": 0, "auto": 0, "error": 0}}

    try:
        query = db.query(AutoAssignEvent).filter(AutoAssignEvent.company_id.in_(company_ids))

        if company_id.strip() and company_id in company_ids:
            query = query.filter(AutoAssignEvent.company_id == company_id.strip())

        if rep_user_id.strip():
            query = query.filter(AutoAssignEvent.assigned_to == rep_user_id.strip())

        if assignment_mode.strip():
            query = query.filter(AutoAssignEvent.assignment_mode == assignment_mode.strip())

        if start_at.strip():
            try:
                parsed_start = _parse_iso_datetime(start_at.strip())
                query = query.filter(AutoAssignEvent.created_at >= parsed_start)
            except Exception:
                pass

        if end_at.strip():
            try:
                parsed_end = _parse_iso_datetime(end_at.strip())
                query = query.filter(AutoAssignEvent.created_at <= parsed_end)
            except Exception:
                pass

        total = query.count()
        rows = query.order_by(AutoAssignEvent.created_at.desc()).offset(offset).limit(limit).all()

        company_map = {c.id: c.name or "" for c in db.query(Company).filter(Company.id.in_(company_ids)).all()}
        rep_ids = list({r.assigned_to for r in rows if r.assigned_to})
        rep_map = {}
        if rep_ids:
            rep_map = {u.id: u.name or "" for u in db.query(User).filter(User.id.in_(rep_ids)).all()}

        lead_ids = [r.lead_id for r in rows if r.lead_id]
        lead_map = {}
        if lead_ids:
            lead_rows = db.query(Lead).filter(Lead.id.in_(lead_ids)).all()
            lead_map = {lead.id: lead for lead in lead_rows}

        items = []
        for row in rows:
            item = row.to_dict()
            lead = lead_map.get(row.lead_id)
            item["lead_name"] = lead.full_name if lead else ""
            item["lead_created_at"] = lead.created_at.isoformat() if lead and lead.created_at else ""
            item["lead_url"] = f"/leads/{row.lead_id}" if row.lead_id else ""
            item["company_name"] = company_map.get(row.company_id, "")
            item["rep_name"] = rep_map.get(row.assigned_to, "") if row.assigned_to else ""
            items.append(item)

        queued_count = query.filter(AutoAssignEvent.assignment_mode == "queued").count()
        auto_count = query.filter(AutoAssignEvent.assignment_mode == "auto").count()
        error_count = query.filter(AutoAssignEvent.assignment_mode == "error").count()

        return {
            "items": items,
            "total": total,
            "has_more": offset + limit < total,
            "stats": {
                "total": total,
                "queued": queued_count,
                "auto": auto_count,
                "error": error_count,
            },
        }
    except Exception as exc:
        logger.warning("Non-fatal auto assignment events read failure: %s", exc)
        return {"items": [], "total": 0, "has_more": False, "stats": {"total": 0, "queued": 0, "auto": 0, "error": 0}}


def _run_backlog_core(db: Session, dry_run: bool = False) -> dict:
    """Core backlog runner — callable internally (scheduler) or via HTTP endpoint."""
    if _auto_assign_dry_run_only() and not dry_run:
        logger.warning("Live auto assignment requested while AUTO_ASSIGN_DRY_RUN_ONLY is enabled; forcing dry run")
        dry_run = True
    now = _utcnow()
    logger.info("Backlog run started: dry_run=%s now=%s", dry_run, now.isoformat())
    if _any_admin_available_now(db, now=now):
        logger.info("Backlog run skipped: at least one admin is available now")
        return {
            "ok": True,
            "message": "Admins are available; backlog auto-assignment skipped.",
            "dry_run": dry_run,
            "stats": {"queued_found": 0, "assigned": 0, "companies_touched": 0},
        }

    # Only process leads that arrived after the currently active admin-unavailability
    # window started. This prevents sweeping old historical unassigned leads.
    active_window_start = (
        db.query(func.min(AdminUnavailability.start_at))
        .filter(
            AdminUnavailability.start_at <= now,
            AdminUnavailability.end_at > now,
        )
        .scalar()
    )
    if not active_window_start:
        logger.info("Backlog run skipped: no active admin unavailability window found")
        return {
            "ok": True,
            "message": "No active admin unavailability window found.",
            "dry_run": dry_run,
            "stats": {"queued_found": 0, "assigned": 0, "companies_touched": 0},
        }
    logger.info("Backlog active window start: %s", active_window_start.isoformat())

    cleared_stale_queued = _clear_stale_queued_events_for_window(active_window_start, db)
    if cleared_stale_queued:
        logger.info(
            "Backlog cleared stale queued events outside active window: %s",
            cleared_stale_queued,
        )

    # Backlog scope is constrained to the active unavailability window.
    queued_leads = (
        db.query(Lead)
        .filter(
            Lead.assigned_to.is_(None),
            Lead.created_at >= active_window_start,
        )
        .order_by(Lead.created_at.asc())
        .all()
    )
    logger.info("Backlog queued leads found in active window: %s", len(queued_leads))
    if not queued_leads:
        logger.info("Backlog run skipped: no unassigned leads found in active window")
        return {
            "ok": True,
            "message": "No unassigned leads found in active admin unavailability window.",
            "dry_run": dry_run,
            "stats": {"queued_found": 0, "assigned": 0, "companies_touched": 0},
        }

    latest_events_by_lead = _latest_assignment_event_by_lead([lead.id for lead in queued_leads], db)
    lead_ids_with_queued_event = _lead_ids_with_any_queued_event([lead.id for lead in queued_leads], db)

    blocked_lead_ids = {
        lead_id
        for lead_id, event in latest_events_by_lead.items()
        if event
        and event.assignment_mode == "error"
    }
    if blocked_lead_ids:
        logger.info(
            "Backlog skipped leads blocked by prior assignment failures: %s",
            len(blocked_lead_ids),
        )
        queued_leads = [lead for lead in queued_leads if lead.id not in blocked_lead_ids]

    if not queued_leads:
        return {
            "ok": True,
            "message": "No retryable unassigned leads found in active admin unavailability window.",
            "dry_run": dry_run,
            "stats": {
                "queued_found": 0,
                "assigned": 0,
                "companies_touched": 0,
                "blocked_sync_failures": len(blocked_lead_ids),
            },
        }

    window_rep_ids = _active_available_rep_ids(db, now=now)
    logger.info("Backlog reps mapped to current admin window: %s", len(window_rep_ids))
    globally_available_rep_ids = _filter_by_rep_availability(list(window_rep_ids), db, now=now)
    logger.info("Backlog reps currently available in admin window: %s", len(globally_available_rep_ids))
    if not globally_available_rep_ids:
        queued_count = _queue_backlog_leads(
            queued_leads,
            assignment_reason="all_admins_unavailable_no_available_reps",
            note="Queued because no reps are available during the admin unavailability window",
            latest_events_by_lead=latest_events_by_lead,
            lead_ids_with_queued_event=lead_ids_with_queued_event,
            db=db,
        )
        db.commit()
        logger.info(
            "Backlog run skipped: no reps currently available in active admin windows; queued_events=%s",
            queued_count,
        )
        return {
            "ok": True,
            "message": "No reps currently available in active admin windows.",
            "dry_run": dry_run,
            "stats": {"queued_found": len(queued_leads), "assigned": 0, "queued_events": queued_count, "companies_touched": 0},
        }

    by_company: dict[str, list[Lead]] = {}
    for lead in queued_leads:
        by_company.setdefault(lead.company_id, []).append(lead)

    assigned_count = 0
    completed_assignments: list[tuple[Lead, User]] = []
    touched_companies = 0
    queued_count = 0
    pool_positions: dict[tuple[str, tuple[str, ...]], int] = {}
    referral_rules = load_referral_assignment_rules(db)
    company_timezones = {
        company_id: (timezone_name or "America/New_York")
        for company_id, timezone_name in db.query(Company.id, Company.timezone).filter(Company.id.in_(by_company.keys())).all()
    }

    for company_id, company_leads in by_company.items():
        active_reps = _active_reps_for_company(company_id, db, allowed_rep_ids=globally_available_rep_ids, now=now)
        if not active_reps:
            logger.info(
                "Backlog company skipped: company_id=%s queued_leads=%s active_reps=0",
                company_id,
                len(company_leads),
            )
            queued_count += _queue_backlog_leads(
                company_leads,
                assignment_reason="all_admins_unavailable_no_available_rep_for_the_company",
                note="Queued because no rep for this company has an active availability slot during the admin unavailability window",
                latest_events_by_lead=latest_events_by_lead,
                lead_ids_with_queued_event=lead_ids_with_queued_event,
                db=db,
            )
            continue

        cleared_for_company = _clear_queued_events_for_leads([lead.id for lead in company_leads], db)
        if cleared_for_company:
            logger.info(
                "Backlog cleared queued events for assignable company: company_id=%s cleared=%s",
                company_id,
                cleared_for_company,
            )

        touched_companies += 1
        logger.info(
            "Backlog company processing: company_id=%s queued_leads=%s active_reps=%s dry_run=%s",
            company_id,
            len(company_leads),
            len(active_reps),
            dry_run,
        )
        for lead in company_leads:
            conflicts = find_assignment_conflicts(
                db,
                company_id=lead.company_id,
                phone=lead.phone,
                email=lead.email,
                exclude_lead_id=lead.id,
            )
            if conflicts.same_company_match:
                queued_count += _queue_backlog_leads(
                    [lead],
                    assignment_reason="matching_assigned_lead_same_company",
                    note="Not auto-assigned because the same phone or email is already assigned in this company",
                    latest_events_by_lead=latest_events_by_lead,
                    lead_ids_with_queued_event=lead_ids_with_queued_event,
                    db=db,
                )
                continue

            configured_rep_ids = configured_rep_ids_for_referral(
                db,
                company_id,
                lead.referral_source,
                rules=referral_rules,
                now=now,
                timezone_name=company_timezones.get(company_id),
            )
            if configured_rep_ids is not None:
                eligible_reps = [
                    rep
                    for rep in active_reps
                    if rep.id in configured_rep_ids and rep.id not in conflicts.excluded_rep_ids
                ]
            else:
                eligible_reps = [rep for rep in active_reps if rep.id not in conflicts.excluded_rep_ids]
            if not eligible_reps:
                no_rep_reason = (
                    "referral_source_rule_all_reps_have_matching_lead"
                    if configured_rep_ids and conflicts.excluded_rep_ids
                    else "referral_source_rule_no_available_rep"
                    if configured_rep_ids is not None
                    else "matching_lead_other_company_excluded_all_reps"
                )
                no_rep_note = (
                    "Not assigned because every configured rep already has this client under another company"
                    if configured_rep_ids and conflicts.excluded_rep_ids
                    else "Queued because no rep configured for this Referral Source is currently eligible"
                    if configured_rep_ids is not None
                    else "Not auto-assigned because matching leads in other companies are assigned to every eligible rep"
                )
                queued_count += _queue_backlog_leads(
                    [lead],
                    assignment_reason=no_rep_reason,
                    note=no_rep_note,
                    latest_events_by_lead=latest_events_by_lead,
                    lead_ids_with_queued_event=lead_ids_with_queued_event,
                    db=db,
                )
                continue

            rep_pool = tuple(rep.id for rep in eligible_reps)
            pool_key = (company_id, rep_pool)
            if pool_key not in pool_positions:
                pool_positions[pool_key] = _next_round_robin_start_index(company_id, list(rep_pool), db)
            pool_position = pool_positions[pool_key]
            rep = eligible_reps[pool_position % len(eligible_reps)]
            pool_positions[pool_key] = (pool_position + 1) % len(eligible_reps)
            dry_run_reason = DRY_RUN_BACKLOG_REASON
            if dry_run:
                latest_event = latest_events_by_lead.get(lead.id)
                if (
                    latest_event
                    and latest_event.assignment_mode == "auto"
                    and latest_event.assignment_reason == dry_run_reason
                ):
                    logger.info(
                        "Backlog lead dry-run already recorded (unchanged): lead_id=%s rep_id=%s",
                        lead.id,
                        rep.id,
                    )
                    assigned_count += 1
                    continue
            logger.info(
                "Backlog lead assigned: lead_id=%s company_id=%s rep_id=%s dry_run=%s",
                lead.id,
                lead.company_id,
                rep.id,
                dry_run,
            )
            if not dry_run:
                sync_result = _sync_assignment_to_smartmoving(lead, rep)
                if not sync_result.get("ok"):
                    failure_note = (
                        "Failed to assign lead; smartmoving sync failed "
                        f"(status={sync_result.get('status', 'n/a')} error={sync_result.get('error', 'unknown')} body={sync_result.get('body', '(empty)')})"
                    )
                    logger.warning(
                        "Backlog lead assignment failed: lead_id=%s company_id=%s rep_id=%s error=%s",
                        lead.id,
                        lead.company_id,
                        rep.id,
                        sync_result.get("error", "unknown"),
                    )
                    latest_event = latest_events_by_lead.get(lead.id)
                    if lead.id in lead_ids_with_queued_event:
                        logger.info(
                            "Backlog lead queue skipped (already queued at least once): lead_id=%s company_id=%s",
                            lead.id,
                            lead.company_id,
                        )
                        continue
                    if latest_event and latest_event.assignment_mode == "queued":
                        logger.info(
                            "Backlog lead queue skipped (already queued): lead_id=%s company_id=%s existing_reason=%s",
                            lead.id,
                            lead.company_id,
                            latest_event.assignment_reason,
                        )
                        continue
                    failed_event = AutoAssignEvent(
                        lead_id=lead.id,
                        company_id=lead.company_id,
                        assigned_to=rep.id,
                        assignment_mode="error",
                        assignment_reason="queued_backlog_round_robin",
                        note=failure_note,
                    )
                    db.add(failed_event)
                    latest_events_by_lead[lead.id] = failed_event
                    lead_ids_with_queued_event.add(lead.id)
                    queued_count += 1
                    continue
                lead.assigned_to = rep.id
                completed_assignments.append((lead, rep))
                success_note = (
                    "Assigned from queued backlog by scheduler run; "
                    f"SmartMoving sync ok (status={sync_result.get('status', 'n/a')} body={sync_result.get('body', '(empty)')})"
                )
            else:
                excluded_note = (
                    f"; excluded {len(conflicts.excluded_rep_ids)} rep(s) assigned to matching leads in other companies"
                    if conflicts.excluded_rep_ids else ""
                )
                success_note = f"DRY RUN: would assign from queued backlog{excluded_note}"
            db.add(
                AutoAssignEvent(
                    lead_id=lead.id,
                    company_id=lead.company_id,
                    assigned_to=rep.id,
                    assignment_mode="auto",
                    assignment_reason=dry_run_reason if dry_run else "queued_backlog_round_robin",
                    note=success_note,
                )
            )
            assigned_count += 1

    db.commit()

    webhook_failures = 0
    from realtime import publish_lead_assigned
    for assigned_lead, assigned_rep in completed_assignments:
        publish_lead_assigned(assigned_lead)
        webhook_result = send_assignment_webhook(assigned_lead, assigned_rep)
        if not webhook_result.get("ok"):
            webhook_failures += 1
            logger.warning(
                "Assignment Rules webhook failed after committed assignment: lead=%s rep=%s error=%s",
                assigned_lead.id,
                assigned_rep.id,
                webhook_result.get("error", "unknown"),
            )

    logger.info(
        "Backlog run finished: dry_run=%s queued_found=%s assigned=%s queued_events=%s companies_touched=%s",
        dry_run,
        len(queued_leads),
        assigned_count,
        queued_count,
        touched_companies,
    )

    return {
        "ok": True,
        "message": "Dry-run backlog simulation completed." if dry_run else "Backlog assignment run completed.",
        "dry_run": dry_run,
        "stats": {
            "queued_found": len(queued_leads),
            "assigned": assigned_count,
            "queued_events": queued_count,
            "companies_touched": touched_companies,
            "webhook_failures": webhook_failures,
            "window_start_at": active_window_start.isoformat() if active_window_start else "",
        },
    }


@router.post("/auto-assign-run")
def run_auto_assign_backlog(
    dry_run: bool = Query(default=True),
    x_api_secret: str = Header(...),
    db: Session = Depends(get_db),
):
    cfg = get_config()
    secret = cfg.get("API_SECRET", os.getenv("API_SECRET", ""))
    if not secret:
        raise HTTPException(status_code=500, detail="API secret not configured")
    if x_api_secret != secret:
        raise HTTPException(status_code=401, detail="Invalid API secret")

    return _run_backlog_core(db, dry_run=dry_run)


@router.get("/auto-assign-mode")
def get_auto_assign_mode(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    dry_run_only = _auto_assign_dry_run_only()
    mode = "dry" if dry_run_only else _get_default_run_mode(db)
    return {"mode": mode, "dry_run": mode == "dry", "dry_run_only": dry_run_only}


@router.put("/auto-assign-mode")
def set_auto_assign_mode(
    mode: str = Query(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    normalized = mode.strip().lower()
    if normalized not in {"dry", "live"}:
        raise HTTPException(status_code=400, detail="mode must be 'dry' or 'live'")
    if normalized == "live" and _auto_assign_dry_run_only():
        raise HTTPException(status_code=403, detail="Live auto assignment is disabled in this environment")
    _set_default_run_mode(normalized, db)
    return {"ok": True, "mode": normalized, "dry_run": normalized == "dry", "dry_run_only": _auto_assign_dry_run_only()}


@router.post("/auto-assign-run-ui")
def run_auto_assign_backlog_ui(
    dry_run: bool | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    if dry_run is None:
        mode = _get_default_run_mode(db)
        dry_run = mode == "dry"
    return _run_backlog_core(db, dry_run=dry_run)
