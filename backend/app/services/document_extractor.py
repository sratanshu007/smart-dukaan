import asyncio
import json
import logging
import mimetypes
import re
from typing import Any

from google import genai
from google.genai import types
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.redis_client import state_store
from app.db.models import CallSession, DocumentContact
from app.services.notifications import normalize_indian_phone

logger = logging.getLogger(__name__)

_SUPPORTED_MIMES = {
    "application/pdf",
    "image/jpeg",
    "image/jpg",
    "image/png",
    "image/webp",
    "image/heic",
    "image/heif",
    "text/plain",
    "text/csv",
}

_EXT_MIME_FALLBACK = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".txt": "text/plain",
    ".csv": "text/csv",
}

_PHONE_CANDIDATE_RE = re.compile(
    r"(?:\+?91[\s\-]*)?[6-9]\d{2}[\s\-]?\d{3}[\s\-]?\d{4}\b|\b0[6-9]\d{9}\b"
)


def resolve_document_mime(filename: str, content_type: str | None) -> str:
    """Resolve and validate supported image/PDF/text MIME type from header or filename."""
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct == "image/jpg":
        ct = "image/jpeg"
    if ct in _SUPPORTED_MIMES:
        return ct
    low = (filename or "").lower()
    for ext, mime in _EXT_MIME_FALLBACK.items():
        if low.endswith(ext):
            return mime
    guessed, _ = mimetypes.guess_type(low)
    if guessed and guessed.lower() in _SUPPORTED_MIMES:
        return guessed.lower()
    return ""


def _parse_json_object(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        text = text[start : end + 1]
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("Extractor output is not a JSON object")
    return parsed


def _regex_extract_contacts(file_bytes: bytes, mime_type: str) -> dict[str, Any]:
    """Fallback phone + line context extraction for plain text, CSV, or raw PDF text streams."""
    if mime_type.startswith("image/"):
        return {"document_summary": "", "suggested_call_topic": "", "contacts": []}
    decoded = file_bytes.decode("utf-8", errors="ignore")
    if not decoded.strip():
        decoded = file_bytes.decode("latin-1", errors="ignore")

    lines = [re.sub(r"\s+", " ", ln).strip() for ln in re.split(r"[\r\n]+", decoded) if ln.strip()]
    contacts: list[dict[str, Any]] = []
    for ln in lines:
        matches = _PHONE_CANDIDATE_RE.findall(ln)
        if not matches:
            continue
        for raw_m in matches:
            e164 = normalize_indian_phone(raw_m, with_plus=True)
            if not e164:
                continue
            cleaned_line = _PHONE_CANDIDATE_RE.sub("", ln).strip(" ,;|-:\t")
            parts = [p.strip() for p in re.split(r"[,\t|;]+", cleaned_line) if p.strip()]
            name = parts[0][:120] if parts else ""
            city = parts[1][:100] if len(parts) > 1 else ""
            notes = " | ".join(parts[2:])[:300] if len(parts) > 2 else cleaned_line[:300]
            contacts.append(
                {
                    "name": name,
                    "phone": raw_m.strip(),
                    "city": city,
                    "topic_or_purpose": notes[:180],
                    "details": {"source_line": ln[:240]},
                    "notes": notes,
                }
            )
    return {
        "document_summary": (
            f"Text/regex scan found {len(contacts)} phone entry lines."
            if contacts
            else ""
        ),
        "suggested_call_topic": "",
        "contacts": contacts,
    }


def _dedupe_and_normalize_contacts(raw_contacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize extracted Indian phone numbers and merge duplicate rows cleanly."""
    merged: dict[str, dict[str, Any]] = {}
    for row in raw_contacts:
        if not isinstance(row, dict):
            continue
        raw_phone = str(row.get("phone") or row.get("phone_number") or row.get("mobile") or "").strip()
        e164 = normalize_indian_phone(raw_phone, with_plus=True)
        if not e164:
            continue

        name = str(row.get("name") or row.get("customer_name") or "").strip()[:160]
        city = str(row.get("city") or row.get("area") or "").strip()[:120]
        topic = str(row.get("topic_or_purpose") or row.get("purpose") or row.get("reason") or "").strip()[:240]
        notes = str(row.get("notes") or row.get("remarks") or "").strip()
        details_raw = row.get("details") if isinstance(row.get("details"), dict) else {}
        details: dict[str, Any] = {
            str(k).strip()[:60]: v
            for k, v in details_raw.items()
            if str(k).strip() and v not in (None, "", [])
        }

        if e164 not in merged:
            merged[e164] = {
                "name": name,
                "phone_number": e164,
                "raw_phone": raw_phone[:64],
                "city": city,
                "topic_or_purpose": topic,
                "extracted_data": details,
                "notes": notes,
            }
        else:
            cur = merged[e164]
            if not cur["name"] and name:
                cur["name"] = name
            if not cur["city"] and city:
                cur["city"] = city
            if topic and topic not in cur["topic_or_purpose"]:
                cur["topic_or_purpose"] = (
                    f"{cur['topic_or_purpose']} | {topic}" if cur["topic_or_purpose"] else topic
                )[:240]
            if notes and notes not in cur["notes"]:
                cur["notes"] = f"{cur['notes']} | {notes}" if cur["notes"] else notes
            cur["extracted_data"].update(details)

    return list(merged.values())


async def _extract_with_gemini(
    *,
    file_bytes: bytes,
    mime_type: str,
    user_topic_hint: str,
) -> tuple[dict[str, Any], str]:
    settings = get_settings()
    if not settings.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured")

    prompt = (
        "Extract ALL contacts, phone numbers, and every relevant detail associated with each phone number "
        "from this uploaded image or PDF document.\n"
        f"Optional user campaign objective hint: {user_topic_hint.strip() or 'Infer from document'}.\n\n"
        "Return strict JSON ONLY matching this exact schema:\n"
        "{\n"
        '  "document_summary": "1-2 line summary of what this document/photo contains (e.g. pending bills list, dealer contacts, enquiry sheet)",\n'
        '  "suggested_call_topic": "short clear reason/objective for calling these numbers",\n'
        '  "contacts": [\n'
        "    {\n"
        '      "name": "person, shop, or company name (empty string if absent)",\n'
        '      "phone": "phone number as written (handle 10-digit Indian numbers, +91, spaces, hyphens)",\n'
        '      "city": "city/area/address if shown",\n'
        '      "topic_or_purpose": "specific reason/subject for calling this person (e.g. Pending Payment ₹18,500, Milk Rusk order follow-up)",\n'
        '      "details": {"key": "value for amounts, bill no, due date, item, qty, status, email, etc."},\n'
        '      "notes": "concise 1-line summary of all info extracted for this row"\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "Rules:\n"
        "- Include every phone/mobile number visible anywhere in tables, columns, margins, stamps, or handwritten notes.\n"
        "- Never invent or hallucinate digits. Only return numbers present in the file.\n"
        "- Preserve Hindi/Hinglish/English facts accurately."
    )

    client = genai.Client(
        api_key=settings.gemini_api_key,
        http_options={"api_version": settings.gemini_api_version},
    )

    if mime_type in {"text/plain", "text/csv"}:
        parts: list[Any] = [prompt, "\n\nDOCUMENT TEXT:\n" + file_bytes.decode("utf-8", errors="ignore")[:80000]]
    else:
        parts = [types.Part.from_bytes(data=file_bytes, mime_type=mime_type), prompt]

    candidates: list[str] = []
    for m in [settings.gemini_summary_model, "gemini-2.5-flash", "gemini-2.0-flash"]:
        if m and m not in candidates:
            candidates.append(m)

    last_err: Exception | None = None
    for model_name in candidates:
        try:
            resp = await asyncio.to_thread(
                lambda mn=model_name: client.models.generate_content(
                    model=mn,
                    contents=parts,
                    config=types.GenerateContentConfig(
                        temperature=0.1,
                        response_mime_type="application/json",
                    ),
                )
            )
            parsed = _parse_json_object(resp.text or "")
            return parsed, model_name
        except Exception as exc:
            last_err = exc
            logger.warning("Gemini document extraction failed on %s: %s", model_name, exc)
    raise RuntimeError(f"Gemini document extraction failed: {last_err}")


async def extract_contacts_from_document(
    *,
    file_bytes: bytes,
    filename: str,
    mime_type: str,
    user_topic_hint: str = "",
) -> dict[str, Any]:
    """
    Read an uploaded photo, PDF, TXT, or CSV using Gemini multimodal (or text/regex fallback)
    and return normalized contacts plus document summary and row context.
    """
    settings = get_settings()
    extractor_used = "regex-fallback"
    raw_result: dict[str, Any] | None = None
    ai_error = ""

    if settings.gemini_api_key:
        try:
            raw_result, extractor_used = await _extract_with_gemini(
                file_bytes=file_bytes,
                mime_type=mime_type,
                user_topic_hint=user_topic_hint,
            )
        except Exception as exc:
            ai_error = str(exc)

    if raw_result is None:
        raw_result = _regex_extract_contacts(file_bytes, mime_type)

    contacts = _dedupe_and_normalize_contacts(raw_result.get("contacts") or [])

    # If AI returned empty on text/PDF, try regex merge as safety net
    if not contacts and mime_type in {"application/pdf", "text/plain", "text/csv"}:
        fb = _regex_extract_contacts(file_bytes, mime_type)
        contacts = _dedupe_and_normalize_contacts(fb.get("contacts") or [])
        if contacts and not raw_result.get("document_summary"):
            raw_result["document_summary"] = fb["document_summary"]

    doc_summary = str(raw_result.get("document_summary") or "").strip()
    if not doc_summary and ai_error and mime_type.startswith("image/"):
        doc_summary = f"Photo extraction failed ({ai_error[:120]})."

    suggested_topic = str(raw_result.get("suggested_call_topic") or "").strip() or user_topic_hint.strip()
    return {
        "document_summary": doc_summary,
        "suggested_call_topic": suggested_topic,
        "contacts": contacts,
        "extractor_used": extractor_used,
        "error": ai_error if not contacts and ai_error else "",
    }


def build_document_contact_context(
    *,
    campaign_topic: str = "",
    document_summary: str = "",
    contact_topic: str = "",
    extracted_data: dict[str, Any] | None = None,
    notes: str = "",
) -> str:
    """Build clear structured context injected into AI outbound prompt for an extracted number."""
    lines: list[str] = []
    if campaign_topic.strip():
        lines.append(f"Call Topic / Objective: {campaign_topic.strip()}")
    if contact_topic.strip() and contact_topic.strip() != campaign_topic.strip():
        lines.append(f"Specific Purpose for this Number: {contact_topic.strip()}")
    if document_summary.strip():
        lines.append(f"Source Document Context: {document_summary.strip()[:220]}")
    if extracted_data:
        detail_parts = [f"{k}: {v}" for k, v in extracted_data.items() if v not in (None, "", [])]
        if detail_parts:
            lines.append("Extracted Details: " + " | ".join(detail_parts)[:400])
    if notes.strip():
        lines.append(f"Notes: {notes.strip()[:300]}")
    return "\n".join(lines).strip()


async def sync_document_contact_for_session(
    db: AsyncSession,
    sess: CallSession,
    *,
    force_status: str | None = None,
) -> None:
    """Keep linked DocumentContact synced with live/final CallSession state and push WS update."""
    contact_id = getattr(sess, "document_contact_id", None)
    if not contact_id:
        return
    contact = await db.get(DocumentContact, contact_id)
    if contact is None:
        return
    contact.last_call_session_id = sess.id
    contact.call_status = force_status or sess.status or contact.call_status
    if sess.ai_summary:
        contact.last_call_summary = sess.ai_summary
    elif sess.error_message and sess.status == "failed":
        contact.last_call_summary = sess.error_message
    outcome = getattr(sess, "call_outcome_status", "") or getattr(sess, "call_classification", "") or ""
    if outcome:
        contact.last_call_outcome = outcome
    await db.commit()
    await state_store.publish_event(
        "document_contact_updated",
        {
            "campaign_id": contact.campaign_id,
            "contact_id": contact.id,
            "call_session_id": sess.id,
            "call_status": contact.call_status,
            "last_call_summary": contact.last_call_summary,
            "last_call_outcome": contact.last_call_outcome,
            "duration_seconds": sess.duration_seconds,
            "report_json": getattr(sess, "report_json", None),
        },
    )
