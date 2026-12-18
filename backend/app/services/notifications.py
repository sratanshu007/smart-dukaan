from datetime import datetime, timedelta, timezone
import logging
import re
from typing import Any

import httpx
import plivo
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings, resolve_store_name
from app.core.redis_client import state_store
from app.db.models import CallbackRequest, CallSession, CustomerEnquiry, NotificationDelivery, StoreSetting

logger = logging.getLogger(__name__)


def normalize_indian_phone(phone: str | None, with_plus: bool = True) -> str:
    if not phone:
        return ""
    digits = re.sub(r"\D", "", phone)
    if not digits:
        return ""
    if len(digits) == 10:
        digits = "91" + digits
    elif digits.startswith("0") and len(digits) == 11:
        digits = "91" + digits[1:]
    elif len(digits) < 10:
        return ""
    return f"+{digits}" if with_plus else digits


def format_owner_enquiry_message(
    enquiry: CustomerEnquiry,
    callback: CallbackRequest | None = None,
    store_name: str = "SDZ Foods Products",
) -> str:
    cat = getattr(enquiry, "lead_category", "") or "inquiry"
    if cat == "complaint":
        header = f"{store_name.upper()} — CUSTOMER COMPLAINT (PRIORITY)"
    elif cat == "wholesale_lead":
        header = f"{store_name.upper()} — WHOLESALE / BULK ORDER LEAD"
    elif cat == "custom_request":
        header = f"{store_name.upper()} — CUSTOM / UNLISTED CUSTOMER REQUEST"
    elif cat == "order":
        header = f"{store_name.upper()} — NEW ORDER REQUEST"
    else:
        header = f"{store_name.upper()} — CUSTOMER INQUIRY"

    qty_display = enquiry.quantity_text or (str(enquiry.quantity) if enquiry.quantity else "")
    action = enquiry.action_required or (
        "Team callback required"
        if (enquiry.callback_requested or callback is not None)
        else "SDZ Foods team follow-up"
    )
    lines = [
        header,
        "",
        f"Reference ID: {enquiry.enquiry_code}",
        f"Record Type: {getattr(enquiry, 'requirement_type', '') or cat.title()}",
        f"Customer Name: {enquiry.customer_name or 'Not provided'}",
        f"Mobile Number: {enquiry.phone_number or 'Not provided'}",
    ]
    if getattr(enquiry, "business_name", ""):
        lines.append(f"Business / Shop Name: {enquiry.business_name}")
    if getattr(enquiry, "order_purpose", ""):
        lines.append(f"Order Purpose: {enquiry.order_purpose.title()}")
    if getattr(enquiry, "order_items_json", None):
        lines.append("Order Items:")
        for item in enquiry.order_items_json or []:
            prod = item.get("product") or ""
            qty = item.get("quantity") or ""
            unit = item.get("unit") or "CB"
            deliv = item.get("delivery_by") or ""
            note = item.get("notes") or ""
            extra_parts = [p for p in [f"Delivery: {deliv}" if deliv else "", note] if p]
            extra_txt = f" ({'; '.join(extra_parts)})" if extra_parts else ""
            lines.append(f"  - {prod}: {qty} {unit}{extra_txt}")
    elif enquiry.product_interested:
        lines.append(f"Product(s): {enquiry.product_interested}")
    if qty_display and not getattr(enquiry, "order_items_json", None):
        lines.append(f"Quantity: {qty_display}")
    if getattr(enquiry, "callback_time", ""):
        lines.append(f"Callback Time: {enquiry.callback_time}")
    if getattr(enquiry, "questions_to_answer", ""):
        lines.append(f"Questions to Confirm: {enquiry.questions_to_answer}")
    if getattr(enquiry, "estimated_total_inr", None) is not None:
        lines.append(
            f"Approved Catalog Est. Total: ₹{int(round(float(enquiry.estimated_total_inr))):,}"
        )
    addr_parts = [
        p
        for p in [
            enquiry.delivery_location,
            getattr(enquiry, "delivery_city", ""),
            getattr(enquiry, "delivery_state", ""),
            getattr(enquiry, "delivery_pincode", ""),
        ]
        if p
    ]
    if addr_parts:
        lines.append(f"Delivery Address: {', '.join(addr_parts)}")
    if getattr(enquiry, "order_reference", ""):
        lines.append(f"Order Reference: {enquiry.order_reference}")
    if getattr(enquiry, "complaint_details", ""):
        lines.append(f"Complaint Details: {enquiry.complaint_details}")
    if enquiry.requirement and enquiry.requirement not in {
        enquiry.product_interested,
        getattr(enquiry, "complaint_details", ""),
    }:
        lines.append(f"Summary: {enquiry.requirement}")
    if enquiry.additional_instructions:
        lines.append(f"Notes: {enquiry.additional_instructions}")
    lines.extend(
        [
            f"Customer Confirmed: {'Yes' if enquiry.customer_confirmed else 'No'}",
            f"Callback Requested: {'Yes' if enquiry.callback_requested else 'No'}",
            f"Status: {enquiry.status}",
            f"Action: {action}",
        ]
    )
    return "\n".join(lines)


def format_customer_whatsapp_summary(
    enquiry: CustomerEnquiry,
    store_name: str = "SDZ Foods Products",
    message_type: str = "requirement_summary",
    custom_summary: str = "",
) -> str:
    customer_label = enquiry.customer_name or "Ji"
    if message_type == "whatsapp_upload_prompt":
        return (
            f"Namaste {customer_label}!\n"
            f"*{store_name}* mein sampark karne ke liye dhanyavaad.\n\n"
            f"Reference ID: *{enquiry.enquiry_code}*\n"
            "Hamari team aapki requirement dekhkar jald aapse contact karegi."
        )

    qty_display = enquiry.quantity_text or (str(enquiry.quantity) if enquiry.quantity else "As discussed")
    lines = [
        f"Namaste {customer_label}!",
        f"*{store_name}* mein aapki details note kar li gayi hain:",
        "",
        f"*Reference ID:* {enquiry.enquiry_code}",
        f"*Product:* {enquiry.product_interested or enquiry.requirement}",
        f"*Quantity:* {qty_display}",
    ]
    if getattr(enquiry, "estimated_total_inr", None) is not None:
        lines.append(
            f"*Catalog Est. Total:* ₹{int(round(float(enquiry.estimated_total_inr))):,}"
        )
    if enquiry.delivery_location:
        lines.append(f"*Address:* {enquiry.delivery_location}")
    if custom_summary and custom_summary.strip():
        lines.append(f"*Note:* {custom_summary.strip()}")
    lines.extend(
        [
            "",
            "Hamari team product availability aur final confirmation ke liye jald aapse contact karegi.",
        ]
    )
    return "\n".join(lines)


def build_whatsapp_payload(
    recipient_e164: str,
    message_body: str,
    enquiry: CustomerEnquiry | None = None,
    template_name: str = "",
) -> dict[str, Any]:
    recipient_digits = normalize_indian_phone(recipient_e164, with_plus=False)
    if template_name and enquiry is not None:
        qty_str = enquiry.quantity_text or str(enquiry.quantity or 1)
        return {
            "messaging_product": "whatsapp",
            "to": recipient_digits,
            "type": "template",
            "template": {
                "name": template_name,
                "language": {"code": "en"},
                "components": [
                    {
                        "type": "body",
                        "parameters": [
                            {"type": "text", "text": enquiry.enquiry_code},
                            {"type": "text", "text": enquiry.customer_name or "Customer"},
                            {"type": "text", "text": enquiry.phone_number or "N/A"},
                            {"type": "text", "text": enquiry.product_interested or "SDZ Foods Products"},
                            {"type": "text", "text": getattr(enquiry, "requirement_type", "") or "Order"},
                            {"type": "text", "text": enquiry.action_required or "SDZ Foods confirmation"},
                        ],
                    }
                ],
            },
        }

    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": recipient_digits,
        "type": "text",
        "text": {"preview_url": False, "body": message_body},
    }


def build_msg91_payload(
    recipient_e164: str,
    template_id: str,
    enquiry: CustomerEnquiry | None = None,
    message_body: str = "",
) -> dict[str, Any]:
    recipient_digits = normalize_indian_phone(recipient_e164, with_plus=False)
    qty_or_loc = (
        (enquiry.quantity_text or f"Qty {enquiry.quantity}")
        if enquiry
        else "N/A"
    )
    recipient_entry = {
        "mobiles": recipient_digits,
        "VAR1": enquiry.enquiry_code if enquiry else "SD-ALERT",
        "VAR2": (enquiry.customer_name or "Customer") if enquiry else "Customer",
        "VAR3": (enquiry.phone_number or "N/A") if enquiry else "N/A",
        "VAR4": (enquiry.product_interested or "Enquiry") if enquiry else message_body[:120],
        "VAR5": qty_or_loc[:60],
        "VAR6": (enquiry.action_required or "Quotation") if enquiry else "Action Required",
    }
    return {
        "template_id": template_id,
        "short_url": "0",
        "recipients": [recipient_entry],
    }


async def _send_whatsapp_cloud(delivery: NotificationDelivery) -> tuple[bool, str | None, str | None]:
    settings = get_settings()
    missing = []
    if not settings.whatsapp_access_token:
        missing.append("WHATSAPP_ACCESS_TOKEN")
    if not settings.whatsapp_phone_number_id:
        missing.append("WHATSAPP_PHONE_NUMBER_ID")
    if not delivery.recipient:
        missing.append(
            "CUSTOMER_WHATSAPP_NUMBER"
            if delivery.recipient_type == "customer"
            else "OWNER_PHONE_NUMBER"
        )
    if missing:
        return (
            False,
            None,
            f"Pending external setup — missing: {', '.join(missing)}",
        )

    url = (
        f"https://graph.facebook.com/{settings.whatsapp_api_version}/"
        f"{settings.whatsapp_phone_number_id}/messages"
    )
    headers = {
        "Authorization": f"Bearer {settings.whatsapp_access_token}",
        "Content-Type": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(url, headers=headers, json=delivery.payload)
        data = resp.json() if resp.content else {}
        if 200 <= resp.status_code < 300:
            msg_id = None
            if isinstance(data.get("messages"), list) and data["messages"]:
                msg_id = data["messages"][0].get("id")
            return True, msg_id, None
        return False, None, f"WhatsApp API {resp.status_code}: {data or resp.text}"
    except Exception as exc:
        return False, None, f"WhatsApp transport error: {exc}"


async def _send_india_sms(delivery: NotificationDelivery) -> tuple[bool, str | None, str | None]:
    settings = get_settings()
    if delivery.provider == "plivo_sms":
        missing = []
        if not settings.plivo_auth_id:
            missing.append("PLIVO_AUTH_ID")
        if not settings.plivo_auth_token:
            missing.append("PLIVO_AUTH_TOKEN")
        if not settings.plivo_sms_sender_id:
            missing.append("PLIVO_SMS_SENDER_ID")
        if not delivery.recipient:
            missing.append("OWNER_PHONE_NUMBER")
        if missing:
            return (
                False,
                None,
                f"Pending external setup — missing: {', '.join(missing)}",
            )
        try:
            client = plivo.RestClient(settings.plivo_auth_id, settings.plivo_auth_token)
            resp = client.messages.create(
                src=settings.plivo_sms_sender_id,
                dst=normalize_indian_phone(delivery.recipient, with_plus=True),
                text=delivery.message_body[:450],
            )
            msg_uuid = getattr(resp, "message_uuid", None)
            if isinstance(msg_uuid, list) and msg_uuid:
                msg_uuid = msg_uuid[0]
            return True, str(msg_uuid or ""), None
        except Exception as exc:
            return False, None, f"Plivo SMS error: {exc}"

    # Default: MSG91 Flow API v5 (India DLT compliant)
    missing = []
    if not settings.msg91_auth_key:
        missing.append("MSG91_AUTH_KEY")
    if not settings.msg91_dlt_template_id:
        missing.append("MSG91_DLT_TEMPLATE_ID")
    if not delivery.recipient:
        missing.append("OWNER_PHONE_NUMBER")
    if missing:
        return (
            False,
            None,
            f"Pending external setup — missing: {', '.join(missing)}",
        )

    url = "https://control.msg91.com/api/v5/flow"
    headers = {
        "accept": "application/json",
        "authkey": settings.msg91_auth_key,
        "content-type": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(url, headers=headers, json=delivery.payload)
        data = resp.json() if resp.content else {}
        if 200 <= resp.status_code < 300 and data.get("type") != "error":
            return True, str(data.get("request_id") or data.get("message") or ""), None
        return False, None, f"MSG91 API {resp.status_code}: {data or resp.text}"
    except Exception as exc:
        return False, None, f"MSG91 transport error: {exc}"


async def attempt_delivery(db: AsyncSession, delivery: NotificationDelivery) -> NotificationDelivery:
    """Attempt delivery via configured external provider; never fakes delivery."""
    delivery.attempts += 1
    if delivery.channel == "whatsapp":
        ok, provider_id, err = await _send_whatsapp_cloud(delivery)
    else:
        ok, provider_id, err = await _send_india_sms(delivery)

    now = datetime.now(timezone.utc)
    if ok:
        delivery.status = "sent"
        delivery.provider_message_id = provider_id
        delivery.last_error = None
        delivery.sent_at = now
        delivery.next_retry_at = None
        if delivery.recipient_type == "customer" and delivery.enquiry_id:
            enq = await db.get(CustomerEnquiry, delivery.enquiry_id)
            if enq:
                enq.whatsapp_summary_sent = True
    else:
        delivery.last_error = err
        if err and err.startswith("Pending external setup"):
            delivery.status = "pending"
            delivery.next_retry_at = None
        else:
            delivery.status = "failed"
            backoff_min = min(60, 2 ** min(delivery.attempts, 5))
            delivery.next_retry_at = now + timedelta(minutes=backoff_min)

    await db.commit()
    await db.refresh(delivery)
    await state_store.publish_event(
        "notification_updated",
        {
            "id": delivery.id,
            "channel": delivery.channel,
            "recipient_type": delivery.recipient_type,
            "status": delivery.status,
            "enquiry_id": delivery.enquiry_id,
            "last_error": delivery.last_error,
        },
    )
    return delivery


async def enqueue_and_dispatch_owner_notifications(
    db: AsyncSession,
    enquiry: CustomerEnquiry,
    callback: CallbackRequest | None = None,
) -> list[NotificationDelivery]:
    """
    Create persistent owner/quotation-team WhatsApp and SMS notification queue entries
    and dispatch immediately if credentials exist; otherwise leave visibly pending.
    """
    settings = get_settings()
    store_setting = await db.get(StoreSetting, 1)
    store_name = resolve_store_name(
        store_setting.store_name if store_setting else None, settings.store_name
    )
    owner_phone_raw = (
        (store_setting.owner_phone if store_setting and store_setting.owner_phone else "")
        or settings.owner_phone_number
        or (store_setting.manager_phone if store_setting and store_setting.manager_phone else "")
        or settings.manager_phone_number
    )
    recipient = normalize_indian_phone(owner_phone_raw, with_plus=True)
    message_body = format_owner_enquiry_message(enquiry, callback=callback, store_name=store_name)

    whatsapp_enabled = store_setting.whatsapp_enabled if store_setting else True
    sms_enabled = store_setting.sms_enabled if store_setting else True

    deliveries: list[NotificationDelivery] = []

    if whatsapp_enabled:
        wa_payload = build_whatsapp_payload(
            recipient_e164=recipient,
            message_body=message_body,
            enquiry=enquiry,
            template_name=settings.whatsapp_template_name,
        )
        wa = NotificationDelivery(
            enquiry_id=enquiry.id,
            callback_id=callback.id if callback else None,
            channel="whatsapp",
            provider="meta_cloud_api",
            recipient_type="owner",
            recipient=recipient,
            message_body=message_body,
            payload=wa_payload,
            status="pending",
        )
        db.add(wa)
        deliveries.append(wa)

    if sms_enabled:
        sms_provider = "plivo_sms" if settings.sms_provider.lower() == "plivo" else "msg91_dlt"
        sms_payload = (
            build_msg91_payload(
                recipient_e164=recipient,
                template_id=settings.msg91_dlt_template_id,
                enquiry=enquiry,
                message_body=message_body,
            )
            if sms_provider == "msg91_dlt"
            else {"src": settings.plivo_sms_sender_id, "dst": recipient, "text": message_body[:450]}
        )
        sms = NotificationDelivery(
            enquiry_id=enquiry.id,
            callback_id=callback.id if callback else None,
            channel="sms",
            provider=sms_provider,
            recipient_type="owner",
            recipient=recipient,
            message_body=message_body,
            payload=sms_payload,
            status="pending",
        )
        db.add(sms)
        deliveries.append(sms)

    await db.commit()
    for d in deliveries:
        await db.refresh(d)
        await attempt_delivery(db, d)

    return deliveries


async def enqueue_and_dispatch_customer_whatsapp(
    db: AsyncSession,
    enquiry: CustomerEnquiry,
    whatsapp_number: str,
    message_type: str = "requirement_summary",
    custom_summary: str = "",
) -> tuple[NotificationDelivery | None, bool, str]:
    """
    Dispatch a confirmed requirement summary or WhatsApp upload confirmation directly
    to the customer's WhatsApp number via Meta Cloud API.
    Returns (delivery_record, actually_sent, reason_if_not_sent).
    """
    settings = get_settings()
    store_setting = await db.get(StoreSetting, 1)
    store_name = resolve_store_name(
        store_setting.store_name if store_setting else None, settings.store_name
    )
    recipient = normalize_indian_phone(whatsapp_number, with_plus=True)

    if not recipient:
        enquiry.whatsapp_summary_sent = False
        enquiry.follow_up_required = True
        await db.commit()
        return None, False, "Valid customer WhatsApp number is required."

    enquiry.whatsapp_number = recipient
    if store_setting and not store_setting.whatsapp_enabled:
        enquiry.whatsapp_summary_sent = False
        enquiry.follow_up_required = True
        await db.commit()
        return None, False, "WhatsApp integration is disabled in shop settings."

    message_body = format_customer_whatsapp_summary(
        enquiry=enquiry,
        store_name=store_name,
        message_type=message_type,
        custom_summary=custom_summary,
    )
    wa_payload = build_whatsapp_payload(
        recipient_e164=recipient,
        message_body=message_body,
        enquiry=enquiry,
        template_name=settings.whatsapp_customer_template_name,
    )
    delivery = NotificationDelivery(
        enquiry_id=enquiry.id,
        channel="whatsapp",
        provider="meta_cloud_api",
        recipient_type="customer",
        recipient=recipient,
        message_body=message_body,
        payload=wa_payload,
        status="pending",
    )
    db.add(delivery)
    await db.commit()
    await db.refresh(delivery)

    updated = await attempt_delivery(db, delivery)
    sent_ok = updated.status == "sent"
    if sent_ok:
        enquiry.whatsapp_summary_sent = True
    else:
        enquiry.whatsapp_summary_sent = False
        enquiry.follow_up_required = True
    await db.commit()
    await db.refresh(enquiry)
    return updated, sent_ok, updated.last_error or ""


async def dispatch_owner_call_report_json(
    db: AsyncSession,
    session: CallSession,
    report_json: dict[str, Any],
    already_notified_during_call: bool = False,
) -> list[NotificationDelivery]:
    """
    Send the exact post-call JSON report to optional OWNER_REPORT_WEBHOOK_URL and
    enqueue/dispatch owner WhatsApp & SMS summary if no enquiry alert was already sent
    for this distributor call (e.g. no_answer, busy_callback, no_order_today).
    """
    settings = get_settings()
    if settings.owner_report_webhook_url.strip():
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    settings.owner_report_webhook_url.strip(),
                    json=report_json,
                )
        except Exception as exc:
            logger.warning("Owner report webhook POST failed: %s", exc)

    if session.direction != "outbound" and already_notified_during_call:
        return []
    if already_notified_during_call:
        return []

    store_setting = await db.get(StoreSetting, 1)
    store_name = resolve_store_name(
        store_setting.store_name if store_setting else None, settings.store_name
    )
    owner_phone_raw = (
        (store_setting.owner_phone if store_setting and store_setting.owner_phone else "")
        or settings.owner_phone_number
        or (store_setting.manager_phone if store_setting and store_setting.manager_phone else "")
        or settings.manager_phone_number
    )
    recipient = normalize_indian_phone(owner_phone_raw, with_plus=True)

    import json as _json

    msg = (
        f"{store_name.upper()} — CALL REPORT ({report_json.get('call_status', '')})\n"
        f"{_json.dumps(report_json, ensure_ascii=False, indent=2)}"
    )
    whatsapp_enabled = store_setting.whatsapp_enabled if store_setting else True
    sms_enabled = store_setting.sms_enabled if store_setting else True
    deliveries: list[NotificationDelivery] = []

    if whatsapp_enabled:
        wa = NotificationDelivery(
            channel="whatsapp",
            provider="meta_cloud_api",
            recipient_type="owner",
            recipient=recipient,
            message_body=msg,
            payload=build_whatsapp_payload(recipient, msg, template_name=settings.whatsapp_template_name),
            status="pending",
        )
        db.add(wa)
        deliveries.append(wa)

    if sms_enabled:
        sms_provider = "plivo_sms" if settings.sms_provider.lower() == "plivo" else "msg91_dlt"
        sms = NotificationDelivery(
            channel="sms",
            provider=sms_provider,
            recipient_type="owner",
            recipient=recipient,
            message_body=msg[:450],
            payload={"dst": recipient, "text": msg[:450]},
            status="pending",
        )
        db.add(sms)
        deliveries.append(sms)

    await db.commit()
    for d in deliveries:
        await db.refresh(d)
        await attempt_delivery(db, d)
    return deliveries


async def process_retry_queue(db: AsyncSession) -> int:
    now = datetime.now(timezone.utc)
    res = await db.execute(
        select(NotificationDelivery).where(
            NotificationDelivery.status == "failed",
            NotificationDelivery.attempts < 5,
            NotificationDelivery.next_retry_at.is_not(None),
            NotificationDelivery.next_retry_at <= now,
        )
    )
    items = list(res.scalars().all())
    for item in items:
        await attempt_delivery(db, item)
    return len(items)
