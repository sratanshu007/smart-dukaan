import asyncio
from datetime import datetime, timezone
import json
import logging
from typing import Any
from zoneinfo import ZoneInfo

from google import genai
from google.genai import types
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.redis_client import state_store
from app.db.base import AsyncSessionLocal
from app.db.models import CallSession, CallTranscriptTurn, CustomerEnquiry, Distributor
from app.services.document_extractor import sync_document_contact_for_session
from app.services.notifications import (
    dispatch_owner_call_report_json,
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
        "mujhe",
        "chahiye",
        "batao",
        "bataiye",
        "order",
        "kitna",
        "kitne",
        "milega",
        "khareedna",
        "bhaiya",
        "ji",
        "haan",
        "nahi",
        "theek",
        "bilkul",
        "wholesale",
        "bulk",
        "pareshani",
        "complaint",
        "delivery",
        "aap",
        "hamara",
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
        "Analyze this SDZ Foods Products (Priya Distributor & Customer Care) AI call transcript "
        "and return ONLY a compact JSON object.\n"
        "Never invent missing details — leave absent strings as ''.\n"
        "IMPORTANT: Set should_create_record=true whenever caller mentioned an order, custom/out-of-list item, "
        "complaint, busy callback, rate/scheme question, wrong number, or enquiry.\n"
        "Keys:\n"
        "- summary (one crisp line summarizing the call)\n"
        "- sentiment (positive|neutral|concerned|urgent)\n"
        "- call_classification (one of: order, custom_request, wholesale_lead, complaint, inquiry)\n"
        "- call_status (one of: connected, no_answer, busy_callback, wrong_number)\n"
        "- should_create_record (boolean)\n"
        "- customer_name (string)\n"
        "- business_name (string)\n"
        "- order_purpose (wholesale|retail|personal|business|'')\n"
        "- product_interested (string)\n"
        "- quantity (integer >= 1)\n"
        "- quantity_text (string)\n"
        "- order_items (array of {product, quantity, unit, delivery_by, notes})\n"
        "- callback_time (string)\n"
        "- questions_to_answer (string)\n"
        "- delivery_address (string)\n"
        "- city (string)\n"
        "- state (string)\n"
        "- pincode (string)\n"
        "- order_reference (string)\n"
        "- complaint_details (string)\n"
        "- customer_confirmed (boolean)\n"
        "- callback_requested (boolean)\n"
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


def build_distributor_call_report(
    session: CallSession,
    enquiries: list[CustomerEnquiry],
    parsed: dict[str, Any] | None = None,
    has_caller_speech: bool = False,
) -> dict[str, Any]:
    """Build exact structured post-call JSON report required for the owner."""
    ist = ZoneInfo("Asia/Kolkata")
    ref_dt = session.started_at or datetime.now(timezone.utc)
    if ref_dt.tzinfo is None:
        ref_dt = ref_dt.replace(tzinfo=timezone.utc)
    date_str = ref_dt.astimezone(ist).strftime("%d-%m-%Y")

    enq_name = next((e.customer_name for e in enquiries if e.customer_name), "")
    dist_name = (
        (session.customer_name or "").strip()
        or enq_name
        or str((parsed.get("customer_name") if parsed else "") or "")
    )
    enq_city = next((e.delivery_city for e in enquiries if e.delivery_city), "")
    city = (
        (getattr(session, "distributor_city", "") or "").strip()
        or enq_city
        or str((parsed.get("city") if parsed else "") or "")
    )

    valid_outcomes = {"connected", "no_answer", "busy_callback", "wrong_number"}
    outcome = (getattr(session, "call_outcome_status", "") or "").strip().lower()
    if outcome not in valid_outcomes:
        if session.status in {"missed", "failed"} or (
            session.direction == "outbound" and not has_caller_speech and not enquiries
        ):
            outcome = "no_answer"
        elif parsed and str(parsed.get("call_status") or "").strip().lower() in valid_outcomes:
            outcome = str(parsed["call_status"]).strip().lower()
        else:
            outcome = "connected"

    order_items: list[dict[str, str]] = []
    for e in enquiries:
        items_list = getattr(e, "order_items_json", None) or []
        if items_list:
            for it in items_list:
                order_items.append(
                    {
                        "product": str(it.get("product") or ""),
                        "quantity": str(it.get("quantity") or ""),
                        "unit": str(it.get("unit") or "CB"),
                        "delivery_by": str(it.get("delivery_by") or ""),
                        "notes": str(it.get("notes") or ""),
                    }
                )
        elif e.lead_category == "order" and e.product_interested:
            order_items.append(
                {
                    "product": str(e.product_interested),
                    "quantity": str(e.quantity or ""),
                    "unit": str(e.quantity_text or "CB"),
                    "delivery_by": "",
                    "notes": str(e.additional_instructions or ""),
                }
            )

    if not order_items and parsed and isinstance(parsed.get("order_items"), list):
        for it in parsed["order_items"]:
            if isinstance(it, dict) and it.get("product"):
                order_items.append(
                    {
                        "product": str(it.get("product") or ""),
                        "quantity": str(it.get("quantity") or ""),
                        "unit": str(it.get("unit") or "CB"),
                        "delivery_by": str(it.get("delivery_by") or ""),
                        "notes": str(it.get("notes") or ""),
                    }
                )

    complaints = [e.complaint_details.strip() for e in enquiries if getattr(e, "complaint_details", "").strip()]
    if not complaints and parsed and parsed.get("complaint_details"):
        complaints.append(str(parsed["complaint_details"]).strip())

    questions = [e.questions_to_answer.strip() for e in enquiries if getattr(e, "questions_to_answer", "").strip()]
    if getattr(session, "questions_to_answer", "").strip():
        q_sess = session.questions_to_answer.strip()
        if q_sess not in questions:
            questions.insert(0, q_sess)
    if not questions and parsed and parsed.get("questions_to_answer"):
        questions.append(str(parsed["questions_to_answer"]).strip())

    cb_times = [
        t
        for t in [
            getattr(session, "callback_time", "").strip(),
            *(getattr(e, "callback_time", "").strip() for e in enquiries),
            str((parsed.get("callback_time") if parsed else "") or "").strip(),
        ]
        if t
    ]

    order_received = bool(
        order_items
        or any(e.lead_category == "order" for e in enquiries)
    )

    return {
        "date": date_str,
        "distributor_name": dist_name,
        "city": city,
        "call_status": outcome,
        "order_received": order_received,
        "order_items": order_items,
        "callback_time": cb_times[0] if cb_times else "",
        "complaint": " | ".join(dict.fromkeys(complaints)),
        "questions_to_answer": " | ".join(dict.fromkeys(questions)),
        "summary": (session.ai_summary or "").strip(),
    }


async def finalize_call_session(
    call_session_id: int,
    final_status: str | None = None,
    hangup_cause: str | None = None,
    error_message: str | None = None,
) -> None:
    """Persist call duration, classification, AI summary, and auto-capture unlogged SDZ Foods orders/leads/complaints."""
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
            if parsed_class in {"order", "custom_request", "wholesale_lead", "complaint", "inquiry"} and session.call_classification in {
                "genuine_inquiry",
                "ai_completed",
                "",
            }:
                session.call_classification = parsed_class

        display_phone = getattr(session, "customer_phone", "") or session.caller_number
        if parsed and parsed.get("summary"):
            session.ai_summary = str(parsed["summary"])
            session.customer_sentiment = str(parsed.get("sentiment") or "neutral")
        elif not session.ai_summary:
            direction_label = "Outbound call to" if session.direction == "outbound" else "Call from"
            if caller_texts:
                session.ai_summary = (
                    f"{direction_label} {display_phone} ({session.duration_seconds}s). "
                    f"Customer spoke about: {' | '.join(caller_texts[:3])[:260]}"
                )
            else:
                session.ai_summary = (
                    f"{direction_label} {display_phone} ended ({session.status}, {session.duration_seconds}s)."
                )
            session.customer_sentiment = session.customer_sentiment or "neutral"

        existing_enq_res = await db.execute(
            select(CustomerEnquiry).where(CustomerEnquiry.call_session_id == session.id)
        )
        enquiries_for_call = list(existing_enq_res.scalars().all())
        existing_enq = enquiries_for_call[0] if enquiries_for_call else None
        if existing_enq is not None and session.call_classification in {"genuine_inquiry", "ai_completed", ""}:
            session.call_classification = existing_enq.lead_category or "order"

        created_enquiry: CustomerEnquiry | None = None
        spoken_chars = len(" ".join(caller_texts).strip())
        if existing_enq is None and caller_texts:
            should_create = bool(parsed and parsed.get("should_create_record")) or (
                parsed is None and spoken_chars >= 8
            )
            if should_create:
                max_res = await db.execute(select(func.max(CustomerEnquiry.id)))
                next_num = 10001 + int(max_res.scalar_one() or 0)
                code = f"SDZ-{next_num}"
                phone = normalize_indian_phone(display_phone) or display_phone
                category_tag = (
                    str(parsed.get("call_classification"))
                    if (
                        parsed
                        and parsed.get("call_classification")
                        in {"order", "custom_request", "wholesale_lead", "complaint", "inquiry"}
                    )
                    else ("custom_request" if spoken_chars >= 8 else "inquiry")
                )
                req_type_map = {
                    "order": "Order Request",
                    "custom_request": "Custom / Noted Request",
                    "wholesale_lead": "Wholesale / Bulk",
                    "complaint": "Complaint",
                    "inquiry": "Product Inquiry",
                }
                qty_int = 1
                if parsed and isinstance(parsed.get("quantity"), (int, float)):
                    qty_int = max(1, int(parsed["quantity"]))
                created_enquiry = CustomerEnquiry(
                    enquiry_code=code,
                    call_session_id=session.id,
                    customer_name=str((parsed.get("customer_name") if parsed else "") or getattr(session, "customer_name", "") or ""),
                    phone_number=phone,
                    requirement_type=req_type_map.get(category_tag, "Custom / Noted Request"),
                    order_purpose=str((parsed.get("order_purpose") if parsed else "") or ""),
                    business_name=str((parsed.get("business_name") if parsed else "") or ""),
                    product_interested=str(
                        (parsed.get("product_interested") if parsed else "")
                        or "Custom / Noted Customer Request"
                    ),
                    brand_preference="SDZ Foods Products",
                    quantity=qty_int,
                    quantity_text=str((parsed.get("quantity_text") if parsed else "") or ""),
                    delivery_location=str((parsed.get("delivery_address") if parsed else "") or ""),
                    delivery_city=str((parsed.get("city") if parsed else "") or getattr(session, "distributor_city", "") or ""),
                    delivery_state=str((parsed.get("state") if parsed else "") or ""),
                    delivery_pincode=str((parsed.get("pincode") if parsed else "") or ""),
                    order_reference=str((parsed.get("order_reference") if parsed else "") or ""),
                    complaint_details=str((parsed.get("complaint_details") if parsed else "") or ""),
                    questions_to_answer=str((parsed.get("questions_to_answer") if parsed else "") or ""),
                    callback_time=str((parsed.get("callback_time") if parsed else "") or ""),
                    lead_category=category_tag,
                    customer_message=" | ".join(caller_texts)[:500],
                    requirement=str((parsed.get("complaint_details") if parsed else "") or " | ".join(caller_texts)[:260]),
                    ai_summary=session.ai_summary or "",
                    action_required=str(
                        (parsed.get("action_required") if parsed else "")
                        or "SDZ Foods team follow-up"
                    ),
                    callback_requested=bool(
                        (parsed and parsed.get("callback_requested"))
                        or category_tag in {"complaint", "wholesale_lead", "custom_request"}
                        or session.transfer_status in {"failed", "unavailable"}
                    ),
                    customer_confirmed=bool(parsed and parsed.get("customer_confirmed")),
                    follow_up_required=True,
                    status="callback_pending" if category_tag in {"complaint", "wholesale_lead", "custom_request"} else "new",
                )
                db.add(created_enquiry)
                enquiries_for_call.append(created_enquiry)

        report_json = build_distributor_call_report(
            session=session,
            enquiries=enquiries_for_call,
            parsed=parsed,
            has_caller_speech=bool(caller_texts),
        )
        session.report_json = report_json
        if not getattr(session, "call_outcome_status", ""):
            session.call_outcome_status = report_json["call_status"]
        if report_json["callback_time"] and not getattr(session, "callback_time", ""):
            session.callback_time = report_json["callback_time"]
        if report_json["questions_to_answer"] and not getattr(session, "questions_to_answer", ""):
            session.questions_to_answer = report_json["questions_to_answer"]

        if getattr(session, "distributor_id", None):
            dist = await db.get(Distributor, session.distributor_id)
            if dist is not None:
                dist.last_called_at = now
                dist.last_call_status = report_json["call_status"]

        await db.commit()
        await sync_document_contact_for_session(db, session)
        if created_enquiry is not None:
            await db.refresh(created_enquiry)
            await enqueue_and_dispatch_owner_notifications(db, created_enquiry)

        await dispatch_owner_call_report_json(
            db,
            session=session,
            report_json=report_json,
            already_notified_during_call=bool(enquiries_for_call),
        )

        await state_store.delete(f"active_call:{session.call_uuid}")
        await state_store.publish_event(
            "call_ended",
            {
                "call_session_id": session.id,
                "call_uuid": session.call_uuid,
                "status": session.status,
                "call_classification": session.call_classification,
                "call_outcome_status": session.call_outcome_status,
                "duration_seconds": session.duration_seconds,
                "ai_summary": session.ai_summary,
                "report_json": session.report_json,
            },
        )
