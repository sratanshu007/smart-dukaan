import asyncio
import logging
from typing import Any
from urllib.parse import urlencode

import plivo

from app.core.config import get_settings, resolve_store_name
from app.services.notifications import normalize_indian_phone

logger = logging.getLogger(__name__)


def _xml_response(response: plivo.xml.ResponseElement) -> str:
    """Return Plivo XML with standard UTF-8 XML declaration."""
    body = response.to_string().lstrip()
    if body.startswith("<?xml"):
        return body
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{body}'


def build_answer_stream_xml(
    call_uuid: str,
    from_number: str,
    to_number: str,
    gemini_ready: bool = True,
    manager_phone: str = "",
    store_name: str | None = None,
    direction: str = "inbound",
    outbound_call_id: int | None = None,
) -> str:
    """
    Build Plivo XML for incoming or answered outgoing calls.
    Connects Plivo bidirectional audio WebSocket to our FastAPI voice engine,
    with safe non-silent fallback if Gemini credentials are missing.
    """
    settings = get_settings()
    effective_store = resolve_store_name(store_name, settings.store_name)
    is_outbound = (direction or "inbound").lower() == "outbound"
    response = plivo.xml.ResponseElement()

    if not gemini_ready:
        if is_outbound:
            response.add(
                plivo.xml.SpeakElement(
                    f"Namaste! Yeh {effective_store} ki taraf se call hai. "
                    "Hamara AI voice system abhi maintenance par hai. Kripya kuch samay baad baat karein. Dhanyavaad.",
                    language="en-IN",
                )
            )
            response.add(plivo.xml.HangupElement())
            return response.to_string()

        response.add(
            plivo.xml.SpeakElement(
                f"Namaste! {effective_store} mein aapka swagat hai. "
                "Hamara AI customer care system abhi maintenance par hai.",
                language="en-IN",
            )
        )
        if manager_phone:
            response.add(
                plivo.xml.SpeakElement(
                    "Hum aapki call manager se connect kar rahe hain. Kripya line par rahein.",
                    language="en-IN",
                )
            )
            dial = plivo.xml.DialElement(
                caller_id=settings.plivo_phone_number or to_number or None,
                timeout=25,
                action=f"{settings.normalized_public_base_url}/api/plivo/dial-action?{urlencode({'call_uuid': call_uuid})}",
                method="POST",
                redirect=True,
            )
            dial.add(plivo.xml.NumberElement(normalize_indian_phone(manager_phone, with_plus=True)))
            response.add(dial)
        else:
            response.add(
                plivo.xml.SpeakElement(
                    "Kripya kuch samay baad dobara call karein. Dhanyavaad.",
                    language="en-IN",
                )
            )
            response.add(plivo.xml.HangupElement())
        return response.to_string()

    query_dict: dict[str, Any] = {
        "call_uuid": call_uuid,
        "caller": from_number or "Unknown",
        "called": to_number or settings.plivo_phone_number or "",
        "direction": "outbound" if is_outbound else "inbound",
    }
    if outbound_call_id is not None:
        query_dict["outbound_call_id"] = outbound_call_id
    query = urlencode(query_dict)
    ws_url = f"{settings.ws_public_base_url}/api/plivo/ws/stream?{query}"
    status_cb = f"{settings.normalized_public_base_url}/api/plivo/stream-status?{urlencode({'call_uuid': call_uuid})}"

    response.add(
        plivo.xml.StreamElement(
            ws_url,
            bidirectional=True,
            keepCallAlive=True,
            contentType=settings.plivo_stream_content_type,
            statusCallbackUrl=status_cb,
            statusCallbackMethod="POST",
            streamTimeout=1800,
        )
    )
    # Safe non-silent fallback if stream terminates unexpectedly without hangup
    response.add(
        plivo.xml.SpeakElement(
            f"{effective_store} se judne ke liye aapka dhanyavaad. Aapka din shubh ho!",
            language="en-IN",
        )
    )
    return _xml_response(response)


def build_free_get_input_xml(
    *,
    action_url: str,
    text: str,
    mp3_url: str | None = None,
    stt_language: str = "hi-IN",
    fallback_timeout_text: str = "Dhanyavaad, aapka din shubh ho.",
    execution_timeout: int = 20,
    speech_end_timeout: int = 3,
) -> str:
    """
    Build Plivo official <GetInput inputType="speech"> XML wrapping <Play> (or <Speak>)
    so caller hears Priya's natural Edge-TTS MP3 and can reply immediately in Hindi/Hinglish.
    Plivo requires speechEndTimeout in 2..10 and executionTimeout in 5..60.
    """
    safe_speech_end = max(2, min(int(speech_end_timeout), 10))
    safe_exec_timeout = max(5, min(int(execution_timeout), 60))

    response = plivo.xml.ResponseElement()
    get_input = plivo.xml.GetInputElement(
        action=action_url,
        method="POST",
        input_type="speech",
        language=stt_language or "hi-IN",
        speech_end_timeout=safe_speech_end,
        execution_timeout=safe_exec_timeout,
        redirect=True,
        profanity_filter=False,
    )
    if mp3_url:
        get_input.add(plivo.xml.PlayElement(mp3_url))
    else:
        get_input.add(plivo.xml.SpeakElement(text, language=stt_language or "hi-IN"))
    response.add(get_input)

    response.add(
        plivo.xml.SpeakElement(fallback_timeout_text, language="en-IN")
    )
    response.add(plivo.xml.HangupElement())
    return _xml_response(response)


def build_free_record_xml(
    *,
    action_url: str,
    text: str,
    mp3_url: str | None = None,
    stt_language: str = "hi-IN",
    fallback_timeout_text: str = "Dhanyavaad, aapka din shubh ho.",
    max_length: int = 20,
    timeout: int = 2,
) -> str:
    """
    100%-compatible fallback for any Plivo account where <GetInput inputType="speech">
    is unavailable: plays Priya's Edge-TTS MP3 and records caller speech for Groq Whisper STT.
    """
    response = plivo.xml.ResponseElement()
    if mp3_url:
        response.add(plivo.xml.PlayElement(mp3_url))
    else:
        response.add(plivo.xml.SpeakElement(text, language=stt_language or "hi-IN"))

    response.add(
        plivo.xml.RecordElement(
            action=action_url,
            method="POST",
            file_format="mp3",
            redirect=True,
            timeout=max(2, min(int(timeout), 10)),
            max_length=max(5, min(int(max_length), 60)),
            play_beep=False,
        )
    )
    response.add(
        plivo.xml.SpeakElement(fallback_timeout_text, language="en-IN")
    )
    response.add(plivo.xml.HangupElement())
    return _xml_response(response)


def build_free_closing_xml(
    *,
    text: str,
    mp3_url: str | None = None,
    language: str = "hi-IN",
) -> str:
    """Play closing message via free Edge-TTS MP3 (or <Speak> fallback) and hang up."""
    response = plivo.xml.ResponseElement()
    if mp3_url:
        response.add(plivo.xml.PlayElement(mp3_url))
    else:
        response.add(plivo.xml.SpeakElement(text, language=language or "hi-IN"))
    response.add(plivo.xml.HangupElement())
    return _xml_response(response)


def build_transfer_xml(call_uuid: str, manager_phone: str, caller_id: str = "") -> str:
    """Build Plivo <Dial> XML to bridge an active caller to the store manager."""
    settings = get_settings()
    target = normalize_indian_phone(manager_phone, with_plus=True)
    effective_caller_id = caller_id or settings.plivo_phone_number or None
    action_url = f"{settings.normalized_public_base_url}/api/plivo/dial-action?{urlencode({'call_uuid': call_uuid})}"

    response = plivo.xml.ResponseElement()
    response.add(
        plivo.xml.SpeakElement(
            "Kripya line par bane rahein. Aapki call hamari team executive se connect ki ja rahi hai.",
            language="en-IN",
        )
    )
    dial = plivo.xml.DialElement(
        action=action_url,
        method="POST",
        timeout=25,
        caller_id=effective_caller_id,
        redirect=True,
    )
    dial.add(plivo.xml.NumberElement(target))
    response.add(dial)
    return _xml_response(response)


def build_dial_action_xml(dial_status: str) -> str:
    """Handle completion or failure of manager transfer <Dial>."""
    response = plivo.xml.ResponseElement()
    status_low = (dial_status or "").strip().lower()
    if status_low in {"completed", "answered"}:
        response.add(plivo.xml.HangupElement())
        return _xml_response(response)

    response.add(
        plivo.xml.SpeakElement(
            "Maaf kijiye, hamari team executive abhi kisi aur call par vyast hain. "
            "Humne aapka callback request priority par note kar liya hai aur woh aapko jald wapas call karengi. "
            "Call karne ke liye dhanyavaad.",
            language="en-IN",
        )
    )
    response.add(plivo.xml.HangupElement())
    return _xml_response(response)


async def transfer_live_call(call_uuid: str, manager_phone: str) -> dict[str, Any]:
    """Trigger live Plivo REST API call transfer on the caller leg (aleg)."""
    settings = get_settings()
    if not settings.plivo_auth_id or not settings.plivo_auth_token:
        return {
            "status": "failed",
            "transferred": False,
            "error": "Plivo credentials are not configured.",
        }
    target = normalize_indian_phone(manager_phone, with_plus=True)
    if not target:
        return {
            "status": "unavailable",
            "transferred": False,
            "error": "Manager phone number is not configured.",
        }

    aleg_url = (
        f"{settings.normalized_public_base_url}/api/plivo/transfer-xml?"
        f"{urlencode({'call_uuid': call_uuid, 'target': target})}"
    )
    try:
        client = plivo.RestClient(settings.plivo_auth_id, settings.plivo_auth_token)
        res = await asyncio.to_thread(
            client.calls.transfer,
            call_uuid=call_uuid,
            legs="aleg",
            aleg_url=aleg_url,
            aleg_method="POST",
        )
        return {
            "status": "transfer_initiated",
            "transferred": True,
            "target": target,
            "plivo_response": str(res),
        }
    except Exception as exc:
        logger.error("Plivo transfer failed for call_uuid=%s: %s", call_uuid, exc)
        return {
            "status": "failed",
            "transferred": False,
            "error": str(exc),
        }


async def initiate_plivo_outbound_call(
    to_number: str,
    outbound_call_id: int,
    ring_timeout: int = 45,
    time_limit: int = 900,
) -> dict[str, Any]:
    """
    Place a real PSTN outbound call via Plivo REST API and connect the answered callee
    to our bidirectional Gemini Live WebSocket engine via /api/plivo/outbound-answer.
    """
    settings = get_settings()
    if not settings.plivo_auth_id or not settings.plivo_auth_token:
        return {
            "initiated": False,
            "error": "PLIVO_AUTH_ID and PLIVO_AUTH_TOKEN are required for outgoing calls.",
        }
    from_number = normalize_indian_phone(settings.plivo_phone_number, with_plus=True)
    if not from_number:
        return {
            "initiated": False,
            "error": "PLIVO_PHONE_NUMBER (KYC-approved Plivo Indian number) is not configured.",
        }
    target = normalize_indian_phone(to_number, with_plus=True)
    if not target:
        return {
            "initiated": False,
            "error": "Valid destination phone number is required (e.g. +9198XXXXXXXX or 10-digit mobile).",
        }
    if target == from_number:
        return {
            "initiated": False,
            "error": "Destination number cannot be the same as PLIVO_PHONE_NUMBER.",
        }

    public_base = settings.normalized_public_base_url
    if not public_base.startswith("https://") and not (
        settings.allow_unsigned_dev_webhooks and not settings.is_production
    ):
        return {
            "initiated": False,
            "error": (
                "PUBLIC_BASE_URL must be a public https:// URL (e.g. Render domain or ngrok) "
                "so Plivo can reach /api/plivo/outbound-answer and wss:// audio stream."
            ),
        }

    qs = urlencode({"outbound_call_id": outbound_call_id})
    answer_url = f"{public_base}/api/plivo/outbound-answer?{qs}"
    ring_url = f"{public_base}/api/plivo/ring?{qs}"
    hangup_url = f"{public_base}/api/plivo/hangup?{qs}"

    try:
        logger.info(
            "Initiating Plivo outbound call from=%s to=%s answer_url=%s ring_timeout=%s",
            from_number,
            target,
            answer_url,
            ring_timeout,
        )
        client = plivo.RestClient(settings.plivo_auth_id, settings.plivo_auth_token)
        res = await asyncio.to_thread(
            client.calls.create,
            from_=from_number,
            to_=target,
            answer_url=answer_url,
            answer_method="POST",
            ring_url=ring_url,
            ring_method="POST",
            hangup_url=hangup_url,
            hangup_method="POST",
            fallback_url=hangup_url,
            fallback_method="POST",
            ring_timeout=max(15, min(int(ring_timeout), 120)),
            time_limit=max(60, min(int(time_limit), 3600)),
        )
        logger.info("Plivo outbound call created to=%s resp=%s", target, res)
        req_uuid: str | None = None
        if isinstance(res, dict):
            val = res.get("request_uuid")
            req_uuid = val[0] if isinstance(val, list) and val else (str(val) if val else None)
        else:
            val = getattr(res, "request_uuid", None)
            if not val and hasattr(res, "__dict__"):
                val = res.__dict__.get("request_uuid")
            req_uuid = val[0] if isinstance(val, list) and val else (str(val) if val else None)
        return {
            "initiated": True,
            "request_uuid": req_uuid,
            "from_number": from_number,
            "to_number": target,
            "answer_url": answer_url,
            "plivo_response": str(res),
        }
    except Exception as exc:
        logger.error("Plivo outbound call create failed to=%s: %s", target, exc)
        return {
            "initiated": False,
            "from_number": from_number,
            "to_number": target,
            "error": str(exc),
        }


async def hangup_live_call(call_uuid: str) -> dict[str, Any]:
    """Terminate an active Plivo PSTN call via REST API after AI executes [END_CALL]."""
    settings = get_settings()
    if not call_uuid:
        return {"hung_up": False, "reason": "Missing call_uuid"}
    if not settings.plivo_auth_id or not settings.plivo_auth_token:
        return {"hung_up": False, "reason": "Plivo credentials are not configured."}
    try:
        client = plivo.RestClient(settings.plivo_auth_id, settings.plivo_auth_token)
        res = await asyncio.to_thread(client.calls.delete, call_uuid=call_uuid)
        return {"hung_up": True, "plivo_response": str(res)}
    except Exception as exc:
        logger.warning("Plivo hangup failed for call_uuid=%s: %s", call_uuid, exc)
        return {"hung_up": False, "error": str(exc)}


def evaluate_india_compliance_readiness() -> dict[str, Any]:
    """
    Evaluate real-world Indian telecom, KYC, number series, and media anchoring readiness
    without fabricating number availability or KYC approval.
    """
    settings = get_settings()
    num = settings.plivo_phone_number.strip()
    digits = "".join(ch for ch in num if ch.isdigit())

    is_https_public = settings.normalized_public_base_url.startswith("https://")
    number_series_warning = None
    if digits.startswith("91140") or digits.startswith("140"):
        number_series_warning = (
            "140-series is restricted by TRAI to promotional outbound calls only; "
            "use a standard Indian landline/DID service series (e.g. 022, 080) for customer care."
        )
    elif digits.startswith("91160") or digits.startswith("160"):
        number_series_warning = (
            "160-series is restricted by TRAI exclusively to BFSI entities."
        )

    return {
        "plivo_credentials_set": bool(settings.plivo_auth_id and settings.plivo_auth_token),
        "plivo_number_configured": bool(num),
        "plivo_number": num or None,
        "https_webhook_url_ready": is_https_public,
        "public_base_url": settings.normalized_public_base_url,
        "signature_verification_enforced": not settings.allow_unsigned_dev_webhooks,
        "outbound_ready": bool(
            settings.plivo_auth_id
            and settings.plivo_auth_token
            and num
            and is_https_public
        ),
        "number_series_warning": number_series_warning,
        "india_requirements": [
            {
                "code": "INDIA_DATA_REGION",
                "title": "Plivo Account in India Data Region (Mumbai)",
                "detail": "Account must be provisioned in Plivo's India region before renting Indian domestic numbers.",
                "requires_manual_verification": True,
            },
            {
                "code": "INDIA_KYC_DOCS",
                "title": "Indian Business KYC Approved",
                "detail": "Requires GST REG-06, MCA Certificate of Incorporation (CIN), or MSME Udyam Certificate + signed & stamped authorization letter. Existing personal mobile SIMs cannot be directly attached.",
                "requires_manual_verification": True,
            },
            {
                "code": "OUTBOUND_CALLER_ID_TRAI",
                "title": "Outgoing Calls: Verified Plivo DID & Customer Consent / DND",
                "detail": "Outgoing calls dial from your approved Plivo Indian number (PLIVO_PHONE_NUMBER) for order confirmations & requested callbacks. Promotional cold calling in India requires TRAI 140-series registration and DND consent.",
                "requires_manual_verification": True,
            },
            {
                "code": "MEDIA_ANCHORING_4590",
                "title": "In-Country Media Anchoring (Avoid Hangup 4590)",
                "detail": "TRAI mandates both call legs and voice backend media servers operate inside India (e.g. AWS ap-south-1 Mumbai or GCP asia-south1 Mumbai).",
                "requires_manual_verification": True,
            },
        ],
    }


async def probe_plivo_connection() -> dict[str, Any]:
    """Check Plivo API connectivity and whether configured Indian number exists in account."""
    settings = get_settings()
    compliance = evaluate_india_compliance_readiness()
    if not settings.plivo_auth_id or not settings.plivo_auth_token:
        return {
            "configured": False,
            "connected": False,
            "status": "missing_credentials",
            "message": "PLIVO_AUTH_ID or PLIVO_AUTH_TOKEN is not set.",
            "compliance": compliance,
        }
    try:
        client = plivo.RestClient(settings.plivo_auth_id, settings.plivo_auth_token)
        account = await asyncio.to_thread(client.account.get)
        number_verified = False
        number_detail = None
        if settings.plivo_phone_number:
            clean_num = settings.plivo_phone_number.lstrip("+")
            try:
                num_obj = await asyncio.to_thread(client.numbers.get, number=clean_num)
                number_verified = True
                number_detail = {
                    "number": getattr(num_obj, "number", clean_num),
                    "country": getattr(num_obj, "country", None),
                    "type": getattr(num_obj, "type", None),
                    "application": getattr(num_obj, "application", None),
                }
            except Exception as num_exc:
                number_detail = {"error": str(num_exc)}

        return {
            "configured": True,
            "connected": True,
            "status": "connected",
            "account_name": getattr(account, "name", None),
            "account_type": getattr(account, "account_type", None),
            "number_verified": number_verified,
            "number_detail": number_detail,
            "message": "Plivo REST API authenticated successfully.",
            "compliance": compliance,
        }
    except Exception as exc:
        return {
            "configured": True,
            "connected": False,
            "status": "connection_error",
            "message": str(exc),
            "compliance": compliance,
        }
