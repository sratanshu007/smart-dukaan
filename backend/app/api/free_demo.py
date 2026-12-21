from datetime import datetime, timezone
from decimal import Decimal
import time
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_admin
from app.core.config import get_settings, resolve_store_name
from app.core.redis_client import state_store
from app.db.base import get_db
from app.db.models import (
    AdminUser,
    CallSession,
    CallTranscriptTurn,
    CustomerEnquiry,
    Distributor,
    Product,
    StoreSetting,
)
from app.services.catalogue import build_prompt_product_list_text
from app.voice.free_brain import (
    empty_report,
    generate_free_brain_reply,
    synthesize_edge_tts_mp3,
)
from app.voice.prompts import (
    DEFAULT_AGENT_NAME,
    DEFAULT_EDITABLE_MASTER_PROMPT,
    build_outbound_opening_line,
    build_smart_dukaan_system_instruction,
    today_date_ist,
)

router = APIRouter(prefix="/api/admin", tags=["free-demo"])


class DemoTTSRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1200)
    voice: str | None = None


class DemoCallStartRequest(BaseModel):
    distributor_id: int | None = None
    distributor_name: str = "Sharma Traders"
    distributor_city: str = "Kanpur"
    phone_number: str = "+919999999999"
    direction: str = "outbound"  # outbound | inbound
    call_purpose: str = "morning_order_call"


class DemoCallTurnRequest(BaseModel):
    user_text: str = Field(min_length=1, max_length=2000)


class DemoCallEndRequest(BaseModel):
    reason: str = "demo_completed"


@router.get("/prompt-preview")
async def get_prompt_preview(
    distributor_name: str = Query(default="Sharma Traders"),
    distributor_city: str = Query(default="Kanpur"),
    direction: str = Query(default="outbound"),
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    store = await db.get(StoreSetting, 1)
    product_list_text = await build_prompt_product_list_text(db)
    rendered = build_smart_dukaan_system_instruction(
        store,
        caller_number="+919999999999",
        direction=direction,
        customer_name=distributor_name,
        outbound_purpose="morning_order_call",
        distributor_city=distributor_city,
        product_list_text=product_list_text,
    )
    settings = get_settings()
    company_name = resolve_store_name(
        store.store_name if store else None, settings.store_name
    )
    agent_name = (
        store.agent_name.strip()
        if store and getattr(store, "agent_name", None) and store.agent_name.strip()
        else DEFAULT_AGENT_NAME
    )
    return {
        "company_name": company_name,
        "agent_name": agent_name,
        "today_date": today_date_ist(),
        "product_list_text": product_list_text,
        "rendered_prompt": rendered,
        "default_template": DEFAULT_EDITABLE_MASTER_PROMPT,
    }


@router.post("/demo/tts")
async def demo_free_tts(
    body: DemoTTSRequest,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> Response:
    store = await db.get(StoreSetting, 1)
    settings = get_settings()
    provider = (
        store.free_tts_provider.strip().lower()
        if store and getattr(store, "free_tts_provider", None)
        else "edge_tts"
    )
    if provider == "browser_tts":
        raise HTTPException(
            status_code=503,
            detail="Browser TTS selected — use client speechSynthesis.",
        )
    voice = (
        (body.voice or "").strip()
        or (store.free_tts_voice.strip() if store and getattr(store, "free_tts_voice", None) else "")
        or settings.free_tts_voice
        or "hi-IN-SwaraNeural"
    )
    audio_bytes, err = await synthesize_edge_tts_mp3(body.text, voice=voice)
    if not audio_bytes:
        raise HTTPException(
            status_code=503,
            detail=f"edge-tts unavailable ({err}). Falling back to browser speechSynthesis.",
        )
    return Response(content=audio_bytes, media_type="audio/mpeg")


@router.post("/demo/call/start")
async def start_free_demo_call(
    body: DemoCallStartRequest,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    store = await db.get(StoreSetting, 1)
    settings = get_settings()
    company_name = resolve_store_name(
        store.store_name if store else None, settings.store_name
    )
    agent_name = (
        store.agent_name.strip()
        if store and getattr(store, "agent_name", None) and store.agent_name.strip()
        else DEFAULT_AGENT_NAME
    )

    dist_name = body.distributor_name.strip() or "Sharma Traders"
    dist_city = body.distributor_city.strip()
    phone = body.phone_number.strip() or "+919999999999"
    if body.distributor_id is not None:
        dist = await db.get(Distributor, body.distributor_id)
        if dist is not None:
            dist_name = dist.name
            dist_city = ", ".join(p for p in [dist.city.strip(), dist.area.strip()] if p)
            phone = dist.phone_number

    product_list_text = await build_prompt_product_list_text(db)
    date_str = today_date_ist()
    direction = "inbound" if body.direction.lower() == "inbound" else "outbound"

    if direction == "outbound":
        opening_line = build_outbound_opening_line(
            company_name=company_name,
            customer_name=dist_name,
            outbound_purpose=body.call_purpose,
            today_date=date_str,
            agent_name=agent_name,
        )
    else:
        raw_greeting = (
            store.greeting_text.strip()
            if store and store.greeting_text and store.greeting_text.strip()
            else f"नमस्ते! {company_name} में आपका स्वागत है। मैं {agent_name} बोल रही हूँ। बताइए आज क्या ऑर्डर लिखूँ?"
        )
        opening_line = raw_greeting.replace("[COMPANY NAME]", company_name).replace("[SHOP NAME]", company_name)

    report = empty_report(
        distributor_name=dist_name,
        distributor_city=dist_city,
        today_date=date_str,
    )
    rendered_prompt = build_smart_dukaan_system_instruction(
        store,
        caller_number=phone,
        direction=direction,
        customer_name=dist_name,
        outbound_purpose=body.call_purpose,
        distributor_city=dist_city,
        product_list_text=product_list_text,
        today_date=date_str,
    )

    sess = CallSession(
        call_uuid=f"free-demo-{uuid4().hex[:10]}",
        caller_number=f"FreeDemo-{company_name[:20]}",
        called_number=phone,
        customer_name=dist_name,
        customer_phone=phone,
        distributor_id=body.distributor_id,
        distributor_city=dist_city,
        direction=direction,
        outbound_purpose=body.call_purpose,
        outbound_opening_line=opening_line,
        status="in_progress",
        answered_at=datetime.now(timezone.utc),
        call_outcome_status="connected",
        report_json=report,
        gemini_model_used=f"free:{(store.free_llm_provider if store and getattr(store, 'free_llm_provider', None) else 'auto')}",
    )
    db.add(sess)
    await db.commit()
    await db.refresh(sess)

    db.add(
        CallTranscriptTurn(
            call_session_id=sess.id,
            speaker="assistant",
            text=opening_line,
        )
    )
    await db.commit()

    await state_store.publish_event(
        "call_started",
        {
            "call_session_id": sess.id,
            "call_uuid": sess.call_uuid,
            "customer_phone": phone,
            "direction": direction,
        },
    )

    return {
        "call_session_id": sess.id,
        "call_uuid": sess.call_uuid,
        "company_name": company_name,
        "agent_name": agent_name,
        "distributor_name": dist_name,
        "distributor_city": dist_city,
        "today_date": date_str,
        "opening_line": opening_line,
        "rendered_prompt_preview": rendered_prompt,
        "report_json": report,
        "tts_provider": (store.free_tts_provider if store and getattr(store, "free_tts_provider", None) else "edge_tts"),
        "tts_voice": (store.free_tts_voice if store and getattr(store, "free_tts_voice", None) else settings.free_tts_voice),
        "stt_language": (store.free_stt_language if store and getattr(store, "free_stt_language", None) else settings.free_stt_language),
    }


@router.post("/demo/call/{call_id}/turn")
async def process_free_demo_turn(
    call_id: int,
    body: DemoCallTurnRequest,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    sess = await db.get(CallSession, call_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Demo call session not found")

    store = await db.get(StoreSetting, 1)
    settings = get_settings()
    company_name = resolve_store_name(
        store.store_name if store else None, settings.store_name
    )
    products = list(
        (await db.execute(select(Product).where(Product.is_active.is_(True)))).scalars().all()
    )
    product_list_text = await build_prompt_product_list_text(db)

    tx_rows = list(
        (
            await db.execute(
                select(CallTranscriptTurn)
                .where(CallTranscriptTurn.call_session_id == sess.id)
                .order_by(CallTranscriptTurn.id.asc())
            )
        ).scalars().all()
    )
    history = [
        {
            "role": "assistant" if t.speaker == "assistant" else "user",
            "content": t.text,
        }
        for t in tx_rows
        if t.speaker in {"caller", "assistant"}
    ]

    current_report = sess.report_json or empty_report(
        distributor_name=sess.customer_name or "Distributor",
        distributor_city=sess.distributor_city or "",
    )
    system_instruction = build_smart_dukaan_system_instruction(
        store,
        caller_number=sess.customer_phone or "",
        direction=sess.direction,
        customer_name=sess.customer_name or "",
        outbound_purpose=sess.outbound_purpose or "morning_order_call",
        distributor_city=sess.distributor_city or "",
        product_list_text=product_list_text,
    )

    reply_text, should_end, updated_report, provider_used = await generate_free_brain_reply(
        store=store,
        products=products,
        system_instruction=system_instruction,
        history=history,
        user_text=body.user_text.strip(),
        current_report=current_report,
        company_name=company_name,
        distributor_name=sess.customer_name or "Distributor",
    )

    db.add(CallTranscriptTurn(call_session_id=sess.id, speaker="caller", text=body.user_text.strip()))
    db.add(CallTranscriptTurn(call_session_id=sess.id, speaker="assistant", text=reply_text))
    sess.report_json = updated_report
    sess.call_outcome_status = updated_report.get("call_status") or "connected"
    sess.callback_time = updated_report.get("callback_time") or ""
    sess.questions_to_answer = updated_report.get("questions_to_answer") or ""
    sess.ai_summary = updated_report.get("summary") or sess.ai_summary
    sess.gemini_model_used = f"free:{provider_used}"
    await db.commit()

    return {
        "reply_text": reply_text,
        "should_end_call": should_end,
        "provider_used": provider_used,
        "report_json": updated_report,
    }


@router.post("/demo/call/{call_id}/end")
async def end_free_demo_call(
    call_id: int,
    body: DemoCallEndRequest,
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    sess = await db.get(CallSession, call_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Demo call session not found")

    now = datetime.now(timezone.utc)
    sess.status = "completed"
    sess.ended_at = now
    sess.ended_by_ai = True
    sess.end_call_reason = body.reason[:190]
    if sess.started_at:
        started = sess.started_at if sess.started_at.tzinfo else sess.started_at.replace(tzinfo=timezone.utc)
        sess.duration_seconds = max(1, int((now - started).total_seconds()))

    report = sess.report_json or empty_report(
        distributor_name=sess.customer_name or "Distributor",
        distributor_city=sess.distributor_city or "",
    )
    if not report.get("summary"):
        if report.get("order_items"):
            report["summary"] = f"ऑर्डर प्राप्त ({len(report['order_items'])} आइटम)"
        elif report.get("complaint"):
            report["summary"] = f"शिकायत दर्ज: {report['complaint'][:80]}"
        elif report.get("callback_time"):
            report["summary"] = f"कॉल बैक समय: {report['callback_time']}"
        else:
            report["summary"] = "डेमो कॉल समाप्त — कोई ऑर्डर नहीं।"

    sess.report_json = report
    sess.ai_summary = report["summary"]
    sess.call_outcome_status = report.get("call_status") or "connected"
    if report.get("order_received") and report.get("order_items"):
        sess.call_classification = "order"
    elif report.get("complaint"):
        sess.call_classification = "complaint"
    else:
        sess.call_classification = "inquiry"

    saved_enquiry_code: str | None = None
    if report.get("order_items") or report.get("complaint") or report.get("questions_to_answer"):
        max_res = await db.execute(select(func.max(CustomerEnquiry.id)))
        next_num = 10001 + int(max_res.scalar_one() or 0)
        code = f"SDZ-{next_num}"
        items = report.get("order_items") or []
        lead_cat = (
            "order"
            if items
            else ("complaint" if report.get("complaint") else "inquiry")
        )
        prod_summary = ", ".join(
            f"{i.get('product')} ({i.get('quantity')} {i.get('unit', 'CB')})"
            for i in items
        )
        enq = CustomerEnquiry(
            enquiry_code=code,
            call_session_id=sess.id,
            customer_name=sess.customer_name or "Distributor",
            phone_number=sess.customer_phone or "",
            requirement_type="Free Demo Distributor Order" if items else "Free Demo Follow-up",
            product_interested=(prod_summary or "Distributor Call Follow-up")[:200],
            quantity=len(items) or 1,
            quantity_text=f"{len(items)} items" if items else "",
            order_items_json=items,
            complaint_details=report.get("complaint", ""),
            questions_to_answer=report.get("questions_to_answer", ""),
            callback_time=report.get("callback_time", ""),
            delivery_city=sess.distributor_city or "",
            lead_category=lead_cat,
            order_purpose="wholesale",
            requirement=prod_summary or report.get("complaint", "") or report.get("questions_to_answer", ""),
            ai_summary=report["summary"],
            action_required="SDZ Foods team: review Free Demo call report",
            callback_requested=bool(report.get("callback_time")),
            customer_confirmed=bool(report.get("order_received")),
            follow_up_required=True,
            status="new",
        )
        db.add(enq)
        saved_enquiry_code = code

    if sess.distributor_id is not None:
        dist = await db.get(Distributor, sess.distributor_id)
        if dist is not None:
            dist.last_called_at = now
            dist.last_call_status = sess.call_outcome_status

    await db.commit()
    return {
        "call_session_id": sess.id,
        "status": sess.status,
        "duration_seconds": sess.duration_seconds,
        "saved_enquiry_code": saved_enquiry_code,
        "report_json": report,
    }


@router.post("/test-voice-pipeline")
async def test_live_voice_pipeline(
    _: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Run an end-to-end latency & readiness check of Brain (Groq) + TTS (edge-tts) + Prompt."""
    store = await db.get(StoreSetting, 1)
    settings = get_settings()
    company_name = resolve_store_name(store.store_name if store else None, settings.store_name)
    products = list(
        (await db.execute(select(Product).where(Product.is_active.is_(True)))).scalars().all()
    )
    product_list_text = await build_prompt_product_list_text(db)
    system_instruction = build_smart_dukaan_system_instruction(
        store,
        caller_number="+919999999999",
        direction="outbound",
        customer_name="Sharma Traders",
        outbound_purpose="morning_order_call",
        distributor_city="Kanpur",
        product_list_text=product_list_text,
    )
    t0 = time.monotonic()
    reply_text, should_end, report, provider_used = await generate_free_brain_reply(
        store=store,
        products=products,
        system_instruction=system_instruction,
        history=[],
        user_text="Milk Rusk 300gm ke 5 CB kal subah ke liye likh lo",
        current_report=empty_report(distributor_name="Sharma Traders", distributor_city="Kanpur"),
        company_name=company_name,
        distributor_name="Sharma Traders",
    )
    llm_ms = int((time.monotonic() - t0) * 1000)

    t1 = time.monotonic()
    voice = (
        (store.free_tts_voice.strip() if store and getattr(store, "free_tts_voice", None) else "")
        or settings.free_tts_voice
        or "hi-IN-SwaraNeural"
    )
    mp3_bytes, tts_err = await synthesize_edge_tts_mp3(reply_text, voice=voice)
    tts_ms = int((time.monotonic() - t1) * 1000)

    return {
        "ok": True,
        "company_name": company_name,
        "provider_used": provider_used,
        "llm_latency_ms": llm_ms,
        "reply_text": reply_text,
        "should_end_call": should_end,
        "extracted_order_items": report.get("order_items", []),
        "tts_voice": voice,
        "tts_ok": bool(mp3_bytes),
        "tts_bytes": len(mp3_bytes) if mp3_bytes else 0,
        "tts_latency_ms": tts_ms,
        "tts_error": tts_err,
    }
