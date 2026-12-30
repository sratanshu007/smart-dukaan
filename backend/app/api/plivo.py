from datetime import datetime, timezone
import hashlib
import logging
import time
from typing import Any
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket
import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings, resolve_store_name
from app.core.redis_client import state_store
from app.core.security import verify_plivo_webhook
from app.db.base import get_db
from app.services.document_extractor import sync_document_contact_for_session
from app.db.models import (
    CallbackRequest,
    CallSession,
    CallTranscriptTurn,
    CustomerEnquiry,
    Distributor,
    Product,
    StoreSetting,
    WebhookEvent,
)
from app.services.catalogue import (
    build_prompt_product_list_text,
    extract_catalogue_item_names,
)
from app.services.notifications import (
    enqueue_and_dispatch_owner_notifications,
    normalize_indian_phone,
)
from app.services.plivo_service import (
    build_answer_stream_xml,
    build_dial_action_xml,
    build_free_closing_xml,
    build_free_get_input_xml,
    build_free_record_xml,
    build_transfer_xml,
)
from app.services.summary_service import finalize_call_session
from app.voice.call_bridge import PlivoGeminiCallBridge
from app.voice.free_brain import (
    empty_report,
    generate_free_brain_reply,
    get_shared_http_client,
    synthesize_edge_tts_mp3,
    transcribe_audio_with_groq,
)
from app.voice.prompts import (
    DEFAULT_AGENT_NAME,
    build_outbound_opening_line,
    build_smart_dukaan_system_instruction,
    today_date_ist,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/plivo", tags=["plivo"])

# Short-lived in-memory cache for free Edge-TTS MP3 audio fetched by Plivo <Play>
_FREE_TTS_CACHE: dict[str, tuple[float, bytes]] = {}
_FREE_TTS_TTL_SECONDS = 300.0
# Track recent /answer hits by call_uuid so if Plivo retries fallback within 10s
# (e.g. if <GetInput speech> isn't supported on that account), we auto-switch to <Record> + Groq Whisper!
_RECENT_ANSWER_CALLS: dict[str, float] = {}
_PREFER_RECORD_FALLBACK = False
_PLIVO_XML_MEDIA_TYPE = "text/xml; charset=utf-8"


def _use_free_voice_engine(store: StoreSetting | None) -> bool:
    mode = (
        (store.voice_engine_mode if store and getattr(store, "voice_engine_mode", None) else "gemini_live")
        .strip()
        .lower()
    )
    return mode == "free_demo"


async def _build_free_tts_url(text: str, store: StoreSetting | None) -> str | None:
    """Generate free Edge-TTS MP3 and return a public HTTPS URL for Plivo <Play>, or None."""
    settings = get_settings()
    provider = (
        store.free_tts_provider.strip().lower()
        if store and getattr(store, "free_tts_provider", None)
        else "edge_tts"
    )
    if provider == "browser_tts":
        return None
    public_base = settings.normalized_public_base_url
    if not public_base.startswith("http"):
        return None
    voice = (
        (store.free_tts_voice.strip() if store and getattr(store, "free_tts_voice", None) else "")
        or settings.free_tts_voice
        or "hi-IN-SwaraNeural"
    )
    now = time.monotonic()
    expired = [k for k, (ts, _) in _FREE_TTS_CACHE.items() if now - ts > _FREE_TTS_TTL_SECONDS]
    for k in expired:
        _FREE_TTS_CACHE.pop(k, None)

    token = hashlib.sha256(f"{voice}:{text}".encode("utf-8")).hexdigest()[:24]
    if token in _FREE_TTS_CACHE:
        url = f"{public_base}/api/plivo/tts/{token}.mp3"
        logger.info("Reusing cached Edge-TTS MP3 token=%s url=%s", token, url)
        return url

    try:
        mp3_bytes, err = await synthesize_edge_tts_mp3(text, voice=voice)
    except Exception as exc:
        logger.warning("Free Edge-TTS exception, falling back to Plivo <Speak>: %s", exc)
        return None
    if not mp3_bytes:
        logger.warning("Free Edge-TTS fallback to Plivo <Speak>: %s", err)
        return None
    _FREE_TTS_CACHE[token] = (now, mp3_bytes)
    url = f"{public_base}/api/plivo/tts/{token}.mp3"
    logger.info("Generated Edge-TTS MP3 voice=%s bytes=%d url=%s", voice, len(mp3_bytes), url)
    return url


@router.api_route("/tts/{token}.mp3", methods=["GET", "HEAD"])
async def serve_free_tts_mp3(token: str, request: Request) -> Response:
    entry = _FREE_TTS_CACHE.get(token)
    if entry is None:
        raise HTTPException(status_code=404, detail="TTS audio expired or not found")
    _, audio_bytes = entry
    headers = {
        "Content-Length": str(len(audio_bytes)),
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
    }
    if request.method.upper() == "HEAD":
        logger.info("Plivo TTS HEAD token=%s bytes=%d ua=%s", token, len(audio_bytes), request.headers.get("user-agent"))
        return Response(status_code=200, media_type="audio/mpeg", headers=headers)
    logger.info(
        "Serving Edge-TTS MP3 to Plivo token=%s bytes=%d ua=%s",
        token,
        len(audio_bytes),
        request.headers.get("user-agent"),
    )
    return Response(content=audio_bytes, media_type="audio/mpeg", headers=headers)


async def _save_free_call_outcome(db: AsyncSession, sess: CallSession, report: dict[str, Any]) -> None:
    now = datetime.now(timezone.utc)
    sess.status = "completed"
    sess.ended_at = now
    sess.ended_by_ai = True
    if sess.started_at:
        started = sess.started_at if sess.started_at.tzinfo else sess.started_at.replace(tzinfo=timezone.utc)
        sess.duration_seconds = max(1, int((now - started).total_seconds()))
    if not report.get("summary"):
        if report.get("order_items"):
            report["summary"] = f"ऑर्डर प्राप्त ({len(report['order_items'])} आइटम)"
        elif report.get("complaint"):
            report["summary"] = f"शिकायत दर्ज: {report['complaint'][:80]}"
        elif report.get("callback_time"):
            report["summary"] = f"कॉल बैक समय: {report['callback_time']}"
        else:
            report["summary"] = "कॉल समाप्त।"
    sess.report_json = report
    sess.ai_summary = report["summary"]
    sess.call_outcome_status = report.get("call_status") or "connected"
    if report.get("order_received") and report.get("order_items"):
        sess.call_classification = "order"
    elif report.get("complaint"):
        sess.call_classification = "complaint"
    else:
        sess.call_classification = "inquiry"

    if report.get("order_items") or report.get("complaint") or report.get("questions_to_answer"):
        existing_enq = (
            await db.execute(
                select(CustomerEnquiry).where(CustomerEnquiry.call_session_id == sess.id)
            )
        ).scalar_one_or_none()
        items = report.get("order_items") or []
        prod_summary = ", ".join(
            f"{i.get('product')} ({i.get('quantity')} {i.get('unit', 'CB')})"
            for i in items
        )
        lead_cat = "order" if items else ("complaint" if report.get("complaint") else "inquiry")
        req_txt = prod_summary or report.get("complaint", "") or report.get("questions_to_answer", "")
        if existing_enq is not None:
            existing_enq.product_interested = (prod_summary or "Distributor Call Follow-up")[:200]
            existing_enq.quantity = len(items) or 1
            existing_enq.quantity_text = f"{len(items)} items" if items else ""
            existing_enq.order_items_json = items
            existing_enq.complaint_details = report.get("complaint", "")
            existing_enq.questions_to_answer = report.get("questions_to_answer", "")
            existing_enq.callback_time = report.get("callback_time", "")
            existing_enq.lead_category = lead_cat
            existing_enq.requirement = req_txt
            existing_enq.ai_summary = report["summary"]
            existing_enq.callback_requested = bool(report.get("callback_time"))
            existing_enq.customer_confirmed = bool(report.get("order_received"))
        else:
            max_res = await db.execute(select(func.max(CustomerEnquiry.id)))
            next_num = 10001 + int(max_res.scalar_one() or 0)
            enq = CustomerEnquiry(
                enquiry_code=f"SDZ-{next_num}",
                call_session_id=sess.id,
                customer_name=sess.customer_name or "Distributor",
                phone_number=sess.customer_phone or sess.caller_number,
                requirement_type="Live Free Voice Order" if items else "Live Free Voice Follow-up",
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
                requirement=req_txt,
                ai_summary=report["summary"],
                action_required="SDZ Foods team: review call report",
                callback_requested=bool(report.get("callback_time")),
                customer_confirmed=bool(report.get("order_received")),
                follow_up_required=True,
                status="new",
            )
            db.add(enq)
    if sess.distributor_id is not None:
        dist = await db.get(Distributor, sess.distributor_id)
        if dist is not None:
            dist.last_called_at = now
            dist.last_call_status = sess.call_outcome_status
    await db.commit()
    await sync_document_contact_for_session(db, sess)
    await state_store.publish_event(
        "call_ended",
        {
            "call_session_id": sess.id,
            "call_uuid": sess.call_uuid,
            "status": sess.status,
            "call_classification": sess.call_classification,
            "call_outcome_status": sess.call_outcome_status,
            "duration_seconds": sess.duration_seconds,
            "ai_summary": sess.ai_summary,
            "report_json": sess.report_json,
        },
    )


async def _publish_free_turn(sess: CallSession, turn: CallTranscriptTurn) -> None:
    """Publish a newly persisted call turn over WebSocket so dashboard updates immediately."""
    await state_store.publish_event(
        "transcript_turn",
        {
            "id": turn.id,
            "call_session_id": sess.id,
            "call_uuid": sess.call_uuid,
            "speaker": turn.speaker,
            "text": turn.text,
            "tool_name": turn.tool_name,
            "tool_payload": turn.tool_payload,
            "timestamp": turn.timestamp.isoformat() if turn.timestamp else None,
        },
    )


async def _parse_plivo_params(request: Request) -> tuple[dict[str, str], dict[str, str]]:
    """Return (merged_params, post_body_only_params) so V3 signature checks POST body accurately."""
    query_params: dict[str, str] = {k: str(v) for k, v in request.query_params.items()}
    post_params: dict[str, str] = {}
    if request.method.upper() == "POST":
        ct = (request.headers.get("content-type") or "").lower()
        if "application/x-www-form-urlencoded" in ct or "multipart/form-data" in ct:
            form = await request.form()
            for k, v in form.items():
                post_params[str(k)] = str(v)
        else:
            try:
                body = await request.json()
                if isinstance(body, dict):
                    for k, v in body.items():
                        post_params[str(k)] = str(v)
            except Exception:
                pass
    merged = {**query_params, **post_params}
    return merged, post_params


async def _record_webhook_once(
    db: AsyncSession,
    event_key: str,
    endpoint: str,
    call_uuid: str | None,
    payload: dict[str, Any],
) -> bool:
    """Prevent duplicate webhook processing using Redis + DB unique key."""
    acquired = await state_store.acquire_idempotency_key(event_key, ttl_seconds=86400)
    if not acquired:
        return False
    existing = await db.execute(
        select(WebhookEvent).where(WebhookEvent.event_key == event_key)
    )
    if existing.scalar_one_or_none() is not None:
        return False
    db.add(
        WebhookEvent(
            event_key=event_key,
            source="plivo",
            endpoint=endpoint,
            call_uuid=call_uuid,
            payload=payload,
        )
    )
    await db.commit()
    return True


async def _find_call_session(
    db: AsyncSession,
    call_uuid: str = "",
    request_uuid: str = "",
    outbound_call_id_raw: str | None = None,
) -> CallSession | None:
    if outbound_call_id_raw and str(outbound_call_id_raw).isdigit():
        sess = await db.get(CallSession, int(outbound_call_id_raw))
        if sess is not None:
            return sess
    if call_uuid:
        res = await db.execute(select(CallSession).where(CallSession.call_uuid == call_uuid))
        sess = res.scalar_one_or_none()
        if sess is not None:
            return sess
    if request_uuid:
        res = await db.execute(
            select(CallSession).where(CallSession.plivo_request_uuid == request_uuid)
        )
        sess = res.scalar_one_or_none()
        if sess is not None:
            return sess
    return None


def _is_plivo_retry_fallback(call_uuid: str, store: StoreSetting | None = None) -> bool:
    global _PREFER_RECORD_FALLBACK
    now = time.monotonic()
    stale = [k for k, ts in _RECENT_ANSWER_CALLS.items() if now - ts > 15.0]
    for k in stale:
        _RECENT_ANSWER_CALLS.pop(k, None)
    prev = _RECENT_ANSWER_CALLS.get(call_uuid)
    _RECENT_ANSWER_CALLS[call_uuid] = now
    if prev is not None and (now - prev) <= 10.0:
        _PREFER_RECORD_FALLBACK = True
        return True
    # When GROQ_API_KEY is configured, skip GetInput round-trip and go straight to
    # ultra-fast <Play> + <Record> + Groq Whisper so calls connect 1.2s faster!
    settings = get_settings()
    groq_ready = bool(
        (store.groq_api_key.strip() if store and getattr(store, "groq_api_key", None) else "")
        or settings.groq_api_key
    )
    if groq_ready and not settings.allow_unsigned_dev_webhooks:
        return True
    return _PREFER_RECORD_FALLBACK


async def _build_free_answer_response(
    *,
    db: AsyncSession,
    sess: CallSession,
    store: StoreSetting | None,
    opening_line: str,
    call_uuid: str,
    endpoint_label: str,
) -> Response:
    settings = get_settings()
    if is_new_turn := not sess.outbound_opening_line or sess.outbound_opening_line != opening_line:
        sess.outbound_opening_line = opening_line
    # Avoid duplicate opening turns if Plivo retries fallback
    existing_turns = (
        await db.execute(
            select(func.count(CallTranscriptTurn.id)).where(
                CallTranscriptTurn.call_session_id == sess.id
            )
        )
    ).scalar_one()
    opening_turn: CallTranscriptTurn | None = None
    if int(existing_turns or 0) == 0:
        opening_turn = CallTranscriptTurn(call_session_id=sess.id, speaker="assistant", text=opening_line)
        db.add(opening_turn)
    await db.commit()
    if opening_turn is not None:
        await db.refresh(opening_turn)
        await state_store.publish_event(
            "call_started",
            {
                "call_session_id": sess.id,
                "call_uuid": sess.call_uuid,
                "caller_number": sess.caller_number,
                "customer_phone": sess.customer_phone,
                "customer_name": sess.customer_name or "",
                "direction": sess.direction,
                "status": sess.status,
            },
        )
        await _publish_free_turn(sess, opening_turn)

    mp3_url = await _build_free_tts_url(opening_line, store)
    stt_lang = (
        store.free_stt_language.strip()
        if store and getattr(store, "free_stt_language", None) and store.free_stt_language.strip()
        else settings.free_stt_language
    )
    use_record_fallback = _is_plivo_retry_fallback(call_uuid, store)
    if use_record_fallback:
        action_url = f"{settings.normalized_public_base_url}/api/plivo/free-record?{urlencode({'call_session_id': sess.id})}"
        xml_out = build_free_record_xml(
            action_url=action_url,
            text=opening_line,
            mp3_url=mp3_url,
            stt_language=stt_lang,
        )
        logger.warning(
            "Plivo %s retry fallback -> switching to <Record>+GroqWhisper XML (session=%s): %s",
            endpoint_label,
            sess.id,
            xml_out.replace("\n", " "),
        )
    else:
        action_url = f"{settings.normalized_public_base_url}/api/plivo/free-input?{urlencode({'call_session_id': sess.id})}"
        xml_out = build_free_get_input_xml(
            action_url=action_url,
            text=opening_line,
            mp3_url=mp3_url,
            stt_language=stt_lang,
        )
        logger.info(
            "Plivo %s returning XML (session=%s): %s",
            endpoint_label,
            sess.id,
            xml_out.replace("\n", " "),
        )
    return Response(content=xml_out, media_type=_PLIVO_XML_MEDIA_TYPE)


async def _handle_free_caller_turn(
    *,
    db: AsyncSession,
    sess: CallSession,
    store: StoreSetting | None,
    speech_text: str,
    mode: str,
) -> Response:
    settings = get_settings()
    stt_lang = (
        store.free_stt_language.strip()
        if store and getattr(store, "free_stt_language", None) and store.free_stt_language.strip()
        else settings.free_stt_language
    )
    action_endpoint = "free-record" if mode == "record" else "free-input"
    action_url = f"{settings.normalized_public_base_url}/api/plivo/{action_endpoint}?{urlencode({'call_session_id': sess.id})}"

    def _build_listen_xml(reply: str, mp3: str | None) -> str:
        if mode == "record":
            return build_free_record_xml(
                action_url=action_url, text=reply, mp3_url=mp3, stt_language=stt_lang
            )
        return build_free_get_input_xml(
            action_url=action_url, text=reply, mp3_url=mp3, stt_language=stt_lang
        )

    if not speech_text:
        reprompt = "जी, क्या आप लाइन पर हैं? कृपया बताइए मैं आपकी क्या सहायता कर सकती हूँ?"
        last_turn = (
            await db.execute(
                select(CallTranscriptTurn)
                .where(CallTranscriptTurn.call_session_id == sess.id)
                .order_by(CallTranscriptTurn.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if last_turn and last_turn.speaker == "assistant" and "लाइन पर हैं" in last_turn.text:
            closing_msg = "कोई आवाज़ नहीं मिल रही जी, कृपया बाद में कॉल करें। धन्यवाद!"
            mp3_url = await _build_free_tts_url(closing_msg, store)
            await _save_free_call_outcome(
                db,
                sess,
                sess.report_json
                or empty_report(
                    distributor_name=sess.customer_name or "Customer",
                    distributor_city=sess.distributor_city or "",
                ),
            )
            return Response(
                content=build_free_closing_xml(text=closing_msg, mp3_url=mp3_url, language=stt_lang),
                media_type=_PLIVO_XML_MEDIA_TYPE,
            )
        reprompt_turn = CallTranscriptTurn(call_session_id=sess.id, speaker="assistant", text=reprompt)
        db.add(reprompt_turn)
        await db.commit()
        await db.refresh(reprompt_turn)
        await _publish_free_turn(sess, reprompt_turn)
        mp3_url = await _build_free_tts_url(reprompt, store)
        return Response(content=_build_listen_xml(reprompt, mp3_url), media_type=_PLIVO_XML_MEDIA_TYPE)

    company_name = resolve_store_name(store.store_name if store else None, settings.store_name)
    products = list(
        (await db.execute(select(Product).where(Product.is_active.is_(True)))).scalars().all()
    )
    product_list_text = await build_prompt_product_list_text(db, store=store)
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
        {"role": "assistant" if t.speaker == "assistant" else "user", "content": t.text}
        for t in tx_rows
        if t.speaker in {"caller", "assistant"}
    ]
    # Commit & stream caller transcript immediately before LLM reply latency
    caller_turn = CallTranscriptTurn(call_session_id=sess.id, speaker="caller", text=speech_text)
    db.add(caller_turn)
    await db.commit()
    await db.refresh(caller_turn)
    await _publish_free_turn(sess, caller_turn)

    current_report = sess.report_json or empty_report(
        distributor_name=sess.customer_name or "Distributor",
        distributor_city=sess.distributor_city or "",
    )
    system_instruction = build_smart_dukaan_system_instruction(
        store,
        caller_number=sess.customer_phone or sess.caller_number,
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
        user_text=speech_text,
        current_report=current_report,
        company_name=company_name,
        distributor_name=sess.customer_name or "Distributor",
    )

    assistant_turn = CallTranscriptTurn(call_session_id=sess.id, speaker="assistant", text=reply_text)
    db.add(assistant_turn)
    sess.report_json = updated_report
    sess.call_outcome_status = updated_report.get("call_status") or "connected"
    sess.callback_time = updated_report.get("callback_time") or ""
    sess.questions_to_answer = updated_report.get("questions_to_answer") or ""
    sess.ai_summary = updated_report.get("summary") or sess.ai_summary
    sess.gemini_model_used = f"free:{provider_used}"
    await db.commit()
    await db.refresh(assistant_turn)
    await _publish_free_turn(sess, assistant_turn)

    mp3_url = await _build_free_tts_url(reply_text, store)
    if should_end:
        await _save_free_call_outcome(db, sess, updated_report)
        return Response(
            content=build_free_closing_xml(text=reply_text, mp3_url=mp3_url, language=stt_lang),
            media_type=_PLIVO_XML_MEDIA_TYPE,
        )
    return Response(content=_build_listen_xml(reply_text, mp3_url), media_type=_PLIVO_XML_MEDIA_TYPE)


@router.api_route("/answer", methods=["GET", "POST"])
async def plivo_answer_webhook(request: Request, db: AsyncSession = Depends(get_db)) -> Response:
    params, post_params = await _parse_plivo_params(request)
    is_valid, reason = verify_plivo_webhook(
        request, post_params if request.method.upper() == "POST" else None
    )
    if not is_valid:
        logger.warning(
            "Rejected Plivo /answer webhook url=%s reason=%s", request.url, reason
        )
        raise HTTPException(status_code=403, detail=f"Invalid Plivo signature: {reason}")
    logger.info(
        "Plivo /answer hit call_uuid=%s from=%s to=%s",
        params.get("CallUUID"),
        params.get("From"),
        params.get("To"),
    )

    settings = get_settings()
    call_uuid = params.get("CallUUID") or params.get("ALegUUID") or f"call-{int(datetime.now(timezone.utc).timestamp())}"
    from_num = normalize_indian_phone(params.get("From")) or params.get("From", "Unknown")
    to_num = normalize_indian_phone(params.get("To")) or params.get("To", settings.plivo_phone_number)

    event_key = f"answer:{call_uuid}"
    is_new = await _record_webhook_once(db, event_key, "/api/plivo/answer", call_uuid, params)
    if is_new:
        existing = await db.execute(select(CallSession).where(CallSession.call_uuid == call_uuid))
        if existing.scalar_one_or_none() is None:
            store = await db.get(StoreSetting, 1)
            new_sess = CallSession(
                call_uuid=call_uuid,
                caller_number=from_num,
                called_number=to_num,
                customer_phone=from_num,
                direction="inbound",
                status="ringing",
                gemini_model_used=store.gemini_model if store else settings.gemini_live_model,
            )
            db.add(new_sess)
            await db.commit()
            await db.refresh(new_sess)
            await state_store.publish_event(
                "call_ringing",
                {
                    "call_session_id": new_sess.id,
                    "call_uuid": call_uuid,
                    "caller_number": from_num,
                    "customer_phone": from_num,
                    "called_number": to_num,
                    "direction": "inbound",
                    "status": new_sess.status,
                },
            )

    store = await db.get(StoreSetting, 1)
    if _use_free_voice_engine(store):
        sess = (
            await db.execute(select(CallSession).where(CallSession.call_uuid == call_uuid))
        ).scalar_one_or_none()
        if sess is None:
            sess = CallSession(
                call_uuid=call_uuid,
                caller_number=from_num,
                called_number=to_num,
                customer_phone=from_num,
                direction="inbound",
                status="in_progress",
                answered_at=datetime.now(timezone.utc),
                gemini_model_used=f"free:{(store.free_llm_provider if store and getattr(store, 'free_llm_provider', None) else 'auto')}",
            )
            db.add(sess)
            await db.commit()
            await db.refresh(sess)
        else:
            sess.status = "in_progress"
            sess.answered_at = sess.answered_at or datetime.now(timezone.utc)
        company_name = resolve_store_name(store.store_name if store else None, settings.store_name)
        agent_name = (
            store.agent_name.strip()
            if store and getattr(store, "agent_name", None) and store.agent_name.strip()
            else DEFAULT_AGENT_NAME
        )
        raw_greeting = (
            store.greeting_text.strip()
            if store and store.greeting_text and store.greeting_text.strip()
            else f"नमस्ते! {company_name} में आपका स्वागत है। मैं {agent_name} बोल रही हूँ। कृपया बताइए मैं आपकी क्या मदद करूँ?"
        )
        opening_line = (
            raw_greeting.replace("[COMPANY NAME]", company_name)
            .replace("[SHOP NAME]", company_name)
            .replace("{{company_name}}", company_name)
            .replace("{{agent_name}}", agent_name)
        )
        if agent_name not in {"प्रिया", "Priya"}:
            opening_line = opening_line.replace("Priya", agent_name).replace("प्रिया", agent_name)
        sess.report_json = sess.report_json or empty_report(
            distributor_name=sess.customer_name or "Customer",
            distributor_city=sess.distributor_city or "",
            today_date=today_date_ist(),
        )
        return await _build_free_answer_response(
            db=db,
            sess=sess,
            store=store,
            opening_line=opening_line,
            call_uuid=call_uuid,
            endpoint_label="/answer",
        )

    manager_phone = (
        (store.manager_phone if store and store.manager_phone else "")
        or settings.manager_phone_number
    )
    xml_body = build_answer_stream_xml(
        call_uuid=call_uuid,
        from_number=from_num,
        to_number=to_num,
        gemini_ready=bool(settings.gemini_api_key),
        manager_phone=manager_phone if (store is None or store.manager_available) else "",
        store_name=resolve_store_name(
            store.store_name if store else None, settings.store_name
        ),
        direction="inbound",
    )
    return Response(content=xml_body, media_type=_PLIVO_XML_MEDIA_TYPE)


@router.api_route("/ring", methods=["GET", "POST"])
async def plivo_outbound_ring_webhook(request: Request, db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    params, post_params = await _parse_plivo_params(request)
    is_valid, reason = verify_plivo_webhook(
        request, post_params if request.method.upper() == "POST" else None
    )
    if not is_valid:
        raise HTTPException(status_code=403, detail=f"Invalid Plivo signature: {reason}")

    call_uuid = params.get("CallUUID") or ""
    request_uuid = params.get("RequestUUID") or ""
    outbound_call_id = params.get("outbound_call_id") or request.query_params.get("outbound_call_id")
    sess = await _find_call_session(db, call_uuid, request_uuid, outbound_call_id)
    if sess is not None:
        if call_uuid and sess.call_uuid != call_uuid:
            conflict = (
                await db.execute(select(CallSession).where(CallSession.call_uuid == call_uuid))
            ).scalar_one_or_none()
            if conflict is None:
                sess.call_uuid = call_uuid
        if request_uuid and not sess.plivo_request_uuid:
            sess.plivo_request_uuid = request_uuid
        if sess.status in {"initiating", "ringing"}:
            sess.status = "ringing"
        await db.commit()
        await state_store.publish_event(
            "call_ringing",
            {
                "call_session_id": sess.id,
                "call_uuid": sess.call_uuid,
                "customer_phone": sess.customer_phone,
                "direction": sess.direction,
            },
        )
    return {"status": "ok"}


@router.api_route("/outbound-answer", methods=["GET", "POST"])
async def plivo_outbound_answer_webhook(request: Request, db: AsyncSession = Depends(get_db)) -> Response:
    params, post_params = await _parse_plivo_params(request)
    is_valid, reason = verify_plivo_webhook(
        request, post_params if request.method.upper() == "POST" else None
    )
    if not is_valid:
        logger.warning(
            "Rejected Plivo /outbound-answer webhook url=%s reason=%s",
            request.url,
            reason,
        )
        raise HTTPException(status_code=403, detail=f"Invalid Plivo signature: {reason}")
    logger.info(
        "Plivo /outbound-answer hit call_uuid=%s from=%s to=%s outbound_call_id=%s",
        params.get("CallUUID"),
        params.get("From"),
        params.get("To"),
        params.get("outbound_call_id") or request.query_params.get("outbound_call_id"),
    )

    settings = get_settings()
    call_uuid = params.get("CallUUID") or f"out-{int(datetime.now(timezone.utc).timestamp())}"
    request_uuid = params.get("RequestUUID") or ""
    outbound_call_id = params.get("outbound_call_id") or request.query_params.get("outbound_call_id")
    from_num = normalize_indian_phone(params.get("From")) or params.get("From", settings.plivo_phone_number)
    to_num = normalize_indian_phone(params.get("To")) or params.get("To", "")

    event_key = f"outbound_answer:{call_uuid}"
    await _record_webhook_once(db, event_key, "/api/plivo/outbound-answer", call_uuid, params)

    store = await db.get(StoreSetting, 1)
    sess = await _find_call_session(db, call_uuid, request_uuid, outbound_call_id)
    if sess is None:
        sess = CallSession(
            call_uuid=call_uuid,
            plivo_request_uuid=request_uuid or None,
            caller_number=from_num or settings.plivo_phone_number or "SDZ Foods",
            called_number=to_num or "Unknown",
            customer_phone=to_num or "Unknown",
            direction="outbound",
            status="in_progress",
            answered_at=datetime.now(timezone.utc),
            gemini_model_used=store.gemini_model if store else settings.gemini_live_model,
        )
        db.add(sess)
        await db.commit()
        await db.refresh(sess)
    else:
        if call_uuid and sess.call_uuid != call_uuid:
            conflict = (
                await db.execute(select(CallSession).where(CallSession.call_uuid == call_uuid))
            ).scalar_one_or_none()
            if conflict is None:
                sess.call_uuid = call_uuid
        if request_uuid and not sess.plivo_request_uuid:
            sess.plivo_request_uuid = request_uuid
        sess.direction = "outbound"
        sess.status = "in_progress"
        if sess.answered_at is None:
            sess.answered_at = datetime.now(timezone.utc)
        if to_num and not sess.customer_phone:
            sess.customer_phone = to_num
        await db.commit()
        await sync_document_contact_for_session(db, sess)

    if _use_free_voice_engine(store):
        company_name = resolve_store_name(store.store_name if store else None, settings.store_name)
        agent_name = (
            store.agent_name.strip()
            if store and getattr(store, "agent_name", None) and store.agent_name.strip()
            else DEFAULT_AGENT_NAME
        )
        opening_line = build_outbound_opening_line(
            company_name=company_name,
            customer_name=sess.customer_name or "",
            outbound_purpose=sess.outbound_purpose or "morning_order_call",
            outbound_context=sess.outbound_context or "",
            custom_opening=sess.outbound_opening_line or "",
            agent_name=agent_name,
        )
        sess.gemini_model_used = f"free:{(store.free_llm_provider if store and getattr(store, 'free_llm_provider', None) else 'auto')}"
        sess.report_json = sess.report_json or empty_report(
            distributor_name=sess.customer_name or "Distributor",
            distributor_city=sess.distributor_city or "",
            today_date=today_date_ist(),
        )
        return await _build_free_answer_response(
            db=db,
            sess=sess,
            store=store,
            opening_line=opening_line,
            call_uuid=sess.call_uuid or call_uuid,
            endpoint_label="/outbound-answer",
        )

    xml_body = build_answer_stream_xml(
        call_uuid=sess.call_uuid,
        from_number=sess.caller_number or from_num,
        to_number=sess.customer_phone or to_num,
        gemini_ready=bool(settings.gemini_api_key),
        store_name=resolve_store_name(
            store.store_name if store else None, settings.store_name
        ),
        direction="outbound",
        outbound_call_id=sess.id,
    )
    return Response(content=xml_body, media_type=_PLIVO_XML_MEDIA_TYPE)


@router.post("/stream-status")
async def plivo_stream_status(request: Request, db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    params, post_params = await _parse_plivo_params(request)
    is_valid, reason = verify_plivo_webhook(request, post_params)
    if not is_valid:
        raise HTTPException(status_code=403, detail=f"Invalid Plivo signature: {reason}")

    call_uuid = params.get("CallUUID") or request.query_params.get("call_uuid", "")
    stream_id = params.get("StreamID") or params.get("streamId") or ""
    event_name = params.get("Event") or params.get("StreamStatus") or "status"
    event_key = f"stream:{call_uuid}:{stream_id}:{event_name}"
    await _record_webhook_once(db, event_key, "/api/plivo/stream-status", call_uuid, params)
    logger.info("Plivo stream status call=%s stream=%s event=%s", call_uuid, stream_id, event_name)
    return {"status": "ok"}


@router.api_route("/hangup", methods=["GET", "POST"])
async def plivo_hangup_webhook(request: Request, db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    params, post_params = await _parse_plivo_params(request)
    is_valid, reason = verify_plivo_webhook(
        request, post_params if request.method.upper() == "POST" else None
    )
    if not is_valid:
        raise HTTPException(status_code=403, detail=f"Invalid Plivo signature: {reason}")

    call_uuid = params.get("CallUUID") or ""
    request_uuid = params.get("RequestUUID") or ""
    outbound_call_id = params.get("outbound_call_id") or request.query_params.get("outbound_call_id")
    call_status = (params.get("CallStatus") or "").lower()
    hangup_cause = params.get("HangupCause") or params.get("HangupCauseName") or ""
    duration = int(float(params.get("Duration") or params.get("BillDuration") or 0))
    logger.info(
        "Plivo /hangup hit call_uuid=%s status=%s cause=%s code=%s src=%s duration=%s params=%s",
        call_uuid,
        call_status,
        hangup_cause,
        params.get("HangupCauseCode"),
        params.get("HangupSource"),
        duration,
        {k: v for k, v in params.items() if k in {"CallStatus", "HangupCause", "HangupCauseName", "HangupCauseCode", "HangupSource", "Duration", "BillDuration", "Error", "Event", "Direction"}},
    )

    event_key = f"hangup:{call_uuid or request_uuid or outbound_call_id}:{call_status}:{hangup_cause}"
    is_new = await _record_webhook_once(db, event_key, "/api/plivo/hangup", call_uuid or request_uuid, params)
    if is_new and (call_uuid or request_uuid or outbound_call_id):
        sess = await _find_call_session(db, call_uuid, request_uuid, outbound_call_id)
        if sess is not None:
            if call_uuid and sess.call_uuid != call_uuid:
                conflict = (
                    await db.execute(select(CallSession).where(CallSession.call_uuid == call_uuid))
                ).scalar_one_or_none()
                if conflict is None:
                    sess.call_uuid = call_uuid
            if duration > 0:
                sess.duration_seconds = max(sess.duration_seconds, duration)
            if hangup_cause:
                sess.hangup_cause = hangup_cause
            mapped_status = None
            if call_status in {"no-answer", "busy", "cancel"} or "486" in hangup_cause or "480" in hangup_cause:
                mapped_status = "missed"
            elif call_status == "failed" or "4590" in hangup_cause:
                mapped_status = "failed"
            await db.commit()
            if (sess.gemini_model_used or "").startswith("free:") and sess.report_json:
                rep = dict(sess.report_json)
                if mapped_status == "missed" and not rep.get("order_items"):
                    rep["call_status"] = "no_answer"
                await _save_free_call_outcome(db, sess, rep)
            else:
                await finalize_call_session(
                    sess.id,
                    final_status=mapped_status,
                    hangup_cause=hangup_cause or None,
                )
    return {"status": "ok"}


@router.api_route("/transfer-xml", methods=["GET", "POST"])
async def plivo_transfer_xml(request: Request, db: AsyncSession = Depends(get_db)) -> Response:
    params, post_params = await _parse_plivo_params(request)
    is_valid, reason = verify_plivo_webhook(
        request, post_params if request.method.upper() == "POST" else None
    )
    if not is_valid:
        raise HTTPException(status_code=403, detail=f"Invalid Plivo signature: {reason}")

    settings = get_settings()
    call_uuid = params.get("call_uuid") or params.get("CallUUID") or ""
    store = await db.get(StoreSetting, 1)
    target = (
        params.get("target")
        or (store.manager_phone if store and store.manager_phone else "")
        or settings.manager_phone_number
    )
    xml_body = build_transfer_xml(
        call_uuid=call_uuid,
        manager_phone=target,
        caller_id=settings.plivo_phone_number,
    )
    return Response(content=xml_body, media_type=_PLIVO_XML_MEDIA_TYPE)


@router.post("/dial-action")
async def plivo_dial_action(request: Request, db: AsyncSession = Depends(get_db)) -> Response:
    params, post_params = await _parse_plivo_params(request)
    is_valid, reason = verify_plivo_webhook(request, post_params)
    if not is_valid:
        raise HTTPException(status_code=403, detail=f"Invalid Plivo signature: {reason}")

    call_uuid = params.get("call_uuid") or params.get("CallUUID") or ""
    dial_status = params.get("DialStatus") or params.get("DialBLegStatus") or "failed"
    dial_cause = params.get("DialHangupCause") or ""
    caller = normalize_indian_phone(params.get("From")) or params.get("From", "Unknown")

    event_key = f"dial_action:{call_uuid}:{dial_status}:{dial_cause}"
    is_new = await _record_webhook_once(db, event_key, "/api/plivo/dial-action", call_uuid, params)

    if is_new and call_uuid:
        res = await db.execute(select(CallSession).where(CallSession.call_uuid == call_uuid))
        sess = res.scalar_one_or_none()
        status_low = dial_status.lower()
        if sess is not None:
            if status_low in {"completed", "answered"}:
                sess.status = "transferred"
                sess.transfer_status = "answered_by_manager"
            else:
                sess.transfer_status = f"manager_{status_low}"
            await db.commit()

        if status_low not in {"completed", "answered"}:
            # Automatically log high-priority callback when manager didn't pick up
            enq = CustomerEnquiry(
                enquiry_code=f"SDZ-CB-{sess.id if sess else call_uuid[-6:]}-{int(datetime.now(timezone.utc).timestamp()) % 10000}",
                call_session_id=sess.id if sess else None,
                customer_name="Caller (Missed Manager Transfer)",
                phone_number=sess.caller_number if sess else caller,
                product_interested="Manager Callback",
                requirement=f"Live transfer ended with DialStatus={dial_status} ({dial_cause})",
                ai_summary=f"Customer requested manager transfer; manager phone returned {dial_status}.",
                action_required="Urgent manager callback required",
                callback_requested=True,
                status="callback_pending",
            )
            db.add(enq)
            await db.commit()
            await db.refresh(enq)

            cb = CallbackRequest(
                enquiry_id=enq.id,
                call_session_id=sess.id if sess else None,
                customer_name=enq.customer_name,
                phone_number=enq.phone_number,
                reason=f"Manager transfer missed ({dial_status})",
                priority="urgent",
                assigned_manager_phone=sess.transfer_target if sess and sess.transfer_target else "",
                transfer_attempted=True,
                transfer_result=f"{dial_status} ({dial_cause})",
                status="pending",
            )
            db.add(cb)
            await db.commit()
            await db.refresh(cb)
            await enqueue_and_dispatch_owner_notifications(db, enq, callback=cb)

    return Response(content=build_dial_action_xml(dial_status), media_type=_PLIVO_XML_MEDIA_TYPE)


@router.api_route("/free-input", methods=["GET", "POST"])
async def plivo_free_input_webhook(request: Request, db: AsyncSession = Depends(get_db)) -> Response:
    """
    Handles Plivo <GetInput inputType="speech"> callback on live PSTN calls using
    our zero-cost Brain (Groq/Ollama/Gemini-Text/Built-in Priya) and Free Edge-TTS MP3.
    """
    params, post_params = await _parse_plivo_params(request)
    is_valid, reason = verify_plivo_webhook(
        request, post_params if request.method.upper() == "POST" else None
    )
    if not is_valid:
        raise HTTPException(status_code=403, detail=f"Invalid Plivo signature: {reason}")

    sess_id_raw = params.get("call_session_id") or request.query_params.get("call_session_id") or ""
    sess = await db.get(CallSession, int(sess_id_raw)) if str(sess_id_raw).isdigit() else None
    if sess is None:
        return Response(
            content=build_free_closing_xml(text="धन्यवाद, आपका दिन शुभ हो।"),
            media_type=_PLIVO_XML_MEDIA_TYPE,
        )

    store = await db.get(StoreSetting, 1)
    speech_text = (
        params.get("Speech")
        or params.get("SpeechResult")
        or params.get("speech")
        or params.get("Digits")
        or ""
    ).strip()
    logger.info("Plivo /free-input hit call_session_id=%s speech=%r", sess.id, speech_text[:120])
    return await _handle_free_caller_turn(
        db=db, sess=sess, store=store, speech_text=speech_text, mode="getinput"
    )


@router.api_route("/free-record", methods=["GET", "POST"])
async def plivo_free_record_webhook(request: Request, db: AsyncSession = Depends(get_db)) -> Response:
    """
    100%-compatible Plivo <Record> callback: fetches recorded caller audio from RecordUrl,
    transcribes Hindi/Hinglish/English via Groq Whisper (whisper-large-v3-turbo),
    and replies with Groq LLM + Edge-TTS MP3.
    """
    params, post_params = await _parse_plivo_params(request)
    is_valid, reason = verify_plivo_webhook(
        request, post_params if request.method.upper() == "POST" else None
    )
    if not is_valid:
        raise HTTPException(status_code=403, detail=f"Invalid Plivo signature: {reason}")

    settings = get_settings()
    sess_id_raw = params.get("call_session_id") or request.query_params.get("call_session_id") or ""
    sess = await db.get(CallSession, int(sess_id_raw)) if str(sess_id_raw).isdigit() else None
    if sess is None:
        return Response(
            content=build_free_closing_xml(text="धन्यवाद, आपका दिन शुभ हो।"),
            media_type=_PLIVO_XML_MEDIA_TYPE,
        )

    store = await db.get(StoreSetting, 1)
    record_url = (params.get("RecordUrl") or "").strip()
    groq_key = (
        (store.groq_api_key.strip() if store and getattr(store, "groq_api_key", None) else "")
        or settings.groq_api_key
    )
    stt_lang = (
        store.free_stt_language.strip()
        if store and getattr(store, "free_stt_language", None) and store.free_stt_language.strip()
        else settings.free_stt_language
    )
    lang_code = stt_lang.split("-")[0].lower() if stt_lang else "hi"

    speech_text = ""
    raw_dur = params.get("RecordingDuration")
    raw_dur_ms = params.get("RecordingDurationMs")
    has_audio = True
    try:
        if raw_dur_ms is not None and float(raw_dur_ms) <= 150:
            has_audio = False
        elif raw_dur is not None and float(raw_dur) <= 0.15:
            has_audio = False
    except (TypeError, ValueError):
        has_audio = True
    if record_url and groq_key and has_audio:
        try:
            custom_cat = (
                store.custom_catalogue_text.strip()
                if store and getattr(store, "custom_catalogue_text", None) and store.custom_catalogue_text.strip()
                else ""
            )
            cat_names = extract_catalogue_item_names(custom_cat) if custom_cat else []
            if not cat_names:
                cat_names = list(
                    (await db.execute(select(Product.name).where(Product.is_active.is_(True)).limit(15))).scalars().all()
                )
            whisper_hint = "Namaste, mujhe " + ", ".join(cat_names[:10]) + " CB carton order chahiye."
            client = get_shared_http_client()
            rec_resp = await client.get(record_url)
            rec_resp.raise_for_status()
            speech_text = await transcribe_audio_with_groq(
                rec_resp.content,
                api_key=groq_key,
                filename="caller.mp3",
                language=lang_code,
                prompt=whisper_hint,
            )
        except Exception as exc:
            logger.warning("Groq Whisper transcription failed on RecordUrl=%s: %s", record_url, exc)
    logger.info(
        "Plivo /free-record hit call_session_id=%s record_url=%s speech=%r",
        sess.id,
        bool(record_url),
        speech_text[:120],
    )
    return await _handle_free_caller_turn(
        db=db, sess=sess, store=store, speech_text=speech_text, mode="record"
    )


@router.websocket("/ws/stream")
async def plivo_media_websocket(websocket: WebSocket) -> None:
    call_uuid = websocket.query_params.get("call_uuid") or f"ws-{int(datetime.now(timezone.utc).timestamp())}"
    caller = websocket.query_params.get("caller") or "Unknown"
    called = websocket.query_params.get("called") or ""
    direction = websocket.query_params.get("direction") or "inbound"
    out_id_raw = websocket.query_params.get("outbound_call_id") or ""
    outbound_call_id = int(out_id_raw) if out_id_raw.isdigit() else None
    bridge = PlivoGeminiCallBridge(
        websocket=websocket,
        call_uuid=call_uuid,
        caller_number=caller,
        called_number=called,
        direction=direction,
        outbound_call_id=outbound_call_id,
        is_diagnostic=False,
    )
    await bridge.run()
