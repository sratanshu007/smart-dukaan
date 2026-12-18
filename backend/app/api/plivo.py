from datetime import datetime, timezone
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings, resolve_store_name
from app.core.redis_client import state_store
from app.core.security import verify_plivo_webhook
from app.db.base import get_db
from app.db.models import (
    CallbackRequest,
    CallSession,
    CustomerEnquiry,
    StoreSetting,
    WebhookEvent,
)
from app.services.notifications import (
    enqueue_and_dispatch_owner_notifications,
    normalize_indian_phone,
)
from app.services.plivo_service import (
    build_answer_stream_xml,
    build_dial_action_xml,
    build_transfer_xml,
)
from app.services.summary_service import finalize_call_session
from app.voice.call_bridge import PlivoGeminiCallBridge

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/plivo", tags=["plivo"])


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


@router.api_route("/answer", methods=["GET", "POST"])
async def plivo_answer_webhook(request: Request, db: AsyncSession = Depends(get_db)) -> Response:
    params, post_params = await _parse_plivo_params(request)
    is_valid, reason = verify_plivo_webhook(
        request, post_params if request.method.upper() == "POST" else None
    )
    if not is_valid:
        logger.warning("Rejected Plivo /answer webhook: %s", reason)
        raise HTTPException(status_code=403, detail=f"Invalid Plivo signature: {reason}")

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
            db.add(
                CallSession(
                    call_uuid=call_uuid,
                    caller_number=from_num,
                    called_number=to_num,
                    customer_phone=from_num,
                    direction="inbound",
                    status="ringing",
                    gemini_model_used=store.gemini_model if store else settings.gemini_live_model,
                )
            )
            await db.commit()
            await state_store.publish_event(
                "call_ringing",
                {
                    "call_uuid": call_uuid,
                    "caller_number": from_num,
                    "called_number": to_num,
                    "direction": "inbound",
                },
            )

    store = await db.get(StoreSetting, 1)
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
    return Response(content=xml_body, media_type="application/xml")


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
        logger.warning("Rejected Plivo /outbound-answer webhook: %s", reason)
        raise HTTPException(status_code=403, detail=f"Invalid Plivo signature: {reason}")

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
    return Response(content=xml_body, media_type="application/xml")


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
    return Response(content=xml_body, media_type="application/xml")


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

    return Response(content=build_dial_action_xml(dial_status), media_type="application/xml")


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
