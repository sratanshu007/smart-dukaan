from dataclasses import dataclass
from decimal import Decimal
import logging
from typing import Any, Awaitable, Callable

from google.genai import types
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.redis_client import state_store
from app.db.base import AsyncSessionLocal
from app.db.models import CallbackRequest, CallSession, CustomerEnquiry, StoreSetting
from app.services.catalogue import (
    find_single_product,
    format_inr,
    get_store_info_dict,
    is_milk_rusk_ambiguous,
    search_products_db,
    serialize_product,
)
from app.services.notifications import (
    enqueue_and_dispatch_customer_whatsapp,
    enqueue_and_dispatch_owner_notifications,
    normalize_indian_phone,
)

logger = logging.getLogger(__name__)


@dataclass
class ToolRuntimeContext:
    call_session_id: int | None = None
    call_uuid: str | None = None
    caller_number: str = ""
    direction: str = "inbound"
    transfer_handler: Callable[[str, str, str], Awaitable[dict[str, Any]]] | None = None
    end_call_handler: Callable[[str, str], Awaitable[dict[str, Any]]] | None = None


def _clean_phone(phone: str | None) -> str:
    return normalize_indian_phone(phone)


async def _next_enquiry_code(db: AsyncSession) -> str:
    res = await db.execute(select(func.max(CustomerEnquiry.id)))
    max_id = int(res.scalar_one() or 0)
    return f"SDZ-{10001 + max_id}"


async def get_store_information(db: AsyncSession) -> dict[str, Any]:
    """Return verified SDZ Foods Products company info, product lines, delivery & ordering rules."""
    return await get_store_info_dict(db)


async def search_products(
    db: AsyncSession,
    query: str | None = None,
    category: str | None = None,
    in_stock_only: bool = False,
    max_budget_inr: float | None = None,
    limit: int = 6,
) -> dict[str, Any]:
    """Search the approved SDZ Foods Products CB/Carton distributor catalogue."""
    items = await search_products_db(
        db,
        query=query,
        category=category,
        max_budget_inr=max_budget_inr,
        in_stock_only=in_stock_only,
        limit=min(max(limit, 1), 12),
        include_pricing=True,
    )
    if not items:
        return {
            "found": False,
            "count": 0,
            "products": [],
            "message": (
                "Item not found in approved distributor price list. NEVER invent rates or schemes. "
                "Say: 'मैं कन्फ़र्म करके आपको बताती हूँ।' And if the distributor wants to order or "
                "enquire about this out-of-list item anyway, note it via `note_customer_request` or "
                "`create_customer_order` marked 'लिस्ट से बाहर'."
            ),
        }
    res: dict[str, Any] = {
        "found": True,
        "count": len(items),
        "products": items,
    }
    if is_milk_rusk_ambiguous(query):
        res["needs_size_clarification"] = True
        res["clarification_message"] = (
            "Milk Rusk comes in TWO sizes: 300gm (₹775 per CB, 20 pkt) and 275gm (₹695 per CB, 20 pkt). "
            "ALWAYS ask the distributor which size (300gm or 275gm) they want!"
        )
    return res


async def get_product_details(db: AsyncSession, product_name_or_sku: str) -> dict[str, Any]:
    """Get approved CB packet count, weight, and tax-inclusive CB rate."""
    if is_milk_rusk_ambiguous(product_name_or_sku):
        return {
            "found": False,
            "needs_size_clarification": True,
            "message": (
                "Milk Rusk comes in two sizes: 300gm (1 CB = 20 pkt, ₹775) and 275gm (1 CB = 20 pkt, ₹695). "
                "Ask the distributor whether they want 300gm or 275gm."
            ),
        }
    product = await find_single_product(db, product_name_or_sku)
    if not product:
        return {
            "found": False,
            "message": (
                f"'{product_name_or_sku}' is not in the approved CB list. Do not invent rates or schemes — "
                "say 'मैं कन्फ़र्म करके आपको बताती हूँ।' and note it via `note_customer_request` marked 'लिस्ट से बाहर'."
            ),
        }
    return {"found": True, "product": serialize_product(product, include_pricing=True)}


async def check_stock(db: AsyncSession, product_name_or_sku: str) -> dict[str, Any]:
    """Check approved catalog availability and CB rate for a product."""
    if is_milk_rusk_ambiguous(product_name_or_sku):
        return {
            "found": True,
            "needs_size_clarification": True,
            "message": (
                "Milk Rusk has two SKUs: 300gm (₹775/CB) and 275gm (₹695/CB). Confirm size first."
            ),
        }
    matches = await search_products_db(
        db, query=product_name_or_sku, limit=3, include_pricing=True
    )
    if not matches:
        return {
            "found": False,
            "in_stock": False,
            "message": (
                f"'{product_name_or_sku}' not found in approved list. "
                "Say 'मैं कन्फ़र्म करके आपको बताती हूँ।' and note under questions_to_answer / 'लिस्ट से बाहर'."
            ),
        }
    top = matches[0]
    return {
        "found": True,
        "product_name": top["name"],
        "pack_size": top["pack_size_and_packaging"],
        "sku": top["sku"],
        "in_stock": top["in_stock"],
        "stock_quantity": top["stock_quantity"],
        "stock_status": top["stock_status"],
        "approved_price_inr": top["approved_price_inr"],
        "selling_price_formatted": top["selling_price_formatted"],
    }


async def calculate_order_total(
    db: AsyncSession,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    Calculate exact order total ONLY when every requested item exists in the approved CB price list
    with verified rate > 0. Enforces Milk Rusk 300gm vs 275gm clarification and CB unit check.
    """
    if not items:
        return {
            "verified_total_available": False,
            "reason": "No items supplied for calculation.",
        }

    line_items: list[dict[str, Any]] = []
    running_total = Decimal("0.00")

    for raw in items:
        ident = str(raw.get("product_name_or_sku") or raw.get("product") or "").strip()
        if is_milk_rusk_ambiguous(ident):
            return {
                "verified_total_available": False,
                "needs_size_clarification": True,
                "reason": "Milk Rusk comes in 300gm (₹775/CB) and 275gm (₹695/CB). Ask distributor for exact size first.",
            }
        qty = max(1, int(raw.get("quantity") or 1))
        unit = str(raw.get("unit") or "CB").strip()
        prod = await find_single_product(db, ident) if ident else None
        if prod is None or float(prod.final_price_inr) <= 0:
            return {
                "verified_total_available": False,
                "reason": (
                    f"Approved rate not verified in list for '{ident or 'unknown item'}'. "
                    "Do NOT calculate or guess a total; mark as 'लिस्ट से बाहर' and team will confirm."
                ),
            }
        if unit.lower() not in {"cb", "carton", "cartons", "कार्टन", ""}:
            return {
                "verified_total_available": False,
                "reason": (
                    f"Approved prices are per CB/Carton, while unit given was '{unit}'. "
                    "Prefer taking order in CB or record without guessing per-piece rate."
                ),
            }
        unit_p = Decimal(str(prod.final_price_inr)).quantize(Decimal("0.01"))
        subtotal = (unit_p * qty).quantize(Decimal("0.01"))
        running_total += subtotal
        line_items.append(
            {
                "sku": prod.sku,
                "name": prod.name,
                "pack_size": prod.model,
                "quantity": qty,
                "unit": "CB",
                "unit_price_inr": float(unit_p),
                "unit_price_formatted": format_inr(unit_p),
                "subtotal_inr": float(subtotal),
                "subtotal_formatted": format_inr(subtotal),
            }
        )

    return {
        "verified_total_available": True,
        "items": line_items,
        "order_total_inr": float(running_total),
        "order_total_formatted": format_inr(running_total),
        "note": "Calculated strictly from approved CB rates (tax included, w.e.f 10-10-2026).",
    }


async def create_customer_order(
    db: AsyncSession,
    ctx: ToolRuntimeContext,
    customer_name: str,
    product_name: str = "",
    quantity: int = 1,
    quantity_text: str = "",
    unit: str = "CB",
    delivery_by: str = "",
    order_items: list[dict[str, Any]] | None = None,
    order_purpose: str = "wholesale",
    phone_number: str = "",
    delivery_address: str = "",
    city: str = "",
    state: str = "",
    pincode: str = "",
    business_name: str = "",
    additional_notes: str = "",
    customer_confirmed: bool = True,
) -> dict[str, Any]:
    """
    Save single-item or multi-item distributor/customer CB order after confirmation.
    Enforces Milk Rusk 300gm/275gm disambiguation and tags non-catalog items as 'लिस्ट से बाहर'.
    """
    effective_phone = _clean_phone(phone_number) or _clean_phone(ctx.caller_number) or phone_number.strip()
    purpose_clean = order_purpose.strip().lower()
    if purpose_clean not in {"personal", "retail", "wholesale", "business"}:
        purpose_clean = "wholesale"

    raw_items: list[dict[str, Any]] = []
    if order_items:
        for it in order_items:
            p_raw = str(it.get("product") or it.get("product_name") or "").strip()
            if not p_raw:
                continue
            raw_items.append(
                {
                    "product": p_raw,
                    "quantity": it.get("quantity") or 1,
                    "unit": str(it.get("unit") or unit or "CB").strip(),
                    "delivery_by": str(it.get("delivery_by") or delivery_by or "").strip(),
                    "notes": str(it.get("notes") or "").strip(),
                }
            )
    elif product_name.strip():
        raw_items.append(
            {
                "product": product_name.strip(),
                "quantity": quantity_text.strip() or quantity or 1,
                "unit": unit.strip() or "CB",
                "delivery_by": delivery_by.strip(),
                "notes": additional_notes.strip(),
            }
        )

    if not raw_items:
        return {
            "saved": False,
            "reason": "At least one product item is required.",
        }

    # Check Milk Rusk ambiguity rule across all line items before recording
    for it in raw_items:
        if is_milk_rusk_ambiguous(it["product"]):
            return {
                "saved": False,
                "needs_size_clarification": True,
                "message": (
                    "Milk Rusk do size mein aata hai: 300gm (₹775/CB) aur 275gm (₹695/CB). "
                    "Pehle distributor se exact size poochhein phir order save karein."
                ),
            }

    normalized_items: list[dict[str, Any]] = []
    all_matched_cb = True
    running_total = Decimal("0.00")
    first_matched_id: int | None = None
    first_unit_price: Decimal | None = None
    total_qty_sum = 0
    has_out_of_list = False

    for it in raw_items:
        p_str = it["product"]
        matched = await find_single_product(db, p_str)
        qty_raw = it["quantity"]
        try:
            qty_num = max(1, int(float(str(qty_raw).split()[0])))
        except Exception:
            qty_num = 1
        total_qty_sum += qty_num
        unit_str = str(it.get("unit") or "CB").strip() or "CB"
        item_note = str(it.get("notes") or "").strip()

        if matched is not None:
            if first_matched_id is None:
                first_matched_id = matched.id
            rate = Decimal(str(matched.final_price_inr)).quantize(Decimal("0.01"))
            if first_unit_price is None:
                first_unit_price = rate
            if unit_str.lower() in {"cb", "carton", "cartons", "कार्टन"} and float(rate) > 0:
                running_total += rate * qty_num
            else:
                all_matched_cb = False
        else:
            all_matched_cb = False
            has_out_of_list = True
            if "लिस्ट से बाहर" not in item_note:
                item_note = ("लिस्ट से बाहर" + (f" | {item_note}" if item_note else "")).strip()

        normalized_items.append(
            {
                "product": matched.name if matched else p_str,
                "quantity": str(qty_raw),
                "unit": unit_str,
                "delivery_by": str(it.get("delivery_by") or delivery_by or "").strip(),
                "notes": item_note,
            }
        )

    est_total: Decimal | None = running_total.quantize(Decimal("0.01")) if (all_matched_cb and running_total > 0) else None
    item_desc_list = [f"{x['product']} ({x['quantity']} {x['unit']})" for x in normalized_items]
    products_summary = ", ".join(item_desc_list)

    full_addr_parts = [p.strip() for p in [delivery_address, city, state, pincode] if p and p.strip()]
    location_str = ", ".join(full_addr_parts)
    qty_desc = quantity_text.strip() or ", ".join(f"{x['quantity']} {x['unit']}" for x in normalized_items)

    existing: CustomerEnquiry | None = None
    if ctx.call_session_id is not None:
        res = await db.execute(
            select(CustomerEnquiry)
            .where(
                CustomerEnquiry.call_session_id == ctx.call_session_id,
                CustomerEnquiry.lead_category == "order",
            )
            .order_by(CustomerEnquiry.id.desc())
            .limit(1)
        )
        existing = res.scalar_one_or_none()

    total_note = f" | Verified CB Total (Incl. Tax): {format_inr(est_total)}" if est_total else ""
    summary = (
        f"Order by {customer_name.strip() or 'Distributor'} ({city.strip() or 'City N/A'}): "
        f"{products_summary}.{total_note}"
    )

    is_new = existing is None
    if existing is None:
        code = await _next_enquiry_code(db)
        order = CustomerEnquiry(
            enquiry_code=code,
            call_session_id=ctx.call_session_id,
            customer_name=customer_name.strip(),
            phone_number=effective_phone,
            requirement_type="Distributor CB Order" if not has_out_of_list else "Distributor Order (Incl. Out-of-List)",
            order_purpose=purpose_clean,
            business_name=business_name.strip() or customer_name.strip(),
            product_interested=products_summary[:200],
            product_id=first_matched_id,
            brand_preference="SDZ Foods Products",
            quantity=total_qty_sum,
            quantity_text=qty_desc[:160],
            unit_price_inr=first_unit_price if len(normalized_items) == 1 else None,
            estimated_total_inr=est_total,
            budget_inr=est_total,
            order_items_json=normalized_items,
            delivery_location=delivery_address.strip() or location_str,
            delivery_city=city.strip(),
            delivery_state=state.strip(),
            delivery_pincode=pincode.strip(),
            additional_instructions=additional_notes.strip(),
            requirement=f"{products_summary} -> {delivery_by or location_str}".strip(" ->"),
            ai_summary=summary,
            action_required="SDZ Foods team: verify availability & confirm order with distributor",
            lead_category="order",
            callback_requested=True,
            customer_confirmed=bool(customer_confirmed),
            follow_up_required=True,
            status="new",
        )
        db.add(order)
    else:
        order = existing
        if customer_name.strip():
            order.customer_name = customer_name.strip()
        if effective_phone:
            order.phone_number = effective_phone
        order.order_purpose = purpose_clean
        order.product_interested = products_summary[:200]
        if first_matched_id:
            order.product_id = first_matched_id
        order.quantity = total_qty_sum
        order.quantity_text = qty_desc[:160]
        order.order_items_json = normalized_items
        if est_total is not None:
            order.estimated_total_inr = est_total
            order.budget_inr = est_total
        if city.strip():
            order.delivery_city = city.strip()
        if delivery_address.strip():
            order.delivery_location = delivery_address.strip()
        if additional_notes.strip():
            order.additional_instructions = additional_notes.strip()
        order.ai_summary = summary
        order.customer_confirmed = bool(customer_confirmed or order.customer_confirmed)

    if ctx.call_session_id is not None:
        sess = await db.get(CallSession, ctx.call_session_id)
        if sess is not None:
            sess.call_outcome_status = "connected"
            if city.strip() and not sess.distributor_city:
                sess.distributor_city = city.strip()
            if customer_name.strip() and not sess.customer_name:
                sess.customer_name = customer_name.strip()

    await db.commit()
    await db.refresh(order)

    deliveries = []
    if is_new:
        deliveries = await enqueue_and_dispatch_owner_notifications(db, order)
        await state_store.publish_event(
            "enquiry_created",
            {
                "id": order.id,
                "enquiry_code": order.enquiry_code,
                "customer_name": order.customer_name,
                "lead_category": "order",
                "product_interested": order.product_interested,
            },
        )

    return {
        "saved": True,
        "order_request_id": order.enquiry_code,
        "enquiry_id": order.enquiry_code,
        "order_items": normalized_items,
        "contains_out_of_list_item": has_out_of_list,
        "verified_total_inr": float(est_total) if est_total else None,
        "verified_total_formatted": format_inr(est_total) if est_total else None,
        "order_status_note": (
            "Order request noted (`saved=true`). NOT yet confirmed/dispatched — "
            "repeat order back cleanly if not already confirmed, then say: "
            "'Ji, maine aapki order details note kar li hain. Hamari team order availability aur final confirmation ke liye aapse contact karegi.'"
        ),
        "notifications": [
            {"channel": d.channel, "status": d.status, "error": d.last_error}
            for d in deliveries
        ],
    }


async def create_wholesale_enquiry(
    db: AsyncSession,
    ctx: ToolRuntimeContext,
    business_name: str,
    customer_name: str,
    product_requirement: str,
    approximate_quantity: str,
    delivery_city: str,
    phone_number: str = "",
    additional_notes: str = "",
) -> dict[str, Any]:
    """Section 6 Wholesale & Bulk Orders: Record bulk inquiry for SDZ Foods sales team."""
    effective_phone = _clean_phone(phone_number) or _clean_phone(ctx.caller_number) or phone_number.strip()
    code = await _next_enquiry_code(db)
    enquiry = CustomerEnquiry(
        enquiry_code=code,
        call_session_id=ctx.call_session_id,
        customer_name=customer_name.strip(),
        phone_number=effective_phone,
        requirement_type="Wholesale / Bulk",
        order_purpose="wholesale",
        business_name=business_name.strip(),
        product_interested=product_requirement.strip(),
        quantity_text=approximate_quantity.strip(),
        delivery_city=delivery_city.strip(),
        delivery_location=delivery_city.strip(),
        additional_instructions=additional_notes.strip(),
        requirement=f"Wholesale: {business_name.strip()} needs {approximate_quantity.strip()} of {product_requirement.strip()} in {delivery_city.strip()}",
        ai_summary=f"Bulk/Wholesale inquiry from {customer_name.strip()} ({business_name.strip()}), Qty: {approximate_quantity.strip()}, City: {delivery_city.strip()}.",
        action_required="SDZ Foods sales team: share bulk pricing & wholesale options",
        lead_category="wholesale_lead",
        callback_requested=True,
        customer_confirmed=True,
        follow_up_required=True,
        status="callback_pending",
    )
    db.add(enquiry)
    await db.commit()
    await db.refresh(enquiry)

    cb = CallbackRequest(
        enquiry_id=enquiry.id,
        call_session_id=ctx.call_session_id,
        customer_name=f"{customer_name.strip()} ({business_name.strip()})".strip(" ()"),
        phone_number=effective_phone,
        reason=f"Wholesale inquiry: {product_requirement.strip()} ({approximate_quantity.strip()}) — {delivery_city.strip()}",
        preferred_time="Sales team follow-up",
        priority="high",
        transfer_attempted=False,
        status="pending",
    )
    db.add(cb)
    await db.commit()
    await db.refresh(cb)

    deliveries = await enqueue_and_dispatch_owner_notifications(db, enquiry, callback=cb)
    await state_store.publish_event(
        "enquiry_created",
        {
            "id": enquiry.id,
            "enquiry_code": enquiry.enquiry_code,
            "customer_name": enquiry.customer_name,
            "lead_category": "wholesale_lead",
        },
    )
    return {
        "saved": True,
        "wholesale_lead_id": enquiry.enquiry_code,
        "enquiry_id": enquiry.enquiry_code,
        "callback_id": cb.id,
        "instruction": "Say: 'Ji, bulk order ke liye hamari sales team aapko special pricing aur available options ke baare mein guide karegi.' Do NOT promise unauthorized discounts.",
        "notifications": [
            {"channel": d.channel, "status": d.status, "error": d.last_error}
            for d in deliveries
        ],
    }


async def log_customer_complaint(
    db: AsyncSession,
    ctx: ToolRuntimeContext,
    customer_name: str,
    complaint_details: str,
    phone_number: str = "",
    order_reference: str = "",
    priority: str = "urgent",
) -> dict[str, Any]:
    """Section 7 Customer Complaints: Record complaint empathetically and alert support team immediately."""
    effective_phone = _clean_phone(phone_number) or _clean_phone(ctx.caller_number) or phone_number.strip()
    code = await _next_enquiry_code(db)
    enquiry = CustomerEnquiry(
        enquiry_code=code,
        call_session_id=ctx.call_session_id,
        customer_name=customer_name.strip(),
        phone_number=effective_phone,
        requirement_type="Complaint",
        product_interested=order_reference.strip() or "Customer Support Complaint",
        order_reference=order_reference.strip(),
        complaint_details=complaint_details.strip(),
        requirement=complaint_details.strip(),
        ai_summary=f"Complaint from {customer_name.strip() or 'Customer'}: {complaint_details.strip()}",
        action_required="Urgent SDZ Foods customer support complaint resolution",
        lead_category="complaint",
        callback_requested=True,
        customer_confirmed=True,
        follow_up_required=True,
        status="callback_pending",
    )
    db.add(enquiry)
    await db.commit()
    await db.refresh(enquiry)

    cb = CallbackRequest(
        enquiry_id=enquiry.id,
        call_session_id=ctx.call_session_id,
        customer_name=customer_name.strip() or "Customer",
        phone_number=effective_phone,
        reason=f"COMPLAINT ({order_reference.strip() or 'No Order Ref'}): {complaint_details.strip()}",
        preferred_time="Immediate resolution",
        priority=priority if priority in {"normal", "high", "urgent"} else "urgent",
        transfer_attempted=False,
        status="pending",
    )
    db.add(cb)
    await db.commit()
    await db.refresh(cb)

    deliveries = await enqueue_and_dispatch_owner_notifications(db, enquiry, callback=cb)
    await state_store.publish_event(
        "callback_created",
        {
            "id": cb.id,
            "enquiry_code": enquiry.enquiry_code,
            "customer_name": cb.customer_name,
            "priority": cb.priority,
        },
    )
    return {
        "saved": True,
        "complaint_id": enquiry.enquiry_code,
        "enquiry_id": enquiry.enquiry_code,
        "callback_id": cb.id,
        "instruction": "Say empathetically: 'Ji, aapko hui pareshani ke liye humein khed hai. Main aapki complaint note kar rahi hoon, hamari team is par aapse jald contact karegi.'",
        "notifications": [
            {"channel": d.channel, "status": d.status, "error": d.last_error}
            for d in deliveries
        ],
    }


async def request_manager_callback(
    db: AsyncSession,
    ctx: ToolRuntimeContext,
    customer_name: str,
    reason: str,
    phone_number: str = "",
    preferred_time: str = "As soon as possible",
    priority: str = "high",
) -> dict[str, Any]:
    """Schedule a callback when customer requires senior team verification or escalation."""
    settings = get_settings()
    store_setting = await db.get(StoreSetting, 1)
    manager_phone = (
        (store_setting.manager_phone if store_setting and store_setting.manager_phone else "")
        or settings.manager_phone_number
    )
    effective_phone = _clean_phone(phone_number) or _clean_phone(ctx.caller_number) or phone_number.strip()
    code = await _next_enquiry_code(db)
    enquiry = CustomerEnquiry(
        enquiry_code=code,
        call_session_id=ctx.call_session_id,
        customer_name=customer_name.strip() or "Customer",
        phone_number=effective_phone,
        requirement_type="Senior Team Escalation",
        product_interested="Senior Team / Sales Verification",
        requirement=reason.strip(),
        ai_summary=f"Callback requested: {reason.strip()}",
        action_required="SDZ Foods senior team callback required",
        lead_category="inquiry",
        callback_requested=True,
        follow_up_required=True,
        status="callback_pending",
    )
    db.add(enquiry)
    await db.commit()
    await db.refresh(enquiry)

    cb = CallbackRequest(
        enquiry_id=enquiry.id,
        call_session_id=ctx.call_session_id,
        customer_name=enquiry.customer_name,
        phone_number=effective_phone,
        reason=reason.strip(),
        preferred_time=preferred_time or "As soon as possible",
        priority=priority if priority in {"normal", "high", "urgent"} else "high",
        assigned_manager_phone=manager_phone,
        transfer_attempted=False,
        status="pending",
    )
    db.add(cb)
    await db.commit()
    await db.refresh(cb)

    deliveries = await enqueue_and_dispatch_owner_notifications(db, enquiry, callback=cb)
    return {
        "saved": True,
        "scheduled": True,
        "callback_id": cb.id,
        "enquiry_id": enquiry.enquiry_code,
        "notifications": [
            {"channel": d.channel, "status": d.status, "error": d.last_error}
            for d in deliveries
        ],
    }


async def note_customer_request(
    db: AsyncSession,
    ctx: ToolRuntimeContext,
    request_summary: str,
    customer_name: str = "",
    requested_item: str = "",
    quantity_text: str = "",
    unit: str = "CB",
    phone_number: str = "",
    preferred_date_or_time: str = "",
    delivery_city_or_address: str = "",
    customization_or_notes: str = "",
    questions_to_answer: str = "",
    request_type: str = "unlisted_request",
) -> dict[str, Any]:
    """
    Note ANY out-of-catalog item ('लिस्ट से बाहर'), rate/scheme question, order change/cancel,
    custom cake/rusk/biscuit requirement, or general request. Never leaves any caller demand unrecorded.
    """
    effective_phone = (
        _clean_phone(phone_number) or _clean_phone(ctx.caller_number) or phone_number.strip()
    )
    item_clean = requested_item.strip()
    matched = await find_single_product(db, item_clean) if item_clean else None

    req_type_norm = (request_type or "unlisted_request").strip().lower()
    if req_type_norm == "custom_order":
        req_label = "Out-of-List Order (लिस्ट से बाहर)" if matched is None else "Distributor Custom Order"
        lead_cat = "custom_request" if matched is None else "order"
    elif req_type_norm in {"order_change", "order_cancel"}:
        req_label = "Order Modify / Cancel"
        lead_cat = "custom_request"
    elif req_type_norm == "rate_or_scheme_question":
        req_label = "Rate / Scheme / Stock Question"
        lead_cat = "custom_request"
    elif req_type_norm == "customization":
        req_label = "Custom Request / Modification"
        lead_cat = "custom_request"
    elif req_type_norm == "feedback":
        req_label = "Customer Feedback / Note"
        lead_cat = "custom_request"
    elif req_type_norm == "general_inquiry":
        req_label = "General Customer Request"
        lead_cat = "custom_request"
    else:
        req_label = "Out-of-List Request (लिस्ट से बाहर)" if matched is None else "Special Note"
        lead_cat = "custom_request"

    notes_parts = [p for p in [customization_or_notes.strip(), preferred_date_or_time.strip()] if p]
    if matched is None and item_clean:
        notes_parts.insert(0, "लिस्ट से बाहर")
    notes_joined = " | ".join(notes_parts)

    items_json = (
        [
            {
                "product": matched.name if matched else item_clean,
                "quantity": quantity_text.strip() or "1",
                "unit": unit.strip() or "CB",
                "delivery_by": preferred_date_or_time.strip(),
                "notes": notes_joined,
            }
        ]
        if item_clean
        else []
    )

    code = await _next_enquiry_code(db)
    summary = request_summary.strip() or f"{item_clean or 'Customer requirement'} {quantity_text.strip()}".strip()
    enquiry = CustomerEnquiry(
        enquiry_code=code,
        call_session_id=ctx.call_session_id,
        customer_name=customer_name.strip() or "Distributor / Caller",
        phone_number=effective_phone,
        requirement_type=req_label,
        order_purpose="wholesale",
        product_interested=(matched.name if matched else item_clean) or "Out-of-List / Special Request",
        product_id=matched.id if matched else None,
        brand_preference="SDZ Foods Products",
        quantity=1,
        quantity_text=quantity_text.strip(),
        order_items_json=items_json,
        delivery_location=delivery_city_or_address.strip(),
        delivery_city=delivery_city_or_address.strip(),
        customer_message=summary,
        questions_to_answer=questions_to_answer.strip() or (summary if req_type_norm == "rate_or_scheme_question" else ""),
        additional_instructions=notes_joined,
        requirement=summary,
        ai_summary=(
            f"Noted request from {customer_name.strip() or 'Caller'}: {summary}"
            + (f" ({'लिस्ट से बाहर: ' if matched is None else ''}{item_clean})" if item_clean else "")
        ),
        action_required="SDZ Foods team: verify & respond to noted request / question",
        lead_category=lead_cat,
        callback_requested=True,
        customer_confirmed=True,
        follow_up_required=True,
        status="callback_pending",
    )
    db.add(enquiry)
    await db.commit()
    await db.refresh(enquiry)

    if ctx.call_session_id is not None:
        sess = await db.get(CallSession, ctx.call_session_id)
        if sess is not None:
            sess.call_outcome_status = sess.call_outcome_status or "connected"
            if questions_to_answer.strip():
                existing_q = (sess.questions_to_answer or "").strip()
                q_new = questions_to_answer.strip()
                sess.questions_to_answer = f"{existing_q}; {q_new}".strip("; ") if existing_q else q_new
            await db.commit()

    cb = CallbackRequest(
        enquiry_id=enquiry.id,
        call_session_id=ctx.call_session_id,
        customer_name=enquiry.customer_name,
        phone_number=effective_phone,
        reason=f"[{req_label}] {item_clean or summary}"[:300],
        preferred_time=preferred_date_or_time.strip() or "SDZ team follow-up",
        priority="high",
        transfer_attempted=False,
        status="pending",
    )
    db.add(cb)
    await db.commit()
    await db.refresh(cb)

    deliveries = await enqueue_and_dispatch_owner_notifications(db, enquiry, callback=cb)
    await state_store.publish_event(
        "enquiry_created",
        {
            "id": enquiry.id,
            "enquiry_code": enquiry.enquiry_code,
            "customer_name": enquiry.customer_name,
            "lead_category": enquiry.lead_category,
            "product_interested": enquiry.product_interested,
        },
    )
    return {
        "saved": True,
        "noted": True,
        "in_catalog": matched is not None,
        "out_of_list_tag": None if matched is not None else "लिस्ट से बाहर",
        "enquiry_id": enquiry.enquiry_code,
        "callback_id": cb.id,
        "instruction": (
            "Tell the caller politely: 'मैंने यह नोट कर लिया है' or 'मैं कन्फ़र्म करके आपको बताती हूँ।' — never guess unverified prices."
        ),
        "notifications": [
            {"channel": d.channel, "status": d.status, "error": d.last_error}
            for d in deliveries
        ],
    }


async def record_distributor_call_outcome(
    db: AsyncSession,
    ctx: ToolRuntimeContext,
    call_status: str,
    order_received: bool = False,
    callback_time: str = "",
    questions_to_answer: str = "",
    alternate_phone: str = "",
    notes: str = "",
    summary: str = "",
) -> dict[str, Any]:
    """
    Record structured daily morning distributor call outcome:
    connected (incl. no order today), no_answer (voicemail), busy_callback, or wrong_number.
    """
    status_norm = (call_status or "connected").strip().lower()
    if status_norm not in {"connected", "no_answer", "busy_callback", "wrong_number"}:
        status_norm = "connected"

    effective_phone = _clean_phone(alternate_phone) or _clean_phone(ctx.caller_number) or ""
    cust_name = "Distributor"

    if ctx.call_session_id is not None:
        sess = await db.get(CallSession, ctx.call_session_id)
        if sess is not None:
            sess.call_outcome_status = status_norm
            if callback_time.strip():
                sess.callback_time = callback_time.strip()
            if questions_to_answer.strip():
                existing_q = (sess.questions_to_answer or "").strip()
                q_new = questions_to_answer.strip()
                sess.questions_to_answer = f"{existing_q}; {q_new}".strip("; ") if existing_q else q_new
            if summary.strip():
                sess.ai_summary = summary.strip()
            if sess.customer_name:
                cust_name = sess.customer_name
            await db.commit()

    created_code = None
    needs_followup_record = bool(
        callback_time.strip()
        or questions_to_answer.strip()
        or status_norm in {"busy_callback", "wrong_number"}
    )
    if needs_followup_record:
        code = await _next_enquiry_code(db)
        created_code = code
        req_type = (
            "Busy Callback"
            if status_norm == "busy_callback"
            else ("Wrong Number / Alternate Contact" if status_norm == "wrong_number" else "Rate / Scheme Question")
        )
        enq = CustomerEnquiry(
            enquiry_code=code,
            call_session_id=ctx.call_session_id,
            customer_name=cust_name,
            phone_number=_clean_phone(ctx.caller_number) or effective_phone,
            alternate_phone=_clean_phone(alternate_phone),
            requirement_type=req_type,
            product_interested="Daily Distributor Call Outcome",
            questions_to_answer=questions_to_answer.strip(),
            callback_time=callback_time.strip(),
            additional_instructions=notes.strip(),
            requirement=summary.strip() or f"{req_type}: {callback_time or questions_to_answer or notes}".strip(),
            ai_summary=summary.strip() or f"Call outcome {status_norm}",
            action_required=f"Priya follow-up: {callback_time or questions_to_answer or status_norm}",
            lead_category="inquiry",
            callback_requested=True,
            customer_confirmed=True,
            follow_up_required=True,
            status="callback_pending",
        )
        db.add(enq)
        await db.commit()
        await db.refresh(enq)

        cb = CallbackRequest(
            enquiry_id=enq.id,
            call_session_id=ctx.call_session_id,
            customer_name=cust_name,
            phone_number=enq.phone_number,
            reason=summary.strip() or f"{req_type}: {questions_to_answer or notes}".strip(),
            preferred_time=callback_time.strip() or "ASAP",
            priority="high" if status_norm == "busy_callback" or questions_to_answer.strip() else "normal",
            status="pending",
        )
        db.add(cb)
        await db.commit()
        await enqueue_and_dispatch_owner_notifications(db, enq, callback=cb)

    return {
        "saved": True,
        "call_status": status_norm,
        "order_received": bool(order_received),
        "callback_time": callback_time.strip(),
        "questions_to_answer": questions_to_answer.strip(),
        "enquiry_id": created_code,
    }


async def send_customer_whatsapp_summary(
    db: AsyncSession,
    ctx: ToolRuntimeContext,
    whatsapp_number: str = "",
    customer_name: str = "",
    message_type: str = "requirement_summary",
    summary_text: str = "",
    enquiry_code: str = "",
) -> dict[str, Any]:
    """Send customer WhatsApp summary ONLY if Meta Cloud API is configured & returns sent=true."""
    target_wa = _clean_phone(whatsapp_number) or _clean_phone(ctx.caller_number)
    enquiry: CustomerEnquiry | None = None

    if enquiry_code.strip():
        res = await db.execute(
            select(CustomerEnquiry).where(CustomerEnquiry.enquiry_code == enquiry_code.strip())
        )
        enquiry = res.scalar_one_or_none()

    if enquiry is None and ctx.call_session_id is not None:
        res = await db.execute(
            select(CustomerEnquiry)
            .where(CustomerEnquiry.call_session_id == ctx.call_session_id)
            .order_by(CustomerEnquiry.id.desc())
            .limit(1)
        )
        enquiry = res.scalar_one_or_none()

    if enquiry is None:
        code = await _next_enquiry_code(db)
        fallback_phone = _clean_phone(ctx.caller_number) or target_wa
        enquiry = CustomerEnquiry(
            enquiry_code=code,
            call_session_id=ctx.call_session_id,
            customer_name=customer_name.strip(),
            phone_number=fallback_phone,
            whatsapp_number=target_wa,
            requirement_type="Inquiry",
            product_interested="SDZ Foods Products Inquiry",
            requirement=summary_text.strip(),
            ai_summary=summary_text.strip() or "WhatsApp details requested.",
            action_required="SDZ Foods team follow-up",
            lead_category="inquiry",
            customer_confirmed=True,
            follow_up_required=True,
            status="new",
        )
        db.add(enquiry)
        await db.commit()
        await db.refresh(enquiry)
        await enqueue_and_dispatch_owner_notifications(db, enquiry)

    if not target_wa:
        target_wa = _clean_phone(enquiry.whatsapp_number) or _clean_phone(enquiry.phone_number)

    if not target_wa:
        enquiry.follow_up_required = True
        await db.commit()
        return {"sent": False, "status": "missing_number", "enquiry_id": enquiry.enquiry_code}

    delivery, sent_ok, err_reason = await enqueue_and_dispatch_customer_whatsapp(
        db=db,
        enquiry=enquiry,
        whatsapp_number=target_wa,
        message_type=message_type if message_type in {"requirement_summary", "whatsapp_upload_prompt"} else "requirement_summary",
        custom_summary=summary_text,
    )

    if sent_ok:
        return {
            "sent": True,
            "status": "sent",
            "enquiry_id": enquiry.enquiry_code,
            "whatsapp_number": enquiry.whatsapp_number,
            "provider_message_id": delivery.provider_message_id if delivery else None,
        }

    return {
        "sent": False,
        "status": delivery.status if delivery else "unavailable",
        "enquiry_id": enquiry.enquiry_code,
        "reason": err_reason or "WhatsApp integration is currently unavailable.",
    }


def get_gemini_tool_declarations() -> list[types.Tool]:
    """Official Gemini Live FunctionDeclarations aligned with SDZ Foods Products Master Prompt."""
    declarations = [
        types.FunctionDeclaration(
            name="get_company_information",
            description="Get verified SDZ Foods Products company info, product categories, business hours, delivery policy, and contact details.",
            parameters={"type": "OBJECT", "properties": {}},
        ),
        types.FunctionDeclaration(
            name="search_products",
            description="Search the approved SDZ Foods Products distributor catalog (Milk Rusk 300gm/275gm, Mawa Rusk, 70gm Rusk, Gattu Rusk, Dry Fruits Rusk, Custom Rusk, Suji Rusk, Biscuits & Nan Khatai, Dry Fruits Biscuits, Jeera Khari).",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "query": {"type": "STRING", "description": "Product name e.g. 'Milk Rusk 300gm', 'Mawa Rusk', 'Suji Rusk', 'Jeera Khari', 'Dry Fruits Biscuits'"},
                    "category": {"type": "STRING"},
                    "in_stock_only": {"type": "BOOLEAN"},
                },
            },
        ),
        types.FunctionDeclaration(
            name="get_product_details",
            description="Get approved packet count per CB and tax-inclusive CB rate for a SKU. Note: Milk Rusk requires 300gm or 275gm.",
            parameters={
                "type": "OBJECT",
                "properties": {"product_name_or_sku": {"type": "STRING"}},
                "required": ["product_name_or_sku"],
            },
        ),
        types.FunctionDeclaration(
            name="check_stock",
            description="Check approved CB catalog availability and rate.",
            parameters={
                "type": "OBJECT",
                "properties": {"product_name_or_sku": {"type": "STRING"}},
                "required": ["product_name_or_sku"],
            },
        ),
        types.FunctionDeclaration(
            name="calculate_order_total",
            description="Calculate the exact CB order total ONLY when approved CB catalog rates exist for all items (and Milk Rusk size 300gm/275gm is specified).",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "items": {
                        "type": "ARRAY",
                        "items": {
                            "type": "OBJECT",
                            "properties": {
                                "product_name_or_sku": {"type": "STRING"},
                                "quantity": {"type": "INTEGER"},
                                "unit": {"type": "STRING", "description": "CB / carton"},
                            },
                            "required": ["product_name_or_sku", "quantity"],
                        },
                    }
                },
                "required": ["items"],
            },
        ),
        types.FunctionDeclaration(
            name="create_customer_order",
            description="Save confirmed distributor/customer CB order (single or multi-item via order_items array). Milk Rusk size (300gm vs 275gm) MUST be confirmed first; out-of-list items are tagged 'लिस्ट से बाहर'.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "customer_name": {"type": "STRING"},
                    "phone_number": {"type": "STRING"},
                    "city": {"type": "STRING", "description": "Distributor city / area"},
                    "delivery_by": {"type": "STRING", "description": "When delivery is requested"},
                    "order_items": {
                        "type": "ARRAY",
                        "description": "List of ordered products for multi-item distributor orders",
                        "items": {
                            "type": "OBJECT",
                            "properties": {
                                "product": {"type": "STRING"},
                                "quantity": {"type": "STRING"},
                                "unit": {"type": "STRING", "description": "CB / carton / piece / box / kg"},
                                "delivery_by": {"type": "STRING"},
                                "notes": {"type": "STRING"},
                            },
                            "required": ["product", "quantity"],
                        },
                    },
                    "product_name": {"type": "STRING"},
                    "quantity": {"type": "INTEGER"},
                    "quantity_text": {"type": "STRING"},
                    "unit": {"type": "STRING"},
                    "order_purpose": {"type": "STRING", "description": "wholesale, retail, personal, or business"},
                    "business_name": {"type": "STRING"},
                    "delivery_address": {"type": "STRING"},
                    "state": {"type": "STRING"},
                    "pincode": {"type": "STRING"},
                    "additional_notes": {"type": "STRING"},
                    "customer_confirmed": {"type": "BOOLEAN"},
                },
                "required": ["customer_name", "customer_confirmed"],
            },
        ),
        types.FunctionDeclaration(
            name="create_wholesale_enquiry",
            description="Section 6 Wholesale & Bulk Orders: Record bulk inquiry with business/shop name, contact person, mobile, products, approximate quantity, and delivery city.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "business_name": {"type": "STRING"},
                    "customer_name": {"type": "STRING"},
                    "phone_number": {"type": "STRING"},
                    "product_requirement": {"type": "STRING"},
                    "approximate_quantity": {"type": "STRING"},
                    "delivery_city": {"type": "STRING"},
                    "additional_notes": {"type": "STRING"},
                },
                "required": ["business_name", "customer_name", "product_requirement", "approximate_quantity", "delivery_city"],
            },
        ),
        types.FunctionDeclaration(
            name="log_customer_complaint",
            description="Section 7 Customer Complaints: Record customer complaint empathetically with contact details and optional order reference for immediate team follow-up.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "customer_name": {"type": "STRING"},
                    "phone_number": {"type": "STRING"},
                    "order_reference": {"type": "STRING"},
                    "complaint_details": {"type": "STRING"},
                    "priority": {"type": "STRING", "description": "high or urgent"},
                },
                "required": ["customer_name", "complaint_details"],
            },
        ),
        types.FunctionDeclaration(
            name="note_customer_request",
            description="Note ANY out-of-list item ('लिस्ट से बाहर'), custom item, order cancellation/modification, rate/scheme/stock question, or special note from the caller.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "customer_name": {"type": "STRING"},
                    "phone_number": {"type": "STRING"},
                    "requested_item": {"type": "STRING"},
                    "quantity_text": {"type": "STRING"},
                    "unit": {"type": "STRING"},
                    "request_summary": {"type": "STRING"},
                    "preferred_date_or_time": {"type": "STRING"},
                    "delivery_city_or_address": {"type": "STRING"},
                    "customization_or_notes": {"type": "STRING"},
                    "questions_to_answer": {"type": "STRING"},
                    "request_type": {
                        "type": "STRING",
                        "description": "unlisted_request, custom_order, order_change, order_cancel, rate_or_scheme_question, general_inquiry, or feedback",
                    },
                },
                "required": ["request_summary"],
            },
        ),
        types.FunctionDeclaration(
            name="record_distributor_call_outcome",
            description="Record call outcome for daily morning distributor calls: no order today (connected), busy_callback (with callback_time), wrong_number, no_answer (voicemail), or pending rate/scheme questions.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "call_status": {
                        "type": "STRING",
                        "description": "connected, no_answer, busy_callback, or wrong_number",
                    },
                    "order_received": {"type": "BOOLEAN"},
                    "callback_time": {"type": "STRING"},
                    "questions_to_answer": {"type": "STRING"},
                    "alternate_phone": {"type": "STRING"},
                    "notes": {"type": "STRING"},
                    "summary": {"type": "STRING"},
                },
                "required": ["call_status"],
            },
        ),
        types.FunctionDeclaration(
            name="request_manager_callback",
            description="Escalate unverified product/pricing questions or senior team callbacks to the SDZ Foods Products team.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "customer_name": {"type": "STRING"},
                    "phone_number": {"type": "STRING"},
                    "reason": {"type": "STRING"},
                    "preferred_time": {"type": "STRING"},
                    "priority": {"type": "STRING"},
                },
                "required": ["customer_name", "reason"],
            },
        ),
        types.FunctionDeclaration(
            name="transfer_to_manager",
            description="Attempt live phone transfer to the human executive / sales team when configured and necessary.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "reason": {"type": "STRING"},
                    "urgency": {"type": "STRING"},
                    "summary": {"type": "STRING"},
                },
                "required": ["reason"],
            },
        ),
        types.FunctionDeclaration(
            name="send_customer_whatsapp_summary",
            description="Optional: Send order/inquiry summary on WhatsApp ONLY if integration is connected and customer agrees. Never claim sent unless sent=true.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "whatsapp_number": {"type": "STRING"},
                    "customer_name": {"type": "STRING"},
                    "summary_text": {"type": "STRING"},
                    "enquiry_code": {"type": "STRING"},
                },
                "required": ["whatsapp_number"],
            },
        ),
        types.FunctionDeclaration(
            name="end_call",
            description="Hang up gracefully AFTER speaking the closing thank-you line when the inquiry/order is completed or caller says goodbye.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "call_classification": {"type": "STRING", "description": "order, wholesale_lead, complaint, inquiry, or caller_ended"},
                    "reason": {"type": "STRING"},
                },
                "required": ["call_classification", "reason"],
            },
        ),
    ]
    return [types.Tool(function_declarations=declarations)]


async def execute_gemini_tool(
    name: str,
    args: dict[str, Any] | None,
    ctx: ToolRuntimeContext,
) -> dict[str, Any]:
    """Execute a named SDZ Foods Products tool in an isolated async DB session."""
    params = args or {}
    async with AsyncSessionLocal() as db:
        if name in {"get_company_information", "get_store_information"}:
            return await get_store_information(db)
        if name == "search_products":
            return await search_products(
                db,
                query=params.get("query"),
                category=params.get("category"),
                in_stock_only=bool(params.get("in_stock_only", False)),
                max_budget_inr=params.get("max_budget_inr"),
            )
        if name == "get_product_details":
            return await get_product_details(db, str(params.get("product_name_or_sku", "")))
        if name == "check_stock":
            return await check_stock(db, str(params.get("product_name_or_sku", "")))
        if name == "calculate_order_total":
            return await calculate_order_total(db, list(params.get("items") or []))
        if name in {"create_customer_order", "create_customer_enquiry"}:
            return await create_customer_order(
                db,
                ctx=ctx,
                customer_name=str(params.get("customer_name", "")),
                product_name=str(params.get("product_name") or params.get("product_interested") or ""),
                quantity=int(params.get("quantity") or 1),
                quantity_text=str(params.get("quantity_text", "")),
                unit=str(params.get("unit", "CB")),
                delivery_by=str(params.get("delivery_by", "")),
                order_items=params.get("order_items"),
                order_purpose=str(params.get("order_purpose", "wholesale")),
                phone_number=str(params.get("phone_number", "")),
                delivery_address=str(params.get("delivery_address") or params.get("delivery_location") or ""),
                city=str(params.get("city", "")),
                state=str(params.get("state", "")),
                pincode=str(params.get("pincode", "")),
                business_name=str(params.get("business_name", "")),
                additional_notes=str(params.get("additional_notes") or params.get("additional_instructions") or ""),
                customer_confirmed=bool(params.get("customer_confirmed", True)),
            )
        if name == "create_wholesale_enquiry":
            return await create_wholesale_enquiry(
                db,
                ctx=ctx,
                business_name=str(params.get("business_name", "")),
                customer_name=str(params.get("customer_name", "")),
                phone_number=str(params.get("phone_number", "")),
                product_requirement=str(params.get("product_requirement", "")),
                approximate_quantity=str(params.get("approximate_quantity", "")),
                delivery_city=str(params.get("delivery_city", "")),
                additional_notes=str(params.get("additional_notes", "")),
            )
        if name == "log_customer_complaint":
            return await log_customer_complaint(
                db,
                ctx=ctx,
                customer_name=str(params.get("customer_name", "")),
                phone_number=str(params.get("phone_number", "")),
                order_reference=str(params.get("order_reference", "")),
                complaint_details=str(params.get("complaint_details", "")),
                priority=str(params.get("priority", "urgent")),
            )
        if name == "note_customer_request":
            return await note_customer_request(
                db,
                ctx=ctx,
                request_summary=str(params.get("request_summary") or params.get("requested_item") or "Customer request"),
                customer_name=str(params.get("customer_name", "")),
                requested_item=str(params.get("requested_item", "")),
                quantity_text=str(params.get("quantity_text", "")),
                unit=str(params.get("unit", "CB")),
                phone_number=str(params.get("phone_number", "")),
                preferred_date_or_time=str(params.get("preferred_date_or_time", "")),
                delivery_city_or_address=str(params.get("delivery_city_or_address", "")),
                customization_or_notes=str(params.get("customization_or_notes", "")),
                questions_to_answer=str(params.get("questions_to_answer", "")),
                request_type=str(params.get("request_type", "unlisted_request")),
            )
        if name == "record_distributor_call_outcome":
            return await record_distributor_call_outcome(
                db,
                ctx=ctx,
                call_status=str(params.get("call_status", "connected")),
                order_received=bool(params.get("order_received", False)),
                callback_time=str(params.get("callback_time", "")),
                questions_to_answer=str(params.get("questions_to_answer", "")),
                alternate_phone=str(params.get("alternate_phone", "")),
                notes=str(params.get("notes", "")),
                summary=str(params.get("summary", "")),
            )
        if name == "request_manager_callback":
            return await request_manager_callback(
                db,
                ctx=ctx,
                customer_name=str(params.get("customer_name", "Customer")),
                phone_number=str(params.get("phone_number", "")),
                reason=str(params.get("reason", "Team callback requested")),
                preferred_time=str(params.get("preferred_time", "As soon as possible")),
                priority=str(params.get("priority", "high")),
            )
        if name == "transfer_to_manager":
            if ctx.transfer_handler is not None:
                return await ctx.transfer_handler(
                    str(params.get("reason", "Customer requested senior team")),
                    str(params.get("urgency", "high")),
                    str(params.get("summary", "")),
                )
            return {
                "status": "unavailable",
                "transferred": False,
                "message": "Live transfer is unavailable; record callback via request_manager_callback.",
            }
        if name == "send_customer_whatsapp_summary":
            return await send_customer_whatsapp_summary(
                db,
                ctx=ctx,
                whatsapp_number=str(params.get("whatsapp_number", "")),
                customer_name=str(params.get("customer_name", "")),
                message_type=str(params.get("message_type", "requirement_summary")),
                summary_text=str(params.get("summary_text", "")),
                enquiry_code=str(params.get("enquiry_code", "")),
            )
        if name == "end_call":
            classification = str(params.get("call_classification", "caller_ended"))
            reason = str(params.get("reason", "Call completed"))
            if ctx.end_call_handler is not None:
                return await ctx.end_call_handler(classification, reason)
            return {"ending": True, "call_classification": classification, "reason": reason}

        return {"error": f"Unknown tool '{name}'"}
