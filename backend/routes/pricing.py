"""Pricing book API backed by normalized Excel imports."""

from __future__ import annotations

from charge_errors import isolated_charge, pending_line

from pickup_areas import PickupArea, pickup_areas, pickup_summary, pickup_match_score, select_pickup_plan, set_pickup_areas

from datetime import date, datetime, timezone
import hashlib
from decimal import Decimal
import json
import math
import re

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func
from sqlalchemy.orm import Session

from auth import get_current_user, require_admin
from database import get_db
from long_distance_packing import PACKING_CARD_PREFIX, PackingCard, MaterialRate, packing_card, plan_packing_card, save_packing_card
from material_calculation import MaterialItem, calculate_materials, customer_material_quotes
from shuttle import SHUTTLE_PREFIX, ShuttleCard, shuttle_card, shuttle_option, plan_shuttle_card, save_shuttle_card
from delivery_fees import ORIGIN_FEE_PREFIX, origin_fee, origin_fee_card, DELIVERY_FEE_PREFIX, DeliveryFeeCard, delivery_fee, delivery_fee_card, save_fee_card, out_of_area_fee
from storage_pricing import STORAGE_PREFIX, StorageCard, storage_card, storage_quote, plan_storage_card, save_storage_card
from extra_stops import EXTRA_STOPS_PREFIX, ExtraStopsCard, stops_card, save_stops_card
from elevator_pricing import ELEVATOR_PREFIX, ElevatorCard, elevator_card, elevator_quote, plan_elevator_card, save_elevator_card
from long_carry_pricing import LONG_CARRY_PREFIX, LongCarryCard, long_carry_card, long_carry_quote, plan_long_carry_card, save_long_carry_card
from stairs_pricing import STAIRS_PREFIX, StairsCard, stairs_card, stairs_quote, plan_stairs_card, save_stairs_card
from models import (
    LocalPricingRoute,
    PricingPlan,
    PricingRate,
    PricingRule,
    PricingService,
    Lead,
    LeadJob,
    LeadJobCharge,
    PublicMoveAccess,
    User,
    UserCompany,
)
from uuid import uuid4
from item_materials import ItemMaterialsInput, material_setup, save_material_assignments
from item_selectors import ItemSelectorsInput, selector_setup, save_selectors, add_service_charges
from pricing_addresses import pricing_location as delivery_location
from pricing_addresses import with_job_locations, job_location
from local_pricing import local_route_matches, match_region_from_address

router = APIRouter(prefix="/api/pricing", tags=["Pricing"])


class MaterialPreview(BaseModel):
    materials: list[MaterialRate] = Field(max_length=500)
    item: MaterialItem


@router.post('/materials/preview')
def preview_materials(body: MaterialPreview, user: User = Depends(get_current_user)):
    if len({row.id for row in body.materials}) != len(body.materials):
        raise HTTPException(422, 'Material IDs must be unique')
    return calculate_materials(body.materials, body.item)


def _plan_counts_by_id(db: Session, plan_ids: list[str]) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    if not plan_ids:
        return {}, {}, {}
    rate_counts = {
        str(plan_id): int(count or 0)
        for plan_id, count in (
            db.query(PricingRate.plan_id, func.count(PricingRate.id))
            .filter(PricingRate.plan_id.in_(plan_ids))
            .group_by(PricingRate.plan_id)
            .all()
        )
    }
    rule_counts = {
        str(plan_id): int(count or 0)
        for plan_id, count in (
            db.query(PricingRule.plan_id, func.count(PricingRule.id))
            .filter(PricingRule.plan_id.in_(plan_ids))
            .group_by(PricingRule.plan_id)
            .all()
        )
    }
    service_counts = {
        str(plan_id): int(count or 0)
        for plan_id, count in (
            db.query(PricingService.plan_id, func.count(PricingService.id))
            .filter(PricingService.plan_id.in_(plan_ids))
            .group_by(PricingService.plan_id)
            .all()
        )
    }
    return rate_counts, rule_counts, service_counts




def _plan_summary_rows(plans: list[PricingPlan], db: Session) -> list[dict]:
    rows: list[dict] = []
    for plan in plans:
        rows.append({
            "id": plan.id,
            "company_id": plan.company_id or "",
            "company_name": plan.company_name,
            "name": plan.name,
            "source_file": plan.source_file,
            "source_sheet": plan.source_sheet,
            "pickup_regions": pickup_summary(pickup_areas(plan)),
            "pickup_areas": pickup_areas(plan),
            "fuel_percent": float(plan.fuel_percent) if plan.fuel_percent is not None else None,
            "admin_fee": float(plan.admin_fee) if plan.admin_fee is not None else None,
            "active": bool(plan.active),
            # A default book: new books can start as a copy of it (pricing_books).
            "is_default": bool(plan.is_default),
            "rate_count": 0,
            "rule_count": 0,
            "service_count": 0,
            "updated_at": plan.updated_at.isoformat() if plan.updated_at else "",
        })
    return rows


def _plan_matches_pickup(plan: PricingPlan, pickup_state: str, pickup_zip: str = "") -> bool:
    return bool(pickup_match_score(pickup_areas(plan), pickup_state, pickup_zip))


def _plan_destination_for_delivery(
    plan: PricingPlan,
    delivery_address: str,
    delivery_state: str,
    delivery_zip: str,
) -> str:
    options = list({row.destination for row in plan.rates if row.destination})
    if not options:
        return ""
    destination = match_region_from_address(delivery_address, options, delivery_state or "", delivery_zip or "")
    return destination


def _plan_versions(company_id, db):
    """Count and last change of the company's active plans and local routes, in one query."""
    from sqlalchemy import select
    active = (PricingPlan.company_id == company_id) & PricingPlan.active.is_(True) & PricingPlan.retired_at.is_(None)
    local = LocalPricingRoute.company_id == company_id
    row = db.execute(select(select(func.count(PricingPlan.id)).where(active).scalar_subquery(),
                            select(func.max(PricingPlan.updated_at)).where(active).scalar_subquery(),
                            select(func.count(LocalPricingRoute.id)).where(local).scalar_subquery(),
                            select(func.max(LocalPricingRoute.updated_at)).where(local).scalar_subquery())).one()
    return [row[0], row[1]], [row[2], row[3]]


def _pricing_match_key(lead, job, db):
    """Fingerprint of everything a plan match depends on; it changes when any of them changes."""
    company_id = job.company_id or lead.company_id
    if not company_id:
        return None
    from request_cache import cached
    plans, routes = cached(db, ('plan-check', company_id), lambda: _plan_versions(company_id, db))
    locations = json.loads(getattr(job, 'customer_packing_package', None) or '{}').get('pricing_locations', [])
    source = [company_id, job.pickup_zip, job.delivery_zip, getattr(lead, 'move_type', None), locations, list(plans), list(routes)]
    return hashlib.sha256(json.dumps(source, sort_keys=True, default=str).encode()).hexdigest()


def infer_job_move_type(lead, job, db, plans=None):
    """The job's move type and pricing plan, matched once and reused until what they depend on changes."""
    if plans is not None:
        return _match_job_move_type(lead, job, db, plans)
    key = _pricing_match_key(lead, job, db)
    if key and getattr(job, 'pricing_match_key', None) == key:
        plan_id = job.pricing_plan_id
        # Only the plan row, kept for the request; each of its tables loads once, when something uses it.
        from sqlalchemy.orm import lazyload
        from request_cache import cached
        plan = cached(db, ('plan', plan_id), lambda: db.get(PricingPlan, plan_id, options=[lazyload('*')])) if plan_id else None
        # An earlier version only while the job still keeps it: once its days are over (unsigned), it is matched again.
        from pricing_books import job_keeps_book
        if plan is None or plan.retired_at is None or job_keeps_book(job, plan, db):
            return job.pricing_move_type, plan
    # A job keeps the book it was priced with (signed, or within its valid days) while that book still fits it;
    # otherwise it takes the current book that fits.
    move_type, plan = _kept_book(lead, job, db) or _match_job_move_type(lead, job, db)
    if plan is not None:
        from request_cache import cached
        cached(db, ('plan', plan.id), lambda: plan)  # The rest of the request uses this plan as loaded.
    if key:
        if (plan.id if plan else None) != job.pricing_plan_id:
            job.pricing_plan_at = datetime.utcnow()  # Its valid days count from here.
        job.pricing_match_key, job.pricing_plan_id, job.pricing_move_type = key, plan.id if plan else None, move_type
        job.minimum_cuft = None  # A new match may mean a different plan minimum.
    return move_type, plan


def _kept_book(lead, job, db):
    """(move type, book) when the job keeps its book (pricing_books.job_keeps_book) and that book still fits it: the
    usual match, on that book alone, and for a long distance move a rate for the delivery. None otherwise."""
    from pricing_books import job_keeps_book
    plan = db.get(PricingPlan, job.pricing_plan_id) if job.pricing_plan_id else None
    if plan is None or not job_keeps_book(job, plan, db):
        return None
    move_type, matched = _match_job_move_type(lead, job, db, [plan])
    if matched is not plan:
        return None
    if move_type == 'Long Distance':
        delivery_address = (job.delivery_zip or '').strip()
        delivery_state, delivery_zip = delivery_location(delivery_address)
        if not _plan_destination_for_delivery(plan, delivery_address, delivery_state, delivery_zip):
            return None
    return move_type, plan


@with_job_locations
def _match_job_move_type(
    lead: Lead,
    job: LeadJob,
    db: Session,
    plans: list[PricingPlan] | None = None,
) -> tuple[str | None, PricingPlan | None]:
    pickup_address = (job.pickup_zip or "").strip()
    delivery_address = (job.delivery_zip or "").strip()
    pickup_state, pickup_zip = delivery_location(pickup_address)
    delivery_state, delivery_zip = delivery_location(delivery_address)
    company_id = job.company_id or lead.company_id
    if not company_id:
        return None, None

    if plans is None and company_id:
        # Matching reads only each plan's pickup areas and rates; its other tables load when something uses them.
        from sqlalchemy.orm import lazyload, selectinload
        plans = (
            db.query(PricingPlan)
            .options(lazyload('*'), selectinload(PricingPlan.pickup_rows), selectinload(PricingPlan.rates))
            # Current books only: an earlier version prices only the jobs that keep it (_kept_book).
            .filter(PricingPlan.company_id == company_id, PricingPlan.active.is_(True), PricingPlan.retired_at.is_(None))
            .order_by(PricingPlan.sort_order, PricingPlan.name)
            .all()
        )
    plans = [plan for plan in (plans or []) if plan.company_id == company_id]
    # Prefer exact ZIP coverage over statewide coverage; retain book order for ties.
    matched_plan = select_pickup_plan(plans, pickup_state, pickup_zip)

    routes = (
        db.query(LocalPricingRoute)
        .filter(LocalPricingRoute.company_id == company_id)
        .order_by(LocalPricingRoute.sort_order, LocalPricingRoute.created_at)
        .all()
    )
    for route in routes:
        if local_route_matches((pickup_state, pickup_zip), (delivery_state, delivery_zip), route.pickup, route.delivery):
            return "Local", matched_plan

    if pickup_state and delivery_state:
        supported = [plan for plan in plans if _plan_destination_for_delivery(plan, delivery_address, delivery_state, delivery_zip)]
        matched_plan = select_pickup_plan(supported, pickup_state, pickup_zip) or matched_plan
        return "Long Distance", matched_plan
    return (getattr(lead, "move_type", None) or "").strip() or None, matched_plan


def _accessible_query(db: Session, user: User):
    query = db.query(PricingPlan)
    if user.role == "admin":
        return query
    company_ids = [
        row[0]
        for row in db.query(UserCompany.company_id)
        .filter(UserCompany.user_id == user.id)
        .all()
    ]
    return query.filter(PricingPlan.company_id.in_(company_ids))


def _plan_or_404(db: Session, user: User, plan_id: str) -> PricingPlan:
    plan = _accessible_query(db, user).filter(PricingPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="Pricing plan not found")
    return plan


def _plan_to_edit(db: Session, user: User, plan_id: str, response: Response | None = None) -> PricingPlan:
    """The book a save goes into (pricing_books.book_to_edit): its current version, or a new version when jobs keep
    the current one. The response names it (X-Pricing-Book-Id), and the Pricing page follows it."""
    from pricing_books import book_to_edit
    return book_to_edit(db, _plan_or_404(db, user, plan_id), response)


class RuleInput(BaseModel):
    id: str | None = Field(default=None, max_length=100)
    category: str = "general"
    title: str = "Pricing rule"
    description: str

    @field_validator('description')
    @classmethod
    def validate_discount(cls, value, info):
        category = info.data.get('category', '')
        if category.startswith('discount_'):
            if category not in {'discount_amount', 'discount_percent', 'discount_rate'}:
                raise ValueError('Unknown discount type')
            if not info.data.get('title', '').strip():
                raise ValueError('Enter a discount name')
            amount = float(value)
            if not math.isfinite(amount) or amount < 0:
                raise ValueError('Discount must be a nonnegative number')
            if category == 'discount_percent' and amount > 100:
                raise ValueError('Discount percentage cannot exceed 100')
        return value


class RateInput(BaseModel):
    id: str | None = Field(default=None, max_length=100)
    destination: str
    destination_group: str = ""
    minimum_price: float | None = None
    minimum_text: str = ""
    band_label: str
    cubic_feet_min: int | None = None
    cubic_feet_max: int | None = None
    rate: float | None = None
    rate_text: str = ""


class ServiceInput(BaseModel):
    id: str | None = Field(default=None, max_length=100)
    name: str
    rate_text: str = ""
    comments: str = ""

    @field_validator('comments')
    @classmethod
    def validate_packing_card(cls, value):
        if value.startswith(PACKING_CARD_PREFIX):
            PackingCard.model_validate_json(value[len(PACKING_CARD_PREFIX):])
        if value.startswith(SHUTTLE_PREFIX):
            ShuttleCard.model_validate_json(value[len(SHUTTLE_PREFIX):])
        if value.startswith(ORIGIN_FEE_PREFIX):
            DeliveryFeeCard.model_validate_json(value[len(ORIGIN_FEE_PREFIX):])
        if value.startswith(DELIVERY_FEE_PREFIX):
            DeliveryFeeCard.model_validate_json(value[len(DELIVERY_FEE_PREFIX):])
        if value.startswith(STORAGE_PREFIX):
            StorageCard.model_validate_json(value[len(STORAGE_PREFIX):])
        if value.startswith(EXTRA_STOPS_PREFIX):
            ExtraStopsCard.model_validate_json(value[len(EXTRA_STOPS_PREFIX):])
        if value.startswith(ELEVATOR_PREFIX):
            ElevatorCard.model_validate_json(value[len(ELEVATOR_PREFIX):])
        if value.startswith(LONG_CARRY_PREFIX):
            LongCarryCard.model_validate_json(value[len(LONG_CARRY_PREFIX):])
        if value.startswith(STAIRS_PREFIX):
            StairsCard.model_validate_json(value[len(STAIRS_PREFIX):])
        return value


class PlanUpdate(BaseModel):
    name: str
    price_valid_days: int = Field(ge=1, le=3650)
    pickup_regions: str = ""
    pickup_areas: list[PickupArea] | None = Field(default=None, max_length=51)
    fuel_percent: float | None = Field(default=None, ge=0, le=100)
    admin_fee: float | None = Field(default=None, ge=0)
    active: bool = True
    rules: list[RuleInput]
    rates: list[RateInput]
    services: list[ServiceInput]


class CalculationInput(BaseModel):
    source_job_id: str | None = Field(default=None, max_length=100)
    destination: str
    pickup_address: str = ""
    delivery_address: str = ''
    shuttle_access: bool | None = None
    available_date: str = ''
    pickup_elevator: bool | None = Field(default=None, strict=True)
    delivery_elevator: bool | None = Field(default=None, strict=True)
    pickup_carry_feet: int | None = Field(default=None, ge=0, le=100000, strict=True)
    delivery_carry_feet: int | None = Field(default=None, ge=0, le=100000, strict=True)
    pickup_flights: int | None = Field(default=None, ge=0, le=1000, strict=True)
    delivery_flights: int | None = Field(default=None, ge=0, le=1000, strict=True)
    cubic_feet: int = Field(ge=0)
    move_date: str = ""
    bulky_items: list[str] = Field(default_factory=list)
    selected_charges: dict[str, bool] = Field(default_factory=dict)
    quantities: dict[str, float] = Field(default_factory=dict)
    manual_amounts: dict[str, float] = Field(default_factory=dict)

    @field_validator("cubic_feet", mode="before")
    @classmethod
    def round_up_cubic_feet(cls, value: object) -> int:
        if value is None or value == "":
            return 0
        parsed = float(value)
        if parsed < 0:
            return parsed
        return math.ceil(parsed)


def _rounded_cubic_feet(value: float | int | Decimal | None) -> int:
    if value is None:
        return 0
    return max(0, math.ceil(float(value)))


def _number(value: str) -> Decimal | None:
    match = re.search(r"\$?\s*(\d+(?:\.\d+)?)", value.replace(",", ""))
    return Decimal(match.group(1)) if match else None


def _parsed_move_date(value: str) -> date | None:
    try:
        return date.fromisoformat((value or "").strip()[:10])
    except ValueError:
        return None


from bulky_items import BULKY_ITEM_MARKER, BULKY_ITEM_PREFIX, is_bulky_row, item_prices, save_bulky_items


def _normalize_item_name(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def _box_base_name(value: str) -> str:
    return re.sub(r'\s*\((?:cp|pbo)\)\s*$', '', str(value or ''), flags=re.IGNORECASE).strip()


def _is_bulky_service(service: PricingService) -> bool:
    return is_bulky_row(service)


def _bulky_item_prices(item) -> dict[str, str]:
    return item_prices(item)


def _service_charge(service: PricingService) -> dict:
    combined = f"{service.rate_text} {service.comments}".strip()
    lower = combined.lower()
    service_context = f"{service.name} {combined}".lower()
    calc_type = "manual"
    rate = 0.0
    quantity_label = ""
    free_months = 0
    if re.fullmatch(r"\s*free\s*", service.rate_text, re.IGNORECASE):
        calc_type = "fixed"
    elif re.search(r"/\s*(?:cf|cu-?ft)", lower):
        parsed = _number(combined)
        if parsed is not None:
            is_monthly = bool(re.search(r"\b(?:months?|mnths?)\b", service_context))
            calc_type = "per_cf_month" if is_monthly else "per_cf"
            rate = float(parsed)
            quantity_label = "Months" if calc_type == "per_cf_month" else ""
            if is_monthly and re.search(r"\b(?:1st|first)\s+month\s+free\b", service_context):
                free_months = 1
    elif re.fullmatch(r"\s*\$?\s*\d+(?:\.\d+)?\s*", service.rate_text):
        calc_type = "fixed"
        rate = float(_number(service.rate_text) or 0)
    minimum_amount = re.search(r"minimum\s*\$?\s*(\d+(?:\.\d+)?)", service.comments, re.IGNORECASE)
    minimum_cubic_feet = re.search(r"min(?:imum)?\s*(\d+(?:\.\d+)?)\s*(?:cf|cu-?ft)", service.comments, re.IGNORECASE)
    return {
        "id": f"service:{service.id}",
        "name": service.name,
        "description": " · ".join(value for value in (service.rate_text, service.comments) if value),
        "calculation_type": calc_type,
        "rate": rate,
        "default_selected": "all jobs" in service.name.lower(),
        "automatic": False,
        "applies": True,
        "quantity_label": quantity_label,
        "free_months": free_months,
        "minimum_amount": float(minimum_amount.group(1)) if minimum_amount else 0,
        "minimum_cubic_feet": float(minimum_cubic_feet.group(1)) if minimum_cubic_feet else 0,
    }


def _packing_service_charges(
    services: list[PricingService],
    cubic_feet: int,
    quantities: dict[str, float],
) -> list[dict]:
    """Collapse imported rate tiers into simple job-level packing and storage choices."""
    packing_groups: dict[str, list[PricingService]] = {"full": [], "partial": []}
    remaining: list[PricingService] = []
    card = packing_card(services)
    storage_config = storage_card(services)
    extra_stops_config = stops_card(services)
    elevator_config = elevator_card(services)
    carry_config = long_carry_card(services)
    stairs_config = stairs_card(services)
    for service in services:
        if service.comments.startswith((PACKING_CARD_PREFIX, SHUTTLE_PREFIX, ORIGIN_FEE_PREFIX, DELIVERY_FEE_PREFIX, STORAGE_PREFIX, STAIRS_PREFIX, LONG_CARRY_PREFIX, ELEVATOR_PREFIX, EXTRA_STOPS_PREFIX)):
            continue
        if extra_stops_config and re.search(r'\b(extra|additional)\b.*\bstops?\b', service.name, re.IGNORECASE):
            continue
        if elevator_config and re.search(r'\belevators?\b', service.name, re.IGNORECASE):
            continue
        if carry_config and re.search(r'\blong[ -]+carry\b', service.name, re.IGNORECASE):
            continue
        if stairs_config and re.search(r'\bstairs?\b|\bstaircases?\b|\bflights?\s+of\s+stairs\b', service.name, re.IGNORECASE):
            continue
        if storage_config and re.match(r'\s*(?:long\s+term\s+)?storage\b', service.name, re.IGNORECASE):
            continue
        if card:
            category = re.match(r"\s*(full\s+packing|partial\s+packing|unpacking)\b", service.name, re.IGNORECASE)
            if category:
                key = category.group(1).lower().split()[0]
                if getattr(card, key) is not None:
                    continue
        if _is_bulky_service(service):
            continue
        match = re.match(r"\s*(full|partial)\s+packing\b", service.name, re.IGNORECASE)
        if match and re.search(r"(?:up\s+to|\d+\s*-\s*\d+|&\s*up)", service.name, re.IGNORECASE):
            packing_groups[match.group(1).lower()].append(service)
        else:
            remaining.append(service)

    storage_services = [
        service for service in remaining
        if re.match(r"\s*(?:long\s+term\s+)?storage\b", service.name, re.IGNORECASE)
    ]
    if len(storage_services) > 1:
        remaining = [service for service in remaining if service not in storage_services]

    charges = [_service_charge(service) for service in remaining]
    if card:
        for key, label in (('full', 'Full packing'), ('partial', 'Partial packing'), ('unpacking', 'Unpacking')):
            rate = getattr(card, key)
            if rate is not None:
                charges.append({
                    'id': f'packing:{key}', 'name': label,
                    'description': f'${rate:g} / CF' + (' - Required-box items and materials included; excludes boxes of personal belongings' if key == 'partial' else ''),
                    'calculation_type': 'per_cf', 'rate': float(rate),
                    'default_selected': False, 'automatic': False, 'applies': True, 'quantity_label': '',
                })
    for packing_type, tiers in packing_groups.items():
        if not tiers:
            continue

        def tier_rank(service: PricingService) -> int:
            name = service.name.lower()
            if "up to" in name:
                return 0
            if re.search(r"\d+\s*-\s*\d+", name):
                return 1
            return 2

        desired_rank = 0 if cubic_feet <= 500 else 1 if cubic_feet <= 1000 else 2
        selected_tier = next(
            (service for service in tiers if tier_rank(service) == desired_rank),
            sorted(tiers, key=lambda service: abs(tier_rank(service) - desired_rank))[0],
        )
        charge = _service_charge(selected_tier)
        charge.update({
            "id": f"packing:{packing_type}",
            "name": f"{packing_type.title()} packing",
            "description": (
                f"{selected_tier.name} · {selected_tier.rate_text}"
                + (f" · {selected_tier.comments}" if selected_tier.comments else "")
            ),
            "quantity_label": "",
        })
        charges.append(charge)

    if len(storage_services) > 1:
        months = max(1, quantities.get("storage", 1))
        regular = next(
            (service for service in storage_services if not re.match(r"\s*long\s+term\b", service.name, re.IGNORECASE)),
            storage_services[0],
        )
        long_term_tiers: list[tuple[int, PricingService]] = []
        for service in storage_services:
            threshold = re.search(r"(\d+)\s*(?:months?|mnths?)", service.name, re.IGNORECASE)
            if threshold:
                long_term_tiers.append((int(threshold.group(1)), service))
        eligible = [tier for tier in long_term_tiers if months >= tier[0]]
        selected_storage = max(eligible, key=lambda tier: tier[0])[1] if eligible else regular
        charge = _service_charge(selected_storage)
        regular_charge = _service_charge(regular)
        charge.update({
            "id": "storage",
            "name": "Storage",
            "description": (
                f"{selected_storage.name} · {selected_storage.rate_text}"
                + (f" · {selected_storage.comments}" if selected_storage.comments else "")
            ),
            "calculation_type": "per_cf_month",
            "quantity_label": "Months",
            "free_months": regular_charge.get("free_months", 0),
            "minimum_amount": max(charge.get("minimum_amount", 0), regular_charge.get("minimum_amount", 0)),
            "minimum_cubic_feet": max(charge.get("minimum_cubic_feet", 0), regular_charge.get("minimum_cubic_feet", 0)),
        })
        charges.append(charge)
    return charges


def _bulky_item_charges(services: list[PricingService], item_names: list[str], rate_multiplier: float = 1.0) -> list[dict]:
    matched_counts: dict[str, int] = {}
    for name in item_names:
        normalized = _normalize_item_name(name)
        if normalized:
            matched_counts[normalized] = matched_counts.get(normalized, 0) + 1
    if not matched_counts:
        return []
    charges: list[dict] = []
    for service in services:
        matched_count = matched_counts.get(_normalize_item_name(service.name), 0)
        if matched_count <= 0:
            continue
        prices = _bulky_item_prices(service)
        for key, label, default_selected, required in (
            ("handling", "Handling", True, True),
            ("packing", "Packing", False, False),
            ("crating", "Crating", False, False),
        ):
            parsed = _number(prices.get(key, ""))
            if parsed is None:
                continue
            charges.append({
                "id": f"bulky:{service.id}:{key}",
                "name": f"{service.name} {label}",
                "description": f"Qty: {matched_count:g}" if matched_count > 1 else "",
                "calculation_type": "fixed",
                "rate": float(parsed * matched_count) * rate_multiplier,
                "default_selected": default_selected,
                "automatic": required,
                "required": required,
                "applies": True,
                "quantity_label": "",
            })
    return charges


def _material_item_names(materials: list[dict], db=None) -> list[str]:
    if db is not None:
        from catalog_names import resolve_catalog_names
        materials = resolve_catalog_names(materials, db)
    names: list[str] = []
    for item in materials:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        try:
            quantity = max(1, int(float(item.get("quantity") or 1)))
        except (TypeError, ValueError):
            quantity = 1
        names.extend(str(item["name"]) for _ in range(quantity))
    return names


def _job_spark_inventory_items(job_id: str, db: Session) -> list[dict]:
    """What ships, from the inventory table, while a report is current (a list not yet priced has none)."""
    from models import LeadJob, LeadLiveSwitch
    from inventory_edits import active_report, shipping_rows
    from box_packing import movers_pack_count
    if not job_id:
        return []
    job = db.get(LeadJob, job_id)
    report = db.get(LeadLiveSwitch, job.lead_id) if job else None
    if not report or not active_report(json.loads(report.details or '{}')):
        return []
    return [{'inventory_row_id': row['inventory_row_id'], 'item_id': row['item_id'], 'catalog_item_id': row['catalog_item_id'], 'name_override': row['name_override'],
             'unit_cuft': row['unit_cuft'], 'name': row['name'], 'quantity': row['amount'], 'room': row['room'] or '',
             'cuft': row['cuft'], 'mover_pack_count': movers_pack_count(row)}
            for row in shipping_rows(job_id, db)]


def _rule_charges(rule: PricingRule) -> list[dict]:
    text = rule.description
    lower = text.lower()
    charges: list[dict] = []
    all_jobs = re.search(
        r"destination\s*&\s*origin\s*\(all jobs\)\s*\$?\s*(\d+(?:\.\d+)?)",
        text,
        re.IGNORECASE,
    )
    if all_jobs:
        charges.append({
            "id": f"rule:{rule.id}:all-jobs",
            "name": "DESTINATION & ORIGIN (All Jobs)",
            "description": text,
            "calculation_type": "fixed",
            "rate": float(all_jobs.group(1)),
            "default_selected": True,
            "automatic": False,
            "applies": True,
            "quantity_label": "",
        })
    adjustment_pattern = re.compile(
        r"(add|take off|reduce).*?\$?(\d+(?:\.\d+)?)\s*(?:/|per\s+)(cf|mile)",
        re.IGNORECASE,
    )
    seasonal_text = ("after" in lower or "move dates of" in lower) and (
        "sep" in lower or "oct" in lower
    )
    for index, match in enumerate(adjustment_pattern.finditer(text)):
        if seasonal_text and match.group(1).lower() == "reduce":
            continue
        rate = float(match.group(2)) * (-1 if match.group(1).lower() != "add" else 1)
        unit = match.group(3).lower()
        charges.append({
            "id": f"rule:{rule.id}:adjustment:{index}",
            "name": "Cubic-foot adjustment" if unit == "cf" else "Mileage adjustment",
            "description": text,
            "calculation_type": "per_cf" if unit == "cf" else "per_unit",
            "rate": rate,
            "default_selected": False,
            "automatic": False,
            "applies": True,
            "quantity_label": "" if unit == "cf" else "Extra miles",
        })
    origin_fee = re.search(
        r"(?:add\s+(?:a\s+)?)\$?(\d+(?:\.\d+)?)\s+origin fee",
        text,
        re.IGNORECASE,
    )
    if origin_fee:
        charges.append({
            "id": f"rule:{rule.id}:origin",
            "name": "Origin fee",
            "description": text,
            "calculation_type": "fixed",
            "rate": float(origin_fee.group(1)),
            "default_selected": "all jobs" in lower,
            "automatic": False,
            "applies": True,
            "quantity_label": "",
        })
    if ("ask" in lower or "not included" in lower) and not charges:
        charges.append({
            "id": f"rule:{rule.id}:manual",
            "name": rule.title or "Manual pricing rule",
            "description": text,
            "calculation_type": "manual",
            "rate": 0.0,
            "default_selected": False,
            "automatic": False,
            "applies": True,
            "quantity_label": "Amount",
        })
    return charges


def _charge_amount(charge: dict, cubic_feet: int, quantity: float, manual: float) -> Decimal:
    rate = Decimal(str(charge["rate"]))
    kind = charge["calculation_type"]
    billable_cubic_feet = max(
        Decimal(cubic_feet),
        Decimal(str(charge.get("minimum_cubic_feet", 0))),
    )
    minimum_amount = Decimal(str(charge.get("minimum_amount", 0)))
    if kind == "fixed":
        return rate
    if kind == "per_cf":
        return max(rate * billable_cubic_feet, minimum_amount)
    if kind == "per_cf_month":
        months = max(Decimal(0), Decimal(str(quantity)))
        billable_months = max(
            Decimal(0),
            months - Decimal(str(charge.get("free_months", 0))),
        )
        return max(rate * billable_cubic_feet * billable_months, minimum_amount if billable_months else Decimal(0))
    if kind == "per_unit":
        return rate * Decimal(str(quantity or 0))
    return Decimal(str(manual or 0))


@router.get("")
def list_pricing_plans(
    company_id: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # Current books only: earlier versions open only by their id (a job's book).
    query = _accessible_query(db, user).filter(PricingPlan.retired_at.is_(None))
    if company_id:
        query = query.filter(PricingPlan.company_id == company_id)
    plans = (
        query
        # The default books first, then the companies' books.
        .order_by(PricingPlan.is_default.desc(), PricingPlan.company_name, PricingPlan.sort_order, PricingPlan.name)
        .all()
    )
    return _plan_summary_rows(plans, db)


@router.get("/context")
def get_job_pricing_context(
    lead_id: str,
    job_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from routes.leads import _get_job_or_404
    job = _get_job_or_404(lead_id, job_id, user, db)
    lead = db.get(Lead, job.lead_id)
    all_plans = (
        _accessible_query(db, user)
        .filter(PricingPlan.active.is_(True), PricingPlan.retired_at.is_(None))
        .order_by(PricingPlan.company_name, PricingPlan.sort_order, PricingPlan.name)
        .all()
    )
    company_plans = [plan for plan in all_plans if plan.company_id == job.company_id]
    pickup_state, pickup_zip_code = job_location(lead, job, db, job.pickup_zip)
    delivery_state, delivery_zip_code = job_location(lead, job, db, job.delivery_zip)

    # The job's own book: the one it keeps (signed, or within its valid days, an earlier version included) while it
    # still fits, else the current match.
    inferred_move_type, recommended = infer_job_move_type(lead, job, db)
    selected_plan = recommended or (company_plans[0] if company_plans else (all_plans[0] if all_plans else None))
    if not pickup_state:
        serviceability = "unknown_pickup"
    elif recommended is None:
        serviceability = "unsupported_pickup"
    else:
        serviceability = "supported"

    job_dict = job.to_dict()
    spark_items = _job_spark_inventory_items(job.id, db)
    if spark_items:
        existing_mat = job_dict.get("estimated_materials") or []
        job_dict["estimated_materials"] = existing_mat + spark_items

    return {
        "lead": {
            "id": lead.id,
            "full_name": lead.full_name,
            "volume": float(lead.volume) if lead.volume is not None else None,
            "weight": float(lead.weight) if lead.weight is not None else None,
        },
        "job": {
            **job_dict,
            "pickup_state": pickup_state,
            "pickup_zip_code": pickup_zip_code,
            "delivery_state": delivery_state,
            "delivery_zip_code": delivery_zip_code,
        },
        "plans": _plan_summary_rows(all_plans, db),
        "shuttle": customer_shuttle(lead, job, db, recommended, inferred_move_type) if recommended else None,
        "storage": customer_storage(lead, job, db, recommended, inferred_move_type) if recommended else None,
        "elevator": customer_elevator(lead, job, db, recommended, inferred_move_type) if recommended else None,
        "long_carry": customer_long_carry(lead, job, db, recommended, inferred_move_type) if recommended else None,
        "stairs": customer_stairs(lead, job, db, recommended, inferred_move_type) if recommended else None,
        "recommended_plan_id": selected_plan.id if selected_plan else "",
        "destination_by_plan": {plan.id: _plan_destination_for_delivery(plan, job.delivery_zip or '', delivery_state, delivery_zip_code) for plan in all_plans},
        "serviceability": serviceability,
        "move_type": inferred_move_type,
    }


def _transportation_price(plan, destination, cubic_feet):
    normalized = destination.strip().lower()
    rates = [row for row in plan.rates if row.destination.strip().lower() == normalized]
    matched = next((row for row in rates
                    if (row.cubic_feet_min is None or cubic_feet >= row.cubic_feet_min)
                    and (row.cubic_feet_max is None or cubic_feet <= row.cubic_feet_max)), None)
    below_first_band = False
    if matched is None and rates:
        first = min(rates, key=lambda row: row.cubic_feet_min or 0)
        if (first.cubic_feet_min is not None and cubic_feet < first.cubic_feet_min
                and first.minimum_price is not None):
            matched = first
            below_first_band = True
    transport = Decimal(cubic_feet) * matched.rate if matched and matched.rate is not None else None
    minimum = matched.minimum_price if matched else None
    if below_first_band:
        base = minimum
    elif transport is not None and minimum is not None:
        base = max(transport, minimum)
    else:
        base = transport if transport is not None else minimum
    return matched, transport, minimum, base


def _service_billable_volume(plan, destination, cubic_feet):
    """Use the destination's first stored transportation band as the volume floor."""
    rates = [row for row in plan.rates
             if row.destination.strip().lower() == destination.strip().lower()]
    minimum = min((row.cubic_feet_min or 0 for row in rates), default=0)
    return max(cubic_feet, minimum)


def customer_minimum_volume(lead, job, db):
    """Destination-specific volume floor, independent of packing availability."""
    move_type, plan = infer_job_move_type(lead, job, db)
    if not plan or not move_type or move_type.lower() == 'local':
        return None
    if getattr(job, 'minimum_cuft', None) is not None:
        return float(job.minimum_cuft)
    state, zip_code = delivery_location(job.delivery_zip or '')
    destination = _plan_destination_for_delivery(plan, job.delivery_zip or '', state or '', zip_code or '')
    minimum = float(_service_billable_volume(plan, destination, 0))
    job.minimum_cuft = int(minimum)
    return minimum


def compute_plan_calculation(plan: PricingPlan, body: CalculationInput, customer_price: bool = False) -> dict:
    cubic_feet = _rounded_cubic_feet(body.cubic_feet)
    failures = []
    try:
        matched, transport, minimum, base = _transportation_price(plan, body.destination, cubic_feet)
        if base is None:
            raise ValueError('No transportation rate is configured for this route.')
    except Exception as error:
        matched = transport = minimum = None
        base = Decimal(0)
        failures.append(pending_line('transportation', 'Transportation charge', error))
    service_volume = _service_billable_volume(plan, body.destination, cubic_feet)

    charges: list[dict] = []
    if plan.fuel_percent is not None:
        charges.append({
            "id": "fuel",
            "name": "Fuel surcharge",
            "description": f"{float(plan.fuel_percent):g}% fuel surcharge",
            "calculation_type": "percent",
            "rate": float(plan.fuel_percent),
            "default_selected": True,
            "automatic": False,
            "applies": True,
            "quantity_label": "",
        })
    if plan.admin_fee is not None:
        charges.append({
            "id": "admin_fee",
            "name": "Origin destination & administration Fee",
            "description": f"${float(plan.admin_fee):,.2f} per job",
            "calculation_type": "fixed",
            "rate": float(plan.admin_fee),
            "default_selected": True,
            "automatic": False,
            "applies": True,
            "quantity_label": "",
            "free_months": 0,
            "minimum_amount": 0,
            "minimum_cubic_feet": 0,
        })
    def collect(key, name, calculate):
        try:
            charges.extend(calculate())
        except Exception as error:
            failures.append(pending_line(key, name, error))
    for service in plan.services:
        collect(f'packing:{service.id}', service.name, lambda service=service: _packing_service_charges([service], service_volume, body.quantities))
    for item in plan.bulky_items:
        collect(f'bulky:{item.id}', item.name, lambda item=item: _bulky_item_charges([item], body.bulky_items))
    # Customer prices never use the plan's additional services & adjustments rules.
    for rule in [] if customer_price else plan.rules:
        if rule.category.startswith('discount_'):
            continue
        # The plan's administration fee replaces the "All Jobs" charge a rule's text may describe.
        collect(f'rule:{rule.id}', getattr(rule, 'name', None) or 'Pricing rule', lambda rule=rule: [
            charge for charge in _rule_charges(rule)
            if plan.admin_fee is None or not charge['id'].endswith(':all-jobs')])

    deduped: list[dict] = []
    seen = set()
    for charge in charges:
        identity = charge["name"]
        if identity.lower() in {"pricing rule", "exception", "manual pricing rule"}:
            identity = charge["description"]
        key = re.sub(r"[^a-z0-9]+", " ", identity.lower()).strip()
        if key in seen:
            continue
        seen.add(key)
        deduped.append(charge)

    total = base or Decimal(0)
    calculated = []
    for charge in deduped:
        quantity = body.quantities.get(charge["id"], 1)
        selected = body.selected_charges.get(
            charge["id"],
            bool(charge["default_selected"] and charge["applies"]),
        )
        if charge.get("required"):
            selected = True
        if charge["automatic"] and not charge["applies"]:
            selected = False
        try:
            if charge["calculation_type"] == "percent":
                if any(line['id'] == 'transportation' for line in failures):
                    raise ValueError('Waiting for the transportation charge to calculate.')
                amount = (base or Decimal(0)) * Decimal(str(charge["rate"])) / Decimal(100)
            else:
                amount = _charge_amount(
                    charge,
                    service_volume,
                    quantity,
                    body.manual_amounts.get(charge["id"], 0),
                )
        except Exception as error:
            if selected:
                calculated.append(pending_line(charge['id'], charge['name'], error))
            continue
        if selected:
            total += amount
        description = charge["description"]
        breakdown = []
        if charge["calculation_type"] == "per_cf_month":
            months = max(0, quantity)
            billable_months = max(0, months - charge.get("free_months", 0))
            free_months = min(months, charge.get("free_months", 0))
            description = f"${charge['rate']:g} / CF"
            if free_months:
                breakdown.append({
                    "label": f"Storage · {free_months:g} free month{'s' if free_months != 1 else ''}",
                    "amount": 0,
                })
            if billable_months:
                breakdown.append({
                    "label": f"Storage · {billable_months:g} billable month{'s' if billable_months != 1 else ''}",
                    "amount": float(amount),
                })
        calculated.append({
            **charge,
            "description": description,
            "breakdown": breakdown,
            "selected": selected,
            "amount": float(amount),
        })

    try:
        config = plan_elevator_card(plan)
        elevator = elevator_quote(config, {}, {}, cubic_feet)
        if elevator:
            saved = {row['location']: {'revision': row['revision'], 'uses_elevator': getattr(body, row['location'] + '_elevator')} for row in elevator['locations']}
            elevator = elevator_quote(config, {}, saved, cubic_feet)
            for row in elevator['locations']:
                if row['uses_elevator'] is None:
                    continue
                calculated.append({'id': f"elevator:{row['location']}", 'name': row['location'].title() + ' elevator',
                                   'description': row['description'], 'calculation_type': 'fixed', 'rate': row['total'],
                                   'default_selected': True, 'automatic': True, 'applies': True, 'required': True,
                                   'quantity_label': '', 'selected': True, 'amount': row['total'],
                                   'subtotal': row['subtotal'], 'discount_amount': row['discount_amount'], 'discount_percent': row['discount_percent']})
                total += Decimal(str(row['total']))
    except Exception as error:
        failures.append(pending_line('elevator', 'Elevator', error))
    try:
        config = plan_long_carry_card(plan)
        long_carry = long_carry_quote(config, {}, {}, cubic_feet, _service_billable_volume(plan, body.destination, 0))
        if long_carry:
            saved = {row['location']: {'revision': row['revision'], 'distance_feet': getattr(body, row['location'] + '_carry_feet')} for row in long_carry['locations']}
            long_carry = long_carry_quote(config, {}, saved, cubic_feet, _service_billable_volume(plan, body.destination, 0))
            for row in long_carry['locations']:
                if row['distance_feet'] is None:
                    continue
                calculated.append({'id': f"long_carry:{row['location']}", 'name': row['location'].title() + ' long carry',
                                   'description': row['description'], 'calculation_type': 'fixed', 'rate': row['total'],
                                   'default_selected': True, 'automatic': True, 'applies': True, 'required': True,
                                   'quantity_label': '', 'selected': True, 'amount': row['total'],
                                   'subtotal': row['subtotal'], 'discount_amount': row['discount_amount'], 'discount_percent': row['discount_percent']})
                total += Decimal(str(row['total']))
    except Exception as error:
        failures.append(pending_line('long-carry', 'Long carry', error))
    try:
        config = plan_stairs_card(plan)
        stairs = stairs_quote(config, {}, {}, cubic_feet, _service_billable_volume(plan, body.destination, 0))
        if stairs:
            saved = {row['location']: {'revision': row['revision'], 'flights': getattr(body, row['location'] + '_flights')} for row in stairs['locations']}
            stairs = stairs_quote(config, {}, saved, cubic_feet, _service_billable_volume(plan, body.destination, 0))
            for row in stairs['locations']:
                if row['flights'] is None:
                    continue
                calculated.append({'id': f"stairs:{row['location']}", 'name': row['location'].title() + ' stairs',
                                   'description': row['description'], 'calculation_type': 'fixed', 'rate': row['total'],
                                   'default_selected': True, 'automatic': True, 'applies': True, 'required': True,
                                   'quantity_label': '', 'selected': True, 'amount': row['total'],
                                   'subtotal': row['subtotal'], 'discount_amount': row['discount_amount'], 'discount_percent': row['discount_percent']})
                total += Decimal(str(row['total']))
    except Exception as error:
        failures.append(pending_line('stairs', 'Stairs', error))
    try:
        storage = storage_quote(plan_storage_card(plan), _parsed_move_date(body.move_date), body.available_date,
                                cubic_feet, _service_billable_volume(plan, body.destination, 0))
        if storage and storage['valid']:
            calculated.append({'id': 'storage-periods', 'name': 'Storage', 'description': storage['description'],
                               'calculation_type': 'fixed', 'rate': storage['total'], 'default_selected': True,
                               'automatic': True, 'applies': True, 'required': True, 'quantity_label': '',
                               'selected': True, 'amount': storage['total']})
            total += Decimal(str(storage['total']))
    except Exception as error:
        failures.append(pending_line('storage', 'Storage', error))
    try:
        if body.pickup_address:
            fee = origin_fee(plan, body.pickup_address)
            if fee:
                calculated.append({'id': 'origin-mileage', 'name': 'Origin fees',
                                   'description': fee['description'], 'calculation_type': 'fixed',
                                   'rate': float(fee['amount']), 'default_selected': True, 'automatic': True,
                                   'applies': True, 'required': True, 'quantity_label': '', 'selected': True,
                                   'amount': float(fee['amount'])})
                total += fee['amount']
    except Exception as error:
        failures.append(pending_line('origin-fees', 'Origin fees', error))
    try:
        if body.delivery_address:
            fee = delivery_fee(plan, body.delivery_address)
            if fee:
                calculated.append({'id': 'delivery-mileage', 'name': 'Destination fees',
                                   'description': fee['description'], 'calculation_type': 'fixed',
                                   'rate': float(fee['amount']), 'default_selected': True, 'automatic': True,
                                   'applies': True, 'required': True, 'quantity_label': '', 'selected': True,
                                   'amount': float(fee['amount'])})
                total += fee['amount']
            state, zip_code = delivery_location(body.delivery_address)
            card = plan_shuttle_card(plan)
            option = shuttle_option(card, body.delivery_address, state, zip_code, cubic_feet,
                                    _service_billable_volume(plan, body.destination, 0), {})
            if option and (option['automatic'] or body.shuttle_access is False):
                calculated.append({'id': 'delivery-shuttle', 'name': 'Delivery shuttle',
                                   'description': f"{option['cubic_feet']} cu ft at ${option['rate']:g} / cu ft",
                                   'calculation_type': 'fixed', 'rate': option['total'],
                                   'default_selected': True, 'automatic': True, 'applies': True,
                                   'required': True, 'quantity_label': '', 'selected': True, 'amount': option['total']})
                total += Decimal(str(option['total']))
    except Exception as error:
        failures.append(pending_line('destination-services', 'Destination services', error))
    return {
        "match": matched.to_dict() if matched else None,
        "transport": float(transport) if transport is not None else None,
        "minimum": float(minimum) if minimum is not None else None,
        "minimum_applied": bool(
            transport is not None and minimum is not None and minimum > transport
        ),
        "base_price": float(base) if base is not None else None,
        "charges": calculated + failures,
        "incomplete": bool(failures or any(row.get("pending") for row in calculated)),
        "total": float(total),
        "warning": "" if matched and matched.rate is not None else "No numeric transportation rate matched. Select another destination or enter manual pricing.",
    }


def customer_packing_options(lead, job, db, plan=None, move_type=None):
    if plan is None:
        move_type, plan = infer_job_move_type(lead, job, db)
    if not plan or not move_type:
        return []
    names = (_material_item_names(job._estimated_materials_data(), db)
             + _material_item_names(_job_spark_inventory_items(job.id, db)))
    saved = json.loads(job.customer_packing or '{}')
    selected = {item_id: 'packing' for item_id in saved} if isinstance(saved, list) else saved
    multiplier = Decimal('0.5') if move_type.lower() == 'local' else Decimal(1)
    options = []
    for service in plan.bulky_items:
        count = sum(_normalize_item_name(n) == _normalize_item_name(service.name) for n in names)
        prices = _bulky_item_prices(service)
        services = []
        for kind in ('packing', 'crating'):
            parsed = _number(prices.get(kind, ''))
            if parsed is not None and parsed >= 0:
                price = (Decimal(str(parsed)) * multiplier).quantize(Decimal('0.01'))
                services.append({'kind': kind, 'price': float(price)})
        if not services:
            continue
        for index in range(count):
            item_id = f'{service.id}:{index + 1}'
            chosen = next((option for option in services if option['kind'] == selected.get(item_id)), None)
            options.append({'id': item_id, 'name': service.name,
                            'label': f'{service.name} ({index + 1} of {count})' if count > 1 else service.name,
                            'services': services, 'selected_service': chosen['kind'] if chosen else None,
                            'price': chosen['price'] if chosen else services[0]['price'], 'selected': chosen is not None})
    return options


def customer_packing_package(lead, job, db, plan=None, move_type=None, selection_override=None):
    from material_calculation import customer_material_quotes, inventory_material_options
    from uuid import NAMESPACE_URL, uuid5
    if plan is None:
        move_type, plan = infer_job_move_type(lead, job, db)
    if not plan or not move_type:
        return None
    local = move_type.lower() == 'local'
    card = plan_packing_card(plan)
    if card is None and not local:
        return None
    # A local sheet needs only one of them: packing materials, or a full packing rate per hour.
    materials = card.materials if card else []
    volume = _rounded_cubic_feet(lead.volume)
    if volume <= 0:
        return None
    inventory_volume = volume
    rates = {}
    if local:
        # Local full packing is charged by the hour (the local price adds it); there is no partial packing.
        from routes.local_pricing import load_settings
        from local_pricing import full_pack_hours
        settings = load_settings(plan, db)
        minimum_volume = 0
        if settings is not None and settings.full_pack_hourly:
            rates['full'] = {'rate': float(settings.full_pack_hourly), 'per': 'hour', 'hours': float(full_pack_hours(Decimal(volume)))}
        if card is None and not rates:
            return None
    else:
        delivery_state, delivery_zip = delivery_location(job.delivery_zip or '')
        destination = _plan_destination_for_delivery(plan, job.delivery_zip or '', delivery_state or '', delivery_zip or '')
        minimum_volume = _service_billable_volume(plan, destination, 0)
        volume = max(volume, minimum_volume)
        for kind in ('full', 'partial'):
            rate = getattr(card, kind)
            if rate is not None:
                rates[kind] = {'rate': float(rate), 'total': float((rate * volume).quantize(Decimal('0.01')))}
    from catalog_names import resolve_catalog_names
    inventory = resolve_catalog_names(job._estimated_materials_data() + _job_spark_inventory_items(job.id, db), db)
    # Bins are already containers; do not offer packing or wrapping for them.
    inventory = [row for row in inventory if not isinstance(row, dict)
                 or not re.search(r'\bbins?\b', str(row.get('name') or ''), re.IGNORECASE)]
    from item_materials import customer_item_materials
    configured_items, configured_names = customer_item_materials(plan, inventory, db)
    ignored_box_words = {'box', 'cp', 'pbo', 'cu', 'cuft', 'cf', 'cubic', 'foot', 'feet', 'pack', 'packing', 'item'}
    def box_words(value):
        words = []
        for word in re.findall(r'[a-z]+', str(value).casefold()):
            word = 'box' if word == 'boxes' else word[:-1] if len(word) > 3 and word.endswith('s') else word
            if word not in ignored_box_words:
                words.append(word)
        return frozenset(words)
    box_rates = [row for row in materials if row.box_capacity_cuft is not None or re.search(r'\bbox(?:es)?\b', row.name, re.IGNORECASE)]
    inventory_boxes = {}
    for row in inventory if not local else []:  # Local packing is by item: no box section.
        if not isinstance(row, dict) or not re.search(r'\bbox(?:es)?\b|\bdish\s*pack\b', str(row.get('name') or ''), re.IGNORECASE):
            continue
        name = _box_base_name(row.get('name') or 'Boxes')
        room = str(row.get('room') or 'Other items').strip() or 'Other items'
        group_key = f'{_normalize_item_name(room)}:{_normalize_item_name(name)}'
        try:
            quantity = max(1, int(float(row.get('amount') or row.get('quantity') or 1)))
        except (TypeError, ValueError):
            quantity = 1
        group = inventory_boxes.setdefault(group_key, {'label': name, 'room': room, 'quantity': 0, 'movers': 0})
        group['quantity'] += quantity
        from box_packing import movers_pack_count
        group['movers'] += movers_pack_count(row)
    box_items = []
    for group_key, group in inventory_boxes.items():
        words = box_words(group['label'])
        matches = sorted(box_rates, key=lambda rate: (
            box_words(rate.name) == words,
            len(box_words(rate.name) & words) / max(1, len(box_words(rate.name) | words)),
        ), reverse=True)
        rate = matches[0] if matches and (box_words(matches[0].name) == words or box_words(matches[0].name) & words) else None
        if rate is None:
            continue
        box_items.append({'id': str(uuid5(NAMESPACE_URL, f'inventory-box:{job.id}:{group_key}')),
                          'label': group['label'], 'room': group['room'], 'quantity': group['quantity'],
                          'material_name': rate.name, 'available': True,
                          'labor_price': float(rate.packing_price),
                          'material_price': float(rate.material_price), 'movers': group['movers']})
    selection = selection_override if selection_override is not None else json.loads(job.customer_packing_package or '{}')
    if selection_override is None:
        # The inventory rows say how many boxes the movers pack.
        selection = {**selection, 'box_quantities': {item['id']: item['movers'] for item in box_items if item['movers'] > 0}}
    # Legacy card.items stays stored, but no longer supplies wizard requirements.
    other_inventory = inventory_material_options([row for row in inventory if isinstance(row, dict) and ' '.join(sorted(re.findall(r'\w+', str(row.get('name') or '').casefold()))) not in configured_names])
    material_quotes = customer_material_quotes(materials, selection.get('additional_items', {}), other_inventory)
    if local:
        # Local jobs pay the movers by the hour: a packed item is charged for its materials only.
        configured_items = [{**item, 'labor_price': 0.0, 'price': item['material_price']} for item in configured_items]
        material_quotes = [{**quote, 'packing_only': Decimal(0), 'packing_and_material': quote['packing_and_material'] - quote['packing_only']}
                           if quote['packing_only'] is not None else quote for quote in material_quotes]
    return {'local': local, 'cubic_feet': volume, 'inventory_cubic_feet': inventory_volume, 'minimum_cubic_feet': minimum_volume, 'rates': rates, 'items': configured_items,
            'box_items': box_items,
            'configured_materials': True,
            'other_inventory': other_inventory,
            'material_rates': [row.model_dump(mode='json') for row in materials],
            'material_quotes': material_quotes,
            'selection': {'mode': 'none', 'unpacking': False, 'item_ids': [], **selection}}


def apply_box_packing_to_inventory(job, db, package, selection):
    """Record on the inventory table how many of each room's boxes of a type the movers pack: that room's rows of the
    type become one row, which records it. As before, units item answers took off leave the list. Does not commit."""
    from uuid import uuid4
    from models import LeadLiveSwitch, InventoryEditRoom, InventoryEditState
    from inventory_edits import active_report, joined_rows, display_name, materialize_exclusions
    saved = db.query(LeadLiveSwitch).filter_by(lead_id=job.lead_id).with_for_update().first()
    if not saved or not active_report(json.loads(saved.details or '{}')):
        return
    rooms = {room.id: room.name for room in db.query(InventoryEditRoom).filter_by(job_id=job.id)}
    def groups():
        rows = [(item, display_name(item, name)) for item, name in joined_rows(job.id, db) if item.going]
        for box in package.get('box_items', []):
            room_key = _normalize_item_name(box.get('room') or 'Other items')
            name_key = _normalize_item_name(_box_base_name(box.get('label') or ''))
            group = [(item, name) for item, name in rows
                     if _normalize_item_name(rooms.get(item.room_id) or 'Other items') == room_key
                     and _normalize_item_name(_box_base_name(name)) == name_key]
            if group:
                yield box, group
    if not any(True for _ in groups()):
        return
    materialize_exclusions(job.id, db)
    quantities = selection.get('box_quantities', {})
    for box, group in list(groups()):
        first, first_name = group[0]
        total = sum(item.quantity for item, _ in group)
        cuft = sum(item.unit_cuft * item.quantity for item, _ in group)
        weight = sum(item.unit_weight * item.quantity for item, _ in group)
        first.quantity, first.unit_cuft, first.unit_weight = total, cuft / total, weight / total
        first.mover_pack, first.mover_pack_count = None, max(0, min(total, int(quantities.get(box['id'], 0) or 0)))
        if len(group) > 1:
            first.question_key = str(uuid4())  # The merged row is a new item to its questions.
        if first.name is not None:
            first.name = _box_base_name(first_name)
        for item, _ in group[1:]:
            db.delete(item)
        db.flush()
    state = db.get(InventoryEditState, job.id)
    if state:
        state.revision = str(uuid4())  # An open inventory window loads the list again.
    db.flush()


def customer_package_lines(package, selection):
    if not package:
        return []
    lines = []
    mode = selection.get('mode', 'none')
    for kind in (mode,) if not package.get('local') else ():
        if kind in package['rates']:
            rate = package['rates'][kind]
            name = {'full': 'Full packing', 'partial': 'Partial packing', 'unpacking': 'Unpacking'}[kind]
            lines.append({'id': f'package:{kind}', 'name': name,
                          'description': f"{package['cubic_feet']} cu ft at ${rate['rate']:g} / cu ft",
                          'amount': Decimal(str(rate['total']))})
    if mode == 'none':
        for item in package.get('material_quotes', []) if selection.get('has_additional_protection') is not False else []:
            service = selection.get('additional_items', {}).get(item['id'], {}).get('service', 'self')
            if service == 'self':
                continue
            if item['status'] != 'priced':
                lines.append(pending_line(f"material:{item['id']}", f"{item['label']} Packing", ValueError('Material pricing needs review.')))
                continue
            lines.append({'id': f"material:{item['id']}", 'name': f"{item['label']} Packing",
                          'description': '; '.join(f"{line['quantity']} {line['unit']} {line['name']}" for line in item['lines']),
                          'amount': Decimal(str(item['packing_and_material'] if service == 'materials' else item['packing_only']))})
        for item in package['items']:
            if item['id'] in selection.get('item_ids', []):
                if item.get('available') is False:
                    lines.append(pending_line(f"box:{item['id']}", f"{item['label']} Boxing", ValueError('Material pricing needs review.')))
                    continue
                lines.append({'id': f"box:{item['id']}", 'name': f"{item['label']} Boxing",
                              'description': ((f"{item['quantity']:g} x " if item.get('quantity') is not None else '') + f"{item['material_name']}. " if item.get('material_name') else '') + (('Materials; packing is in the hourly rate' if package.get('local') else 'Packing labor and materials') if item['id'] in selection.get('material_item_ids', selection.get('item_ids', [])) else ('Customer supplies materials; packing is in the hourly rate' if package.get('local') else 'Packing labor only; customer supplies materials')),
                              'amount': Decimal(str(item.get('labor_price', item['price']))) + (Decimal(str(item.get('material_price', 0))) if item['id'] in selection.get('material_item_ids', selection.get('item_ids', [])) else Decimal(0))})
    if mode != 'full':
        quantities = selection.get('box_quantities', {})
        for item in package.get('box_items', []):
            quantity = int(quantities.get(item['id'], 0) or 0)
            if quantity <= 0:
                continue
            if item.get('available') is False:
                lines.append(pending_line(f"inventory-box:{item['id']}", f"{item['label']} Packing", ValueError('Box packing pricing needs review.')))
                continue
            unit_price = Decimal(str(item.get('labor_price', 0))) + Decimal(str(item.get('material_price', 0)))
            lines.append({'id': f"inventory-box:{item['id']}", 'name': f"{item['label']} Packing",
                          'description': f"Movers pack {quantity} of {item['quantity']} boxes; labor and materials included",
                          'amount': unit_price * quantity})
    return lines


@isolated_charge('Packing services')
def add_customer_package_charges(lead, job, db, plan, move_type):
    package = customer_packing_package(lead, job, db, plan, move_type)
    total = Decimal(0)
    for index, line in enumerate(customer_package_lines(package, package['selection'] if package else {})):
        db.add(LeadJobCharge(id=customer_packing_charge_id(job.id, line['id']), job_id=job.id,
                            name=line['name'], description=line['description'], sort_order=2000 + index,
                            subtotal=line['amount'], discount_amount=0, total_cost=line['amount']))
        total += line['amount']
    return total


def customer_packing_charge_id(job_id, item_id):
    from uuid import uuid5, NAMESPACE_URL
    return str(uuid5(NAMESPACE_URL, f'customer-packing:{job_id}:{item_id}'))


def customer_shuttle(lead, job, db, plan=None, move_type=None):
    if plan is None:
        move_type, plan = infer_job_move_type(lead, job, db)
    if not plan or (move_type or '').lower() == 'local':
        return None
    state, zip_code = delivery_location(job.delivery_zip or '')
    destination = _plan_destination_for_delivery(plan, job.delivery_zip or '', state, zip_code)
    saved = json.loads(job.customer_packing_package or '{}').get('shuttle', {})
    return shuttle_option(plan_shuttle_card(plan), job.delivery_zip or '', state, zip_code,
                          _rounded_cubic_feet(lead.volume), _service_billable_volume(plan, destination, 0), saved)


def customer_storage(lead, job, db, plan=None, move_type=None):
    if plan is None:
        move_type, plan = infer_job_move_type(lead, job, db)
    if not plan or (move_type or '').lower() == 'local':
        return None
    state, zip_code = delivery_location(job.delivery_zip or '')
    destination = _plan_destination_for_delivery(plan, job.delivery_zip or '', state, zip_code)
    available = json.loads(job.customer_packing_package or '{}').get('storage_date', '')
    return storage_quote(plan_storage_card(plan), _parsed_move_date(job.move_date or ''), available,
                         _rounded_cubic_feet(lead.volume), _service_billable_volume(plan, destination, 0))


def customer_elevator(lead, job, db, plan=None, move_type=None):
    if plan is None:
        move_type, plan = infer_job_move_type(lead, job, db)
    if not plan or (move_type or '').lower() == 'local':
        return None
    state, zip_code = delivery_location(job.delivery_zip or '')
    destination = _plan_destination_for_delivery(plan, job.delivery_zip or '', state, zip_code)
    saved = json.loads(job.customer_packing_package or '{}').get('elevator', {})
    return elevator_quote(plan_elevator_card(plan), {'pickup': job.pickup_zip or '', 'delivery': job.delivery_zip or ''},
                        saved, _rounded_cubic_feet(lead.volume))


@isolated_charge('Elevator')
def add_elevator_charges(lead, job, db, plan=None, move_type=None, location=None):
    option = customer_elevator(lead, job, db, plan, move_type)
    total = Decimal(0)
    for row in option['locations'] if option else []:
        if (location and row['location'] != location) or not row['uses_elevator']:
            continue
        amount = Decimal(str(row['total']))
        db.add(LeadJobCharge(id=customer_packing_charge_id(job.id, 'elevator:' + row['location']), job_id=job.id,
                            name=row['location'].title() + ' elevator', description=row['description'],
                            sort_order=2870 if row['location'] == 'pickup' else 2871,
                            subtotal=Decimal(str(row['subtotal'])), discount_amount=Decimal(str(row['discount_amount'])), total_cost=amount))
        total += amount
    return total


def sync_elevator_charges(lead, job, db, location=None):
    if job.price is None:
        return
    ids = [customer_packing_charge_id(job.id, 'elevator:' + place) for place in ('pickup', 'delivery') if not location or place == location]
    old = db.query(LeadJobCharge).filter(LeadJobCharge.job_id == job.id, LeadJobCharge.id.in_(ids)).all()
    old_total = sum((row.total_cost for row in old), Decimal(0))
    from charge_updates import ChargeUpdates
    updates = ChargeUpdates(db, old)
    delta = add_elevator_charges(lead, job, updates, location=location) - old_total
    updates.finish()
    job.price += delta
    for link in db.query(PublicMoveAccess).filter_by(job_id=job.id).all():
        if link.published_price is not None:
            link.published_price += delta
    from routes.leads import _refresh_lead_estimated_total
    _refresh_lead_estimated_total(lead.id, db)


def customer_long_carry(lead, job, db, plan=None, move_type=None):
    if plan is None:
        move_type, plan = infer_job_move_type(lead, job, db)
    if not plan or (move_type or '').lower() == 'local':
        return None
    state, zip_code = delivery_location(job.delivery_zip or '')
    destination = _plan_destination_for_delivery(plan, job.delivery_zip or '', state, zip_code)
    saved = json.loads(job.customer_packing_package or '{}').get('long_carry', {})
    card = plan_long_carry_card(plan)
    addresses = {'pickup': job.pickup_zip or '', 'delivery': job.delivery_zip or ''}
    volume = _rounded_cubic_feet(lead.volume)
    minimum = _service_billable_volume(plan, destination, 0)
    option = long_carry_quote(card, addresses, saved, volume, minimum)
    shuttle = customer_shuttle(lead, job, db, plan, move_type)
    if option and shuttle and not shuttle['automatic'] and shuttle['answer'] is True:
        delivery = next(row for row in option['locations'] if row['location'] == 'delivery')
        saved = {**saved, 'delivery': {'revision': delivery['revision'], 'distance_feet': 0}}
        option = long_carry_quote(card, addresses, saved, volume, minimum)
    return option


@isolated_charge('Long carry')
def add_long_carry_charges(lead, job, db, plan=None, move_type=None, location=None):
    option = customer_long_carry(lead, job, db, plan, move_type)
    total = Decimal(0)
    for row in option['locations'] if option else []:
        if (location and row['location'] != location) or not row['paid_increments']:
            continue
        amount = Decimal(str(row['total']))
        db.add(LeadJobCharge(id=customer_packing_charge_id(job.id, 'long_carry:' + row['location']), job_id=job.id,
                            name=row['location'].title() + ' long carry', description=row['description'],
                            sort_order=2850 if row['location'] == 'pickup' else 2851,
                            subtotal=Decimal(str(row['subtotal'])), discount_amount=Decimal(str(row['discount_amount'])), total_cost=amount))
        total += amount
    return total


def sync_long_carry_charges(lead, job, db, location=None):
    if job.price is None:
        return
    ids = [customer_packing_charge_id(job.id, 'long_carry:' + place) for place in ('pickup', 'delivery') if not location or place == location]
    old = db.query(LeadJobCharge).filter(LeadJobCharge.job_id == job.id, LeadJobCharge.id.in_(ids)).all()
    old_total = sum((row.total_cost for row in old), Decimal(0))
    from charge_updates import ChargeUpdates
    updates = ChargeUpdates(db, old)
    delta = add_long_carry_charges(lead, job, updates, location=location) - old_total
    updates.finish()
    job.price += delta
    for link in db.query(PublicMoveAccess).filter_by(job_id=job.id).all():
        if link.published_price is not None:
            link.published_price += delta
    from routes.leads import _refresh_lead_estimated_total
    _refresh_lead_estimated_total(lead.id, db)


def customer_stairs(lead, job, db, plan=None, move_type=None):
    if plan is None:
        move_type, plan = infer_job_move_type(lead, job, db)
    if not plan or (move_type or '').lower() == 'local':
        return None
    state, zip_code = delivery_location(job.delivery_zip or '')
    destination = _plan_destination_for_delivery(plan, job.delivery_zip or '', state, zip_code)
    saved = json.loads(job.customer_packing_package or '{}').get('stairs', {})
    return stairs_quote(plan_stairs_card(plan), {'pickup': job.pickup_zip or '', 'delivery': job.delivery_zip or ''},
                        saved, _rounded_cubic_feet(lead.volume), _service_billable_volume(plan, destination, 0))


@isolated_charge('Stairs')
def add_stairs_charges(lead, job, db, plan=None, move_type=None, location=None):
    option = customer_stairs(lead, job, db, plan, move_type)
    total = Decimal(0)
    for row in option['locations'] if option else []:
        if (location and row['location'] != location) or not row['paid_flights']:
            continue
        amount = Decimal(str(row['total']))
        db.add(LeadJobCharge(id=customer_packing_charge_id(job.id, 'stairs:' + row['location']), job_id=job.id,
                            name=row['location'].title() + ' stairs', description=row['description'],
                            sort_order=2800 if row['location'] == 'pickup' else 2801,
                            subtotal=Decimal(str(row['subtotal'])), discount_amount=Decimal(str(row['discount_amount'])), total_cost=amount))
        total += amount
    return total


def sync_stairs_charges(lead, job, db, location=None):
    if job.price is None:
        return
    ids = [customer_packing_charge_id(job.id, 'stairs:' + place) for place in ('pickup', 'delivery') if not location or place == location]
    old = db.query(LeadJobCharge).filter(LeadJobCharge.job_id == job.id, LeadJobCharge.id.in_(ids)).all()
    old_total = sum((row.total_cost for row in old), Decimal(0))
    from charge_updates import ChargeUpdates
    updates = ChargeUpdates(db, old)
    delta = add_stairs_charges(lead, job, updates, location=location) - old_total
    updates.finish()
    job.price += delta
    for link in db.query(PublicMoveAccess).filter_by(job_id=job.id).all():
        if link.published_price is not None:
            link.published_price += delta
    from routes.leads import _refresh_lead_estimated_total
    _refresh_lead_estimated_total(lead.id, db)


@isolated_charge('Storage')
def add_storage_charge(lead, job, db, plan=None, move_type=None):
    option = customer_storage(lead, job, db, plan, move_type)
    if not option or not option['valid'] or not option['paid_periods']:
        return Decimal(0)
    amount = Decimal(str(option['total']))
    db.add(LeadJobCharge(id=customer_packing_charge_id(job.id, 'storage-periods'), job_id=job.id,
                        name='Storage', description=option['description'], sort_order=2700,
                        subtotal=amount, discount_amount=0, total_cost=amount))
    return amount


def sync_storage_charge(lead, job, db):
    if job.price is None:
        return
    old = db.get(LeadJobCharge, customer_packing_charge_id(job.id, 'storage-periods'))
    old_total = old.total_cost if old else Decimal(0)
    from charge_updates import ChargeUpdates
    updates = ChargeUpdates(db, [old] if old else [])
    delta = add_storage_charge(lead, job, updates) - old_total
    updates.finish()
    job.price += delta
    for link in db.query(PublicMoveAccess).filter_by(job_id=job.id).all():
        if link.published_price is not None:
            link.published_price += delta
    from routes.leads import _refresh_lead_estimated_total
    _refresh_lead_estimated_total(lead.id, db)


@isolated_charge('Shuttle')
def add_customer_shuttle_charge(lead, job, db, plan=None, move_type=None):
    option = customer_shuttle(lead, job, db, plan, move_type)
    if not option or not option['required']:
        return Decimal(0)
    amount = Decimal(str(option['total']))
    reason = 'Required for delivery area' if option['automatic'] else 'Customer confirmed no semi-trailer access'
    db.add(LeadJobCharge(id=customer_packing_charge_id(job.id, 'shuttle'), job_id=job.id,
                        name='Delivery shuttle', description=f"{option['cubic_feet']} cu ft at ${option['rate']:g} / cu ft. {reason}.",
                        sort_order=2500, subtotal=amount, discount_amount=0, total_cost=amount))
    return amount


def sync_customer_shuttle_charge(lead, job, db):
    """Update only the shuttle line and published totals; leave all other charges intact."""
    if job.price is None:
        return
    old = db.get(LeadJobCharge, customer_packing_charge_id(job.id, 'shuttle'))
    old_total = old.total_cost if old else Decimal(0)
    from charge_updates import ChargeUpdates
    updates = ChargeUpdates(db, [old] if old else [])
    delta = add_customer_shuttle_charge(lead, job, updates) - old_total
    updates.finish()
    job.price += delta
    for link in db.query(PublicMoveAccess).filter_by(job_id=job.id).all():
        if link.published_price is not None:
            link.published_price += delta
    from routes.leads import _refresh_lead_estimated_total
    _refresh_lead_estimated_total(lead.id, db)


def job_delivery_fee(job, plan):
    selection = json.loads(job.customer_packing_package or '{}')
    fee = delivery_fee(plan, job.delivery_zip or '', selection.get('delivery_route')) if plan else None
    if fee:
        selection['delivery_route'] = {key: fee[key] for key in ('revision', 'meters')}
    else:
        selection.pop('delivery_route', None)
    job.customer_packing_package = json.dumps(selection)
    return fee


@isolated_charge('Destination fees')
def add_delivery_fee_charge(job, db, fee):
    if callable(fee):
        fee = fee()
    if not fee:
        return Decimal(0)
    db.add(LeadJobCharge(id=customer_packing_charge_id(job.id, 'delivery-mileage'), job_id=job.id,
                        name='Destination fees', description=fee['description'], sort_order=2600,
                        subtotal=fee['amount'], discount_amount=0, total_cost=fee['amount']))
    return fee['amount']


def sync_delivery_fee(lead, job, db):
    if job.price is None:
        return
    move_type, plan = infer_job_move_type(lead, job, db)
    fee = lambda: job_delivery_fee(job, plan if (move_type or '').lower() != 'local' else None)
    old = db.get(LeadJobCharge, customer_packing_charge_id(job.id, 'delivery-mileage'))
    old_total = old.total_cost if old else Decimal(0)
    from charge_updates import ChargeUpdates
    updates = ChargeUpdates(db, [old] if old else [])
    delta = add_delivery_fee_charge(job, updates, fee) - old_total
    updates.finish()
    job.price += delta
    for link in db.query(PublicMoveAccess).filter_by(job_id=job.id).all():
        if link.published_price is not None:
            link.published_price += delta
    from routes.leads import _refresh_lead_estimated_total
    _refresh_lead_estimated_total(lead.id, db)


def job_origin_fee(job, plan):
    selection = json.loads(job.customer_packing_package or '{}')
    fee = origin_fee(plan, job.pickup_zip or '', selection.get('origin_route')) if plan else None
    if fee:
        selection['origin_route'] = {key: fee[key] for key in ('revision', 'meters')}
    else:
        selection.pop('origin_route', None)
    job.customer_packing_package = json.dumps(selection)
    return fee


@isolated_charge('Origin fees')
def add_origin_fee_charge(job, db, fee):
    if callable(fee):
        fee = fee()
    if not fee:
        return Decimal(0)
    db.add(LeadJobCharge(id=customer_packing_charge_id(job.id, 'origin-mileage'), job_id=job.id,
                        name='Origin fees', description=fee['description'], sort_order=2590,
                        subtotal=fee['amount'], discount_amount=0, total_cost=fee['amount']))
    return fee['amount']


def sync_origin_fee(lead, job, db):
    if job.price is None:
        return
    move_type, plan = infer_job_move_type(lead, job, db)
    fee = lambda: job_origin_fee(job, plan if (move_type or '').lower() != 'local' else None)
    old = db.get(LeadJobCharge, customer_packing_charge_id(job.id, 'origin-mileage'))
    old_total = old.total_cost if old else Decimal(0)
    from charge_updates import ChargeUpdates
    updates = ChargeUpdates(db, [old] if old else [])
    delta = add_origin_fee_charge(job, updates, fee) - old_total
    updates.finish()
    job.price += delta
    for link in db.query(PublicMoveAccess).filter_by(job_id=job.id).all():
        if link.published_price is not None:
            link.published_price += delta
    from routes.leads import _refresh_lead_estimated_total
    _refresh_lead_estimated_total(lead.id, db)


def job_out_of_area_fee(job, plan):
    return out_of_area_fee(plan, job.pickup_zip or '', job.out_of_area_revision, job.out_of_area_meters) if plan else None


@isolated_charge('Out-of-area fee')
def add_out_of_area_charge(job, db, fee):
    if callable(fee):
        fee = fee()
    if not fee:
        return Decimal(0)
    db.add(LeadJobCharge(id=customer_packing_charge_id(job.id, 'out-of-area'), job_id=job.id,
                        name='Out-of-area fee', description=fee['description'], sort_order=2580,
                        subtotal=fee['amount'], discount_amount=0, total_cost=fee['amount']))
    return fee['amount']


def sync_out_of_area_fee(lead, job, db):
    if job.price is None:
        return
    move_type, plan = infer_job_move_type(lead, job, db)
    fee = lambda: job_out_of_area_fee(job, plan if (move_type or '').lower() != 'local' else None)
    old = db.get(LeadJobCharge, customer_packing_charge_id(job.id, 'out-of-area'))
    old_total = old.total_cost if old else Decimal(0)
    from charge_updates import ChargeUpdates
    updates = ChargeUpdates(db, [old] if old else [])
    delta = add_out_of_area_charge(job, updates, fee) - old_total
    updates.finish()
    job.price += delta
    for link in db.query(PublicMoveAccess).filter_by(job_id=job.id).all():
        if link.published_price is not None:
            link.published_price += delta
    from routes.leads import _refresh_lead_estimated_total
    _refresh_lead_estimated_total(lead.id, db)


@isolated_charge('Item packing')
def add_customer_packing_charges(lead, job, db, plan, move_type):
    total = Decimal(0)
    for index, item in enumerate(customer_packing_options(lead, job, db, plan, move_type)):
        if item['selected']:
            amount = Decimal(str(item['price']))
            db.add(LeadJobCharge(id=customer_packing_charge_id(job.id, item['id']), job_id=job.id,
                                name=f"{item['label']} {item['selected_service'].title()}", description='', sort_order=1000 + index,
                                subtotal=amount, discount_amount=0, total_cost=amount))
            total += amount
    return total


@with_job_locations
def calculate_and_save_lead_job_price(lead: Lead, job: LeadJob, db: Session) -> float | None:
    def no_price(reason):
        if job is not None:
            job.price_refresh_error = 'Your inventory is saved. Estimate unavailable: ' + reason
        return None

    if not lead or not job:
        return no_price('The lead or move record could not be found.')
    vol = _rounded_cubic_feet(lead.volume)
    if vol <= 0:
        # An empty inventory clears the estimate; it is not a pricing failure.
        for charge in db.query(LeadJobCharge).filter_by(job_id=job.id).all():
            db.delete(charge)
        db.query(LeadJob).filter_by(id=job.id).update({
            LeadJob.price: None, LeadJob.price_calculated_at: datetime.utcnow(),
            LeadJob.price_refresh_error: None,
        }, synchronize_session="fetch")
        db.query(Lead).filter_by(id=lead.id).update({
            Lead.estimated_total: None,
        }, synchronize_session="fetch")
        db.query(PublicMoveAccess).filter_by(job_id=job.id).update({
            PublicMoveAccess.published_price: None, PublicMoveAccess.published_cuft: None,
            PublicMoveAccess.published_at: None,
        }, synchronize_session="fetch")
        return 0.0

    company_id = job.company_id or lead.company_id
    if not company_id:
        from models import Company
        default_co = db.query(Company).filter(Company.is_default_company.is_(True)).first()
        if default_co:
            company_id = default_co.id
            if not job.company_id:
                job.company_id = default_co.id
    if not company_id:
        return no_price('No company is assigned and no default company is configured.')

    pickup_addr = (job.pickup_zip or "").strip()
    delivery_addr = (job.delivery_zip or "").strip()

    pickup_state, pickup_zip = delivery_location(pickup_addr)
    delivery_state, delivery_zip = delivery_location(delivery_addr)

    # The job's book: the one it keeps (signed, or within its valid days) while it still fits, else the current match.
    move_type, matched_plan = infer_job_move_type(lead, job, db)
    if not matched_plan and not db.query(PricingPlan.id).filter(
            PricingPlan.company_id == company_id, PricingPlan.active.is_(True), PricingPlan.retired_at.is_(None)).first():
        return no_price('There are no active pricing sheets for the move company.')
    if move_type:
        lead.move_type = move_type
    if not move_type or not matched_plan:
        if not matched_plan:
            return no_price(f'No active pricing sheet matches pickup "{pickup_addr or "not entered"}" (state: {pickup_state or "not recognized"}, ZIP: {pickup_zip or "not recognized"}).')
        return no_price('The move type could not be determined from the saved move details.')

    if move_type.lower() == "local":
        from routes.local_pricing import calculate_book_price
        from local_pricing import LocalCalculation
        try:
            full_pack = json.loads(job.customer_packing_package or '{}').get('mode') == 'full'
            quote = calculate_book_price(matched_plan, LocalCalculation(cubic_feet=Decimal(vol), full_pack=full_pack),
                                         db, pickup_addr, delivery_addr)
        except Exception as error:
            quote = {'total': 0, 'incomplete': True, 'charges': [pending_line('local-moving', 'Local moving', error)]}
        total = quote.get("total")
        if total is None:
            quote['charges'].append(pending_line('local-moving', 'Local moving', ValueError(quote.get('warning') or 'Hourly rate is not configured.')))
            quote['incomplete'] = True
        if (total is None or total <= 0) and not quote.get('incomplete'):
            return no_price(f'Local pricing sheet "{matched_plan.name}" returned no positive total for {vol} cu ft.')

        all_materials = (
            _material_item_names(job._estimated_materials_data(), db)
            + _material_item_names(_job_spark_inventory_items(job.id, db))
        )
        bulky_charges = []
        for service in matched_plan.bulky_items:
            try:
                bulky_charges.extend(_bulky_item_charges([service], all_materials, rate_multiplier=0.5))
            except Exception as error:
                quote['charges'].append(pending_line(f'bulky:{service.id}', service.name, error))

        from charge_updates import ChargeUpdates
        db = ChargeUpdates(db, db.query(LeadJobCharge).filter_by(job_id=job.id).all(), match_legacy_base=True, remove_missing=False)
        all_lines = list(quote.get("charges", []))
        for b_charge in bulky_charges:
            if b_charge.get("default_selected", False) and b_charge.get("rate", 0) > 0:
                amt = Decimal(str(b_charge["rate"]))
                all_lines.append({
                    "name": b_charge["name"],
                    "description": b_charge.get("description", ""),
                    "subtotal": amt,
                    "discountAmount": Decimal(0),
                    "totalCost": amt,
                })

        for idx, line in enumerate(all_lines):
            if line.get("totalCost", 0) > 0 or line.get("pending"):
                db.add(LeadJobCharge(
                    id=str(uuid4()),
                    job_id=job.id,
                    name=line["name"],
                    description=line.get("description", ""),
                    sort_order=idx,
                    subtotal=line["subtotal"],
                    discount_amount=line.get("discountAmount", Decimal(0)),
                    total_cost=line["totalCost"],
                ))
        job.price = sum((l["totalCost"] for l in all_lines if l.get("totalCost", 0) > 0), Decimal(0))
        job.price += add_customer_packing_charges(lead, job, db, matched_plan, move_type)
        job.price += add_customer_package_charges(lead, job, db, matched_plan, move_type)
        job.price += add_customer_shuttle_charge(lead, job, db, matched_plan, move_type)
        job.price += add_storage_charge(lead, job, db, matched_plan, move_type)
        job.price += add_stairs_charges(lead, job, db, matched_plan, move_type)
        job.price += add_long_carry_charges(lead, job, db, matched_plan, move_type)
        job.price += add_elevator_charges(lead, job, db, matched_plan, move_type)
        # Local jobs have no additional stops.
        job.price += add_service_charges(lead, job, db, matched_plan)
        db.finish()
        from routes.leads import _refresh_lead_estimated_total
        _refresh_lead_estimated_total(lead.id, db)
        access = db.query(PublicMoveAccess).filter_by(job_id=job.id).first()
        if access:
            access.published_price = job.price
            access.published_cuft = lead.volume
            access.published_at = datetime.utcnow()
        selection = json.loads(job.customer_packing_package or '{}')
        selection.pop('pricing_pending', None)
        job.customer_packing_package = json.dumps(selection)
        job.price_calculated_at = datetime.utcnow()
        job.price_refresh_error = None
        return float(job.price)

    else:
        destination = _plan_destination_for_delivery(matched_plan, delivery_addr, delivery_state or "", delivery_zip or "")
        if not destination:
            return no_price(f'Pricing sheet "{matched_plan.name}" has no matching destination for "{delivery_addr or "not entered"}" (state: {delivery_state or "not recognized"}, ZIP: {delivery_zip or "not recognized"}).')

        all_materials = (
            _material_item_names(job._estimated_materials_data(), db)
            + _material_item_names(_job_spark_inventory_items(job.id, db))
        )
        calc_body = CalculationInput(
            destination=destination,
            cubic_feet=vol,
            move_date=job.move_date or "",
            bulky_items=all_materials,
        )
        quote = compute_plan_calculation(matched_plan, calc_body, customer_price=True)
        total = quote.get("total", 0.0)
        if total <= 0 and not quote.get("incomplete"):
            return no_price(f'Pricing sheet "{matched_plan.name}" returned no positive total for destination "{destination}" and {vol} cu ft.')

        lines = []
        if quote.get("base_price", 0) > 0:
            lines.append({
                "name": "Transportation charge",
                "description": (
                    f"${float(quote['match']['rate']):,.2f} per cu ft"
                    + (f" (minimum charge ${quote['minimum']:,.2f})" if quote.get('minimum_applied') else '')
                    if (quote.get('match') or {}).get('rate') is not None
                    else 'Minimum transportation charge'
                ),
                "subtotal": Decimal(str(quote["base_price"])),
                "discount_amount": Decimal(0),
                "total_cost": Decimal(str(quote["base_price"])),
            })
        for c in quote.get("charges", []):
            if c.get("selected") and (c.get("amount", 0) > 0 or c.get("pending")):
                amt = Decimal(str(c["amount"]))
                lines.append({
                    "name": c["name"],
                    "description": c.get("description", ""),
                    "subtotal": amt,
                    "discount_amount": Decimal(0),
                    "total_cost": amt,
                })
        if not lines:
            return no_price(f'Pricing sheet "{matched_plan.name}" returned no billable or pending charges for destination "{destination}" and {vol} cu ft.')

        from charge_updates import ChargeUpdates
        db = ChargeUpdates(db, db.query(LeadJobCharge).filter_by(job_id=job.id).all(), match_legacy_base=True, remove_missing=False)
        for idx, line in enumerate(lines):
            db.add(LeadJobCharge(
                id=str(uuid4()),
                job_id=job.id,
                name=line["name"],
                description=line["description"],
                sort_order=idx,
                subtotal=line["subtotal"],
                discount_amount=line["discount_amount"],
                total_cost=line["total_cost"],
            ))
        job.price = sum(l["total_cost"] for l in lines)
        job.price += add_origin_fee_charge(job, db, lambda: job_origin_fee(job, matched_plan))
        job.price += add_out_of_area_charge(job, db, lambda: job_out_of_area_fee(job, matched_plan))
        job.price += add_delivery_fee_charge(job, db, lambda: job_delivery_fee(job, matched_plan))
        job.price += add_customer_packing_charges(lead, job, db, matched_plan, move_type)
        job.price += add_customer_package_charges(lead, job, db, matched_plan, move_type)
        job.price += add_customer_shuttle_charge(lead, job, db, matched_plan, move_type)
        job.price += add_storage_charge(lead, job, db, matched_plan, move_type)
        job.price += add_stairs_charges(lead, job, db, matched_plan, move_type)
        job.price += add_long_carry_charges(lead, job, db, matched_plan, move_type)
        job.price += add_elevator_charges(lead, job, db, matched_plan, move_type)
        from extra_stops import add_charges as add_extra_stop_charges
        job.price += add_extra_stop_charges(lead,job,db,matched_plan)
        job.price += add_service_charges(lead, job, db, matched_plan)
        db.finish()
        from routes.leads import _refresh_lead_estimated_total
        _refresh_lead_estimated_total(lead.id, db)
        access = db.query(PublicMoveAccess).filter_by(job_id=job.id).first()
        if access:
            access.published_price = job.price
            access.published_cuft = lead.volume
            access.published_at = datetime.utcnow()
        selection = json.loads(job.customer_packing_package or '{}')
        selection.pop('pricing_pending', None)
        job.customer_packing_package = json.dumps(selection)
        job.price_calculated_at = datetime.utcnow()
        job.price_refresh_error = None
        return float(job.price)


@router.post("/{plan_id}/calculate")
def calculate_pricing(
    plan_id: str,
    body: CalculationInput,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    plan = _plan_or_404(db, user, plan_id)
    input_failures = []
    try:
        card = origin_fee_card(plan)
        if not body.pickup_address and card and card.enabled and card.rules:
            raise HTTPException(422, 'Enter the pickup address or ZIP to calculate origin fees.')
    except Exception as error:
        input_failures.append(pending_line('origin-fees', 'Origin fees', error))
    try:
        card = delivery_fee_card(plan)
        if not body.delivery_address and card and card.enabled and card.rules:
            raise HTTPException(422, 'Enter the delivery address or ZIP to calculate destination fees.')
    except Exception as error:
        input_failures.append(pending_line('destination-fees', 'Destination fees', error))
    try:
        storage = storage_quote(plan_storage_card(plan), _parsed_move_date(body.move_date), body.available_date, body.cubic_feet, 0)
        if storage and not storage['valid']:
            raise HTTPException(422, 'Choose a pickup date and an earliest delivery date on or after pickup to calculate storage.')
    except Exception as error:
        input_failures.append(pending_line('storage', 'Storage', error))
    try:
        stairs = plan_stairs_card(plan)
        if stairs and stairs.enabled and (body.pickup_flights is None or body.delivery_flights is None):
            raise HTTPException(422, 'Enter the outdoor/building flights at pickup and delivery, including zero when there are no stairs.')
    except Exception as error:
        input_failures.append(pending_line('stairs', 'Stairs', error))
    try:
        carry = plan_long_carry_card(plan)
        if carry and carry.enabled and (body.pickup_carry_feet is None or body.delivery_carry_feet is None):
            raise HTTPException(422, 'Enter the carrying distance at pickup and delivery in feet.')
    except Exception as error:
        input_failures.append(pending_line('long-carry', 'Long carry', error))
    try:
        elevator = plan_elevator_card(plan)
        if elevator and elevator.enabled and (body.pickup_elevator is None or body.delivery_elevator is None):
            raise HTTPException(422, 'Answer whether an elevator is needed at pickup and delivery.')
    except Exception as error:
        input_failures.append(pending_line('elevator', 'Elevator', error))
    result = compute_plan_calculation(plan, body)
    result['charges'].extend(input_failures)
    result['incomplete'] = result.get('incomplete', False) or bool(input_failures)
    if body.source_job_id:
        from routes.leads import _get_job_or_404
        from extra_stops import option as extra_stops_option
        job = db.get(LeadJob, body.source_job_id)
        if job is None: raise HTTPException(404, 'Job not found')
        job = _get_job_or_404(job.lead_id, job.id, user, db)
        lead = db.get(Lead,job.lead_id)
        extra = extra_stops_option(lead,job,db,plan,refresh=True)
        for group in extra['locations'] if extra else []:
            for i,row in enumerate(group['stops']):
                if row['total'] is None:
                    result['charges'].append(pending_line('extra-stop:' + row['id'], f"Extra {group['location']} stop {i+1}", ValueError('Driving distance is not available.')))
                    result['incomplete'] = True
                    continue
                result['charges'].append({'id':'extra-stop:'+row['id'], 'name':f"Extra {group['location']} stop {i+1}",
                    'description':f"{row['address']}; {row['miles']} driving miles from {group['origin']}; {group['free_miles']} free miles, ${group['stop_fee']:.2f} per chargeable stop plus ${group['per_mile']:.2f} per mile beyond the allowance.",
                    'calculation_type':'fixed','rate':row['total'],'amount':row['total'],'selected':True,
                    'default_selected':True,'automatic':True,'applies':True,'required':True,'quantity_label':''})
                result['total']=float(Decimal(str(result['total']))+Decimal(str(row['total'] or 0)))
        db.commit()
    return result


class NewPricingPlan(BaseModel):
    # A company's book, or a default book (is_default, no company).
    company_id: str = Field(default="", max_length=36)
    is_default: bool = False
    # The book's name: the area it prices, such as "MD, VA, DC", or "Default North East".
    name: str = Field(min_length=1, max_length=255)
    # The book it starts as a full copy of: a default or any company's book; none leaves it empty.
    source_id: str = Field(default="", max_length=36)


@router.post("")
def create_pricing_plan(body: NewPricingPlan, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """A new pricing book, for a company or a default one, after the others of its kind: a full copy of the book picked
    (its pickup areas and local pricing included), or empty."""
    from uuid import uuid4
    from sqlalchemy import func
    from models import Company
    from pricing_books import copy_book
    if not body.name.strip():
        raise HTTPException(status_code=422, detail="Enter a name for the pricing book")
    source = _plan_or_404(db, user, body.source_id) if body.source_id else None
    if body.is_default:
        company = None
        last = db.query(func.max(PricingPlan.sort_order)).filter(PricingPlan.is_default.is_(True)).scalar()
    else:
        company = db.get(Company, body.company_id) if body.company_id else None
        if company is None:
            raise HTTPException(status_code=404, detail="Company not found")
        last = db.query(func.max(PricingPlan.sort_order)).filter(PricingPlan.company_id == company.id).scalar()
    plan = PricingPlan(company_id=company.id if company else None, company_name=company.name if company else "",
                       name=body.name.strip(), source_key=f"manual:{uuid4()}", sort_order=(last or 0) + 1,
                       # A default book never prices a job.
                       is_default=body.is_default, active=not body.is_default)
    db.add(plan)
    db.flush()
    if source is not None:
        copy_book(db.connection(), source.id, plan.id)
    db.commit()
    db.refresh(plan)
    return _plan_summary_rows([plan], db)[0]


class CopyFromBook(BaseModel):
    # The book to copy from: a default or any company's book.
    source_id: str = Field(min_length=1, max_length=36)
    # The cards to copy (pricing_books.PARTS); the book's other cards, its name and company stay.
    parts: list[str] = Field(min_length=1, max_length=50)


@router.post("/{plan_id}/copy-from")
def copy_into_plan(plan_id: str, body: CopyFromBook, user: User = Depends(require_admin), db: Session = Depends(get_db), response: Response = None):
    """Replaces the chosen cards of this book with another book's."""
    from pricing_books import PARTS, copy_book
    if not body.parts or not set(body.parts) <= set(PARTS):
        raise HTTPException(status_code=422, detail="Choose the cards to copy")
    source = _plan_or_404(db, user, body.source_id)
    if source.id == plan_id:
        raise HTTPException(status_code=400, detail="Choose another book to copy from")
    plan = _plan_to_edit(db, user, plan_id, response)
    copy_book(db.connection(), source.id, plan.id, list(dict.fromkeys(body.parts)))
    db.commit()
    db.expire_all()
    return _plan_summary_rows([db.get(PricingPlan, plan.id)], db)[0]


@router.delete("/{plan_id}")
def delete_pricing_plan(plan_id: str, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Deletes a pricing book with everything in it (its tables are deleted with it by the database). Jobs it priced keep
    their saved prices; their next price matches the company's remaining books."""
    from models import AppSetting
    from pricing_books import kept_by_jobs, retire
    plan = _plan_or_404(db, user, plan_id)
    if kept_by_jobs(db, plan):
        # Jobs still keep it (signed, or within its valid days): it is retired, not deleted, and prices only them.
        retire(db, plan)
        db.commit()
        return {"deleted": plan_id}
    db.query(PricingPlan).filter(PricingPlan.id == plan.id).delete(synchronize_session=False)
    # Its local pricing is a setting named after it.
    db.query(AppSetting).filter(AppSetting.key == f"local_pricing:{plan.id}").delete(synchronize_session=False)
    db.commit()
    return {"deleted": plan_id}


@router.get("/{plan_id}")
def get_pricing_plan(
    plan_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return _plan_or_404(db, user, plan_id).to_dict()


@router.get("/{plan_id}/quote")
def lookup_pricing(
    plan_id: str,
    destination: str = Query(min_length=1),
    cubic_feet: float = Query(ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    plan = _plan_or_404(db, user, plan_id)
    rounded_cubic_feet = _rounded_cubic_feet(cubic_feet)
    rate, transport, minimum, base = _transportation_price(plan, destination, rounded_cubic_feet)
    fuel = (
        base * plan.fuel_percent / Decimal(100)
        if base is not None and plan.fuel_percent is not None
        else None
    )
    return {
        "match": rate.to_dict() if rate else None,
        "transport": float(transport) if transport is not None else None,
        "minimum_applied": bool(
            transport is not None and minimum is not None and minimum > transport
        ),
        "base_price": float(base) if base is not None else None,
        "fuel": float(fuel) if fuel is not None else None,
        "total_before_services": float(base + fuel) if base is not None and fuel is not None else (float(base) if base is not None else None),
        "warning": "" if rate and rate.rate is not None else "No numeric rate matched; review the rate instruction.",
    }


@router.put("/{plan_id}")
def update_pricing_plan(
    plan_id: str,
    body: PlanUpdate,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
    response: Response = None,
):
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="Plan name is required")
    if not body.rates:
        raise HTTPException(status_code=400, detail="At least one pricing rate is required")
    plan = _plan_to_edit(db, user, plan_id, response)

    from pricing_service_updates import prepare_service_updates
    stop_cards = [row for row in body.services if row.comments.startswith(EXTRA_STOPS_PREFIX)]
    body.services = [row for row in body.services if not row.comments.startswith(EXTRA_STOPS_PREFIX)]
    save_stops_card(plan, ExtraStopsCard.model_validate_json(stop_cards[0].comments[len(EXTRA_STOPS_PREFIX):]) if stop_cards else None)
    elevator_cards = [row for row in body.services if row.comments.startswith(ELEVATOR_PREFIX)]
    body.services = [row for row in body.services if not row.comments.startswith(ELEVATOR_PREFIX)]
    save_elevator_card(plan, ElevatorCard.model_validate_json(elevator_cards[0].comments[len(ELEVATOR_PREFIX):]) if elevator_cards else None)
    carry_cards = [row for row in body.services if row.comments.startswith(LONG_CARRY_PREFIX)]
    body.services = [row for row in body.services if not row.comments.startswith(LONG_CARRY_PREFIX)]
    save_long_carry_card(plan, LongCarryCard.model_validate_json(carry_cards[0].comments[len(LONG_CARRY_PREFIX):]) if carry_cards else None)
    stairs_cards = [row for row in body.services if row.comments.startswith(STAIRS_PREFIX)]
    body.services = [row for row in body.services if not row.comments.startswith(STAIRS_PREFIX)]
    save_stairs_card(plan, StairsCard.model_validate_json(stairs_cards[0].comments[len(STAIRS_PREFIX):]) if stairs_cards else None)
    storage_cards = [row for row in body.services if row.comments.startswith(STORAGE_PREFIX)]
    body.services = [row for row in body.services if not row.comments.startswith(STORAGE_PREFIX)]
    save_storage_card(plan, StorageCard.model_validate_json(storage_cards[0].comments[len(STORAGE_PREFIX):]) if storage_cards else None)
    shuttle_cards = [row for row in body.services if row.comments.startswith(SHUTTLE_PREFIX)]
    body.services = [row for row in body.services if not row.comments.startswith(SHUTTLE_PREFIX)]
    save_shuttle_card(plan, ShuttleCard.model_validate_json(shuttle_cards[0].comments[len(SHUTTLE_PREFIX):]) if shuttle_cards else None)
    packing_cards = [row for row in body.services if row.comments.startswith(PACKING_CARD_PREFIX)]
    body.services = [row for row in body.services if not row.comments.startswith(PACKING_CARD_PREFIX)]
    save_packing_card(plan, PackingCard.model_validate_json(packing_cards[0].comments[len(PACKING_CARD_PREFIX):]) if packing_cards else None)
    bulky_rows = [row for row in body.services if is_bulky_row(row)]
    body.services = [row for row in body.services if not is_bulky_row(row)]
    save_bulky_items(plan, bulky_rows, max((row.sort_order for row in plan.services), default=-1) + 1)
    for prefix in (ORIGIN_FEE_PREFIX, DELIVERY_FEE_PREFIX):
        fee_cards = [row for row in body.services if row.comments.startswith(prefix)]
        body.services = [row for row in body.services if not row.comments.startswith(prefix)]
        save_fee_card(plan, prefix, DeliveryFeeCard.model_validate_json(fee_cards[0].comments[len(prefix):]) if fee_cards else None)
    service_updates = prepare_service_updates(list(plan.services), body.services)
    from pricing_row_updates import prepare_row_updates
    rule_updates = prepare_row_updates(list(plan.rules), body.rules, ('category', 'title'), ('description',))
    rate_updates = prepare_row_updates(list(plan.rates), body.rates,
                                       ('destination', 'band_label'), ('destination', 'band_label'))

    plan.name = body.name.strip()
    if body.pickup_areas is not None:
        states = [area.state for area in body.pickup_areas]
        if len(states) != len(set(states)):
            raise HTTPException(400, 'Add each state once and enter its ZIP codes in the same row')
        set_pickup_areas(plan, [area.model_dump() for area in body.pickup_areas])
    plan.fuel_percent = body.fuel_percent
    plan.admin_fee = getattr(body, 'admin_fee', None)
    plan.price_valid_days = body.price_valid_days
    plan.active = body.active
    retained_rules = []
    for index, (existing, row) in enumerate(rule_updates):
        rule = existing if existing is not None else PricingRule()
        rule.category = row.category.strip() or 'general'
        rule.title = row.title.strip() or 'Pricing rule'
        rule.description = row.description.strip()
        rule.sort_order = index
        retained_rules.append(rule)
    plan.rules[:] = retained_rules
    retained_rates = []
    for index, (existing, row) in enumerate(rate_updates):
        rate = existing if existing is not None else PricingRate()
        for key in ('destination', 'destination_group', 'minimum_text', 'band_label', 'rate_text'):
            setattr(rate, key, getattr(row, key).strip())
        for key in ('minimum_price', 'cubic_feet_min', 'cubic_feet_max', 'rate'):
            setattr(rate, key, getattr(row, key))
        rate.sort_order = index
        retained_rates.append(rate)
    plan.rates[:] = retained_rates
    retained_services = []
    for index, (existing, row) in enumerate(service_updates):
        service = existing if existing is not None else PricingService()
        service.name = row.name.strip()
        service.rate_text = row.rate_text.strip()
        service.comments = row.comments.strip()
        service.sort_order = index
        retained_services.append(service)
    plan.services[:] = retained_services
    plan.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(plan)
    return plan.to_dict()


@router.put('/{plan_id}/discounts')
def update_discounts(plan_id: str, body: list[RuleInput], user: User = Depends(require_admin), db: Session = Depends(get_db), response: Response = None):
    plan = _plan_to_edit(db, user, plan_id, response)
    if any(row.category not in {'discount_amount', 'discount_percent', 'discount_rate'} for row in body):
        raise HTTPException(422, 'Only transportation discounts can be saved here.')
    from pricing_row_updates import prepare_row_updates
    existing = [row for row in plan.rules if row.category.startswith('discount_')]
    updates = prepare_row_updates(existing, body, ('category', 'title'), ('description',))
    retained = [row for row in plan.rules if not row.category.startswith('discount_')]
    for index, (current, value) in enumerate(updates):
        row = current if current is not None else PricingRule()
        row.category, row.title, row.description = value.category, value.title.strip(), value.description.strip()
        row.sort_order = len(retained) + index
        retained.append(row)
    plan.rules[:] = retained
    db.commit()
    return [row.to_dict() for row in plan.rules if row.category.startswith('discount_')]


class SectionUpdate(BaseModel):
    model_config = {'extra': 'forbid'}
    services: list[ServiceInput] | None = None
    rates: list[RateInput] | None = None
    pickup_areas: list[PickupArea] | None = None
    rules: list[RuleInput] | None = None
    name: str | None = Field(default=None, min_length=1)
    # The book's company; None for a book of no company, like the default book.
    company_id: str | None = None
    fuel_percent: float | None = Field(default=None, ge=0, le=100)
    admin_fee: float | None = Field(default=None, ge=0)
    # Out-of-area fee: both set, or both None for no such fee.
    out_of_area_miles: int | None = Field(default=None, ge=1, le=10000)
    out_of_area_fee: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    price_valid_days: int | None = Field(default=None, ge=1, le=3650)


@router.put('/{plan_id}/sections/{section}')
def update_pricing_section(plan_id: str, section: str, body: SectionUpdate, user: User = Depends(require_admin), db: Session = Depends(get_db), response: Response = None):
    plan = _plan_to_edit(db, user, plan_id, response)
    from pricing_row_updates import prepare_row_updates
    from pricing_service_updates import prepare_service_updates
    prefixes = {'extraStops': EXTRA_STOPS_PREFIX, 'elevator': ELEVATOR_PREFIX,
                'longCarry': LONG_CARRY_PREFIX, 'stairs': STAIRS_PREFIX, 'storage': STORAGE_PREFIX,
                'originFees': ORIGIN_FEE_PREFIX, 'deliveryFees': DELIVERY_FEE_PREFIX,
                'shuttle': SHUTTLE_PREFIX, 'packing': PACKING_CARD_PREFIX, 'materials': PACKING_CARD_PREFIX,
                'bulkyItems': BULKY_ITEM_MARKER}
    field = 'rates' if section == 'rates' else 'pickup_areas' if section == 'pickup' else 'services'
    fields = {'services', 'rules'} if section == 'services' else {'name', 'fuel_percent', 'admin_fee', 'price_valid_days'} if section == 'details' else {field}
    if section == 'details':
        fields = fields | ({'company_id', 'out_of_area_miles', 'out_of_area_fee'} & body.model_fields_set)
    if section not in {'rates', 'pickup', 'services', 'details', *prefixes} or body.model_fields_set != fields:
        raise HTTPException(422, 'Send only the fields for this pricing section.')
    if section == 'details':
        if not body.name or not body.name.strip() or body.price_valid_days is None:
            raise HTTPException(422, 'Name and price validity are required.')
        plan.name = body.name.strip()
        if 'company_id' in body.model_fields_set:
            from models import Company
            company =db.get(Company, body.company_id) if body.company_id else None
            if body.company_id and not company:
                raise HTTPException(404, 'Company not found')
            plan.company_id = company.id if company else None
            plan.company_name = company.name if company else ''
        plan.fuel_percent = body.fuel_percent
        plan.admin_fee = body.admin_fee
        plan.price_valid_days = body.price_valid_days
        if {'out_of_area_miles', 'out_of_area_fee'} & body.model_fields_set:
            if (body.out_of_area_miles is None) != (body.out_of_area_fee is None):
                raise HTTPException(422, 'Enter both the out-of-area miles and fee, or leave both blank.')
            plan.out_of_area_miles, plan.out_of_area_fee = body.out_of_area_miles, body.out_of_area_fee
    elif section == 'services':
        belongs = lambda row: not row.comments.startswith(tuple(prefixes.values()))
        is_discount = lambda row: row.category in {'discount_amount', 'discount_percent', 'discount_rate'}
        if body.services is None or body.rules is None or any(not belongs(row) for row in body.services) or any(is_discount(row) for row in body.rules):
            raise HTTPException(422, 'Send only additional services and adjustments.')
        service_updates = prepare_service_updates([row for row in plan.services if belongs(row)], body.services)
        rule_updates = prepare_row_updates([row for row in plan.rules if not is_discount(row)], body.rules, ('category', 'title'), ('category', 'title'))
        for collection, updates, keep, row_type in [(plan.services, service_updates, lambda row: not belongs(row), PricingService), (plan.rules, rule_updates, is_discount, PricingRule)]:
            retained = [row for row in collection if keep(row)]
            for current, value in updates:
                row = current if current is not None else row_type()
                for key, val in value.model_dump(exclude={'id'}).items():
                    setattr(row, key, val.strip() if isinstance(val, str) else val)
                if current is None:
                    row.sort_order = max((r.sort_order for r in collection), default=-1) + 1
                retained.append(row)
            collection[:] = retained
    elif section == 'extraStops':
        if body.services is None or any(not row.comments.startswith(EXTRA_STOPS_PREFIX) for row in body.services):
            raise HTTPException(422, 'Service belongs to a different pricing section.')
        save_stops_card(plan, ExtraStopsCard.model_validate_json(body.services[0].comments[len(EXTRA_STOPS_PREFIX):]) if body.services else None)
    elif section == 'elevator':
        if body.services is None or any(not row.comments.startswith(ELEVATOR_PREFIX) for row in body.services):
            raise HTTPException(422, 'Service belongs to a different pricing section.')
        save_elevator_card(plan, ElevatorCard.model_validate_json(body.services[0].comments[len(ELEVATOR_PREFIX):]) if body.services else None)
    elif section == 'longCarry':
        if body.services is None or any(not row.comments.startswith(LONG_CARRY_PREFIX) for row in body.services):
            raise HTTPException(422, 'Service belongs to a different pricing section.')
        save_long_carry_card(plan, LongCarryCard.model_validate_json(body.services[0].comments[len(LONG_CARRY_PREFIX):]) if body.services else None)
    elif section == 'stairs':
        if body.services is None or any(not row.comments.startswith(STAIRS_PREFIX) for row in body.services):
            raise HTTPException(422, 'Service belongs to a different pricing section.')
        save_stairs_card(plan, StairsCard.model_validate_json(body.services[0].comments[len(STAIRS_PREFIX):]) if body.services else None)
    elif section == 'storage':
        if body.services is None or any(not row.comments.startswith(STORAGE_PREFIX) for row in body.services):
            raise HTTPException(422, 'Service belongs to a different pricing section.')
        save_storage_card(plan, StorageCard.model_validate_json(body.services[0].comments[len(STORAGE_PREFIX):]) if body.services else None)
    elif section == 'shuttle':
        if body.services is None or any(not row.comments.startswith(SHUTTLE_PREFIX) for row in body.services):
            raise HTTPException(422, 'Service belongs to a different pricing section.')
        save_shuttle_card(plan, ShuttleCard.model_validate_json(body.services[0].comments[len(SHUTTLE_PREFIX):]) if body.services else None)
    elif section in ('originFees', 'deliveryFees'):
        prefix = prefixes[section]
        if body.services is None or any(not row.comments.startswith(prefix) for row in body.services):
            raise HTTPException(422, 'Service belongs to a different pricing section.')
        save_fee_card(plan, prefix, DeliveryFeeCard.model_validate_json(body.services[0].comments[len(prefix):]) if body.services else None)
    elif section in ('packing', 'materials'):
        if body.services is None or any(not row.comments.startswith(PACKING_CARD_PREFIX) for row in body.services):
            raise HTTPException(422, 'Service belongs to a different pricing section.')
        if len(body.services) != 1:
            raise HTTPException(422, 'One packing configuration is required.')
        incoming = PackingCard.model_validate_json(body.services[0].comments[len(PACKING_CARD_PREFIX):])
        current = plan_packing_card(plan)
        # Each section replaces only its own part; the other part is kept exactly as saved.
        rates = incoming if section == 'packing' else current
        materials = incoming.materials if section == 'materials' else (current.materials if current else [])
        save_packing_card(plan, PackingCard.model_construct(
            full=rates.full if rates else None, partial=rates.partial if rates else None,
            unpacking=rates.unpacking if rates else None, items=[], materials=materials))
    elif section == 'bulkyItems':
        if body.services is None or any(not is_bulky_row(row) for row in body.services):
            raise HTTPException(422, 'Service belongs to a different pricing section.')
        first = min((item.sort_order for item in plan.bulky_items),
                    default=max((row.sort_order for row in plan.services), default=-1) + 1)
        save_bulky_items(plan, body.services, first)
    elif section == 'pickup':
        areas = body.pickup_areas
        if areas is None or len({area.state for area in areas}) != len(areas):
            raise HTTPException(422, 'Add each pickup state only once.')
        set_pickup_areas(plan, [area.model_dump() for area in areas])
    elif section == 'rates':
        if not body.rates:
            raise HTTPException(422, 'At least one pricing rate is required.')
        updates = prepare_row_updates(list(plan.rates), body.rates, ('destination', 'band_label'), ('destination', 'band_label'))
        retained = []
        for index, (current, value) in enumerate(updates):
            row = current if current is not None else PricingRate()
            for key, val in value.model_dump(exclude={'id'}).items():
                setattr(row, key, val.strip() if isinstance(val, str) else val)
            row.sort_order = index
            retained.append(row)
        plan.rates[:] = retained
    plan.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(plan)
    return plan.to_dict()


@router.get('/{plan_id}/item-materials')
def get_item_materials(plan_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return material_setup(_plan_or_404(db, user, plan_id), db)


@router.put('/{plan_id}/item-materials')
def put_item_materials(plan_id: str, body: ItemMaterialsInput, user: User = Depends(require_admin), db: Session = Depends(get_db), response: Response = None):
    plan = _plan_to_edit(db, user, plan_id, response)
    return save_material_assignments(plan, body, db)


@router.get('/{plan_id}/item-selectors')
def get_item_selectors(plan_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return selector_setup(_plan_or_404(db, user, plan_id), db)


@router.put('/{plan_id}/item-selectors')
def put_item_selectors(plan_id: str, body: ItemSelectorsInput, user: User = Depends(require_admin), db: Session = Depends(get_db), response: Response = None):
    return save_selectors(_plan_to_edit(db, user, plan_id, response), body, db)
