import asyncio
from datetime import datetime, timezone
import json
import logging
from typing import Any

from google import genai
from google.genai import types
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.redis_client import state_store
from app.db.base import AsyncSessionLocal
from app.db.models import CallSession, CallTranscriptTurn, CustomerEnquiry
from app.services.notifications import (
    enqueue_and_dispatch_owner_notifications,
    normalize_indian_phone,
)

logger = logging.getLogger(__name__)


def _infer_language(texts: list[str]) -> str:
    joined = " ".join(texts).lower()
    if not joined.strip():
        return "hinglish"
    if any("\u0900" <= ch <= "\u097f" for ch in joined):
        latin_words = [w for w in joined.split() if w.isascii() and w.isalpha()]
        return "hinglish" if len(latin_words) >= 3 else "hindi"
    hinglish_markers = {
        "namaste",
        "hazaar",
        "kitna",
        "kitne",
        "milega",
        "milegi",
        "chahiye",
        "aapko",
        "aapka",
        "baat",
        "karni",
        "kaise",
        "mein",
        "hain",
        "achha",
        "kaunsa",
        "bhaiya",
        "kripya",
        "dhanyavaad",
        "shukriya",
        "bijli",
        "pankha",
        "taar",
        "bhej",
        "dijiye",
        "bataiye",
        "batao",
        "haan",
        "nahi",
        "theek",
        "bilkul",
        "bahut",
        "badhiya",
        "sir",
        "mam",
        "ji",
    }
    words = set(joined.split())
    if words & hinglish_markers:
        return "hinglish"
    return "english"


async def _generate_gemini_summary(transcript_lines: list[str]) -> dict[str, Any] | None:
    settings = get_settings()
    if not settings.gemini_api_key or not transcript_lines:
        return None
    convo = "\n".join(transcript_lines[-40:])
    prompt = (
        "Analyze this Electrical Shop AI calling assistant phone call transcript and return ONLY a compact JSON object "
        "with keys:\n"
        "- summary (1-2 crisp sentences in English/Hinglish)\n"
        "- sentiment (positive|neutral|concerned|urgent)\n"
        "- should_create_enquiry (boolean: true if customer enquired about any electrical product, quotation, or shop follow-up)\n"
        "- customer_name (string, or 'Caller' if unknown)\n"
        "- whatsapp_number (string, or '' if not provided)\n"
        "- product_interested (string summarizing requested electrical products)\n"
        "- brand_preference (string, or '')\n"
        "- quantity (integer >= 1)\n"
        "- quantity_text (string, e.g. '20 LED panel lights + 10 ceiling fans')\n"
        "- specifications (string: wattage, size, rating, model, sq mm, etc.)\n"
        "- project_application (string: home, office, site, etc.)\n"
        "- delivery_location (string: city or area)\n"
        "- additional_instructions (string)\n"
        "- customer_confirmed (boolean: true if customer confirmed repeated summary)\n"
        "- follow_up_required (boolean)\n"
        "- requirement (string)\n"
        "- action_required (string, e.g. 'Quotation executive to share quote').\n\n"
        f"TRANSCRIPT:\n{convo}"
    )
    try:
        client = genai.Client(api_key=settings.gemini_api_key)
        resp = await asyncio.wait_for(
            asyncio.to_thread(
                client.models.generate_content,
                model=settings.gemini_summary_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1,
                ),
            ),
            timeout=5.0,
        )
        raw = getattr(resp, "text", None) or ""
        return json.loads(raw)
    except Exception as exc:
        logger.warning("Post-call Gemini summary failed (falling back to rule summary): %s", exc)
        return None


async def finalize_call_session(
    call_session_id: int,
    final_status: str | None = None,
    hangup_cause: str | None = None,
    error_message: str | None = None,
) -> None:
    """Persist call duration, language, AI summary, and auto-capture unlogged electrical enquiry if needed."""
    async with AsyncSessionLocal() as db:
        session = await db.get(CallSession, call_session_id)
        if session is None:
            return

        now = datetime.now(timezone.utc)
        if session.ended_at is None:
            session.ended_at = now
        if session.started_at:
            started = session.started_at
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            ended = session.ended_at
            if ended.tzinfo is None:
                ended = ended.replace(tzinfo=timezone.utc)
            session.duration_seconds = max(
                session.duration_seconds, int((ended - started).total_seconds())
            )

        if hangup_cause:
            session.hangup_cause = hangup_cause
        if error_message:
            session.error_message = error_message

        turns_res = await db.execute(
            select(CallTranscriptTurn)
            .where(CallTranscriptTurn.call_session_id == session.id)
            .order_by(CallTranscriptTurn.id.asc())
        )
        turns = list(turns_res.scalars().all())
        caller_texts = [t.text for t in turns if t.speaker == "caller"]
        all_texts = [t.text for t in turns if t.speaker in {"caller", "assistant"}]

        if final_status:
            session.status = final_status
        elif session.status in {"ringing"} and not caller_texts and session.duration_seconds <= 3:
            session.status = "missed"
        elif session.status not in {"transferred", "missed", "failed"}:
            session.status = "completed"

        session.detected_language = _infer_language(caller_texts or all_texts)

        transcript_lines = [
            f"{t.speaker.upper()}: {t.text}"
            for t in turns
            if t.speaker in {"caller", "assistant"}
        ]
        parsed = await _generate_gemini_summary(transcript_lines)

        if parsed and parsed.get("summary"):
            session.ai_summary = str(parsed["summary"])
            session.customer_sentiment = str(parsed.get("sentiment") or "neutral")
        elif not session.ai_summary:
            if caller_texts:
                session.ai_summary = (
                    f"Call from {session.caller_number} ({session.duration_seconds}s). "
                    f"Customer spoke about: {' | '.join(caller_texts[:3])[:260]}"
                )
            else:
                session.ai_summary = (
                    f"Call from {session.caller_number} ended ({session.status}, {session.duration_seconds}s)."
                )
            session.customer_sentiment = session.customer_sentiment or "neutral"

        existing_enq_res = await db.execute(
            select(CustomerEnquiry).where(CustomerEnquiry.call_session_id == session.id)
        )
        existing_enq = existing_enq_res.scalars().first()

        created_enquiry: CustomerEnquiry | None = None
        if existing_enq is None and caller_texts:
            should_create = bool(parsed and parsed.get("should_create_enquiry")) or len(caller_texts) >= 2
            if should_create:
                max_res = await db.execute(select(func.max(CustomerEnquiry.id)))
                next_num = 10001 + int(max_res.scalar_one() or 0)
                code = f"SD-{next_num}"
                phone = normalize_indian_phone(session.caller_number) or session.caller_number
                wa_raw = str((parsed.get("whatsapp_number") if parsed else "") or "")
                wa_clean = normalize_indian_phone(wa_raw) or wa_raw.strip()
                qty_int = 1
                if parsed and isinstance(parsed.get("quantity"), (int, float)):
                    qty_int = max(1, int(parsed["quantity"]))
                created_enquiry = CustomerEnquiry(
                    enquiry_code=code,
                    call_session_id=session.id,
                    customer_name=str(
                        (parsed.get("customer_name") if parsed else None) or "Caller"
                    ),
                    phone_number=phone,
                    whatsapp_number=wa_clean,
                    product_interested=str(
                        (parsed.get("product_interested") if parsed else None)
                        or "Electrical Product Enquiry"
                    ),
                    brand_preference=str((parsed.get("brand_preference") if parsed else "") or ""),
                    quantity=qty_int,
                    quantity_text=str((parsed.get("quantity_text") if parsed else "") or ""),
                    specifications=str((parsed.get("specifications") if parsed else "") or ""),
                    project_application=str((parsed.get("project_application") if parsed else "") or ""),
                    delivery_location=str((parsed.get("delivery_location") if parsed else "") or ""),
                    additional_instructions=str(
                        (parsed.get("additional_instructions") if parsed else "") or ""
                    ),
                    requirement=str(
                        (parsed.get("requirement") if parsed else None)
                        or caller_texts[0][:240]
                    ),
                    ai_summary=session.ai_summary or "",
                    action_required=str(
                        (parsed.get("action_required") if parsed else None)
                        or "Quotation executive follow-up"
                    ),
                    callback_requested=session.transfer_status in {"failed", "unavailable"},
                    customer_confirmed=bool(parsed and parsed.get("customer_confirmed")),
                    follow_up_required=bool(parsed.get("follow_up_required", True)) if parsed else True,
                    status="new",
                )
                db.add(created_enquiry)

        await db.commit()
        if created_enquiry is not None:
            await db.refresh(created_enquiry)
            await enqueue_and_dispatch_owner_notifications(db, created_enquiry)

        await state_store.delete(f"active_call:{session.call_uuid}")
        await state_store.publish_event(
            "call_ended",
            {
                "call_session_id": session.id,
                "call_uuid": session.call_uuid,
                "status": session.status,
                "duration_seconds": session.duration_seconds,
                "ai_summary": session.ai_summary,
            },
        )
