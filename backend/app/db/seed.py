from decimal import Decimal
import logging

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import (
    get_settings,
    resolve_store_address,
    resolve_store_name,
)
from app.core.security import hash_password
from app.db.models import AdminUser, CustomerEnquiry, Product, StoreSetting

logger = logging.getLogger(__name__)

LEGACY_ELECTRONICS_GREETING = (
    "Namaste! Smart Dukaan mein aapka swagat hai. "
    "Main Smart Dukaan ka AI customer-care assistant hoon. "
    "Aapko kis product ya service ke baare mein jaankari chahiye?"
)

LEGACY_ELECTRICAL_GREETING = (
    "Namaste! [SHOP NAME] mein aapka swagat hai. "
    "Main shop ki AI assistant bol rahi hoon. "
    "Bataiye, main aapki kya help kar sakti hoon?"
)

EXACT_AI_GREETING = (
    "Hello! Thank you for calling [COMPANY NAME]. I am your AI Assistant. "
    "Could you please tell me what kind of application you want to build "
    "or what type of automation you need for your business?"
)

DEFAULT_RECORDING_NOTICE = (
    "This call may be recorded and transcribed for quality purposes."
)

LEGACY_DEMO_PREFIXES = (
    "SD-PHN-",
    "SD-LPT-",
    "SD-TV-",
    "SD-FRG-",
    "SD-AC-",
    "SD-WM-",
    "SD-AUD-",
    "SD-WTC-",
    "SD-HAP-",
    "SD-ACC-",
    "SD-LED-",
    "SD-BLB-",
    "SD-FAN-",
    "SD-WIR-",
    "SD-MCB-",
    "SD-SWI-",
    "SD-INV-",
    "SD-CON-",
    "SD-GEY-",
    "SD-MTR-",
)


def _final_price(price: float, discount_pct: float) -> Decimal:
    p = Decimal(str(price))
    d = Decimal(str(discount_pct))
    return (p * (Decimal("100") - d) / Decimal("100")).quantize(Decimal("0.01"))


DEMO_SOLUTIONS: list[dict] = [
    {
        "sku": "DD-APP-001",
        "name": "Android & iOS Mobile Application",
        "brand": "Application",
        "model": "Mobile App (Android / iOS)",
        "category": "Mobile Applications",
        "price_inr": 0,
        "discount_percent": 0,
        "discount_label": "Custom Scope & Quote",
        "stock_quantity": 1,
        "warranty": "Ongoing Team Support Options",
        "specifications": {
            "Platforms": "Android, iOS, Cross-Platform",
            "Typical Use": "Customer apps, booking apps, delivery/field staff apps, B2B portals",
        },
        "description": "Custom Android and iOS mobile applications tailored to business workflows, user roles, and backend APIs.",
        "highlights": ["Android & iOS", "Role-Based Access", "API & Push Notifications"],
    },
    {
        "sku": "DD-WEB-001",
        "name": "Custom Web Application & Business Portal",
        "brand": "Application",
        "model": "Web Application",
        "category": "Web Applications",
        "price_inr": 0,
        "discount_percent": 0,
        "discount_label": "Custom Scope & Quote",
        "stock_quantity": 1,
        "warranty": "Ongoing Team Support Options",
        "specifications": {
            "Platforms": "Web / Desktop Browser",
            "Typical Use": "Customer portals, SaaS products, operations & vendor management",
        },
        "description": "Responsive web applications and browser portals built around business operations and user workflows.",
        "highlights": ["Cloud Web App", "Custom Workflows", "Multi-User Roles"],
    },
    {
        "sku": "DD-ECM-001",
        "name": "E-Commerce Platform & Online Storefront",
        "brand": "Application",
        "model": "E-Commerce Web / App",
        "category": "E-Commerce Platforms",
        "price_inr": 0,
        "discount_percent": 0,
        "discount_label": "Custom Scope & Quote",
        "stock_quantity": 1,
        "warranty": "Ongoing Team Support Options",
        "specifications": {
            "Platforms": "Web + Optional Android/iOS Companion",
            "Capabilities": "Product catalog, cart, order tracking, admin console",
        },
        "description": "End-to-end e-commerce storefront and order operations dashboard for D2C or B2B businesses.",
        "highlights": ["Order Management", "Catalog & Inventory", "Admin Control"],
    },
    {
        "sku": "DD-CRM-001",
        "name": "Custom CRM & Business Operations Dashboard",
        "brand": "Application",
        "model": "CRM / Analytics Dashboard",
        "category": "Custom CRM & Dashboards",
        "price_inr": 0,
        "discount_percent": 0,
        "discount_label": "Custom Scope & Quote",
        "stock_quantity": 1,
        "warranty": "Ongoing Team Support Options",
        "specifications": {
            "Platforms": "Web Dashboard",
            "Capabilities": "Lead pipeline, customer history, team tasks, analytics reporting",
        },
        "description": "Centralized CRM and management dashboard to track leads, inquiries, follow-ups, and business KPIs.",
        "highlights": ["Lead Pipeline", "Follow-Up Tracking", "Live KPIs"],
    },
    {
        "sku": "DD-SFT-001",
        "name": "Custom Business Software & Internal ERP",
        "brand": "Application",
        "model": "Custom Web / Desktop Software",
        "category": "Custom Software",
        "price_inr": 0,
        "discount_percent": 0,
        "discount_label": "Custom Scope & Quote",
        "stock_quantity": 1,
        "warranty": "Ongoing Team Support Options",
        "specifications": {
            "Platforms": "Web / Desktop",
            "Capabilities": "Custom internal software tailored to existing spreadsheets or legacy operations",
        },
        "description": "Bespoke software built around specialized business rules, approvals, and internal operations.",
        "highlights": ["Bespoke Architecture", "Legacy Replacement", "Custom Reporting"],
    },
    {
        "sku": "DD-WAA-001",
        "name": "WhatsApp Business Automation & Lead Bot",
        "brand": "Automation",
        "model": "WhatsApp Automation",
        "category": "WhatsApp Automation",
        "price_inr": 0,
        "discount_percent": 0,
        "discount_label": "Custom Scope & Quote",
        "stock_quantity": 1,
        "warranty": "Ongoing Team Support Options",
        "specifications": {
            "Channels": "WhatsApp Business Cloud API",
            "Capabilities": "Instant inquiry capture, automated follow-ups, owner alerts, CRM sync",
        },
        "description": "Automated WhatsApp customer inquiry flows, instant notifications, and structured CRM handoff.",
        "highlights": ["Auto Replies", "Lead Capture", "CRM Sync"],
    },
    {
        "sku": "DD-VOC-001",
        "name": "AI Voice Calling Assistant (Inbound & Follow-Up)",
        "brand": "Automation",
        "model": "AI Calling Agent",
        "category": "AI Calling & Voice Agents",
        "price_inr": 0,
        "discount_percent": 0,
        "discount_label": "Custom Scope & Quote",
        "stock_quantity": 1,
        "warranty": "Ongoing Team Support Options",
        "specifications": {
            "Languages": "English, Hindi, Hinglish",
            "Capabilities": "Call qualification, spam/IVR filtering, transcript & lead alerts",
        },
        "description": "Conversational AI phone assistant that qualifies inquiries naturally, filters spam, and logs structured leads.",
        "highlights": ["English/Hindi/Hinglish", "Lead Qualification", "Real-Time Transcripts"],
    },
    {
        "sku": "DD-BOT-001",
        "name": "Website & Support AI Chatbot Automation",
        "brand": "Automation",
        "model": "AI Chatbot",
        "category": "AI Chatbots",
        "price_inr": 0,
        "discount_percent": 0,
        "discount_label": "Custom Scope & Quote",
        "stock_quantity": 1,
        "warranty": "Ongoing Team Support Options",
        "specifications": {
            "Channels": "Website Widget, WhatsApp, Social DMs",
            "Capabilities": "24/7 customer inquiry qualification and team handoff",
        },
        "description": "AI chatbot assistant to capture requirements, answer verified FAQs, and route qualified inquiries.",
        "highlights": ["24/7 Response", "Lead Qualification", "Verified Answers"],
    },
    {
        "sku": "DD-LED-001",
        "name": "Lead Management & CRM Integration Automation",
        "brand": "Automation",
        "model": "Lead & CRM Sync",
        "category": "Lead & CRM Automation",
        "price_inr": 0,
        "discount_percent": 0,
        "discount_label": "Custom Scope & Quote",
        "stock_quantity": 1,
        "warranty": "Ongoing Team Support Options",
        "specifications": {
            "Integrations": "CRM, Forms, WhatsApp, Call Logs, Google Sheets",
            "Capabilities": "Zero manual copy-paste, instant sales team notifications",
        },
        "description": "End-to-end workflow automation linking incoming calls, forms, and WhatsApp leads directly into your CRM.",
        "highlights": ["Auto Lead Routing", "CRM Integration", "Follow-Up Reminders"],
    },
    {
        "sku": "DD-INV-001",
        "name": "Invoice & Back-Office Workflow Automation",
        "brand": "Automation",
        "model": "Invoice & Ops Automation",
        "category": "Invoice & Workflow Automation",
        "price_inr": 0,
        "discount_percent": 0,
        "discount_label": "Custom Scope & Quote",
        "stock_quantity": 1,
        "warranty": "Ongoing Team Support Options",
        "specifications": {
            "Capabilities": "Automated invoice generation, payment reminders, ERP/sheet sync",
        },
        "description": "Automates repetitive billing, invoicing, approvals, and status updates across existing business tools.",
        "highlights": ["Auto Invoicing", "Payment Reminders", "Workflow Sync"],
    },
]


def _is_old_greeting(text: str | None) -> bool:
    raw = (text or "").strip()
    if not raw:
        return True
    low = raw.lower()
    return (
        raw == LEGACY_ELECTRONICS_GREETING
        or raw == LEGACY_ELECTRICAL_GREETING
        or "main shop ki ai assistant bol rahi hoon" in low
        or "smart dukaan" in low
        or "shree dm electric" in low
        or "diffic digital" in low
    )


async def ensure_seed_data(db: AsyncSession) -> dict[str, int]:
    """Idempotently seed StoreSetting, AdminUser, and Deific Digital verified solutions catalog."""
    settings = get_settings()
    created_products = 0

    # 1. Agency / Store settings singleton
    existing_store = await db.get(StoreSetting, 1)
    if existing_store is None:
        db.add(
            StoreSetting(
                id=1,
                store_name=settings.store_name,
                address=settings.store_address,
                opening_hours=settings.store_opening_hours,
                support_email=settings.store_support_email,
                contact_number=settings.store_contact_number or settings.plivo_phone_number or settings.owner_phone_number,
                official_whatsapp_number=settings.store_whatsapp_number or settings.owner_phone_number,
                brands_dealt_in=settings.store_brands_dealt_in,
                delivery_availability=settings.store_delivery_availability,
                payment_options=settings.store_payment_options,
                business_info=settings.store_business_info,
                greeting_text=EXACT_AI_GREETING,
                system_prompt_extra="",
                recording_notice_enabled=settings.recording_notice_enabled,
                recording_notice_text=DEFAULT_RECORDING_NOTICE,
                gemini_model=settings.gemini_live_model,
                gemini_voice=settings.gemini_voice_name,
                manager_name="Deific Digital Team",
                manager_phone=settings.manager_phone_number,
                manager_available=False,
                owner_phone=settings.owner_phone_number,
                whatsapp_enabled=True,
                sms_enabled=True,
                language_mode="auto-hi-en-hinglish",
            )
        )
    else:
        existing_store.store_name = resolve_store_name(
            existing_store.store_name, settings.store_name
        )
        if _is_old_greeting(existing_store.greeting_text):
            existing_store.greeting_text = EXACT_AI_GREETING
        existing_store.address = resolve_store_address(
            existing_store.address, settings.store_address
        )
        if (existing_store.support_email or "").strip().lower() in {
            "support@smartdukaan.in",
            "support@shreedmelectric.in",
        }:
            existing_store.support_email = settings.store_support_email
        if (existing_store.recording_notice_text or "").strip().startswith("Quality aur training ke liye"):
            existing_store.recording_notice_text = DEFAULT_RECORDING_NOTICE
        if (existing_store.manager_name or "").strip() in {
            "Rajesh Sharma (Quotation Executive)",
            "Diffic Digital Team",
        }:
            existing_store.manager_name = "Deific Digital Team"
        if (existing_store.opening_hours or "").strip() == "Monday to Saturday, 9:30 AM to 8:30 PM IST":
            existing_store.opening_hours = settings.store_opening_hours
        if not (existing_store.brands_dealt_in or "").strip() or any(
            b in (existing_store.brands_dealt_in or "").lower()
            for b in ("havells", "polycab", "crompton", "finolex")
        ):
            existing_store.brands_dealt_in = settings.store_brands_dealt_in
        if (
            not (existing_store.delivery_availability or "").strip()
            or "ncr/city" in (existing_store.delivery_availability or "").lower()
            or "kanpur" in (existing_store.delivery_availability or "").lower()
        ):
            existing_store.delivery_availability = settings.store_delivery_availability
        if not (existing_store.payment_options or "").strip() or "cheque / gst billing" in (
            existing_store.payment_options or ""
        ).lower():
            existing_store.payment_options = settings.store_payment_options
        if (
            not (existing_store.business_info or "").strip()
            or "electrical goods supplier" in (existing_store.business_info or "").lower()
            or "diffic digital" in (existing_store.business_info or "").lower()
        ):
            existing_store.business_info = settings.store_business_info

    # 2. Admin user
    res = await db.execute(
        select(AdminUser).where(AdminUser.username == settings.admin_username)
    )
    if res.scalar_one_or_none() is None:
        db.add(
            AdminUser(
                username=settings.admin_username,
                password_hash=hash_password(settings.admin_password),
                role="admin",
                is_active=True,
            )
        )

    # 3. Clean up legacy electronics/electrical demo items
    legacy_res = await db.execute(
        select(Product).where(Product.is_demo_data.is_(True))
    )
    legacy_to_remove_ids: list[int] = []
    for prod in legacy_res.scalars().all():
        if prod.sku.startswith(LEGACY_DEMO_PREFIXES):
            legacy_to_remove_ids.append(prod.id)

    if legacy_to_remove_ids:
        ref_res = await db.execute(
            select(CustomerEnquiry.product_id).where(
                CustomerEnquiry.product_id.in_(legacy_to_remove_ids)
            )
        )
        referenced_ids = {pid for pid in ref_res.scalars().all() if pid is not None}
        unreferenced_ids = [pid for pid in legacy_to_remove_ids if pid not in referenced_ids]
        if unreferenced_ids:
            await db.execute(delete(Product).where(Product.id.in_(unreferenced_ids)))
        if referenced_ids:
            ref_prods = await db.execute(select(Product).where(Product.id.in_(referenced_ids)))
            for p in ref_prods.scalars().all():
                p.is_active = False

    # 4. Deific Digital verified solutions catalog
    existing_skus_res = await db.execute(select(Product.sku))
    existing_skus = set(existing_skus_res.scalars().all())

    for item in DEMO_SOLUTIONS:
        if item["sku"] in existing_skus:
            continue
        price = Decimal(str(item["price_inr"]))
        discount = Decimal(str(item.get("discount_percent", 0)))
        final_p = _final_price(float(price), float(discount))
        stock_qty = int(item.get("stock_quantity", 1))
        db.add(
            Product(
                sku=item["sku"],
                name=item["name"],
                brand=item["brand"],
                model=item["model"],
                category=item["category"],
                price_inr=price,
                discount_percent=discount,
                discount_label=item.get("discount_label", ""),
                final_price_inr=final_p,
                stock_quantity=stock_qty,
                in_stock=stock_qty > 0,
                specifications=item.get("specifications", {}),
                description=item.get("description", ""),
                warranty=item.get("warranty", "Custom Scope"),
                highlights=item.get("highlights", []),
                is_demo_data=True,
                is_active=True,
            )
        )
        created_products += 1

    await db.commit()
    total_res = await db.execute(select(func.count(Product.id)).where(Product.is_active.is_(True)))
    total_products = int(total_res.scalar_one() or 0)
    logger.info(
        "Seed verification complete: %d newly added, %d total active Deific Digital solutions",
        created_products,
        total_products,
    )
    return {"created_products": created_products, "total_products": total_products}
