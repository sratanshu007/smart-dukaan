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
) -> dict[str, Any]:
    """Search the Smart Dukaan product catalogue."""
    items = await search_products_db(
        db,
        query=query,
        category=category,
        brand=brand,
        max_budget_inr=max_budget_inr,
        min_budget_inr=min_budget_inr,
        in_stock_only=in_stock_only,
        limit=min(max(limit, 1), 10),
    )
    return {
        "found": len(items) > 0,
        "count": len(items),
        "products": items,
        "inventory_disclaimer": "Demo Smart Dukaan catalogue figures.",
    }


async def get_product_details(db: AsyncSession, product_name_or_sku: str) -> dict[str, Any]:
    """Get complete specifications, warranty, offers, and pricing for a product."""
    product = await find_single_product(db, product_name_or_sku)
    if not product:
        return {
            "found": False,
            "message": f"Product '{product_name_or_sku}' was not found in Smart Dukaan's catalogue.",
        }
    return {"found": True, "product": serialize_product(product)}


async def check_stock(db: AsyncSession, product_name_or_sku: str) -> dict[str, Any]:
    """Check current stock availability for a product or variant."""
    matches = await search_products_db(db, query=product_name_or_sku, limit=3)
    if not matches:
        return {
            "found": False,
            "in_stock": False,
            "message": f"No product matching '{product_name_or_sku}' was found in the Smart Dukaan catalogue.",
        }
    top = matches[0]
    return {
        "found": True,
        "product_name": top["name"],
        "sku": top["sku"],
        "in_stock": top["in_stock"],
        "stock_quantity": top["stock_quantity"],
        "stock_status": top["stock_status"],
        "selling_price_formatted": top["selling_price_formatted"],
        "other_matches": [
            {
                "name": m["name"],
                "in_stock": m["in_stock"],
                "stock_quantity": m["stock_quantity"],
                "selling_price_formatted": m["selling_price_formatted"],
            }
            for m in matches[1:]
        ],
    }


async def get_product_price(db: AsyncSession, product_name_or_sku: str) -> dict[str, Any]:
    """Get exact MRP, discount offer, and final selling price in INR."""
    matches = await search_products_db(db, query=product_name_or_sku, limit=4)
    if not matches:
        return {
            "found": False,
            "message": f"Cannot confirm price because '{product_name_or_sku}' is not in Smart Dukaan's catalogue.",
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
    """Compare 2 to 4 products or brands side-by-side."""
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
        # Fallback if a single combined string was passed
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
    """Recommend best in-stock products matching customer's need and budget."""
    matches = await search_products_db(
        db,
        query=category_or_need,
        brand=brand_preference,
        max_budget_inr=max_budget_inr,
        in_stock_only=True,
        limit=5,
    )
    if not matches and max_budget_inr is not None:
        # Also return slightly above-budget options clearly labeled so AI can inform honestly
        near_matches = await search_products_db(
            db,
            query=category_or_need,
            brand=brand_preference,
            max_budget_inr=max_budget_inr * 1.15,
            in_stock_only=True,
            limit=3,
        )
        return {
            "found_within_budget": False,
            "requested_budget_inr": max_budget_inr,
            "closest_slightly_above_budget": near_matches,
            "message": (
                f"No exact in-stock match under ₹{int(max_budget_inr):,}. "
                "Share closest options honestly or offer a manager callback."
            ),
        }
    return {
        "found_within_budget": len(matches) > 0,
        "requested_budget_inr": max_budget_inr,
        "recommendations": matches,
    }


async def get_store_information(db: AsyncSession) -> dict[str, Any]:
    """Return Smart Dukaan shop address, opening hours, email, and manager availability."""
    return await get_store_info_dict(db)


async def create_customer_enquiry(
    db: AsyncSession,
    ctx: ToolRuntimeContext,
    customer_name: str,
    product_interested: str,
    requirement: str,
    phone_number: str = "",
    budget_inr: float | None = None,
    quantity: int = 1,
    callback_requested: bool = False,
    action_required: str = "Owner follow-up",
) -> dict[str, Any]:
    """Save a verified customer enquiry and generate owner WhatsApp/SMS notifications."""
    effective_phone = normalize_indian_phone(phone_number or ctx.caller_number) or (
        phone_number or ctx.caller_number or "Not provided"
    )
    matched = await find_single_product(db, product_interested) if product_interested else None
    code = await _next_enquiry_code(db)
    enquiry = CustomerEnquiry(
        enquiry_code=code,
        call_session_id=ctx.call_session_id,
        customer_name=(customer_name or "Valued Customer").strip(),
        phone_number=effective_phone,
        product_interested=product_interested.strip() if product_interested else "General Enquiry",
        product_id=matched.id if matched else None,
        budget_inr=Decimal(str(budget_inr)) if budget_inr is not None else None,
        quantity=max(1, int(quantity or 1)),
        requirement=requirement.strip() if requirement else "Product enquiry via AI phone call",
        ai_summary=f"{customer_name or 'Customer'} enquired about {product_interested or 'products'}. {requirement or ''}".strip(),
        action_required=action_required,
        callback_requested=bool(callback_requested),
        status="callback_pending" if callback_requested else "new",
    )
    db.add(enquiry)
    await db.commit()
    await db.refresh(enquiry)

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
        "enquiry_id": enquiry.enquiry_code,
        "phone_recorded": enquiry.phone_number,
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
    """Schedule a callback request for the store manager and notify owner/manager."""
    settings = get_settings()
    store_setting = await db.get(StoreSetting, 1)
    manager_phone = (
        (store_setting.manager_phone if store_setting and store_setting.manager_phone else "")
        or settings.manager_phone_number
    )
    effective_phone = normalize_indian_phone(phone_number or ctx.caller_number) or (
        phone_number or ctx.caller_number or "Not provided"
    )

    code = await _next_enquiry_code(db)
    enquiry = CustomerEnquiry(
        enquiry_code=code,
        call_session_id=ctx.call_session_id,
        customer_name=(customer_name or "Valued Customer").strip(),
        phone_number=effective_phone,
        product_interested="Manager Callback Request",
        requirement=reason,
        ai_summary=f"Callback requested: {reason}",
        action_required="Manager callback required",
        callback_requested=True,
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
    """Return official Gemini Live FunctionDeclarations for all Smart Dukaan backend functions."""
    declarations = [
        types.FunctionDeclaration(
            name="search_products",
            description="Search Smart Dukaan's product catalogue by keyword, category, brand, or INR budget.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "query": {"type": "STRING", "description": "Search text such as 'Samsung 256 GB phone' or '1.5 ton split AC'"},
                    "category": {"type": "STRING", "description": "Category like Smartphones, Laptops, Televisions, Refrigerators, Air Conditioners, Washing Machines, Headphones, Smartwatches, Home Appliances, Accessories"},
                    "brand": {"type": "STRING", "description": "Brand name like Samsung, LG, Vivo, Sony, Apple, Daikin"},
                    "max_budget_inr": {"type": "NUMBER", "description": "Maximum price in Indian Rupees"},
                    "min_budget_inr": {"type": "NUMBER", "description": "Minimum price in Indian Rupees"},
                    "in_stock_only": {"type": "BOOLEAN", "description": "If true, only return in-stock items"},
                },
            },
        ),
        types.FunctionDeclaration(
            name="get_product_details",
            description="Get full specs, warranty, discount offer, and price for a specific product.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "product_name_or_sku": {"type": "STRING", "description": "Product name, model, or SKU"},
                },
                "required": ["product_name_or_sku"],
            },
        ),
        types.FunctionDeclaration(
            name="check_stock",
            description="Check whether a specific product or storage/model variant is in stock.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "product_name_or_sku": {"type": "STRING", "description": "Product name, model, variant, or SKU"},
                },
                "required": ["product_name_or_sku"],
            },
        ),
        types.FunctionDeclaration(
            name="get_product_price",
            description="Get exact stored MRP, discount offer, and final selling price in INR.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "product_name_or_sku": {"type": "STRING", "description": "Product name, brand+model, or SKU"},
                },
                "required": ["product_name_or_sku"],
            },
        ),
        types.FunctionDeclaration(
            name="compare_products",
            description="Compare two or more products or brands side-by-side based on customer's priority.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "product_names": {
                        "type": "ARRAY",
                        "items": {"type": "STRING"},
                        "description": "List of 2 to 4 product names, models, or brands to compare",
                    },
                    "customer_priority": {"type": "STRING", "description": "What matters most to the customer, e.g. camera, battery, gaming, budget, energy saving"},
                },
                "required": ["product_names"],
            },
        ),
        types.FunctionDeclaration(
            name="recommend_products",
            description="Recommend the best in-stock products matching a customer's need and INR budget.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "category_or_need": {"type": "STRING", "description": "Product type or need, e.g. smartphone, double door fridge, ANC headphones"},
                    "max_budget_inr": {"type": "NUMBER", "description": "Customer's maximum budget in INR"},
                    "brand_preference": {"type": "STRING", "description": "Optional preferred brand"},
                },
                "required": ["category_or_need"],
            },
        ),
        types.FunctionDeclaration(
            name="get_store_information",
            description="Get Smart Dukaan store address, opening hours, support email, and manager availability.",
            parameters={"type": "OBJECT", "properties": {}},
        ),
        types.FunctionDeclaration(
            name="create_customer_enquiry",
            description="Save a customer product enquiry in Smart Dukaan's database and notify the shop owner.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "customer_name": {"type": "STRING", "description": "Customer's name"},
                    "phone_number": {"type": "STRING", "description": "Customer phone number if stated; optional if caller ID is already present"},
                    "product_interested": {"type": "STRING", "description": "Product or category customer wants"},
                    "budget_inr": {"type": "NUMBER", "description": "Customer budget in INR if mentioned"},
                    "quantity": {"type": "INTEGER", "description": "Number of units if mentioned"},
                    "requirement": {"type": "STRING", "description": "Short description of what customer wants to buy or know"},
                    "callback_requested": {"type": "BOOLEAN", "description": "Whether customer wants a callback"},
                    "action_required": {"type": "STRING", "description": "Recommended follow-up action for owner/manager"},
                },
                "required": ["customer_name", "product_interested", "requirement"],
            },
        ),
        types.FunctionDeclaration(
            name="request_manager_callback",
            description="Schedule a callback request for the store manager when manager is unavailable or customer prefers a callback.",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "customer_name": {"type": "STRING", "description": "Customer's name"},
                    "phone_number": {"type": "STRING", "description": "Customer phone number if stated"},
                    "reason": {"type": "STRING", "description": "Why customer needs a manager callback"},
                    "preferred_time": {"type": "STRING", "description": "Preferred callback window"},
                    "priority": {"type": "STRING", "description": "normal, high, or urgent"},
                },
                "required": ["customer_name", "reason"],
            },
        ),
        types.FunctionDeclaration(
            name="transfer_to_manager",
            description=(
                "Attempt a live telephone transfer to the Smart Dukaan human manager. "
                "Use ONLY when the customer explicitly asks to speak to a human/manager OR has a complaint, refund, payment dispute, or warranty escalation. "
                "Wait for the return status and NEVER tell the customer the transfer succeeded unless status is 'transfer_initiated'."
            ),
            parameters={
                "type": "OBJECT",
                "properties": {
                    "reason": {"type": "STRING", "description": "Reason for human transfer"},
                    "urgency": {"type": "STRING", "description": "normal, high, or urgent"},
                    "summary": {"type": "STRING", "description": "Brief summary for the manager"},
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
    """Execute a named Smart Dukaan backend tool inside an isolated DB session."""
    params = args or {}
    async with AsyncSessionLocal() as db:
        if name == "search_products":
            return await search_products(
                db,
                query=params.get("query"),
                category=params.get("category"),
                brand=params.get("brand"),
                max_budget_inr=params.get("max_budget_inr"),
                min_budget_inr=params.get("min_budget_inr"),
                in_stock_only=bool(params.get("in_stock_only", False)),
            )
        if name == "get_product_details":
            return await get_product_details(db, str(params.get("product_name_or_sku", "")))
        if name == "check_stock":
            return await check_stock(db, str(params.get("product_name_or_sku", "")))
        if name == "get_product_price":
            return await get_product_price(db, str(params.get("product_name_or_sku", "")))
        if name == "compare_products":
            raw_names = params.get("product_names") or []
            if isinstance(raw_names, str):
                raw_names = [raw_names]
            return await compare_products(
                db,
                product_names=[str(x) for x in raw_names],
                customer_priority=str(params.get("customer_priority") or "overall value"),
            )
        if name == "recommend_products":
            return await recommend_products(
                db,
                category_or_need=str(params.get("category_or_need", "")),
                max_budget_inr=params.get("max_budget_inr"),
                brand_preference=params.get("brand_preference"),
            )
        if name == "get_store_information":
            return await get_store_information(db)
        if name == "create_customer_enquiry":
            return await create_customer_enquiry(
                db,
                ctx=ctx,
                customer_name=str(params.get("customer_name", "Valued Customer")),
                phone_number=str(params.get("phone_number", "")),
                product_interested=str(params.get("product_interested", "General Enquiry")),
                budget_inr=params.get("budget_inr"),
                quantity=int(params.get("quantity") or 1),
                requirement=str(params.get("requirement", "")),
                callback_requested=bool(params.get("callback_requested", False)),
                action_required=str(params.get("action_required", "Owner follow-up")),
            )
        if name == "request_manager_callback":
            return await request_manager_callback(
                db,
                ctx=ctx,
                customer_name=str(params.get("customer_name", "Valued Customer")),
                phone_number=str(params.get("phone_number", "")),
                reason=str(params.get("reason", "Customer requested manager callback")),
                preferred_time=str(params.get("preferred_time", "As soon as possible")),
                priority=str(params.get("priority", "high")),
            )
        if name == "transfer_to_manager":
            if ctx.transfer_handler is not None:
                return await ctx.transfer_handler(
                    str(params.get("reason", "Customer requested human manager")),
                    str(params.get("urgency", "high")),
                    str(params.get("summary", "")),
                )
            return {
                "status": "unavailable",
                "transferred": False,
                "message": "Live PSTN call transfer is not active on this connection; please offer a callback via request_manager_callback.",
            }

        return {"error": f"Unknown tool '{name}'"}
