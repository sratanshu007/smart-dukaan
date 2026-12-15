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
        # Mix of Devanagari + Latin words = Hinglish, else Hindi
        latin_words = [w for w in joined.split() if w.isascii() and w.isalpha()]
        return "hinglish" if len(latin_words) >= 3 else "hindi"
    hinglish_markers = {
        "namaste",
        "hazaar",
        "kitna",
        "kitne",
        "milega",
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
        "Analyze this Smart Dukaan customer care phone call transcript and return ONLY a compact JSON object "
        "with keys: summary (1-2 crisp sentences in English/Hinglish), sentiment (positive|neutral|concerned|urgent), "
        "should_create_enquiry (boolean: true if customer asked about buying or checking any specific product/service), "
        "customer_name (string, or 'Caller' if unknown), product_interested (string), "
        "budget_inr (number or null), requirement (string), action_required (string).\n\n"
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
    """Persist call duration, language, AI summary, and auto-capture missed enquiry if needed."""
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

        # Ensure an enquiry & owner notification are generated if customer meaningfully inquired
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
                budget_val = parsed.get("budget_inr") if parsed else None
                created_enquiry = CustomerEnquiry(
                    enquiry_code=code,
                    call_session_id=session.id,
                    customer_name=str(
                        (parsed.get("customer_name") if parsed else None) or "Caller"
                    ),
                    phone_number=phone,
                    product_interested=str(
                        (parsed.get("product_interested") if parsed else None)
                        or "Product Enquiry"
                    ),
                    budget_inr=budget_val if isinstance(budget_val, (int, float)) else None,
                    quantity=1,
                    requirement=str(
                        (parsed.get("requirement") if parsed else None)
                        or caller_texts[0][:240]
                    ),
                    ai_summary=session.ai_summary or "",
                    action_required=str(
                        (parsed.get("action_required") if parsed else None)
                        or "Owner follow-up"
                    ),
                    callback_requested=session.transfer_status in {"failed", "unavailable"},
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
