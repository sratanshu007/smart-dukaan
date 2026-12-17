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

NON_LEAD_CLASSIFICATIONS = {"ivr_spam", "telemarketing", "time_wasting"}


def _infer_language(texts: list[str]) -> str:
    joined = " ".join(texts).lower()
    if not joined.strip():
        return "english"
    if any("\u0900" <= ch <= "\u097f" for ch in joined):
        latin_words = [w for w in joined.split() if w.isascii() and w.isalpha()]
        return "hinglish" if len(latin_words) >= 3 else "hindi"
    hinglish_markers = {
        "namaste",
        "mujhe",
        "chahiye",
        "batao",
        "bataiye",
        "banwana",
        "karna",
        "karni",
        "kaise",
        "mein",
        "hain",
        "hai",
        "achha",
        "haan",
        "nahi",
        "theek",
        "bilkul",
        "aap",
        "aapko",
        "hum",
        "karwa",
        "chahie",
    }
    words = set(joined.split())
    if words & hinglish_markers:
        return "hinglish"
    return "english"


async def _generate_gemini_summary(transcript_lines: list[str]) -> dict[str, Any] | None:
    settings = get_settings()
    if not settings.gemini_api_key or not transcript_lines:
        return None
    convo = "\n".join(transcript_lines[-45:])
    prompt = (
        "Analyze this Deific Digital AI Voice Assistant incoming business inquiry call transcript "
        "and return ONLY a compact JSON object following the Internal Lead Information Checklist.\n"
        "Leave unprovided fields as empty string '' — NEVER invent missing details.\n"
        "Keys:\n"
        "- summary (1-2 crisp sentences)\n"
        "- sentiment (positive|neutral|concerned|urgent)\n"
        "- call_classification (one of: genuine_lead, owner_message, ivr_spam, telemarketing, time_wasting, general_inquiry)\n"
        "- should_create_lead (boolean: true ONLY for genuine_lead or owner_message; MUST be false for ivr_spam, telemarketing, time_wasting)\n"
        "- customer_name (string)\n"
        "- alternate_phone (string)\n"
        "- email (string)\n"
        "- requirement_type (one of: Application, Automation, Both, Owner Message, or '')\n"
        "- application_or_automation_details (string)\n"
        "- platform_target (string: Android/iOS/Web/Desktop/WhatsApp/CRM/etc.)\n"
        "- business_problem (string)\n"
        "- expected_solution (string)\n"
        "- important_features (string)\n"
        "- current_workflow_tools (string)\n"
        "- customer_message (string, if caller asked for owner/human)\n"
        "- callback_requested (boolean)\n"
        "- customer_confirmed (boolean)\n"
        "- follow_up_required (boolean)\n"
        "- action_required (string)\n\n"
        f"TRANSCRIPT:\n{convo}"
    )
    try:
        client = genai.Client(api_key=settings.gemini_api_key)
        resp = await asyncio.to_thread(
            client.models.generate_content,
            model=settings.gemini_summary_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
            ),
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
    """Persist call duration, classification, AI summary, and auto-capture valid Deific Digital leads."""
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

        if parsed and parsed.get("call_classification"):
            parsed_class = str(parsed["call_classification"]).strip()
            if parsed_class in {
                "genuine_lead",
                "owner_message",
                "ivr_spam",
                "telemarketing",
                "time_wasting",
                "general_inquiry",
            } and session.call_classification in {"genuine_inquiry", "ai_completed", ""}:
                session.call_classification = parsed_class

        if parsed and parsed.get("summary"):
            session.ai_summary = str(parsed["summary"])
            session.customer_sentiment = str(parsed.get("sentiment") or "neutral")
        elif not session.ai_summary:
            if caller_texts:
                session.ai_summary = (
                    f"Call from {session.caller_number} ({session.duration_seconds}s, {session.call_classification}). "
                    f"Caller spoke about: {' | '.join(caller_texts[:3])[:260]}"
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
        is_spam_or_junk = session.call_classification in NON_LEAD_CLASSIFICATIONS
        if existing_enq is None and caller_texts and not is_spam_or_junk:
            should_create = bool(parsed and parsed.get("should_create_lead")) or (
                parsed is None and len(caller_texts) >= 2
            )
            if should_create:
                max_res = await db.execute(select(func.max(CustomerEnquiry.id)))
                next_num = 10001 + int(max_res.scalar_one() or 0)
                code = f"DD-{next_num}"
                phone = normalize_indian_phone(session.caller_number) or session.caller_number
                alt_raw = str((parsed.get("alternate_phone") if parsed else "") or "")
                alt_clean = normalize_indian_phone(alt_raw) or alt_raw.strip()
                req_type = str((parsed.get("requirement_type") if parsed else "") or "Application")
                lead_cat = (
                    "owner_message"
                    if (session.call_classification == "owner_message" or req_type == "Owner Message")
                    else "business_lead"
                )
                details = str(
                    (parsed.get("application_or_automation_details") if parsed else "")
                    or ("Message for Owner" if lead_cat == "owner_message" else "Business Inquiry")
                )
                created_enquiry = CustomerEnquiry(
                    enquiry_code=code,
                    call_session_id=session.id,
                    customer_name=str((parsed.get("customer_name") if parsed else "") or ""),
                    phone_number=phone,
                    alternate_phone=alt_clean,
                    email=str((parsed.get("email") if parsed else "") or ""),
                    requirement_type=req_type,
                    product_interested=details,
                    platform_target=str((parsed.get("platform_target") if parsed else "") or ""),
                    business_problem=str((parsed.get("business_problem") if parsed else "") or ""),
                    expected_solution=str((parsed.get("expected_solution") if parsed else "") or ""),
                    important_features=str((parsed.get("important_features") if parsed else "") or ""),
                    current_workflow_tools=str((parsed.get("current_workflow_tools") if parsed else "") or ""),
                    customer_message=str((parsed.get("customer_message") if parsed else "") or ""),
                    lead_category=lead_cat,
                    project_application=req_type,
                    specifications=str((parsed.get("important_features") if parsed else "") or ""),
                    requirement=details or caller_texts[0][:240],
                    ai_summary=session.ai_summary or "",
                    action_required=str(
                        (parsed.get("action_required") if parsed else "")
                        or "Deific Digital team follow-up"
                    ),
                    callback_requested=bool(
                        (parsed and parsed.get("callback_requested"))
                        or lead_cat == "owner_message"
                    ),
                    customer_confirmed=bool(parsed and parsed.get("customer_confirmed")),
                    follow_up_required=bool(parsed.get("follow_up_required", True)) if parsed else True,
                    status="callback_pending" if lead_cat == "owner_message" else "new",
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
                "call_classification": session.call_classification,
                "duration_seconds": session.duration_seconds,
                "ai_summary": session.ai_summary,
            },
        )
