from dataclasses import dataclass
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
    end_call_handler: Callable[[str, str], Awaitable[dict[str, Any]]] | None = None


def _clean_phone(phone: str | None) -> str:
    return normalize_indian_phone(phone)


async def _next_enquiry_code(db: AsyncSession) -> str:
    res = await db.execute(select(func.max(CustomerEnquiry.id)))
    max_id = int(res.scalar_one() or 0)
    return f"DD-{10001 + max_id}"


async def get_store_information(db: AsyncSession) -> dict[str, Any]:
    """Return Deific Digital verified company info, supported solutions, hours, and line readiness."""
    return await get_store_info_dict(db)


async def search_services(
    db: AsyncSession,
    query: str | None = None,
    category: str | None = None,
    solution_track: str | None = None,
    limit: int = 6,
) -> dict[str, Any]:
    """Search Deific Digital's verified application & automation capabilities (pricing strictly omitted)."""
    items = await search_products_db(
        db,
        query=query,
        category=category,
        brand=solution_track,
        limit=min(max(limit, 1), 10),
        include_pricing=False,
    )
    return {
        "found": len(items) > 0,
        "count": len(items),
        "services": items,
        "policy": (
            "The exact pricing and delivery timeline can only be confirmed after "
            "understanding complete requirements. Never guess cost, duration, or unverified tech details."
        ),
    }


async def get_service_details(db: AsyncSession, service_name_or_code: str) -> dict[str, Any]:
    """Get verified details for a specific Deific Digital app/automation offering (no pricing)."""
    item = await find_single_product(db, service_name_or_code)
    if not item:
        return {
            "found": False,
            "message": f"No specific offering matching '{service_name_or_code}' was found; capture custom requirements carefully for our team.",
        }
    return {"found": True, "service": serialize_product(item, include_pricing=False)}


async def save_business_lead(
    db: AsyncSession,
    ctx: ToolRuntimeContext,
    customer_name: str = "",
    phone_number: str = "",
    alternate_phone: str = "",
    email: str = "",
    whatsapp_number: str = "",
    requirement_type: str = "Application",
    application_or_automation_details: str = "",
    platform_target: str = "",
    business_problem: str = "",
    expected_solution: str = "",
    important_features: str = "",
    current_workflow_tools: str = "",
    additional_notes: str = "",
    requirement_summary: str = "",
    customer_confirmed: bool = False,
    callback_requested: bool = True,
    follow_up_required: bool = True,
    action_required: str = "Deific Digital team to review lead and contact customer",
) -> dict[str, Any]:
    """
    Save or update a structured Deific Digital lead following Section 11 Internal Lead Checklist.
    Leaves any unprovided fields blank — never invents missing details.
    """
    caller_clean = _clean_phone(phone_number) or _clean_phone(ctx.caller_number) or phone_number.strip()
    alt_clean = _clean_phone(alternate_phone) or alternate_phone.strip()
    wa_clean = _clean_phone(whatsapp_number) or whatsapp_number.strip()
    email_clean = email.strip()

    existing_lead: CustomerEnquiry | None = None
    if ctx.call_session_id is not None:
        res = await db.execute(
            select(CustomerEnquiry)
            .where(CustomerEnquiry.call_session_id == ctx.call_session_id)
            .order_by(CustomerEnquiry.id.desc())
            .limit(1)
        )
        existing_lead = res.scalar_one_or_none()

    req_type_norm = (requirement_type or "Application").strip()
    if req_type_norm.lower() in {"app", "application"}:
        req_type_norm = "Application"
    elif req_type_norm.lower() in {"auto", "automation"}:
        req_type_norm = "Automation"
    elif "both" in req_type_norm.lower():
        req_type_norm = "Both"

    details_clean = application_or_automation_details.strip()
    summary_text = requirement_summary.strip() or " | ".join(
        p
        for p in [
            details_clean,
            f"Problem: {business_problem.strip()}" if business_problem.strip() else "",
            f"Expected: {expected_solution.strip()}" if expected_solution.strip() else "",
        ]
        if p
    )

    ai_summary_parts = [
        f"{customer_name.strip() or 'Caller'} inquired about {req_type_norm}: {details_clean or summary_text or 'Business Inquiry'}."
    ]
    if platform_target.strip():
        ai_summary_parts.append(f"Platform/Target: {platform_target.strip()}.")
    if business_problem.strip():
        ai_summary_parts.append(f"Problem: {business_problem.strip()}.")
    ai_summary = " ".join(ai_summary_parts).strip()

    is_new = existing_lead is None
    if existing_lead is None:
        code = await _next_enquiry_code(db)
        lead = CustomerEnquiry(
            enquiry_code=code,
            call_session_id=ctx.call_session_id,
            customer_name=customer_name.strip(),
            phone_number=caller_clean,
            alternate_phone=alt_clean,
            email=email_clean,
            whatsapp_number=wa_clean,
            requirement_type=req_type_norm,
            product_interested=details_clean or req_type_norm,
            platform_target=platform_target.strip(),
            specifications=important_features.strip(),
            business_problem=business_problem.strip(),
            expected_solution=expected_solution.strip(),
            important_features=important_features.strip(),
            current_workflow_tools=current_workflow_tools.strip(),
            project_application=req_type_norm,
            additional_instructions=additional_notes.strip(),
            requirement=summary_text,
            ai_summary=ai_summary,
            action_required=action_required.strip() or "Deific Digital team to contact customer",
            lead_category="business_lead",
            callback_requested=bool(callback_requested),
            customer_confirmed=bool(customer_confirmed),
            follow_up_required=bool(follow_up_required),
            status="new",
        )
        db.add(lead)
    else:
        lead = existing_lead
        if customer_name.strip():
            lead.customer_name = customer_name.strip()
        if caller_clean:
            lead.phone_number = caller_clean
        if alt_clean:
            lead.alternate_phone = alt_clean
        if email_clean:
            lead.email = email_clean
        if wa_clean:
            lead.whatsapp_number = wa_clean
        if req_type_norm:
            lead.requirement_type = req_type_norm
            lead.project_application = req_type_norm
        if details_clean:
            lead.product_interested = details_clean
        if platform_target.strip():
            lead.platform_target = platform_target.strip()
        if business_problem.strip():
            lead.business_problem = business_problem.strip()
        if expected_solution.strip():
            lead.expected_solution = expected_solution.strip()
        if important_features.strip():
            lead.important_features = important_features.strip()
            lead.specifications = important_features.strip()
        if current_workflow_tools.strip():
            lead.current_workflow_tools = current_workflow_tools.strip()
        if additional_notes.strip():
            lead.additional_instructions = additional_notes.strip()
        if summary_text:
            lead.requirement = summary_text
        lead.ai_summary = ai_summary
        lead.customer_confirmed = bool(customer_confirmed or lead.customer_confirmed)
        lead.callback_requested = bool(callback_requested or lead.callback_requested)
        lead.follow_up_required = bool(follow_up_required)
        if action_required.strip():
            lead.action_required = action_required.strip()

    await db.commit()
    await db.refresh(lead)

    deliveries = []
    if is_new:
        deliveries = await enqueue_and_dispatch_owner_notifications(db, lead)
        await state_store.publish_event(
            "enquiry_created",
            {
                "id": lead.id,
                "enquiry_code": lead.enquiry_code,
                "customer_name": lead.customer_name,
                "requirement_type": lead.requirement_type,
                "product_interested": lead.product_interested,
            },
        )

    any_sent = any(d.status == "sent" for d in deliveries)
    return {
        "saved": True,
        "updated_existing": not is_new,
        "lead_id": lead.enquiry_code,
        "enquiry_id": lead.enquiry_code,
        "customer_confirmed": lead.customer_confirmed,
        "owner_notification_delivered": any_sent,
        "notifications": [
            {"channel": d.channel, "status": d.status, "error": d.last_error}
            for d in deliveries
        ],
        "truthfulness_note": (
            "Lead saved in internal database. Check `notifications`: if external WhatsApp/SMS "
            "status is 'pending', NEVER claim an external message was delivered to the owner — "
            "only state that requirements were noted for the Deific Digital team."
        ),
    }


async def record_owner_message_and_callback(
    db: AsyncSession,
    ctx: ToolRuntimeContext,
    customer_name: str = "",
    phone_number: str = "",
    alternate_phone: str = "",
    message: str = "",
    preferred_time: str = "As soon as possible",
    priority: str = "high",
) -> dict[str, Any]:
    """
    Section 7 Flow: Record a caller's message and callback request for the owner / human team
    when the owner is busy or unavailable to take the call directly.
    """
    settings = get_settings()
    store_setting = await db.get(StoreSetting, 1)
    manager_phone = (
        (store_setting.manager_phone if store_setting and store_setting.manager_phone else "")
        or settings.manager_phone_number
    )
    effective_phone = (
        _clean_phone(phone_number)
        or _clean_phone(ctx.caller_number)
        or phone_number.strip()
    )
    alt_clean = _clean_phone(alternate_phone) or alternate_phone.strip()
    msg_clean = message.strip()

    code = await _next_enquiry_code(db)
    enquiry = CustomerEnquiry(
        enquiry_code=code,
        call_session_id=ctx.call_session_id,
        customer_name=customer_name.strip(),
        phone_number=effective_phone,
        alternate_phone=alt_clean,
        requirement_type="Owner Message",
        product_interested="Message for Owner / Team Callback",
        customer_message=msg_clean,
        requirement=msg_clean or "Customer requested callback from owner/human team",
        ai_summary=f"Owner/Human Request from {customer_name.strip() or 'Caller'}: {msg_clean}".strip(),
        action_required="Pass message to owner / Deific Digital human callback",
        lead_category="owner_message",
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
        customer_name=customer_name.strip() or "Caller",
        phone_number=alt_clean or effective_phone,
        reason=msg_clean or "Caller requested to speak directly with owner / human team",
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

    any_sent = any(d.status == "sent" for d in deliveries)
    return {
        "saved": True,
        "scheduled": True,
        "callback_id": cb.id,
        "lead_id": enquiry.enquiry_code,
        "enquiry_id": enquiry.enquiry_code,
        "phone_recorded": effective_phone,
        "alternate_phone_recorded": alt_clean,
        "owner_notification_delivered": any_sent,
        "notifications": [
            {"channel": d.channel, "status": d.status, "error": d.last_error}
            for d in deliveries
        ],
        "truthfulness_note": (
            "Message noted in database (`saved=true`). Only say you have noted the message "
            "to pass it on; do NOT claim WhatsApp/SMS/CRM alert was delivered externally if status is 'pending'."
        ),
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
    """Send confirmed summary on WhatsApp ONLY if Meta Cloud API integration is configured and succeeds."""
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
            requirement_type="Application",
            product_interested="Business Inquiry",
            requirement=summary_text.strip(),
            ai_summary=summary_text.strip() or "WhatsApp follow-up requested.",
            action_required="Deific Digital team WhatsApp follow-up",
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
        return {
            "sent": False,
            "status": "missing_number",
            "lead_id": enquiry.enquiry_code,
            "manual_follow_up_flagged": True,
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
            "lead_id": enquiry.enquiry_code,
            "whatsapp_number": enquiry.whatsapp_number,
            "provider_message_id": delivery.provider_message_id if delivery else None,
        }

    return {
        "sent": False,
        "status": delivery.status if delivery else "unavailable",
        "lead_id": enquiry.enquiry_code,
        "whatsapp_number": enquiry.whatsapp_number,
        "reason": err_reason or "WhatsApp integration is unavailable.",
        "manual_follow_up_flagged": True,
    }


def get_gemini_tool_declarations() -> list[types.Tool]:
    """Return official Gemini Live FunctionDeclarations aligned with Deific Digital Master Prompt."""
    declarations = [
        types.FunctionDeclaration(
            name="get_company_information",
            description=(
                "Get verified Deific Digital information: company name, capabilities, business hours, "
                "contact info, and whether automated external integrations are active."
            ),
            parameters={"type": "OBJECT", "properties": {}},
        ),
        types.FunctionDeclaration(
            name="search_services",
            description=(
                "Search Deific Digital's verified application and automation solutions catalog "
                "(Android/iOS apps, web apps, e-commerce, CRM, WhatsApp automation, AI calling, chatbots, invoice automation). "
                "Pricing and delivery timelines are never included here."
            ),
            parameters={
                "type": "OBJECT",
                "properties": {
                    "query": {"type": "STRING", "description": "Search keyword such as 'CRM', 'WhatsApp automation', 'Android app', 'invoice automation'"},
                    "category": {"type": "STRING", "description": "Optional solution category"},
                },
            },
        ),
        types.FunctionDeclaration(
            name="save_business_lead",
            description=(
                "Save or update a qualified Deific Digital lead per the Internal Lead Information Checklist "
                "(Call ONLY after summarizing and receiving customer confirmation). Leave unprovided fields empty — NEVER invent data."
            ),
            parameters={
                "type": "OBJECT",
                "properties": {
                    "customer_name": {"type": "STRING", "description": "Customer's full name if stated"},
                    "phone_number": {"type": "STRING", "description": "Incoming or primary phone number if confirmed"},
                    "alternate_phone": {"type": "STRING", "description": "Alternative contact number if customer shared one"},
                    "email": {"type": "STRING", "description": "Email address if customer shared one"},
                    "whatsapp_number": {"type": "STRING", "description": "WhatsApp number if explicitly provided"},
                    "requirement_type": {
                        "type": "STRING",
                        "description": "Must be one of: 'Application', 'Automation', or 'Both'",
                    },
                    "application_or_automation_details": {
                        "type": "STRING",
                        "description": "Type of application (Android/iOS/Web/E-commerce/CRM/Dashboard/Custom) or automation (WhatsApp/AI Calling/Chatbots/CRM/Invoice/Workflow)",
                    },
                    "platform_target": {"type": "STRING", "description": "Target platforms or existing tools/platforms used"},
                    "business_problem": {"type": "STRING", "description": "Main business problem or challenge described by customer"},
                    "expected_solution": {"type": "STRING", "description": "Expected outcome / solution the customer wants"},
                    "important_features": {"type": "STRING", "description": "Required features, target users, or special requirements"},
                    "current_workflow_tools": {"type": "STRING", "description": "Existing system, current workflow, or tools currently used"},
                    "additional_notes": {"type": "STRING", "description": "Any additional customer notes"},
                    "requirement_summary": {"type": "STRING", "description": "Concise natural-language summary of confirmed requirements"},
                    "customer_confirmed": {"type": "BOOLEAN", "description": "True only after customer confirmed the repeated summary"},
                    "callback_requested": {"type": "BOOLEAN", "description": "Whether customer wants a Deific Digital team callback"},
                },
                "required": ["requirement_type", "requirement_summary", "customer_confirmed"],
            },
        ),
        types.FunctionDeclaration(
            name="record_owner_message_and_callback",
            description=(
                "Section 7 Message Taking Flow: Record the customer's message and callback request for the owner / human team "
                "after confirming their message, name, and callback number."
            ),
            parameters={
                "type": "OBJECT",
                "properties": {
                    "customer_name": {"type": "STRING", "description": "Customer's name if provided"},
                    "phone_number": {"type": "STRING", "description": "Customer's current or preferred callback phone number"},
                    "alternate_phone": {"type": "STRING", "description": "Alternative contact number if provided"},
                    "message": {"type": "STRING", "description": "Confirmed customer message for the owner / team"},
                    "preferred_time": {"type": "STRING", "description": "Preferred callback timing if mentioned"},
                    "priority": {"type": "STRING", "description": "normal, high, or urgent"},
                },
                "required": ["message"],
            },
        ),
        types.FunctionDeclaration(
            name="send_customer_whatsapp_summary",
            description=(
                "Optional: Send requirement confirmation on WhatsApp ONLY if integration is connected and customer asked/confirmed. "
                "Never claim sent unless tool returns sent=true."
            ),
            parameters={
                "type": "OBJECT",
                "properties": {
                    "whatsapp_number": {"type": "STRING", "description": "Confirmed WhatsApp number"},
                    "customer_name": {"type": "STRING", "description": "Customer name"},
                    "summary_text": {"type": "STRING", "description": "Confirmed summary text"},
                    "enquiry_code": {"type": "STRING", "description": "Lead ID (e.g. DD-10001)"},
                },
                "required": ["whatsapp_number"],
            },
        ),
        types.FunctionDeclaration(
            name="end_call",
            description=(
                "Execute [END_CALL] to hang up the phone call gracefully. Call this IMMEDIATELY after speaking the closing sentence for: "
                "IVR/recorded systems ('ivr_spam'), telemarketing/promotional spam ('telemarketing'), time-wasting/irrelevant calls ('time_wasting'), "
                "completed owner message ('owner_message'), or completed genuine business inquiry ('genuine_lead'). "
                "Never speak '[END_CALL]' aloud."
            ),
            parameters={
                "type": "OBJECT",
                "properties": {
                    "call_classification": {
                        "type": "STRING",
                        "description": "One of: genuine_lead, owner_message, ivr_spam, telemarketing, time_wasting, caller_ended",
                    },
                    "reason": {
                        "type": "STRING",
                        "description": "Short reason why the call is ending (e.g. 'IVR detected', 'Lead saved and confirmed')",
                    },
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
    """Execute a named Deific Digital backend tool inside an isolated DB session."""
    params = args or {}
    async with AsyncSessionLocal() as db:
        if name in {"get_company_information", "get_store_information"}:
            return await get_store_information(db)
        if name in {"search_services", "search_products"}:
            return await search_services(
                db,
                query=params.get("query"),
                category=params.get("category"),
                solution_track=params.get("brand") or params.get("solution_track"),
            )
        if name in {"get_service_details", "get_product_details"}:
            return await get_service_details(
                db,
                str(params.get("service_name_or_code") or params.get("product_name_or_sku") or ""),
            )
        if name in {"save_business_lead", "create_customer_enquiry"}:
            return await save_business_lead(
                db,
                ctx=ctx,
                customer_name=str(params.get("customer_name", "")),
                phone_number=str(params.get("phone_number", "")),
                alternate_phone=str(params.get("alternate_phone", "")),
                email=str(params.get("email", "")),
                whatsapp_number=str(params.get("whatsapp_number", "")),
                requirement_type=str(params.get("requirement_type", "Application")),
                application_or_automation_details=str(
                    params.get("application_or_automation_details")
                    or params.get("product_interested")
                    or ""
                ),
                platform_target=str(params.get("platform_target", "")),
                business_problem=str(params.get("business_problem", "")),
                expected_solution=str(params.get("expected_solution", "")),
                important_features=str(
                    params.get("important_features") or params.get("specifications") or ""
                ),
                current_workflow_tools=str(params.get("current_workflow_tools", "")),
                additional_notes=str(
                    params.get("additional_notes") or params.get("additional_instructions") or ""
                ),
                requirement_summary=str(
                    params.get("requirement_summary") or params.get("requirement") or ""
                ),
                customer_confirmed=bool(params.get("customer_confirmed", False)),
                callback_requested=bool(params.get("callback_requested", True)),
                follow_up_required=bool(params.get("follow_up_required", True)),
                action_required=str(
                    params.get("action_required", "Deific Digital team to contact customer")
                ),
            )
        if name in {"record_owner_message_and_callback", "request_manager_callback"}:
            return await record_owner_message_and_callback(
                db,
                ctx=ctx,
                customer_name=str(params.get("customer_name", "")),
                phone_number=str(params.get("phone_number", "")),
                alternate_phone=str(params.get("alternate_phone", "")),
                message=str(params.get("message") or params.get("reason") or ""),
                preferred_time=str(params.get("preferred_time", "As soon as possible")),
                priority=str(params.get("priority", "high")),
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
        if name == "end_call":
            classification = str(params.get("call_classification", "caller_ended"))
            reason = str(params.get("reason", "Call completed"))
            if ctx.end_call_handler is not None:
                return await ctx.end_call_handler(classification, reason)
            return {
                "ending": True,
                "call_classification": classification,
                "reason": reason,
            }
        if name == "transfer_to_manager":
            if ctx.transfer_handler is not None:
                return await ctx.transfer_handler(
                    str(params.get("reason", "Customer requested human team")),
                    str(params.get("urgency", "high")),
                    str(params.get("summary", "")),
                )
            return {
                "status": "unavailable",
                "transferred": False,
                "message": "Follow Section 7 Message Taking Flow instead.",
            }

        return {"error": f"Unknown tool '{name}'"}
