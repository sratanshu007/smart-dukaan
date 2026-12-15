from datetime import datetime, timedelta, timezone
import logging
import re
from typing import Any

import httpx
import plivo
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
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
    return f"+{digits}" if with_plus else digits


def format_owner_enquiry_message(
    enquiry: CustomerEnquiry,
    callback: CallbackRequest | None = None,
) -> str:
    budget_str = (
        f"₹{int(round(float(enquiry.budget_inr))):,}"
        if enquiry.budget_inr is not None
        else "Not specified"
    )
    phone_display = enquiry.phone_number or "Not available"
    qty_line = f"\nQuantity: {enquiry.quantity}" if enquiry.quantity and enquiry.quantity > 1 else ""
    action = enquiry.action_required or (
        "Manager callback required"
        if (enquiry.callback_requested or callback is not None)
        else "Customer follow-up recommended"
    )
    return (
        "SMART DUKAAN — NEW CUSTOMER ENQUIRY\n\n"
        f"Customer: {enquiry.customer_name or 'Unknown Caller'}\n"
        f"Phone: {phone_display}\n"
        f"Product: {enquiry.product_interested or 'General Enquiry'}\n"
        f"Budget: {budget_str}"
        f"{qty_line}\n"
        f"Requirement: {enquiry.requirement or 'Customer enquired on call'}\n"
        f"AI Summary: {enquiry.ai_summary or enquiry.requirement or 'Enquiry captured during AI voice call.'}\n"
        f"Action: {action}\n\n"
        f"Enquiry ID: {enquiry.enquiry_code}"
    )


def build_whatsapp_payload(
    recipient_e164: str,
    message_body: str,
    enquiry: CustomerEnquiry | None = None,
    template_name: str = "",
) -> dict[str, Any]:
    recipient_digits = normalize_indian_phone(recipient_e164, with_plus=False)
    if template_name and enquiry is not None:
        budget_str = (
            f"₹{int(round(float(enquiry.budget_inr))):,}"
            if enquiry.budget_inr is not None
            else "Not specified"
        )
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
                            {"type": "text", "text": enquiry.product_interested or "Product"},
                            {"type": "text", "text": budget_str},
                            {"type": "text", "text": enquiry.action_required or "Follow up"},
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
    budget_str = (
        f"Rs.{int(round(float(enquiry.budget_inr)))}"
        if (enquiry and enquiry.budget_inr is not None)
        else "N/A"
    )
    recipient_entry = {
        "mobiles": recipient_digits,
        "VAR1": enquiry.enquiry_code if enquiry else "SD-ALERT",
        "VAR2": (enquiry.customer_name or "Customer") if enquiry else "Customer",
        "VAR3": (enquiry.phone_number or "N/A") if enquiry else "N/A",
        "VAR4": (enquiry.product_interested or "Enquiry") if enquiry else message_body[:120],
        "VAR5": budget_str,
        "VAR6": (enquiry.action_required or "Callback") if enquiry else "Action Required",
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
        missing.append("OWNER_PHONE_NUMBER")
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
    else:
        delivery.last_error = err
        if err and err.startswith("Pending external setup"):
            # Keep explicitly in pending queue until credentials are supplied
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
    Create persistent owner WhatsApp and SMS notification queue entries and
    dispatch immediately if credentials exist; otherwise leave visibly pending.
    """
    settings = get_settings()
    store_setting = await db.get(StoreSetting, 1)
    owner_phone_raw = (
        (store_setting.owner_phone if store_setting and store_setting.owner_phone else "")
        or settings.owner_phone_number
        or (store_setting.manager_phone if store_setting and store_setting.manager_phone else "")
        or settings.manager_phone_number
    )
    recipient = normalize_indian_phone(owner_phone_raw, with_plus=True)
    message_body = format_owner_enquiry_message(enquiry, callback=callback)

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
