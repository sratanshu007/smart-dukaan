import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import json
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_admin
from app.core.config import (
    get_settings,
    resolve_store_address,
    resolve_store_name,
)
from app.core.redis_client import state_store
from app.core.security import decode_access_token
from app.db.base import AsyncSessionLocal, get_db
from app.db.models import (
    AdminUser,
    CallbackRequest,
    CallSession,
    CallTranscriptTurn,
    CustomerEnquiry,
    Distributor,
    DocumentCampaign,
    DocumentContact,
    NotificationDelivery,
    Product,
    StoreSetting,
)
from app.services.catalogue import format_inr, search_products_db, serialize_product
from app.services.document_extractor import (
    build_document_contact_context,
    extract_contacts_from_document,
    resolve_document_mime,
    sync_document_contact_for_session,
)
from uuid import uuid4

from app.services.notifications import (
    attempt_delivery,
    enqueue_and_dispatch_owner_notifications,
    normalize_indian_phone,
)
from app.services.plivo_service import (
    hangup_live_call,
    initiate_plivo_outbound_call,
    probe_plivo_connection,
)
from app.services.summary_service import finalize_call_session
from app.voice.call_bridge import PlivoGeminiCallBridge
from app.voice.free_brain import (
    SUPPORTED_FREE_LLM_PROVIDERS,
    SUPPORTED_FREE_TTS_VOICES,
    probe_free_voice_status,
)
from app.voice.gemini_live import (
    SUPPORTED_LIVE_MODELS,
    SUPPORTED_VOICES,
    probe_gemini_connection,
)
from app.voice.prompts import (
    DEFAULT_AGENT_NAME,
    DEFAULT_DISTRIBUTOR_PRODUCT_LIST,
    DEFAULT_EDITABLE_MASTER_PROMPT,
    build_outbound_opening_line,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])


# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------
class ProductCreate(BaseModel):
    sku: str = Field(min_length=2, max_length=48)
    name: str = Field(min_length=2, max_length=200)
    brand: str = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=120)
    category: str = Field(min_length=2, max_length=80)
    price_inr: float = Field(default=0, ge=0)
    discount_percent: float = Field(default=0, ge=0, le=95)
    discount_label: str = "Tax Included · Approved CB Rate"
    stock_quantity: int = Field(default=100, ge=0)
    specifications: dict[str, Any] = Field(default_factory=dict)
    description: str = ""
    warranty: str = "Best Before per pack"
    highlights: list[str] = Field(default_factory=list)


class ProductUpdate(BaseModel):
    name: str | None = None
    brand: str | None = None
    model: str | None = None
    category: str | None = None
    price_inr: float | None = Field(default=None, ge=0)
    discount_percent: float | None = Field(default=None, ge=0, le=95)
    discount_label: str | None = None
    stock_quantity: int | None = Field(default=None, ge=0)
    in_stock: bool | None = None
    specifications: dict[str, Any] | None = None
    description: str | None = None
    warranty: str | None = None
    highlights: list[str] | None = None
    is_active: bool | None = None


class StoreSettingUpdate(BaseModel):
    store_name: str | None = None
    address: str | None = None
    opening_hours: str | None = None
    support_email: str | None = None
    contact_number: str | None = None
    official_whatsapp_number: str | None = None
    brands_dealt_in: str | None = None
    delivery_availability: str | None = None
    payment_options: str | None = None
    business_info: str | None = None
    greeting_text: str | None = None
    system_prompt_extra: str | None = None
    custom_system_prompt: str | None = None
    custom_catalogue_text: str | None = None
    agent_name: str | None = None
    voice_engine_mode: str | None = None
    free_llm_provider: str | None = None
    ollama_base_url: str | None = None
    ollama_model: str | None = None
    groq_api_key: str | None = None
    groq_model: str | None = None
    free_tts_provider: str | None = None
    free_tts_voice: str | None = None
    free_stt_language: str | None = None
    recording_notice_enabled: bool | None = None
    recording_notice_text: str | None = None
    gemini_model: str | None = None
    gemini_voice: str | None = None
    manager_name: str | None = None
    manager_phone: str | None = None
    manager_available: bool | None = None
    owner_phone: str | None = None
    whatsapp_enabled: bool | None = None
    sms_enabled: bool | None = None
    language_mode: str | None = None


class EnquiryStatusUpdate(BaseModel):
    status: str
    action_required: str | None = None


class CallbackStatusUpdate(BaseModel):
    status: str
    notes: str | None = None


class OutboundCallCreate(BaseModel):
    to_number: str = Field(min_length=10, max_length=32)
    customer_name: str = ""
    distributor_city: str = ""
    distributor_id: int | None = None
    call_purpose: str = "morning_order_call"
    context_note: str = ""
    opening_line: str = ""
    related_enquiry_id: int | None = None
    related_callback_id: int | None = None
    document_contact_id: int | None = None
    ring_timeout: int = Field(default=45, ge=15, le=120)
    max_duration_seconds: int = Field(default=300, ge=60, le=3600)


class DistributorCreate(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    phone_number: str = Field(min_length=10, max_length=32)
    city: str = ""
    area: str = ""
    preferred_call_time: str = "09:30 AM"
    notes: str = ""


class DistributorUpdate(BaseModel):
    name: str | None = None
    phone_number: str | None = None
    city: str | None = None
    area: str | None = None
    preferred_call_time: str | None = None
    notes: str | None = None
    is_active: bool | None = None


class DistributorBatchCallRequest(BaseModel):
    distributor_ids: list[int] | None = None
    delay_seconds: int = Field(default=2, ge=0, le=15)
    context_note: str = ""


def _ser_distributor(d: Distributor) -> dict[str, Any]:
    return {
        "id": d.id,
        "name": d.name,
        "phone_number": d.phone_number,
        "city": d.city,
        "area": d.area,
        "preferred_call_time": d.preferred_call_time,
        "notes": d.notes,
        "is_active": d.is_active,
        "last_called_at": d.last_called_at.isoformat() if d.last_called_at else None,
        "last_call_status": d.last_call_status,
        "created_at": d.created_at.isoformat() if d.created_at else None,
    }


# ---------------------------------------------------------------------------
# Serializers
# ---------------------------------------------------------------------------
def _ser_call(c: CallSession) -> dict[str, Any]:
    return {
        "id": c.id,
        "call_uuid": c.call_uuid,
        "stream_id": c.stream_id,
        "caller_number": c.caller_number,
        "called_number": c.called_number,
        "customer_name": getattr(c, "customer_name", "") or "",
        "customer_phone": (
            getattr(c, "customer_phone", "")
            or (c.called_number if c.direction == "outbound" else c.caller_number)
        ),
        "direction": c.direction,
        "distributor_id": getattr(c, "distributor_id", None),
        "distributor_city": getattr(c, "distributor_city", "") or "",
        "call_outcome_status": getattr(c, "call_outcome_status", "") or "",
        "callback_time": getattr(c, "callback_time", "") or "",
        "questions_to_answer": getattr(c, "questions_to_answer", "") or "",
        "report_json": getattr(c, "report_json", None),
        "outbound_purpose": getattr(c, "outbound_purpose", "") or "",
        "outbound_context": getattr(c, "outbound_context", "") or "",
        "outbound_opening_line": getattr(c, "outbound_opening_line", "") or "",
        "plivo_request_uuid": getattr(c, "plivo_request_uuid", None),
        "related_enquiry_id": getattr(c, "related_enquiry_id", None),
        "related_callback_id": getattr(c, "related_callback_id", None),
        "document_contact_id": getattr(c, "document_contact_id", None),
        "status": c.status,
        "detected_language": c.detected_language,
        "recording_consent_announced": c.recording_consent_announced,
        "started_at": c.started_at.isoformat() if c.started_at else None,
        "answered_at": c.answered_at.isoformat() if c.answered_at else None,
        "ended_at": c.ended_at.isoformat() if c.ended_at else None,
        "duration_seconds": c.duration_seconds,
        "hangup_cause": c.hangup_cause,
        "call_classification": c.call_classification,
        "ended_by_ai": c.ended_by_ai,
        "end_call_reason": c.end_call_reason,
        "transfer_status": c.transfer_status,
        "transfer_target": c.transfer_target,
        "ai_summary": c.ai_summary,
        "customer_sentiment": c.customer_sentiment,
        "tool_calls_count": c.tool_calls_count,
        "gemini_model_used": c.gemini_model_used,
        "error_message": c.error_message,
    }


def _ser_enquiry(e: CustomerEnquiry) -> dict[str, Any]:
    return {
        "id": e.id,
        "enquiry_code": e.enquiry_code,
        "call_session_id": e.call_session_id,
        "customer_name": e.customer_name,
        "phone_number": e.phone_number,
        "alternate_phone": e.alternate_phone,
        "email": e.email,
        "whatsapp_number": e.whatsapp_number,
        "requirement_type": e.requirement_type,
        "product_interested": e.product_interested,
        "platform_target": e.platform_target,
        "product_id": e.product_id,
        "brand_preference": e.brand_preference,
        "budget_inr": float(e.budget_inr) if e.budget_inr is not None else None,
        "budget_formatted": format_inr(e.budget_inr) if e.budget_inr is not None else None,
        "quantity": e.quantity,
        "quantity_text": e.quantity_text,
        "specifications": e.specifications,
        "business_problem": e.business_problem,
        "expected_solution": e.expected_solution,
        "important_features": e.important_features,
        "current_workflow_tools": e.current_workflow_tools,
        "customer_message": e.customer_message,
        "lead_category": e.lead_category,
        "order_purpose": e.order_purpose,
        "business_name": e.business_name,
        "delivery_city": e.delivery_city,
        "delivery_state": e.delivery_state,
        "delivery_pincode": e.delivery_pincode,
        "unit_price_inr": float(e.unit_price_inr) if e.unit_price_inr is not None else None,
        "estimated_total_inr": float(e.estimated_total_inr) if e.estimated_total_inr is not None else None,
        "estimated_total_formatted": format_inr(e.estimated_total_inr) if e.estimated_total_inr is not None else None,
        "complaint_details": e.complaint_details,
        "order_reference": e.order_reference,
        "order_items_json": getattr(e, "order_items_json", None) or [],
        "questions_to_answer": getattr(e, "questions_to_answer", "") or "",
        "callback_time": getattr(e, "callback_time", "") or "",
        "project_application": e.project_application,
        "delivery_location": e.delivery_location,
        "additional_instructions": e.additional_instructions,
        "requirement": e.requirement,
        "ai_summary": e.ai_summary,
        "action_required": e.action_required,
        "callback_requested": e.callback_requested,
        "whatsapp_summary_sent": e.whatsapp_summary_sent,
        "customer_confirmed": e.customer_confirmed,
        "follow_up_required": e.follow_up_required,
        "status": e.status,
        "created_at": e.created_at.isoformat() if e.created_at else None,
    }


def _ser_callback(cb: CallbackRequest) -> dict[str, Any]:
    return {
        "id": cb.id,
        "enquiry_id": cb.enquiry_id,
        "call_session_id": cb.call_session_id,
        "customer_name": cb.customer_name,
        "phone_number": cb.phone_number,
        "reason": cb.reason,
        "preferred_time": cb.preferred_time,
        "priority": cb.priority,
        "assigned_manager_phone": cb.assigned_manager_phone,
        "transfer_attempted": cb.transfer_attempted,
        "transfer_result": cb.transfer_result,
        "status": cb.status,
        "notes": cb.notes,
        "created_at": cb.created_at.isoformat() if cb.created_at else None,
    }


def _ser_notification(n: NotificationDelivery) -> dict[str, Any]:
    return {
        "id": n.id,
        "enquiry_id": n.enquiry_id,
        "callback_id": n.callback_id,
        "channel": n.channel,
        "provider": n.provider,
        "recipient_type": n.recipient_type,
        "recipient": n.recipient,
        "message_body": n.message_body,
        "status": n.status,
        "attempts": n.attempts,
        "provider_message_id": n.provider_message_id,
        "last_error": n.last_error,
        "sent_at": n.sent_at.isoformat() if n.sent_at else None,
        "created_at": n.created_at.isoformat() if n.created_at else None,
    }


def _ser_settings(s: StoreSetting) -> dict[str, Any]:
    app_settings = get_settings()
    return {
        "store_name": resolve_store_name(s.store_name, app_settings.store_name),
        "address": resolve_store_address(s.address, app_settings.store_address),
        "opening_hours": s.opening_hours,
        "support_email": s.support_email,
        "contact_number": s.contact_number,
        "official_whatsapp_number": s.official_whatsapp_number,
        "brands_dealt_in": s.brands_dealt_in,
        "delivery_availability": s.delivery_availability,
        "payment_options": s.payment_options,
        "business_info": s.business_info,
        "greeting_text": s.greeting_text,
        "system_prompt_extra": s.system_prompt_extra,
        "custom_system_prompt": (getattr(s, "custom_system_prompt", None) or DEFAULT_EDITABLE_MASTER_PROMPT),
        "custom_catalogue_text": (
            getattr(s, "custom_catalogue_text", None)
            if getattr(s, "custom_catalogue_text", None) not in (None, "")
            else DEFAULT_DISTRIBUTOR_PRODUCT_LIST
        ),
        "agent_name": (getattr(s, "agent_name", None) or DEFAULT_AGENT_NAME),
        "voice_engine_mode": (getattr(s, "voice_engine_mode", None) or "gemini_live"),
        "free_llm_provider": (getattr(s, "free_llm_provider", None) or "auto"),
        "ollama_base_url": (getattr(s, "ollama_base_url", None) or app_settings.ollama_base_url),
        "ollama_model": (getattr(s, "ollama_model", None) or app_settings.ollama_model),
        "groq_api_key": (getattr(s, "groq_api_key", None) or ""),
        "groq_model": (getattr(s, "groq_model", None) or app_settings.groq_model),
        "free_tts_provider": (getattr(s, "free_tts_provider", None) or "edge_tts"),
        "free_tts_voice": (getattr(s, "free_tts_voice", None) or app_settings.free_tts_voice),
        "free_stt_language": (getattr(s, "free_stt_language", None) or app_settings.free_stt_language),
        "recording_notice_enabled": s.recording_notice_enabled,
        "recording_notice_text": s.recording_notice_text,
        "gemini_model": s.gemini_model,
        "gemini_voice": s.gemini_voice,
        "manager_name": s.manager_name,
        "manager_phone": s.manager_phone,
        "manager_available": s.manager_available,
        "owner_phone": s.owner_phone,
        "whatsapp_enabled": s.whatsapp_enabled,
        "sms_enabled": s.sms_enabled,
        "language_mode": s.language_mode,
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
    }


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.get("/status")
async def get_system_status(
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    settings = get_settings()
    store = await db.get(StoreSetting, 1)
    gemini_status, plivo_status, free_voice_status = await asyncio.gather(
        probe_gemini_connection(),
        probe_plivo_connection(),
        probe_free_voice_status(store),
    )
    db_backend = (
        "postgresql"
        if settings.normalized_database_url.startswith("postgresql")
        else "sqlite_local_fallback"
    )
    return {
        "database": {"backend": db_backend, "connected": True},
        "redis": {
            "connected": state_store.redis_connected,
            "mode": "redis" if state_store.redis_connected else "in_memory_fallback",
        },
        "gemini": gemini_status,
        "plivo": plivo_status,
        "free_voice": free_voice_status,
        "notifications": {
            "whatsapp_configured": bool(
                settings.whatsapp_access_token and settings.whatsapp_phone_number_id
            ),
            "sms_provider": settings.sms_provider,
            "msg91_configured": bool(
                settings.msg91_auth_key and settings.msg91_dlt_template_id
            ),
            "plivo_sms_configured": bool(
                settings.plivo_auth_id
                and settings.plivo_auth_token
                and settings.plivo_sms_sender_id
            ),
            "owner_phone_set": bool(settings.owner_phone_number),
        },
        "audio_bridge": {
            "plivo_stream_content_type": settings.plivo_stream_content_type,
            "plivo_l16_endianness": settings.plivo_l16_endianness,
            "gemini_input_format": "audio/pcm;rate=16000 (16-bit LE mono)",
            "gemini_output_format": "audio/pcm;rate=24000 (16-bit LE mono)",
        },
    }


@router.get("/dashboard")
async def get_dashboard_overview(
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    status_counts_res = await db.execute(
        select(CallSession.status, func.count(CallSession.id)).group_by(CallSession.status)
    )
    counts = {row[0]: int(row[1]) for row in status_counts_res.all()}

    total_calls = sum(counts.values())
    active_calls_count = counts.get("ringing", 0) + counts.get("in_progress", 0) + counts.get("transferring", 0)
    completed_calls_count = counts.get("completed", 0) + counts.get("transferred", 0)
    missed_calls_count = counts.get("missed", 0) + counts.get("failed", 0)

    enq_count = int(
        (await db.execute(select(func.count(CustomerEnquiry.id)))).scalar_one() or 0
    )
    cb_pending = int(
        (
            await db.execute(
                select(func.count(CallbackRequest.id)).where(
                    CallbackRequest.status == "pending"
                )
            )
        ).scalar_one()
        or 0
    )
    notif_pending = int(
        (
            await db.execute(
                select(func.count(NotificationDelivery.id)).where(
                    NotificationDelivery.status.in_(["pending", "failed"])
                )
            )
        ).scalar_one()
        or 0
    )
    prod_count = int(
        (
            await db.execute(
                select(func.count(Product.id)).where(Product.is_active.is_(True))
            )
        ).scalar_one()
        or 0
    )

    orders_count = int(
        (
            await db.execute(
                select(func.count(CustomerEnquiry.id)).where(
                    CustomerEnquiry.lead_category == "order"
                )
            )
        ).scalar_one()
        or 0
    )
    custom_requests_count = int(
        (
            await db.execute(
                select(func.count(CustomerEnquiry.id)).where(
                    CustomerEnquiry.lead_category == "custom_request"
                )
            )
        ).scalar_one()
        or 0
    )
    wholesale_leads_count = int(
        (
            await db.execute(
                select(func.count(CustomerEnquiry.id)).where(
                    CustomerEnquiry.lead_category == "wholesale_lead"
                )
            )
        ).scalar_one()
        or 0
    )
    complaints_count = int(
        (
            await db.execute(
                select(func.count(CustomerEnquiry.id)).where(
                    CustomerEnquiry.lead_category == "complaint"
                )
            )
        ).scalar_one()
        or 0
    )
    incoming_calls_count = int(
        (
            await db.execute(
                select(func.count(CallSession.id)).where(CallSession.direction == "inbound")
            )
        ).scalar_one()
        or 0
    )
    outgoing_calls_count = int(
        (
            await db.execute(
                select(func.count(CallSession.id)).where(CallSession.direction == "outbound")
            )
        ).scalar_one()
        or 0
    )

    active_calls_res = await db.execute(
        select(CallSession)
        .where(CallSession.status.in_(["initiating", "ringing", "in_progress", "transferring"]))
        .order_by(desc(CallSession.started_at))
        .limit(10)
    )
    recent_calls_res = await db.execute(
        select(CallSession).order_by(desc(CallSession.started_at)).limit(10)
    )
    recent_enq_res = await db.execute(
        select(CustomerEnquiry).order_by(desc(CustomerEnquiry.created_at)).limit(8)
    )
    recent_cb_res = await db.execute(
        select(CallbackRequest).order_by(desc(CallbackRequest.created_at)).limit(8)
    )

    return {
        "metrics": {
            "total_incoming_calls": total_calls,
            "incoming_calls": incoming_calls_count,
            "outgoing_calls": outgoing_calls_count,
            "active_calls": active_calls_count,
            "completed_calls": completed_calls_count,
            "missed_calls": missed_calls_count,
            "orders_count": orders_count,
            "custom_requests_count": custom_requests_count,
            "wholesale_leads_count": wholesale_leads_count,
            "complaints_count": complaints_count,
            "total_enquiries": enq_count,
            "pending_callbacks": cb_pending,
            "pending_notifications": notif_pending,
            "total_products": prod_count,
        },
        "active_calls": [_ser_call(c) for c in active_calls_res.scalars().all()],
        "recent_calls": [_ser_call(c) for c in recent_calls_res.scalars().all()],
        "recent_enquiries": [_ser_enquiry(e) for e in recent_enq_res.scalars().all()],
        "recent_callbacks": [_ser_callback(cb) for cb in recent_cb_res.scalars().all()],
    }


@router.get("/calls")
async def list_calls(
    status: str | None = Query(default=None),
    direction: str | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(CallSession).order_by(desc(CallSession.started_at))
    if direction and direction in {"inbound", "outbound", "diagnostic"}:
        stmt = stmt.where(CallSession.direction == direction)
    if status and status != "all":
        if status == "active":
            stmt = stmt.where(
                CallSession.status.in_(["initiating", "ringing", "in_progress", "transferring"])
            )
        elif status == "completed":
            stmt = stmt.where(CallSession.status.in_(["completed", "transferred"]))
        elif status in {"order", "custom_request", "wholesale_lead", "complaint", "inquiry"}:
            stmt = stmt.where(CallSession.call_classification == status)
        else:
            stmt = stmt.where(CallSession.status == status)
    if search:
        like = f"%{search.strip()}%"
        stmt = stmt.where(
            (CallSession.caller_number.ilike(like))
            | (CallSession.called_number.ilike(like))
            | (CallSession.customer_phone.ilike(like))
            | (CallSession.customer_name.ilike(like))
            | (CallSession.ai_summary.ilike(like))
            | (CallSession.call_uuid.ilike(like))
        )
    res = await db.execute(stmt.limit(limit))
    return {"calls": [_ser_call(c) for c in res.scalars().all()]}


async def _initiate_outbound_call_internal(
    db: AsyncSession,
    body: OutboundCallCreate,
) -> tuple[bool, int, dict[str, Any]]:
    """Shared outbound call launcher for single dialer, distributor button, and morning batches."""
    settings = get_settings()
    target_e164 = normalize_indian_phone(body.to_number, with_plus=True)
    if not target_e164:
        return (
            False,
            400,
            {"detail": "Please enter a valid 10-digit Indian mobile number or E.164 number (+91XXXXXXXXXX)."},
        )

    store = await db.get(StoreSetting, 1)
    company_name = resolve_store_name(store.store_name if store else None, settings.store_name)
    agent_name = (
        store.agent_name.strip()
        if store and getattr(store, "agent_name", None) and store.agent_name.strip()
        else DEFAULT_AGENT_NAME
    )
    opening_line = build_outbound_opening_line(
        company_name=company_name,
        customer_name=body.customer_name,
        outbound_purpose=body.call_purpose,
        outbound_context=body.context_note,
        custom_opening=body.opening_line,
        agent_name=agent_name,
    )
    from_num = normalize_indian_phone(settings.plivo_phone_number, with_plus=True) or settings.plivo_phone_number or "Plivo-DID"

    sess = CallSession(
        call_uuid=f"pending-out-{uuid4().hex[:12]}",
        caller_number=from_num,
        called_number=target_e164,
        customer_name=body.customer_name.strip(),
        customer_phone=target_e164,
        distributor_id=body.distributor_id,
        distributor_city=body.distributor_city.strip(),
        direction="outbound",
        outbound_purpose=body.call_purpose.strip() or "morning_order_call",
        outbound_context=body.context_note.strip(),
        outbound_opening_line=opening_line,
        related_enquiry_id=body.related_enquiry_id,
        related_callback_id=body.related_callback_id,
        document_contact_id=body.document_contact_id,
        status="initiating",
        gemini_model_used=store.gemini_model if store else settings.gemini_live_model,
    )
    db.add(sess)
    await db.commit()
    await db.refresh(sess)

    plivo_res = await initiate_plivo_outbound_call(
        to_number=target_e164,
        outbound_call_id=sess.id,
        ring_timeout=body.ring_timeout,
        time_limit=body.max_duration_seconds,
    )
    if not plivo_res.get("initiated"):
        err_msg = str(plivo_res.get("error") or "Plivo outbound call failed")
        sess.status = "failed"
        sess.call_outcome_status = "no_answer"
        sess.error_message = err_msg
        sess.ended_at = datetime.now(timezone.utc)
        await db.commit()
        await db.refresh(sess)
        await sync_document_contact_for_session(db, sess)
        status_code = 400 if "required" in err_msg.lower() or "public_base_url" in err_msg.lower() else 502
        return False, status_code, {"detail": err_msg, "call": _ser_call(sess)}

    req_uuid = plivo_res.get("request_uuid")
    if req_uuid:
        sess.plivo_request_uuid = str(req_uuid)
        sess.call_uuid = str(req_uuid)
    sess.status = "ringing"
    await db.commit()
    await db.refresh(sess)
    await sync_document_contact_for_session(db, sess)

    await state_store.publish_event(
        "call_ringing",
        {
            "call_session_id": sess.id,
            "call_uuid": sess.call_uuid,
            "customer_phone": sess.customer_phone,
            "customer_name": sess.customer_name or "",
            "direction": "outbound",
            "status": sess.status,
            "call": _ser_call(sess),
        },
    )
    return (
        True,
        200,
        {
            "initiated": True,
            "call": _ser_call(sess),
            "plivo_request_uuid": req_uuid,
            "opening_line_preview": opening_line,
        },
    )


@router.post("/calls/outbound")
async def start_outbound_call(
    body: OutboundCallCreate,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ok, status_code, payload = await _initiate_outbound_call_internal(db, body)
    if not ok:
        raise HTTPException(status_code=status_code, detail=payload["detail"])
    return payload


@router.get("/distributors")
async def list_distributors(
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    res = await db.execute(
        select(Distributor).where(Distributor.is_active.is_(True)).order_by(Distributor.name.asc())
    )
    return {"distributors": [_ser_distributor(d) for d in res.scalars().all()]}


@router.post("/distributors")
async def create_distributor(
    body: DistributorCreate,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    norm_phone = normalize_indian_phone(body.phone_number, with_plus=True)
    if not norm_phone:
        raise HTTPException(status_code=400, detail="Valid Indian mobile number is required.")
    existing = (
        await db.execute(select(Distributor).where(Distributor.phone_number == norm_phone))
    ).scalar_one_or_none()
    if existing is not None:
        if not existing.is_active:
            existing.is_active = True
            existing.name = body.name.strip()
            existing.city = body.city.strip()
            existing.area = body.area.strip()
            existing.preferred_call_time = body.preferred_call_time.strip() or "09:30 AM"
            existing.notes = body.notes.strip()
            await db.commit()
            await db.refresh(existing)
            return {"distributor": _ser_distributor(existing)}
        raise HTTPException(status_code=409, detail="Distributor with this phone number already exists.")
    dist = Distributor(
        name=body.name.strip(),
        phone_number=norm_phone,
        city=body.city.strip(),
        area=body.area.strip(),
        preferred_call_time=body.preferred_call_time.strip() or "09:30 AM",
        notes=body.notes.strip(),
        is_active=True,
    )
    db.add(dist)
    await db.commit()
    await db.refresh(dist)
    return {"distributor": _ser_distributor(dist)}


@router.patch("/distributors/{distributor_id}")
async def update_distributor(
    distributor_id: int,
    body: DistributorUpdate,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    dist = await db.get(Distributor, distributor_id)
    if dist is None:
        raise HTTPException(status_code=404, detail="Distributor not found")
    data = body.model_dump(exclude_unset=True)
    if "phone_number" in data and data["phone_number"] is not None:
        norm = normalize_indian_phone(data["phone_number"], with_plus=True)
        if not norm:
            raise HTTPException(status_code=400, detail="Invalid phone number.")
        dist.phone_number = norm
        del data["phone_number"]
    for k, v in data.items():
        setattr(dist, k, v)
    await db.commit()
    await db.refresh(dist)
    return {"distributor": _ser_distributor(dist)}


@router.delete("/distributors/{distributor_id}")
async def delete_distributor(
    distributor_id: int,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    dist = await db.get(Distributor, distributor_id)
    if dist is None:
        raise HTTPException(status_code=404, detail="Distributor not found")
    dist.is_active = False
    await db.commit()
    return {"deleted": True, "id": distributor_id}


@router.post("/distributors/{distributor_id}/call")
async def call_single_distributor(
    distributor_id: int,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    dist = await db.get(Distributor, distributor_id)
    if dist is None or not dist.is_active:
        raise HTTPException(status_code=404, detail="Distributor not found")
    city_label = ", ".join(p for p in [dist.city.strip(), dist.area.strip()] if p)
    ok, status_code, payload = await _initiate_outbound_call_internal(
        db,
        OutboundCallCreate(
            to_number=dist.phone_number,
            customer_name=dist.name,
            distributor_city=city_label,
            distributor_id=dist.id,
            call_purpose="morning_order_call",
            context_note=dist.notes.strip() or "Daily morning distributor order collection call",
        ),
    )
    if not ok:
        raise HTTPException(status_code=status_code, detail=payload["detail"])
    return payload


@router.post("/distributors/call-batch")
async def call_distributors_batch(
    body: DistributorBatchCallRequest,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(Distributor).where(Distributor.is_active.is_(True)).order_by(Distributor.name.asc())
    if body.distributor_ids:
        stmt = stmt.where(Distributor.id.in_(body.distributor_ids))
    distributors = list((await db.execute(stmt.limit(50))).scalars().all())
    if not distributors:
        raise HTTPException(status_code=400, detail="No active distributors found to call.")

    results: list[dict[str, Any]] = []
    for idx, dist in enumerate(distributors):
        city_label = ", ".join(p for p in [dist.city.strip(), dist.area.strip()] if p)
        ok, _, payload = await _initiate_outbound_call_internal(
            db,
            OutboundCallCreate(
                to_number=dist.phone_number,
                customer_name=dist.name,
                distributor_city=city_label,
                distributor_id=dist.id,
                call_purpose="morning_order_call",
                context_note=(body.context_note or dist.notes or "Daily morning order call").strip(),
            ),
        )
        results.append(
            {
                "distributor_id": dist.id,
                "distributor_name": dist.name,
                "phone_number": dist.phone_number,
                "initiated": ok,
                "error": None if ok else payload.get("detail"),
                "call_id": payload.get("call", {}).get("id") if ok else None,
            }
        )
        if idx + 1 < len(distributors) and body.delay_seconds > 0:
            await asyncio.sleep(body.delay_seconds)

    initiated_count = sum(1 for r in results if r["initiated"])
    return {
        "total_attempted": len(results),
        "initiated_count": initiated_count,
        "failed_count": len(results) - initiated_count,
        "results": results,
    }


# ---------------------------------------------------------------------------
# Photo / PDF Upload & Extracted Contacts Calling Campaigns
# ---------------------------------------------------------------------------
_MAX_DOCUMENT_BYTES = 15 * 1024 * 1024
_DOCUMENT_QUEUE_TASKS: dict[int, asyncio.Task[None]] = {}


class DocumentCampaignUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    call_topic: str | None = None


class DocumentContactCreate(BaseModel):
    name: str = ""
    phone_number: str = Field(min_length=10, max_length=32)
    city: str = ""
    topic_or_purpose: str = ""
    extracted_data: dict[str, Any] = Field(default_factory=dict)
    notes: str = ""
    is_selected: bool = True


class DocumentContactUpdate(BaseModel):
    name: str | None = None
    phone_number: str | None = None
    city: str | None = None
    topic_or_purpose: str | None = None
    extracted_data: dict[str, Any] | None = None
    notes: str | None = None
    is_selected: bool | None = None


class DocumentBatchCallRequest(BaseModel):
    contact_ids: list[int] | None = None
    delay_seconds: int = Field(default=4, ge=0, le=30)
    only_pending: bool = False
    background: bool = True


def _ser_document_contact(
    c: DocumentContact, sess: CallSession | None = None
) -> dict[str, Any]:
    call_info = None
    if sess is not None:
        call_info = {
            "id": sess.id,
            "status": sess.status,
            "duration_seconds": sess.duration_seconds,
            "ai_summary": sess.ai_summary or "",
            "call_outcome_status": getattr(sess, "call_outcome_status", "") or "",
            "call_classification": sess.call_classification or "",
            "report_json": getattr(sess, "report_json", None),
            "callback_time": getattr(sess, "callback_time", "") or "",
            "questions_to_answer": getattr(sess, "questions_to_answer", "") or "",
            "error_message": sess.error_message or "",
            "started_at": sess.started_at.isoformat() if sess.started_at else None,
            "ended_at": sess.ended_at.isoformat() if sess.ended_at else None,
        }
    return {
        "id": c.id,
        "campaign_id": c.campaign_id,
        "name": c.name,
        "phone_number": c.phone_number,
        "raw_phone": c.raw_phone,
        "city": c.city,
        "topic_or_purpose": c.topic_or_purpose,
        "extracted_data": c.extracted_data or {},
        "notes": c.notes,
        "call_status": (sess.status if sess is not None and sess.status else c.call_status),
        "last_call_session_id": c.last_call_session_id,
        "last_call_summary": (
            (sess.ai_summary if sess is not None and sess.ai_summary else "")
            or c.last_call_summary
        ),
        "last_call_outcome": (
            (getattr(sess, "call_outcome_status", "") if sess is not None else "")
            or c.last_call_outcome
        ),
        "is_selected": c.is_selected,
        "call_session": call_info,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
    }


def _ser_document_campaign(
    camp: DocumentCampaign, contacts: list[DocumentContact]
) -> dict[str, Any]:
    task = _DOCUMENT_QUEUE_TASKS.get(camp.id)
    queue_running = bool(task and not task.done())
    completed_count = sum(1 for c in contacts if c.call_status == "completed")
    called_count = sum(1 for c in contacts if c.call_status not in {"pending", "queued"})
    return {
        "id": camp.id,
        "title": camp.title,
        "filename": camp.filename,
        "mime_type": camp.mime_type,
        "file_size_bytes": camp.file_size_bytes,
        "document_summary": camp.document_summary,
        "call_topic": camp.call_topic,
        "extractor_used": camp.extractor_used,
        "total_contacts": len(contacts),
        "called_count": called_count,
        "completed_count": completed_count,
        "pending_count": len(contacts) - called_count,
        "queue_running": queue_running,
        "created_at": camp.created_at.isoformat() if camp.created_at else None,
        "updated_at": camp.updated_at.isoformat() if camp.updated_at else None,
    }


async def _launch_call_for_document_contact(
    db: AsyncSession,
    campaign: DocumentCampaign,
    contact: DocumentContact,
) -> tuple[bool, int, dict[str, Any]]:
    context_note = build_document_contact_context(
        campaign_topic=campaign.call_topic,
        document_summary=campaign.document_summary,
        contact_topic=contact.topic_or_purpose,
        extracted_data=contact.extracted_data,
        notes=contact.notes,
    )
    return await _initiate_outbound_call_internal(
        db,
        OutboundCallCreate(
            to_number=contact.phone_number,
            customer_name=contact.name or "Customer",
            distributor_city=contact.city,
            call_purpose="document_campaign",
            context_note=context_note,
            document_contact_id=contact.id,
        ),
    )


async def _run_document_call_queue(
    campaign_id: int, contact_ids: list[int], delay_seconds: int
) -> None:
    try:
        for idx, cid in enumerate(contact_ids):
            async with AsyncSessionLocal() as db:
                camp = await db.get(DocumentCampaign, campaign_id)
                contact = await db.get(DocumentContact, cid)
                if camp is None or contact is None:
                    continue
                if contact.call_status != "queued":
                    continue
                await _launch_call_for_document_contact(db, camp, contact)
            if idx + 1 < len(contact_ids) and delay_seconds > 0:
                await asyncio.sleep(delay_seconds)
    except asyncio.CancelledError:
        async with AsyncSessionLocal() as db:
            rows = (
                await db.execute(
                    select(DocumentContact).where(
                        DocumentContact.campaign_id == campaign_id,
                        DocumentContact.call_status == "queued",
                    )
                )
            ).scalars().all()
            for r in rows:
                r.call_status = "pending"
                await state_store.publish_event(
                    "document_contact_updated",
                    {
                        "campaign_id": campaign_id,
                        "contact_id": r.id,
                        "call_status": "pending",
                    },
                )
            await db.commit()
    finally:
        cur = _DOCUMENT_QUEUE_TASKS.get(campaign_id)
        if cur is asyncio.current_task():
            _DOCUMENT_QUEUE_TASKS.pop(campaign_id, None)


async def _build_campaign_detail_payload(
    db: AsyncSession, camp: DocumentCampaign
) -> dict[str, Any]:
    contacts = list(
        (
            await db.execute(
                select(DocumentContact)
                .where(DocumentContact.campaign_id == camp.id)
                .order_by(DocumentContact.id.asc())
            )
        ).scalars().all()
    )
    sess_ids = [c.last_call_session_id for c in contacts if c.last_call_session_id]
    sess_map: dict[int, CallSession] = {}
    if sess_ids:
        sess_rows = (
            await db.execute(select(CallSession).where(CallSession.id.in_(sess_ids)))
        ).scalars().all()
        sess_map = {s.id: s for s in sess_rows}
    return {
        "campaign": _ser_document_campaign(camp, contacts),
        "contacts": [
            _ser_document_contact(c, sess_map.get(c.last_call_session_id) if c.last_call_session_id else None)
            for c in contacts
        ],
    }


@router.post("/documents/extract")
async def upload_and_extract_document(
    file: UploadFile = File(...),
    title: str = Form(""),
    call_topic: str = Form(""),
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    filename = (file.filename or "uploaded_file").strip()
    mime_type = resolve_document_mime(filename, file.content_type)
    if not mime_type:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file type. Please upload a Photo (JPG/PNG/WebP), PDF, TXT, or CSV file.",
        )

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(file_bytes) > _MAX_DOCUMENT_BYTES:
        raise HTTPException(status_code=400, detail="File too large (maximum 15 MB allowed).")

    extracted = await extract_contacts_from_document(
        file_bytes=file_bytes,
        filename=filename,
        mime_type=mime_type,
        user_topic_hint=call_topic,
    )

    clean_title = title.strip() or filename.rsplit(".", 1)[0][:180] or "Document Contact List"
    camp = DocumentCampaign(
        title=clean_title,
        filename=filename[:255],
        mime_type=mime_type,
        file_size_bytes=len(file_bytes),
        document_summary=extracted["document_summary"],
        call_topic=extracted["suggested_call_topic"] or call_topic.strip(),
        extractor_used=extracted["extractor_used"],
    )
    db.add(camp)
    await db.commit()
    await db.refresh(camp)

    for row in extracted["contacts"]:
        db.add(
            DocumentContact(
                campaign_id=camp.id,
                name=row["name"],
                phone_number=row["phone_number"],
                raw_phone=row["raw_phone"],
                city=row["city"],
                topic_or_purpose=row["topic_or_purpose"],
                extracted_data=row["extracted_data"],
                notes=row["notes"],
                call_status="pending",
                is_selected=True,
            )
        )
    await db.commit()

    payload = await _build_campaign_detail_payload(db, camp)
    payload["extraction_warning"] = extracted.get("error", "")
    return payload


@router.get("/documents")
async def list_document_campaigns(
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    camps = list(
        (await db.execute(select(DocumentCampaign).order_by(desc(DocumentCampaign.created_at)).limit(50)))
        .scalars()
        .all()
    )
    camp_ids = [c.id for c in camps]
    by_camp: dict[int, list[DocumentContact]] = {cid: [] for cid in camp_ids}
    if camp_ids:
        contacts = (
            await db.execute(
                select(DocumentContact).where(DocumentContact.campaign_id.in_(camp_ids))
            )
        ).scalars().all()
        for ct in contacts:
            by_camp.setdefault(ct.campaign_id, []).append(ct)
    return {
        "campaigns": [_ser_document_campaign(c, by_camp.get(c.id, [])) for c in camps]
    }


@router.get("/documents/{campaign_id}")
async def get_document_campaign(
    campaign_id: int,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    camp = await db.get(DocumentCampaign, campaign_id)
    if camp is None:
        raise HTTPException(status_code=404, detail="Document campaign not found")
    return await _build_campaign_detail_payload(db, camp)


@router.patch("/documents/{campaign_id}")
async def update_document_campaign(
    campaign_id: int,
    body: DocumentCampaignUpdate,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    camp = await db.get(DocumentCampaign, campaign_id)
    if camp is None:
        raise HTTPException(status_code=404, detail="Document campaign not found")
    for k, v in body.model_dump(exclude_unset=True).items():
        if v is not None:
            setattr(camp, k, v.strip() if isinstance(v, str) else v)
    await db.commit()
    await db.refresh(camp)
    return await _build_campaign_detail_payload(db, camp)


@router.delete("/documents/{campaign_id}")
async def delete_document_campaign(
    campaign_id: int,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    task = _DOCUMENT_QUEUE_TASKS.pop(campaign_id, None)
    if task and not task.done():
        task.cancel()
    camp = await db.get(DocumentCampaign, campaign_id)
    if camp is None:
        raise HTTPException(status_code=404, detail="Document campaign not found")
    await db.delete(camp)
    await db.commit()
    return {"deleted": True, "id": campaign_id}


@router.post("/documents/{campaign_id}/contacts")
async def add_document_contact(
    campaign_id: int,
    body: DocumentContactCreate,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    camp = await db.get(DocumentCampaign, campaign_id)
    if camp is None:
        raise HTTPException(status_code=404, detail="Document campaign not found")
    e164 = normalize_indian_phone(body.phone_number, with_plus=True)
    if not e164:
        raise HTTPException(status_code=400, detail="Valid 10-digit Indian mobile number is required.")
    ct = DocumentContact(
        campaign_id=camp.id,
        name=body.name.strip()[:160],
        phone_number=e164,
        raw_phone=body.phone_number.strip()[:64],
        city=body.city.strip()[:120],
        topic_or_purpose=body.topic_or_purpose.strip()[:240],
        extracted_data=body.extracted_data or {},
        notes=body.notes.strip(),
        call_status="pending",
        is_selected=body.is_selected,
    )
    db.add(ct)
    await db.commit()
    await db.refresh(ct)
    return {"contact": _ser_document_contact(ct)}


@router.patch("/documents/contacts/{contact_id}")
async def update_document_contact(
    contact_id: int,
    body: DocumentContactUpdate,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ct = await db.get(DocumentContact, contact_id)
    if ct is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    data = body.model_dump(exclude_unset=True)
    if "phone_number" in data and data["phone_number"] is not None:
        e164 = normalize_indian_phone(data["phone_number"], with_plus=True)
        if not e164:
            raise HTTPException(status_code=400, detail="Invalid phone number.")
        ct.raw_phone = str(data["phone_number"])[:64]
        ct.phone_number = e164
        del data["phone_number"]
    for k, v in data.items():
        if v is not None:
            setattr(ct, k, v.strip() if isinstance(v, str) else v)
    await db.commit()
    await db.refresh(ct)
    return {"contact": _ser_document_contact(ct)}


@router.delete("/documents/contacts/{contact_id}")
async def delete_document_contact(
    contact_id: int,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ct = await db.get(DocumentContact, contact_id)
    if ct is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    await db.delete(ct)
    await db.commit()
    return {"deleted": True, "id": contact_id}


@router.post("/documents/contacts/{contact_id}/call")
async def call_document_contact(
    contact_id: int,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ct = await db.get(DocumentContact, contact_id)
    if ct is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    camp = await db.get(DocumentCampaign, ct.campaign_id)
    if camp is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    ok, status_code, payload = await _launch_call_for_document_contact(db, camp, ct)
    if not ok:
        raise HTTPException(status_code=status_code, detail=payload["detail"])
    await db.refresh(ct)
    payload["contact"] = _ser_document_contact(ct)
    return payload


@router.post("/documents/{campaign_id}/call-all")
async def call_all_document_contacts(
    campaign_id: int,
    body: DocumentBatchCallRequest,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    camp = await db.get(DocumentCampaign, campaign_id)
    if camp is None:
        raise HTTPException(status_code=404, detail="Document campaign not found")

    stmt = (
        select(DocumentContact)
        .where(DocumentContact.campaign_id == campaign_id)
        .order_by(DocumentContact.id.asc())
    )
    if body.contact_ids:
        stmt = stmt.where(DocumentContact.id.in_(body.contact_ids))
    else:
        stmt = stmt.where(DocumentContact.is_selected.is_(True))
    if body.only_pending:
        stmt = stmt.where(DocumentContact.call_status.in_(["pending", "failed", "missed"]))

    contacts = list((await db.execute(stmt.limit(100))).scalars().all())
    if not contacts:
        raise HTTPException(status_code=400, detail="No selected/eligible contacts found to call.")

    if body.background and len(contacts) > 1 and body.delay_seconds > 0:
        existing_task = _DOCUMENT_QUEUE_TASKS.get(campaign_id)
        if existing_task and not existing_task.done():
            raise HTTPException(status_code=409, detail="Calling queue is already running for this document.")
        queued_ids: list[int] = []
        for ct in contacts:
            ct.call_status = "queued"
            queued_ids.append(ct.id)
        await db.commit()
        for ct in contacts:
            await state_store.publish_event(
                "document_contact_updated",
                {"campaign_id": campaign_id, "contact_id": ct.id, "call_status": "queued"},
            )
        task = asyncio.create_task(
            _run_document_call_queue(campaign_id, queued_ids, body.delay_seconds),
            name=f"doc-queue-{campaign_id}",
        )
        _DOCUMENT_QUEUE_TASKS[campaign_id] = task
        return {
            "mode": "background",
            "queued_count": len(queued_ids),
            "campaign_id": campaign_id,
            "total_attempted": len(queued_ids),
            "initiated_count": 0,
        }

    results: list[dict[str, Any]] = []
    for idx, ct in enumerate(contacts):
        ok, _, payload = await _launch_call_for_document_contact(db, camp, ct)
        results.append(
            {
                "contact_id": ct.id,
                "name": ct.name,
                "phone_number": ct.phone_number,
                "initiated": ok,
                "error": None if ok else payload.get("detail"),
                "call_id": payload.get("call", {}).get("id") if ok else None,
            }
        )
        if idx + 1 < len(contacts) and body.delay_seconds > 0:
            await asyncio.sleep(body.delay_seconds)

    initiated_count = sum(1 for r in results if r["initiated"])
    return {
        "mode": "inline",
        "total_attempted": len(results),
        "initiated_count": initiated_count,
        "failed_count": len(results) - initiated_count,
        "results": results,
    }


@router.post("/documents/{campaign_id}/stop-calls")
async def stop_document_call_queue(
    campaign_id: int,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    task = _DOCUMENT_QUEUE_TASKS.pop(campaign_id, None)
    if task and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    rows = (
        await db.execute(
            select(DocumentContact).where(
                DocumentContact.campaign_id == campaign_id,
                DocumentContact.call_status == "queued",
            )
        )
    ).scalars().all()
    for r in rows:
        r.call_status = "pending"
    await db.commit()
    return {"stopped": True, "reverted_to_pending": len(rows)}


@router.post("/calls/{call_id}/hangup")
async def cancel_or_hangup_call(
    call_id: int,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    sess = await db.get(CallSession, call_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Call session not found")
    target_uuid = sess.call_uuid
    if target_uuid.startswith("pending-out-") and sess.plivo_request_uuid:
        target_uuid = sess.plivo_request_uuid
    res = await hangup_live_call(target_uuid)
    if res.get("hung_up"):
        await finalize_call_session(sess.id, hangup_cause="ADMIN_HANGUP")
        await db.refresh(sess)
    return {"hangup_result": res, "call": _ser_call(sess)}


@router.get("/calls/{call_id}")
async def get_call_detail(
    call_id: int,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    call = await db.get(CallSession, call_id)
    if call is None:
        raise HTTPException(status_code=404, detail="Call session not found")
    tx_res = await db.execute(
        select(CallTranscriptTurn)
        .where(CallTranscriptTurn.call_session_id == call.id)
        .order_by(CallTranscriptTurn.id.asc())
    )
    enq_res = await db.execute(
        select(CustomerEnquiry).where(CustomerEnquiry.call_session_id == call.id)
    )
    return {
        "call": _ser_call(call),
        "transcripts": [
            {
                "id": t.id,
                "speaker": t.speaker,
                "text": t.text,
                "tool_name": t.tool_name,
                "tool_payload": t.tool_payload,
                "timestamp": t.timestamp.isoformat() if t.timestamp else None,
            }
            for t in tx_res.scalars().all()
        ],
        "enquiries": [_ser_enquiry(e) for e in enq_res.scalars().all()],
    }


@router.get("/enquiries")
async def list_enquiries(
    status: str | None = Query(default=None),
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(CustomerEnquiry).order_by(desc(CustomerEnquiry.created_at))
    if status and status != "all":
        stmt = stmt.where(CustomerEnquiry.status == status)
    enquiries = list((await db.execute(stmt.limit(100))).scalars().all())
    enq_ids = [e.id for e in enquiries]
    notif_map: dict[int, list[dict[str, Any]]] = {}
    if enq_ids:
        n_res = await db.execute(
            select(NotificationDelivery).where(
                NotificationDelivery.enquiry_id.in_(enq_ids)
            )
        )
        for n in n_res.scalars().all():
            if n.enquiry_id is not None:
                notif_map.setdefault(n.enquiry_id, []).append(_ser_notification(n))
    return {
        "enquiries": [
            {**_ser_enquiry(e), "notifications": notif_map.get(e.id, [])}
            for e in enquiries
        ]
    }


@router.patch("/enquiries/{enquiry_id}")
async def update_enquiry(
    enquiry_id: int,
    body: EnquiryStatusUpdate,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    enq = await db.get(CustomerEnquiry, enquiry_id)
    if enq is None:
        raise HTTPException(status_code=404, detail="Enquiry not found")
    enq.status = body.status
    if body.action_required is not None:
        enq.action_required = body.action_required
    await db.commit()
    await db.refresh(enq)
    return {"enquiry": _ser_enquiry(enq)}


@router.get("/callbacks")
async def list_callbacks(
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    res = await db.execute(
        select(CallbackRequest).order_by(desc(CallbackRequest.created_at)).limit(100)
    )
    return {"callbacks": [_ser_callback(cb) for cb in res.scalars().all()]}


@router.patch("/callbacks/{callback_id}")
async def update_callback(
    callback_id: int,
    body: CallbackStatusUpdate,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    cb = await db.get(CallbackRequest, callback_id)
    if cb is None:
        raise HTTPException(status_code=404, detail="Callback request not found")
    cb.status = body.status
    if body.notes is not None:
        cb.notes = body.notes
    await db.commit()
    await db.refresh(cb)
    return {"callback": _ser_callback(cb)}


@router.get("/notifications")
async def list_notifications(
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    res = await db.execute(
        select(NotificationDelivery)
        .order_by(desc(NotificationDelivery.created_at))
        .limit(120)
    )
    return {"notifications": [_ser_notification(n) for n in res.scalars().all()]}


@router.post("/notifications/{delivery_id}/retry")
async def retry_notification(
    delivery_id: int,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    delivery = await db.get(NotificationDelivery, delivery_id)
    if delivery is None:
        raise HTTPException(status_code=404, detail="Notification entry not found")
    updated = await attempt_delivery(db, delivery)
    return {"notification": _ser_notification(updated)}


@router.post("/notifications/test")
async def send_test_notification(
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    max_res = await db.execute(select(func.max(CustomerEnquiry.id)))
    next_num = 10001 + int(max_res.scalar_one() or 0)
    enq = CustomerEnquiry(
        enquiry_code=f"SDZ-{next_num}",
        customer_name="Sharma Traders (Test Order)",
        phone_number="+919999999999",
        whatsapp_number="+919999999999",
        requirement_type="Distributor CB Order",
        order_purpose="wholesale",
        business_name="Sharma Traders",
        product_interested="Milk Rusk 300gm (10 CB)",
        quantity=10,
        quantity_text="10 CB",
        unit_price_inr=Decimal("775.00"),
        estimated_total_inr=Decimal("7750.00"),
        order_items_json=[
            {
                "product": "Milk Rusk 300gm",
                "quantity": "10",
                "unit": "CB",
                "delivery_by": "Kal subah",
                "notes": "Incl. tax @ ₹775/CB",
            }
        ],
        delivery_location="12/45 Transport Nagar",
        delivery_city="Kanpur",
        delivery_state="Uttar Pradesh",
        delivery_pincode="208012",
        lead_category="order",
        requirement="10 CB Milk Rusk 300gm -> Kanpur",
        ai_summary="Diagnostic test distributor CB order triggered from SDZ Foods Products Console.",
        action_required="SDZ Foods team: verify availability & confirm order",
        callback_requested=True,
        customer_confirmed=True,
        follow_up_required=True,
        status="new",
    )
    db.add(enq)
    await db.commit()
    await db.refresh(enq)
    deliveries = await enqueue_and_dispatch_owner_notifications(db, enq)
    return {
        "enquiry": _ser_enquiry(enq),
        "deliveries": [_ser_notification(d) for d in deliveries],
    }


@router.get("/products")
async def list_products(
    search: str | None = Query(default=None),
    category: str | None = Query(default=None),
    in_stock_only: bool = Query(default=False),
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if search or (category and category != "all") or in_stock_only:
        items = await search_products_db(
            db,
            query=search,
            category=None if category == "all" else category,
            in_stock_only=in_stock_only,
            limit=100,
        )
    else:
        res = await db.execute(
            select(Product)
            .where(Product.is_active.is_(True))
            .order_by(Product.category.asc(), Product.final_price_inr.asc())
        )
        items = [serialize_product(p) for p in res.scalars().all()]

    cat_res = await db.execute(
        select(Product.category).where(Product.is_active.is_(True)).distinct()
    )
    categories = sorted(cat_res.scalars().all())
    return {"products": items, "categories": categories, "total": len(items)}


@router.post("/products")
async def create_product(
    body: ProductCreate,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    existing = await db.execute(select(Product).where(Product.sku == body.sku.strip()))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="Product SKU already exists")

    price = Decimal(str(body.price_inr))
    disc = Decimal(str(body.discount_percent))
    final_p = (price * (Decimal("100") - disc) / Decimal("100")).quantize(
        Decimal("0.01")
    )
    prod = Product(
        sku=body.sku.strip(),
        name=body.name.strip(),
        brand=body.brand.strip(),
        model=body.model.strip(),
        category=body.category.strip(),
        price_inr=price,
        discount_percent=disc,
        discount_label=body.discount_label.strip(),
        final_price_inr=final_p,
        stock_quantity=body.stock_quantity,
        in_stock=body.stock_quantity > 0,
        specifications=body.specifications,
        description=body.description.strip(),
        warranty=body.warranty.strip(),
        highlights=body.highlights,
        is_demo_data=False,
        is_active=True,
    )
    db.add(prod)
    await db.commit()
    await db.refresh(prod)
    return {"product": serialize_product(prod)}


@router.patch("/products/{product_id}")
async def update_product(
    product_id: int,
    body: ProductUpdate,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    prod = await db.get(Product, product_id)
    if prod is None:
        raise HTTPException(status_code=404, detail="Product not found")

    data = body.model_dump(exclude_unset=True)
    for k, v in data.items():
        if k in {"price_inr", "discount_percent"} and v is not None:
            setattr(prod, k, Decimal(str(v)))
        else:
            setattr(prod, k, v)

    prod.final_price_inr = (
        prod.price_inr * (Decimal("100") - prod.discount_percent) / Decimal("100")
    ).quantize(Decimal("0.01"))
    if "stock_quantity" in data and "in_stock" not in data:
        prod.in_stock = prod.stock_quantity > 0

    await db.commit()
    await db.refresh(prod)
    return {"product": serialize_product(prod)}


@router.delete("/products/{product_id}")
async def delete_product(
    product_id: int,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    prod = await db.get(Product, product_id)
    if prod is None:
        raise HTTPException(status_code=404, detail="Product not found")
    prod.is_active = False
    await db.commit()
    return {"deleted": True, "id": product_id}


@router.get("/settings")
async def get_store_settings(
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    store = await db.get(StoreSetting, 1)
    if store is None:
        raise HTTPException(status_code=404, detail="Store settings not initialized")
    return {
        "settings": _ser_settings(store),
        "supported_models": SUPPORTED_LIVE_MODELS,
        "supported_voices": SUPPORTED_VOICES,
        "supported_free_llm_providers": SUPPORTED_FREE_LLM_PROVIDERS,
        "supported_free_tts_voices": SUPPORTED_FREE_TTS_VOICES,
        "default_master_prompt": DEFAULT_EDITABLE_MASTER_PROMPT,
        "default_catalogue_text": DEFAULT_DISTRIBUTOR_PRODUCT_LIST,
    }


@router.patch("/settings")
async def update_store_settings(
    body: StoreSettingUpdate,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    store = await db.get(StoreSetting, 1)
    if store is None:
        raise HTTPException(status_code=404, detail="Store settings not initialized")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(store, k, v)
    await db.commit()
    await db.refresh(store)
    return {"settings": _ser_settings(store)}


@router.websocket("/ws/events")
async def admin_live_events(websocket: WebSocket) -> None:
    token = websocket.query_params.get("token") or ""
    payload = decode_access_token(token)
    if not payload:
        await websocket.close(code=4401)
        return
    await websocket.accept()
    send_lock = asyncio.Lock()

    async def _heartbeat() -> None:
        while True:
            await asyncio.sleep(25)
            async with send_lock:
                await websocket.send_text(json.dumps({"type": "heartbeat"}))

    hb_task = asyncio.create_task(_heartbeat())
    try:
        async for evt in state_store.subscribe_events():
            async with send_lock:
                await websocket.send_text(json.dumps(evt))
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        hb_task.cancel()
        try:
            await hb_task
        except asyncio.CancelledError:
            pass
        except Exception:
            pass


@router.websocket("/ws/diagnostic-voice")
async def diagnostic_voice_stream(websocket: WebSocket) -> None:
    """
    Authenticated admin diagnostic voice pipe using the same Plivo audio protocol
    so administrators can verify microphone audio, Gemini Live Hindi/Hinglish voice,
    and tool calling before going live on PSTN.
    """
    token = websocket.query_params.get("token") or ""
    payload = decode_access_token(token)
    if not payload:
        await websocket.close(code=4401)
        return
    call_uuid = f"diag-{int(datetime.now(timezone.utc).timestamp() * 1000)}"
    bridge = PlivoGeminiCallBridge(
        websocket=websocket,
        call_uuid=call_uuid,
        caller_number="Admin-Diagnostic",
        called_number="SDZ-Foods-Console",
        is_diagnostic=True,
    )
    await bridge.run()
