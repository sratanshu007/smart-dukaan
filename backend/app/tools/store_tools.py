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
from app.db.models import CallbackRequest, CustomerEnquiry, StoreSetting
from app.services.catalogue import (
    find_single_product,
    get_store_info_dict,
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
    transfer_handler: Callable[[str, str, str], Awaitable[dict[str, Any]]] | None = None


def _clean_phone(phone: str | None) -> str:
    return normalize_indian_phone(phone)


async def _next_enquiry_code(db: AsyncSession) -> str:
    res = await db.execute(select(func.max(CustomerEnquiry.id)))
    max_id = int(res.scalar_one() or 0)
    return f"SD-{10001 + max_id}"


async def search_products(
    db: AsyncSession,
    query: str | None = None,
    category: str | None = None,
    brand: str | None = None,
    max_budget_inr: float | None = None,
    min_budget_inr: float | None = None,
    in_stock_only: bool = False,
    limit: int = 6,
    include_pricing: bool = True,
) -> dict[str, Any]:
    """Search the verified Shree DM Electric Company electrical product catalogue."""
    items = await search_products_db(
        db,
        query=query,
        category=category,
        brand=brand,
        max_budget_inr=max_budget_inr,
        min_budget_inr=min_budget_inr,
        in_stock_only=in_stock_only,
        limit=min(max(limit, 1), 10),
        include_pricing=include_pricing,
    )
    return {
        "found": len(items) > 0,
        "count": len(items),
        "products": items,
        "catalogue_note": (
            "Verified electrical catalogue items. Exact pricing depends on brand, model, and quantity; "
            "quotation executive shares exact pricing."
        ),
    }


async def get_product_details(
    db: AsyncSession,
    product_name_or_sku: str,
    include_pricing: bool = True,
) -> dict[str, Any]:
    """Get complete verified specifications and warranty for an electrical product."""
    product = await find_single_product(db, product_name_or_sku)
    if not product:
        return {
            "found": False,
            "message": f"Product '{product_name_or_sku}' was not found in the verified shop catalogue.",
        }
    return {"found": True, "product": serialize_product(product, include_pricing=include_pricing)}


async def check_stock(
    db: AsyncSession,
    product_name_or_sku: str,
    include_pricing: bool = True,
) -> dict[str, Any]:
    """Check current verified stock availability for an electrical product."""
    matches = await search_products_db(
        db, query=product_name_or_sku, limit=3, include_pricing=include_pricing
    )
    if not matches:
        return {
            "found": False,
            "in_stock": False,
            "message": f"No product matching '{product_name_or_sku}' was found in the verified catalogue. Do not claim stock availability; note requirement for the team.",
        }
    top = matches[0]
    res: dict[str, Any] = {
        "found": True,
        "product_name": top["name"],
        "brand": top["brand"],
        "sku": top["sku"],
        "in_stock": top["in_stock"],
        "stock_quantity": top["stock_quantity"],
        "stock_status": top["stock_status"],
        "other_matches": [
            {
                "name": m["name"],
                "brand": m["brand"],
                "in_stock": m["in_stock"],
                "stock_quantity": m["stock_quantity"],
                **({"selling_price_formatted": m["selling_price_formatted"]} if include_pricing else {}),
            }
            for m in matches[1:]
        ],
    }
    if include_pricing:
        res["selling_price_formatted"] = top["selling_price_formatted"]
    return res


async def get_product_price(db: AsyncSession, product_name_or_sku: str) -> dict[str, Any]:
    """Internal reference lookup for catalogue pricing (not exposed to AI call assistant)."""
    matches = await search_products_db(db, query=product_name_or_sku, limit=4, include_pricing=True)
    if not matches:
        return {
            "found": False,
            "message": f"Cannot confirm price because '{product_name_or_sku}' is not in the shop catalogue.",
        }
    return {
        "found": True,
        "primary_match": {
            "name": matches[0]["name"],
            "brand": matches[0]["brand"],
            "mrp_formatted": matches[0]["mrp_formatted"],
            "discount_label": matches[0]["discount_label"],
            "selling_price_inr": matches[0]["selling_price_inr"],
            "selling_price_formatted": matches[0]["selling_price_formatted"],
            "in_stock": matches[0]["in_stock"],
        },
        "related_models": [
            {
                "name": m["name"],
                "selling_price_formatted": m["selling_price_formatted"],
                "discount_label": m["discount_label"],
                "in_stock": m["in_stock"],
            }
            for m in matches[1:]
        ],
    }


async def compare_products(
    db: AsyncSession,
    product_names: list[str],
    customer_priority: str = "overall value",
) -> dict[str, Any]:
    """Compare 2 to 4 electrical products or brands side-by-side."""
    compared: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for name in product_names[:4]:
        matches = await search_products_db(db, query=name, limit=2)
        for m in matches:
            if m["id"] not in seen_ids:
                seen_ids.add(m["id"])
                compared.append(m)
                break
    if len(compared) < 2 and len(product_names) == 1:
        matches = await search_products_db(db, query=product_names[0], limit=3)
        for m in matches:
            if m["id"] not in seen_ids:
                seen_ids.add(m["id"])
                compared.append(m)
    if not compared:
        return {
            "found": False,
            "message": "Could not find matching products to compare in the catalogue.",
        }
    return {
        "found": True,
        "customer_priority": customer_priority,
        "products_compared": compared,
    }


async def recommend_products(
    db: AsyncSession,
    category_or_need: str,
    max_budget_inr: float | None = None,
    brand_preference: str | None = None,
) -> dict[str, Any]:
    """Internal helper to match products by category, brand, and optional budget."""
    matches = await search_products_db(
        db,
        query=category_or_need,
        brand=brand_preference,
        max_budget_inr=max_budget_inr,
        in_stock_only=True,
        limit=5,
    )
    return {
        "found_within_budget": len(matches) > 0,
        "requested_budget_inr": max_budget_inr,
        "recommendations": matches,
    }


async def get_store_information(db: AsyncSession) -> dict[str, Any]:
    """Return full shop knowledge base info: name, address, hours, categories, brands, contact, WhatsApp, delivery, payment."""
    return await get_store_info_dict(db)


async def create_customer_enquiry(
    db: AsyncSession,
    ctx: ToolRuntimeContext,
    customer_name: str,
    product_interested: str,
    requirement: str,
    phone_number: str = "",
    whatsapp_number: str = "",
    brand_preference: str = "",
    budget_inr: float | None = None,
    quantity: int = 1,
    quantity_text: str = "",
    specifications: str = "",
    project_application: str = "",
    delivery_location: str = "",
    additional_instructions: str = "",
    customer_confirmed: bool = False,
    follow_up_required: bool = True,
    callback_requested: bool = False,
    action_required: str = "Quotation executive to share quotation",
) -> dict[str, Any]:
    """Save or update a structured electrical customer enquiry and notify the owner/quotation executive."""
    effective_phone = _clean_phone(phone_number) or _clean_phone(ctx.caller_number) or (
        phone_number.strip() if phone_number.strip() else "Not provided"
    )
    effective_wa = _clean_phone(whatsapp_number) or (
        whatsapp_number.strip() if whatsapp_number.strip() else ""
    )
    matched = await find_single_product(db, product_interested) if product_interested else None

    existing_enquiry: CustomerEnquiry | None = None
    if ctx.call_session_id is not None:
        res = await db.execute(
            select(CustomerEnquiry)
            .where(CustomerEnquiry.call_session_id == ctx.call_session_id)
            .order_by(CustomerEnquiry.id.desc())
            .limit(1)
        )
        existing_enquiry = res.scalar_one_or_none()

    summary_parts = [
        f"{(customer_name or 'Customer').strip()} requested quotation for {(product_interested or 'electrical products').strip()}."
    ]
    if quantity_text:
        summary_parts.append(f"Qty: {quantity_text.strip()}.")
    elif quantity and quantity > 1:
        summary_parts.append(f"Qty: {quantity}.")
    if brand_preference:
        summary_parts.append(f"Brand: {brand_preference.strip()}.")
    if specifications:
        summary_parts.append(f"Specs: {specifications.strip()}.")
    if delivery_location:
        summary_parts.append(f"Location: {delivery_location.strip()}.")
    if requirement:
        summary_parts.append(requirement.strip())
    ai_summary = " ".join(summary_parts).strip()

    is_new = existing_enquiry is None
    if existing_enquiry is None:
        code = await _next_enquiry_code(db)
        enquiry = CustomerEnquiry(
            enquiry_code=code,
            call_session_id=ctx.call_session_id,
            customer_name=(customer_name or "Valued Customer").strip(),
            phone_number=effective_phone,
            whatsapp_number=effective_wa,
            product_interested=product_interested.strip() if product_interested else "Electrical Product Enquiry",
            product_id=matched.id if matched else None,
            brand_preference=brand_preference.strip(),
            budget_inr=Decimal(str(budget_inr)) if budget_inr is not None else None,
            quantity=max(1, int(quantity or 1)),
            quantity_text=quantity_text.strip(),
            specifications=specifications.strip(),
            project_application=project_application.strip(),
            delivery_location=delivery_location.strip(),
            additional_instructions=additional_instructions.strip(),
            requirement=requirement.strip() if requirement else "Electrical product enquiry via AI phone call",
            ai_summary=ai_summary,
            action_required=action_required.strip() or "Quotation executive to share quotation",
            callback_requested=bool(callback_requested),
            customer_confirmed=bool(customer_confirmed),
            follow_up_required=bool(follow_up_required),
            status="callback_pending" if callback_requested else "new",
        )
        db.add(enquiry)
    else:
        enquiry = existing_enquiry
        if customer_name and customer_name.strip():
            enquiry.customer_name = customer_name.strip()
        if effective_phone and effective_phone != "Not provided":
            enquiry.phone_number = effective_phone
        if effective_wa:
            enquiry.whatsapp_number = effective_wa
        if product_interested and product_interested.strip():
            enquiry.product_interested = product_interested.strip()
        if matched and not enquiry.product_id:
            enquiry.product_id = matched.id
        if brand_preference.strip():
            enquiry.brand_preference = brand_preference.strip()
        if budget_inr is not None:
            enquiry.budget_inr = Decimal(str(budget_inr))
        if quantity and int(quantity) > 1:
            enquiry.quantity = int(quantity)
        if quantity_text.strip():
            enquiry.quantity_text = quantity_text.strip()
        if specifications.strip():
            enquiry.specifications = specifications.strip()
        if project_application.strip():
            enquiry.project_application = project_application.strip()
        if delivery_location.strip():
            enquiry.delivery_location = delivery_location.strip()
        if additional_instructions.strip():
            enquiry.additional_instructions = additional_instructions.strip()
        if requirement.strip():
            enquiry.requirement = requirement.strip()
        enquiry.ai_summary = ai_summary
        if action_required.strip():
            enquiry.action_required = action_required.strip()
        enquiry.customer_confirmed = bool(customer_confirmed or enquiry.customer_confirmed)
        enquiry.follow_up_required = bool(follow_up_required)
        enquiry.callback_requested = bool(callback_requested or enquiry.callback_requested)

    await db.commit()
    await db.refresh(enquiry)

    deliveries = []
    if is_new:
        deliveries = await enqueue_and_dispatch_owner_notifications(db, enquiry)
        await state_store.publish_event(
            "enquiry_created",
            {
                "id": enquiry.id,
                "enquiry_code": enquiry.enquiry_code,
                "customer_name": enquiry.customer_name,
                "product_interested": enquiry.product_interested,
            },
        )

    return {
        "saved": True,
        "updated_existing": not is_new,
        "enquiry_id": enquiry.enquiry_code,
        "phone_recorded": enquiry.phone_number,
        "whatsapp_recorded": enquiry.whatsapp_number,
        "customer_confirmed": enquiry.customer_confirmed,
        "notifications": [
            {"channel": d.channel, "status": d.status, "error": d.last_error}
            for d in deliveries
        ],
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
    """
    Send the confirmed requirement summary (or WhatsApp upload confirmation) to the customer's
    WhatsApp number via the connected WhatsApp Cloud API. Never claims delivery unless status == 'sent'.
    """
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
        fallback_phone = _clean_phone(ctx.caller_number) or target_wa or "Not provided"
        enquiry = CustomerEnquiry(
            enquiry_code=code,
            call_session_id=ctx.call_session_id,
            customer_name=(customer_name or "Valued Customer").strip(),
            phone_number=fallback_phone,
            whatsapp_number=target_wa,
            product_interested="WhatsApp Enquiry",
            requirement=(summary_text or "Customer agreed to share requirement on WhatsApp").strip(),
            ai_summary=(summary_text or "Customer requested WhatsApp follow-up.").strip(),
            action_required=(
                "Awaiting customer requirement on shop WhatsApp; quotation executive to follow up"
                if message_type == "whatsapp_upload_prompt"
                else "Quotation executive to share quotation"
            ),
            customer_confirmed=(message_type != "whatsapp_upload_prompt"),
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
        return {
            "sent": False,
            "status": "missing_number",
            "enquiry_id": enquiry.enquiry_code,
            "manual_follow_up_flagged": True,
            "instruction": (
                "No valid customer WhatsApp number was provided. Politely ask for their 10-digit WhatsApp number "
                "or let them know our team will follow up on their contact number."
            ),
        }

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
            "message": "WhatsApp message delivered successfully to the customer.",
        }

    return {
        "sent": False,
        "status": delivery.status if delivery else "unavailable",
        "enquiry_id": enquiry.enquiry_code,
        "whatsapp_number": enquiry.whatsapp_number,
        "reason": err_reason or "WhatsApp integration is currently unavailable.",
        "manual_follow_up_flagged": True,
        "instruction": (
            "CRITICAL: WhatsApp message was NOT delivered. NEVER tell the customer it was sent. "
            "Politely explain that automatic WhatsApp sending is unavailable right now, and assure them "
            "that your enquiry has been saved and our quotation executive/team will follow up manually."
        ),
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
    """Schedule a callback request for the human manager / quotation executive and notify owner/manager."""
    settings = get_settings()
    store_setting = await db.get(StoreSetting, 1)
    manager_phone = (
        (store_setting.manager_phone if store_setting and store_setting.manager_phone else "")
        or settings.manager_phone_number
    )
    effective_phone = _clean_phone(phone_number) or _clean_phone(ctx.caller_number) or (
        phone_number.strip() if phone_number.strip() else "Not provided"
    )

    code = await _next_enquiry_code(db)
    enquiry = CustomerEnquiry(
        enquiry_code=code,
        call_session_id=ctx.call_session_id,
        customer_name=(customer_name or "Valued Customer").strip(),
        phone_number=effective_phone,
        product_interested="Human Team / Quotation Executive Callback",
        requirement=reason,
        ai_summary=f"Callback requested: {reason}",
        action_required="Human team / quotation executive callback required",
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
        reason=reason,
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
    await state_store.publish_event(
        "callback_created",
        {
            "id": cb.id,
            "enquiry_code": enquiry.enquiry_code,
            "customer_name": cb.customer_name,
            "phone_number": cb.phone_number,
            "priority": cb.priority,
        },
    )
    return {
        "scheduled": True,
        "callback_id": cb.id,
        "enquiry_id": enquiry.enquiry_code,
        "phone_recorded": effective_phone,
        "preferred_time": cb.preferred_time,
        "notifications": [
            {"channel": d.channel, "status": d.status, "error": d.last_error}
            for d in deliveries
        ],
    }


def get_gemini_tool_declarations() -> list[types.Tool]:
    """Return official Gemini Live FunctionDeclarations aligned with the Electrical Shop Calling Assistant."""
    declarations = [
        types.FunctionDeclaration(
            name="get_store_information",
            description=(
                "Get verified shop information from the knowledge base: shop name, address, opening hours, "
                "available electrical product categories, brands dealt in, contact number, official WhatsApp number, "
                "delivery availability, payment options, general business info, and whether automated WhatsApp sending is ready."
            ),
            parameters={"type": "OBJECT", "properties": {}},
        ),
        types.FunctionDeclaration(
            name="search_products",
            description=(
                "Search the verified electrical shop product catalogue by keyword, category, or brand to share basic "
                "verified product info and specifications. Never quote or invent pricing."
            ),
            parameters={
                "type": "OBJECT",
                "properties": {
                    "query": {
                        "type": "STRING",
                        "description": "Search query such as '18W LED panel light', '1200mm BLDC ceiling fan', '2.5 sq mm Polycab wire', or '32A MCB'",
                    },
                    "category": {
                        "type": "STRING",
                        "description": "Category such as LED Panel Lights, LED Bulbs & Battens, Ceiling & Exhaust Fans, Wires & Cables, MCB & Distribution Boards, Modular Switches & Sockets, Inverters & Stabilizers, Conduits & Accessories, Water Heaters & Geysers, Motors, Pumps & Industrial",
                    },
                    "brand": {
                        "type": "STRING",
                        "description": "Brand name such as Philips, Havells, Polycab, Crompton, Schneider Electric, Finolex, Anchor, Legrand, Orient Electric, Atomberg, Luminous, V-Guard",
                    },
                    "in_stock_only": {
                        "type": "BOOLEAN",
                        "description": "If true, only return items marked in stock",
                    },
                },
            },
        ),
        types.FunctionDeclaration(
            name="get_product_details",
            description="Get verified specifications and warranty for a specific electrical product from the catalogue (no pricing).",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "product_name_or_sku": {
                        "type": "STRING",
                        "description": "Product name, model, or SKU",
                    },
                },
                "required": ["product_name_or_sku"],
            },
        ),
        types.FunctionDeclaration(
            name="check_stock",
            description="Check verified catalogue availability for an electrical product without making unverified stock claims.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "product_name_or_sku": {
                        "type": "STRING",
                        "description": "Product name, rating/size variant, or SKU",
                    },
                },
                "required": ["product_name_or_sku"],
            },
        ),
        types.FunctionDeclaration(
            name="create_customer_enquiry",
            description=(
                "Save or update the structured customer electrical enquiry in the database and alert the shop owner / quotation executive. "
                "For full call enquiries, call ONLY AFTER repeating the complete requirement to the customer and receiving confirmation (customer_confirmed=true). "
                "Also use if the customer agrees to send their requirement on WhatsApp or needs quotation follow-up."
            ),
            parameters={
                "type": "OBJECT",
                "properties": {
                    "customer_name": {"type": "STRING", "description": "Customer's full name"},
                    "phone_number": {"type": "STRING", "description": "Customer contact number if stated; optional if caller ID is available"},
                    "whatsapp_number": {"type": "STRING", "description": "Customer WhatsApp number if confirmed/provided"},
                    "product_interested": {"type": "STRING", "description": "Summary of electrical products requested (e.g. '18W LED Panel Lights & Ceiling Fans')"},
                    "brand_preference": {"type": "STRING", "description": "Preferred brands (e.g. 'Philips or Havells') or 'Any'"},
                    "quantity": {"type": "INTEGER", "description": "Total numeric unit count if single item"},
                    "quantity_text": {"type": "STRING", "description": "Human-readable quantity breakdown (e.g. '20 LED panel lights + 10 ceiling fans')"},
                    "specifications": {"type": "STRING", "description": "Technical specs: wattage, size, sq mm, amps/poles, color temp, model, rating"},
                    "project_application": {"type": "STRING", "description": "Project or application (e.g. home renovation, office, shop, factory, construction site)"},
                    "delivery_location": {"type": "STRING", "description": "Delivery city, area, or site location"},
                    "additional_instructions": {"type": "STRING", "description": "Any special customer instructions or urgency"},
                    "requirement": {"type": "STRING", "description": "Complete natural-language requirement summary"},
                    "customer_confirmed": {"type": "BOOLEAN", "description": "True only after repeating complete requirement and customer confirmed it"},
                    "follow_up_required": {"type": "BOOLEAN", "description": "Whether quotation/team follow-up is required (default true)"},
                    "callback_requested": {"type": "BOOLEAN", "description": "True if customer requested a callback or urgent human contact"},
                    "action_required": {"type": "STRING", "description": "Next action for quotation executive (e.g. 'Quotation executive to share quote')"},
                },
                "required": ["customer_name", "product_interested", "requirement"],
            },
        ),
        types.FunctionDeclaration(
            name="send_customer_whatsapp_summary",
            description=(
                "Send the confirmed requirement summary (or a WhatsApp upload prompt if customer agreed to send their list on WhatsApp) "
                "to the customer's confirmed WhatsApp number via the WhatsApp Cloud integration. "
                "Call ONLY after customer agrees and confirms their WhatsApp number. "
                "Wait for the return status: NEVER claim WhatsApp was sent unless 'sent' is true."
            ),
            parameters={
                "type": "OBJECT",
                "properties": {
                    "whatsapp_number": {"type": "STRING", "description": "Customer's confirmed WhatsApp number (10-digit or +91...)"},
                    "customer_name": {"type": "STRING", "description": "Customer's name"},
                    "message_type": {
                        "type": "STRING",
                        "description": "'requirement_summary' after collecting & confirming details on call, or 'whatsapp_upload_prompt' when customer agreed to send their requirement on WhatsApp",
                    },
                    "summary_text": {"type": "STRING", "description": "Optional summary text reinforcing products, quantities, specs, and delivery location"},
                    "enquiry_code": {"type": "STRING", "description": "Existing enquiry ID (e.g. SD-10001) if already created in this call"},
                },
                "required": ["whatsapp_number"],
            },
        ),
        types.FunctionDeclaration(
            name="request_manager_callback",
            description=(
                "Schedule a priority callback with a human team member / quotation executive when live transfer is unavailable "
                "or for complaints, urgent orders, or complex technical enquiries."
            ),
            parameters={
                "type": "OBJECT",
                "properties": {
                    "customer_name": {"type": "STRING", "description": "Customer's name"},
                    "phone_number": {"type": "STRING", "description": "Customer phone number if stated"},
                    "reason": {"type": "STRING", "description": "Why customer needs a human / quotation executive callback"},
                    "preferred_time": {"type": "STRING", "description": "Preferred callback window"},
                    "priority": {"type": "STRING", "description": "normal, high, or urgent"},
                },
                "required": ["customer_name", "reason"],
            },
        ),
        types.FunctionDeclaration(
            name="transfer_to_manager",
            description=(
                "Attempt a live telephone transfer to the human executive / manager. "
                "Use ONLY when the customer explicitly asks to speak to a human/executive OR has a complaint, urgent issue, or complicated technical enquiry. "
                "Wait for the return status and NEVER tell the customer transfer succeeded unless status is 'transfer_initiated'."
            ),
            parameters={
                "type": "OBJECT",
                "properties": {
                    "reason": {"type": "STRING", "description": "Reason for human transfer"},
                    "urgency": {"type": "STRING", "description": "normal, high, or urgent"},
                    "summary": {"type": "STRING", "description": "Brief summary for the team"},
                },
                "required": ["reason"],
            },
        ),
    ]
    return [types.Tool(function_declarations=declarations)]


async def execute_gemini_tool(
    name: str,
    args: dict[str, Any] | None,
    ctx: ToolRuntimeContext,
) -> dict[str, Any]:
    """Execute a named backend tool inside an isolated DB session."""
    params = args or {}
    async with AsyncSessionLocal() as db:
        if name == "search_products":
            return await search_products(
                db,
                query=params.get("query"),
                category=params.get("category"),
                brand=params.get("brand"),
                in_stock_only=bool(params.get("in_stock_only", False)),
                include_pricing=False,
            )
        if name == "get_product_details":
            return await get_product_details(
                db,
                str(params.get("product_name_or_sku", "")),
                include_pricing=False,
            )
        if name == "check_stock":
            return await check_stock(
                db,
                str(params.get("product_name_or_sku", "")),
                include_pricing=False,
            )
        if name == "get_store_information":
            return await get_store_information(db)
        if name == "create_customer_enquiry":
            return await create_customer_enquiry(
                db,
                ctx=ctx,
                customer_name=str(params.get("customer_name", "Valued Customer")),
                phone_number=str(params.get("phone_number", "")),
                whatsapp_number=str(params.get("whatsapp_number", "")),
                product_interested=str(params.get("product_interested", "Electrical Product Enquiry")),
                brand_preference=str(params.get("brand_preference", "")),
                budget_inr=params.get("budget_inr"),
                quantity=int(params.get("quantity") or 1),
                quantity_text=str(params.get("quantity_text", "")),
                specifications=str(params.get("specifications", "")),
                project_application=str(params.get("project_application", "")),
                delivery_location=str(params.get("delivery_location", "")),
                additional_instructions=str(params.get("additional_instructions", "")),
                requirement=str(params.get("requirement", "")),
                customer_confirmed=bool(params.get("customer_confirmed", False)),
                follow_up_required=bool(params.get("follow_up_required", True)),
                callback_requested=bool(params.get("callback_requested", False)),
                action_required=str(
                    params.get("action_required", "Quotation executive to share quotation")
                ),
            )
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
        if name == "request_manager_callback":
            return await request_manager_callback(
                db,
                ctx=ctx,
                customer_name=str(params.get("customer_name", "Valued Customer")),
                phone_number=str(params.get("phone_number", "")),
                reason=str(params.get("reason", "Customer requested quotation / human callback")),
                preferred_time=str(params.get("preferred_time", "As soon as possible")),
                priority=str(params.get("priority", "high")),
            )
        if name == "transfer_to_manager":
            if ctx.transfer_handler is not None:
                return await ctx.transfer_handler(
                    str(params.get("reason", "Customer requested human executive")),
                    str(params.get("urgency", "high")),
                    str(params.get("summary", "")),
                )
            return {
                "status": "unavailable",
                "transferred": False,
                "message": "Live PSTN call transfer is not active on this connection; please offer a callback via request_manager_callback.",
            }

        return {"error": f"Unknown tool '{name}'"}
