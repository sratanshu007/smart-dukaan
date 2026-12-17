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
from app.db.models import CallbackRequest, CustomerEnquiry, NotificationDelivery, StoreSetting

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
    store_name: str = "Deific Digital",
) -> str:
    is_owner_msg = (
        getattr(enquiry, "lead_category", "") == "owner_message"
        or getattr(enquiry, "requirement_type", "") == "Owner Message"
    )
    header = (
        f"{store_name.upper()} — OWNER MESSAGE"
        if is_owner_msg
        else f"{store_name.upper()} — NEW BUSINESS LEAD"
    )
    action = enquiry.action_required or (
        "Owner / Team callback requested"
        if (enquiry.callback_requested or callback is not None)
        else "Deific Digital team follow-up"
    )
    lines = [
        header,
        "",
        f"Lead ID: {enquiry.enquiry_code}",
        f"Requirement Type: {getattr(enquiry, 'requirement_type', '') or 'General'}",
        f"Customer: {enquiry.customer_name or 'Not provided'}",
        f"Incoming Phone: {enquiry.phone_number or 'Not provided'}",
    ]
    if getattr(enquiry, "alternate_phone", ""):
        lines.append(f"Alternative Contact: {enquiry.alternate_phone}")
    if getattr(enquiry, "email", ""):
        lines.append(f"Email Address: {enquiry.email}")
    if enquiry.product_interested:
        lines.append(f"Details: {enquiry.product_interested}")
    if getattr(enquiry, "platform_target", ""):
        lines.append(f"Platform / Tools: {enquiry.platform_target}")
    if getattr(enquiry, "business_problem", ""):
        lines.append(f"Main Business Problem: {enquiry.business_problem}")
    if getattr(enquiry, "expected_solution", ""):
        lines.append(f"Expected Solution: {enquiry.expected_solution}")
    if getattr(enquiry, "important_features", "") or enquiry.specifications:
        lines.append(f"Important Features: {getattr(enquiry, 'important_features', '') or enquiry.specifications}")
    if getattr(enquiry, "current_workflow_tools", ""):
        lines.append(f"Current Workflow / Tools: {enquiry.current_workflow_tools}")
    if getattr(enquiry, "customer_message", ""):
        lines.append(f"Customer Message: {enquiry.customer_message}")
    if enquiry.requirement and enquiry.requirement not in {
        enquiry.product_interested,
        getattr(enquiry, "customer_message", ""),
    }:
        lines.append(f"Summary: {enquiry.requirement}")
    if enquiry.additional_instructions:
        lines.append(f"Additional Notes: {enquiry.additional_instructions}")
    lines.extend(
        [
            f"Callback Requested: {'Yes' if enquiry.callback_requested else 'No'}",
            f"Customer Confirmed: {'Yes' if enquiry.customer_confirmed else 'No'}",
            f"Status: {enquiry.status}",
            f"Action: {action}",
        ]
    )
    return "\n".join(lines)


def format_customer_whatsapp_summary(
    enquiry: CustomerEnquiry,
    store_name: str = "Deific Digital",
    message_type: str = "requirement_summary",
    custom_summary: str = "",
) -> str:
    customer_label = enquiry.customer_name or "there"
    if message_type == "whatsapp_upload_prompt":
        return (
            f"Hello {customer_label}!\n"
            f"Thank you for calling *{store_name}*.\n\n"
            "You can reply to this WhatsApp message with any extra project notes or reference documents.\n\n"
            f"Reference ID: *{enquiry.enquiry_code}*\n"
            "Our team will review your requirements and connect with you shortly."
        )

    lines = [
        f"Hello {customer_label}!",
        f"Thank you for contacting *{store_name}*. Here is your confirmed inquiry summary:",
        "",
        f"*Lead ID:* {enquiry.enquiry_code}",
        f"*Type:* {getattr(enquiry, 'requirement_type', '') or 'Business Inquiry'}",
    ]
    if enquiry.product_interested:
        lines.append(f"*Details:* {enquiry.product_interested}")
    if getattr(enquiry, "platform_target", ""):
        lines.append(f"*Platform:* {enquiry.platform_target}")
    if getattr(enquiry, "business_problem", ""):
        lines.append(f"*Business Problem:* {enquiry.business_problem}")
    if getattr(enquiry, "expected_solution", ""):
        lines.append(f"*Expected Solution:* {enquiry.expected_solution}")
    if getattr(enquiry, "important_features", ""):
        lines.append(f"*Key Features:* {enquiry.important_features}")
    if custom_summary and custom_summary.strip():
        lines.append(f"*Summary:* {custom_summary.strip()}")
    lines.extend(
        [
            "",
            "Our team will review your requirements and contact you shortly.",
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
                            {"type": "text", "text": enquiry.product_interested or "Business Inquiry"},
                            {"type": "text", "text": getattr(enquiry, "requirement_type", "") or "Inquiry"},
                            {"type": "text", "text": enquiry.action_required or "Deific Digital follow-up"},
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
