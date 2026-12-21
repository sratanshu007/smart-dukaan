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
from app.voice.prompts import (
    DEFAULT_AGENT_NAME,
    DEFAULT_DISTRIBUTOR_PRODUCT_LIST,
    DEFAULT_EDITABLE_MASTER_PROMPT,
)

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
    "Namaste! [COMPANY NAME] mein aapka swagat hai. "
    "Main Priya bol rahi hoon, company ki customer care executive. "
    "Bataiye, aaj ka CB order note karoon ya kisi product ki jaankari chahiye?"
)

DEFAULT_RECORDING_NOTICE = (
    "Quality aur service training ke liye yeh call record aur transcribe ho sakti hai."
)

LEGACY_DEMO_PREFIXES = (
    "SD-",
    "DD-",
    "SDZ-SPC-",
    "SDZ-ATT-",
    "SDZ-RIC-",
    "SDZ-OIL-",
    "SDZ-DAL-",
    "SDZ-DRY-",
    "SDZ-SNK-",
    "SDZ-TEA-",
    "SDZ-HNY-",
    "SDZ-PCK-",
    "SDZ-PPD-",
    "SDZ-CAK-",
    "SDZ-COK-",
    "SDZ-BRD-",
    "SDZ-RSK-",
    "SDZ-PUF-",
    "SDZ-HMP-",
)


def _final_price(price: float, discount_pct: float) -> Decimal:
    p = Decimal(str(price))
    d = Decimal(str(discount_pct))
    return (p * (Decimal("100") - d) / Decimal("100")).quantize(Decimal("0.01"))


DISTRIBUTOR_PRODUCTS: list[dict] = [
    {
        "sku": "SDZ-DST-001",
        "name": "Milk Rusk 300gm",
        "brand": "SDZ Foods Products",
        "model": "1 CB = 20 pkt",
        "category": "Milk & Premium Rusks",
        "price_inr": 775,
        "discount_percent": 0.0,
        "discount_label": "Tax Included · Effective 10-10-2026",
        "stock_quantity": 500,
        "warranty": "Best Before per pack",
        "specifications": {
            "Pack Weight": "300gm",
            "Order Unit": "CB (Carton)",
            "Packets per CB": "20 pkt",
            "Rate per CB (Incl. Tax)": "₹775",
            "Effective From": "10-10-2026",
            "Size Note": "Available in 300gm & 275gm — always confirm size with distributor",
        },
        "description": "Approved SDZ Foods distributor SKU: Milk Rusk 300gm (1 CB = 20 pkt, ₹775 per CB, tax included).",
        "highlights": ["300gm Pack", "1 CB = 20 pkt", "₹775 / CB (Incl. Tax)"],
    },
    {
        "sku": "SDZ-DST-002",
        "name": "Milk Rusk 275gm",
        "brand": "SDZ Foods Products",
        "model": "1 CB = 20 pkt",
        "category": "Milk & Premium Rusks",
        "price_inr": 695,
        "discount_percent": 0.0,
        "discount_label": "Tax Included · Effective 10-10-2026",
        "stock_quantity": 500,
        "warranty": "Best Before per pack",
        "specifications": {
            "Pack Weight": "275gm",
            "Order Unit": "CB (Carton)",
            "Packets per CB": "20 pkt",
            "Rate per CB (Incl. Tax)": "₹695",
            "Effective From": "10-10-2026",
            "Size Note": "Available in 300gm & 275gm — always confirm size with distributor",
        },
        "description": "Approved SDZ Foods distributor SKU: Milk Rusk 275gm (1 CB = 20 pkt, ₹695 per CB, tax included).",
        "highlights": ["275gm Pack", "1 CB = 20 pkt", "₹695 / CB (Incl. Tax)"],
    },
    {
        "sku": "SDZ-DST-003",
        "name": "Mawa Rusk 350gm",
        "brand": "SDZ Foods Products",
        "model": "1 CB = 20 pkt",
        "category": "Milk & Premium Rusks",
        "price_inr": 1033,
        "discount_percent": 0.0,
        "discount_label": "Tax Included · Effective 10-10-2026",
        "stock_quantity": 400,
        "warranty": "Best Before per pack",
        "specifications": {
            "Pack Weight": "350gm",
            "Order Unit": "CB (Carton)",
            "Packets per CB": "20 pkt",
            "Rate per CB (Incl. Tax)": "₹1033",
            "Effective From": "10-10-2026",
        },
        "description": "Approved SDZ Foods distributor SKU: Mawa Rusk 350gm (1 CB = 20 pkt, ₹1033 per CB, tax included).",
        "highlights": ["350gm Pack", "1 CB = 20 pkt", "₹1033 / CB (Incl. Tax)"],
    },
    {
        "sku": "SDZ-DST-004",
        "name": "70gm Rusk",
        "brand": "SDZ Foods Products",
        "model": "1 CB = 24 pkt",
        "category": "Value & Special Rusks",
        "price_inr": 197,
        "discount_percent": 0.0,
        "discount_label": "Tax Included · Effective 10-10-2026",
        "stock_quantity": 600,
        "warranty": "Best Before per pack",
        "specifications": {
            "Pack Weight": "70gm",
            "Order Unit": "CB (Carton)",
            "Packets per CB": "24 pkt",
            "Rate per CB (Incl. Tax)": "₹197",
            "Effective From": "10-10-2026",
        },
        "description": "Approved SDZ Foods distributor SKU: 70gm Rusk (1 CB = 24 pkt, ₹197 per CB, tax included).",
        "highlights": ["70gm Pack", "1 CB = 24 pkt", "₹197 / CB (Incl. Tax)"],
    },
    {
        "sku": "SDZ-DST-005",
        "name": "Gattu Rusk 300gm",
        "brand": "SDZ Foods Products",
        "model": "1 CB = 24 pkt",
        "category": "Value & Special Rusks",
        "price_inr": 880,
        "discount_percent": 0.0,
        "discount_label": "Tax Included · Effective 10-10-2026",
        "stock_quantity": 450,
        "warranty": "Best Before per pack",
        "specifications": {
            "Pack Weight": "300gm",
            "Order Unit": "CB (Carton)",
            "Packets per CB": "24 pkt",
            "Rate per CB (Incl. Tax)": "₹880",
            "Effective From": "10-10-2026",
        },
        "description": "Approved SDZ Foods distributor SKU: Gattu Rusk 300gm (1 CB = 24 pkt, ₹880 per CB, tax included).",
        "highlights": ["300gm Pack", "1 CB = 24 pkt", "₹880 / CB (Incl. Tax)"],
    },
    {
        "sku": "SDZ-DST-006",
        "name": "Dry Fruits Rusk 400gm",
        "brand": "SDZ Foods Products",
        "model": "1 CB = 12 pkt",
        "category": "Milk & Premium Rusks",
        "price_inr": 828,
        "discount_percent": 0.0,
        "discount_label": "Tax Included · Effective 10-10-2026",
        "stock_quantity": 350,
        "warranty": "Best Before per pack",
        "specifications": {
            "Pack Weight": "400gm",
            "Order Unit": "CB (Carton)",
            "Packets per CB": "12 pkt",
            "Rate per CB (Incl. Tax)": "₹828",
            "Effective From": "10-10-2026",
        },
        "description": "Approved SDZ Foods distributor SKU: Dry Fruits Rusk 400gm (1 CB = 12 pkt, ₹828 per CB, tax included).",
        "highlights": ["400gm Pack", "1 CB = 12 pkt", "₹828 / CB (Incl. Tax)"],
    },
    {
        "sku": "SDZ-DST-007",
        "name": "Custom Rusk 300gm",
        "brand": "SDZ Foods Products",
        "model": "1 CB = 20 pkt",
        "category": "Value & Special Rusks",
        "price_inr": 780,
        "discount_percent": 0.0,
        "discount_label": "Tax Included · Effective 10-10-2026",
        "stock_quantity": 400,
        "warranty": "Best Before per pack",
        "specifications": {
            "Pack Weight": "300gm",
            "Order Unit": "CB (Carton)",
            "Packets per CB": "20 pkt",
            "Rate per CB (Incl. Tax)": "₹780",
            "Effective From": "10-10-2026",
        },
        "description": "Approved SDZ Foods distributor SKU: Custom Rusk 300gm (1 CB = 20 pkt, ₹780 per CB, tax included).",
        "highlights": ["300gm Pack", "1 CB = 20 pkt", "₹780 / CB (Incl. Tax)"],
    },
    {
        "sku": "SDZ-DST-008",
        "name": "Suji Rusk 350gm",
        "brand": "SDZ Foods Products",
        "model": "1 CB = 20 pkt",
        "category": "Milk & Premium Rusks",
        "price_inr": 920,
        "discount_percent": 0.0,
        "discount_label": "Tax Included · Effective 10-10-2026",
        "stock_quantity": 450,
        "warranty": "Best Before per pack",
        "specifications": {
            "Pack Weight": "350gm",
            "Order Unit": "CB (Carton)",
            "Packets per CB": "20 pkt",
            "Rate per CB (Incl. Tax)": "₹920",
            "Effective From": "10-10-2026",
        },
        "description": "Approved SDZ Foods distributor SKU: Suji Rusk 350gm (1 CB = 20 pkt, ₹920 per CB, tax included).",
        "highlights": ["350gm Pack", "1 CB = 20 pkt", "₹920 / CB (Incl. Tax)"],
    },
    {
        "sku": "SDZ-DST-009",
        "name": "Biscuits & Nan Khatai 250gm",
        "brand": "SDZ Foods Products",
        "model": "1 CB = 20 pkt",
        "category": "Biscuits, Nan Khatai & Khari",
        "price_inr": 680,
        "discount_percent": 0.0,
        "discount_label": "Tax Included · Effective 10-10-2026",
        "stock_quantity": 500,
        "warranty": "Best Before per pack",
        "specifications": {
            "Pack Weight": "250gm",
            "Order Unit": "CB (Carton)",
            "Packets per CB": "20 pkt",
            "Rate per CB (Incl. Tax)": "₹680",
            "Effective From": "10-10-2026",
        },
        "description": "Approved SDZ Foods distributor SKU: Biscuits & Nan Khatai 250gm (1 CB = 20 pkt, ₹680 per CB, tax included).",
        "highlights": ["250gm Pack", "1 CB = 20 pkt", "₹680 / CB (Incl. Tax)"],
    },
    {
        "sku": "SDZ-DST-010",
        "name": "Dry Fruits Biscuits 250gm",
        "brand": "SDZ Foods Products",
        "model": "1 CB = 20 pkt",
        "category": "Biscuits, Nan Khatai & Khari",
        "price_inr": 980,
        "discount_percent": 0.0,
        "discount_label": "Tax Included · Effective 10-10-2026",
        "stock_quantity": 400,
        "warranty": "Best Before per pack",
        "specifications": {
            "Pack Weight": "250gm",
            "Order Unit": "CB (Carton)",
            "Packets per CB": "20 pkt",
            "Rate per CB (Incl. Tax)": "₹980",
            "Effective From": "10-10-2026",
        },
        "description": "Approved SDZ Foods distributor SKU: Dry Fruits Biscuits 250gm (1 CB = 20 pkt, ₹980 per CB, tax included).",
        "highlights": ["250gm Pack", "1 CB = 20 pkt", "₹980 / CB (Incl. Tax)"],
    },
    {
        "sku": "SDZ-DST-011",
        "name": "Jeera (Khari) 180gm",
        "brand": "SDZ Foods Products",
        "model": "1 CB = 24 pkt",
        "category": "Biscuits, Nan Khatai & Khari",
        "price_inr": 692,
        "discount_percent": 0.0,
        "discount_label": "Tax Included · Effective 10-10-2026",
        "stock_quantity": 500,
        "warranty": "Best Before per pack",
        "specifications": {
            "Pack Weight": "180gm",
            "Order Unit": "CB (Carton)",
            "Packets per CB": "24 pkt",
            "Rate per CB (Incl. Tax)": "₹692",
            "Effective From": "10-10-2026",
        },
        "description": "Approved SDZ Foods distributor SKU: Jeera (Khari) 180gm (1 CB = 24 pkt, ₹692 per CB, tax included).",
        "highlights": ["180gm Pack", "1 CB = 24 pkt", "₹692 / CB (Incl. Tax)"],
    },
]

# Backward-compatible aliases
DEMO_BAKERY_PRODUCTS = DISTRIBUTOR_PRODUCTS
DEMO_FOOD_PRODUCTS = DISTRIBUTOR_PRODUCTS


def _is_old_greeting(text: str | None) -> bool:
    raw = (text or "").strip()
    if not raw:
        return True
    low = raw.lower()
    return (
        raw == LEGACY_ELECTRONICS_GREETING
        or raw == LEGACY_ELECTRICAL_GREETING
        or "main shop ki ai assistant bol rahi hoon" in low
        or "main aapki customer care executive hoon" in low
        or "smart dukaan" in low
        or "shree dm electric" in low
        or "diffic digital" in low
        or "deific digital" in low
        or "application you want to build" in low
    )


async def ensure_seed_data(db: AsyncSession) -> dict[str, int]:
    """Idempotently seed StoreSetting, AdminUser, and editable SDZ Foods demo product catalogue."""
    settings = get_settings()
    created_products = 0

    # 1. Company settings singleton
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
                custom_system_prompt=DEFAULT_EDITABLE_MASTER_PROMPT,
                custom_catalogue_text=DEFAULT_DISTRIBUTOR_PRODUCT_LIST,
                agent_name=DEFAULT_AGENT_NAME,
                voice_engine_mode="gemini_live",
                free_llm_provider="auto",
                ollama_base_url=settings.ollama_base_url,
                ollama_model=settings.ollama_model,
                groq_api_key=settings.groq_api_key,
                groq_model=settings.groq_model,
                free_tts_provider="edge_tts",
                free_tts_voice=settings.free_tts_voice,
                free_stt_language=settings.free_stt_language,
                recording_notice_enabled=settings.recording_notice_enabled,
                recording_notice_text=DEFAULT_RECORDING_NOTICE,
                gemini_model=settings.gemini_live_model,
                gemini_voice=settings.gemini_voice_name,
                manager_name="SDZ Foods Team",
                manager_phone=settings.manager_phone_number,
                manager_available=True,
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
        if not (getattr(existing_store, "custom_system_prompt", None) or "").strip():
            existing_store.custom_system_prompt = DEFAULT_EDITABLE_MASTER_PROMPT
        if not (getattr(existing_store, "custom_catalogue_text", None) or "").strip():
            existing_store.custom_catalogue_text = DEFAULT_DISTRIBUTOR_PRODUCT_LIST
        if not (getattr(existing_store, "agent_name", None) or "").strip():
            existing_store.agent_name = DEFAULT_AGENT_NAME
        if (getattr(existing_store, "voice_engine_mode", None) or "") in {"", "free_demo"}:
            existing_store.voice_engine_mode = "gemini_live"
        existing_store.address = resolve_store_address(
            existing_store.address, settings.store_address
        )
        if (existing_store.support_email or "").strip().lower() in {
            "support@smartdukaan.in",
            "support@shreedmelectric.in",
        }:
            existing_store.support_email = settings.store_support_email
        if (existing_store.recording_notice_text or "").strip().startswith("This call may be recorded"):
            existing_store.recording_notice_text = DEFAULT_RECORDING_NOTICE
        if (existing_store.manager_name or "").strip() in {
            "Rajesh Sharma (Quotation Executive)",
            "Diffic Digital Team",
            "Deific Digital Team",
        }:
            existing_store.manager_name = "SDZ Foods Team"
        if (existing_store.opening_hours or "").strip() in {
            "Monday to Saturday, 9:30 AM to 8:30 PM IST",
            "Monday to Saturday, 10:00 AM to 7:00 PM IST",
        }:
            existing_store.opening_hours = settings.store_opening_hours
        brands_low = (existing_store.brands_dealt_in or "").lower()
        if not brands_low.strip() or any(
            m in brands_low
            for m in (
                "havells",
                "polycab",
                "mobile apps",
                "whatsapp automation",
                "whole & ground spices",
                "chakki fresh atta",
                "fresh eggless & cream cakes",
            )
        ):
            existing_store.brands_dealt_in = settings.store_brands_dealt_in
        deliv_low = (existing_store.delivery_availability or "").lower()
        if not deliv_low.strip() or any(
            m in deliv_low
            for m in (
                "ncr/city",
                "kanpur",
                "android/ios mobile apps",
                "workflow automations",
                "personal, retail, wholesale, and business orders accepted across india",
                "bulk party bakery orders accepted",
            )
        ):
            existing_store.delivery_availability = settings.store_delivery_availability
        pay_low = (existing_store.payment_options or "").lower()
        if not pay_low.strip() or any(
            m in pay_low
            for m in (
                "cheque / gst billing",
                "after requirement review",
                "payment options and final order total are confirmed",
                "gst billing for bulk & corporate",
            )
        ):
            existing_store.payment_options = settings.store_payment_options
        info_low = (existing_store.business_info or "").lower()
        if not info_low.strip() or any(
            m in info_low
            for m in (
                "electrical goods supplier",
                "diffic digital",
                "deific digital",
                "quality packaged food products",
                "custom celebration cakes",
            )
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

    # 3. Remove previous non-SDZ demo entries cleanly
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

    # 4. Seed exact SDZ Foods Products 11-item CB distributor price list
    existing_skus_res = await db.execute(select(Product.sku))
    existing_skus = set(existing_skus_res.scalars().all())

    for item in DISTRIBUTOR_PRODUCTS:
        if item["sku"] in existing_skus:
            continue
        price = Decimal(str(item["price_inr"]))
        discount = Decimal(str(item.get("discount_percent", 0)))
        final_p = _final_price(float(price), float(discount))
        stock_qty = int(item.get("stock_quantity", 0))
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
                warranty=item.get("warranty", "Best Before per pack"),
                highlights=item.get("highlights", []),
                is_demo_data=False,
                is_active=True,
            )
        )
        created_products += 1

    await db.commit()
    total_res = await db.execute(select(func.count(Product.id)).where(Product.is_active.is_(True)))
    total_products = int(total_res.scalar_one() or 0)
    logger.info(
        "Seed verification complete: %d newly added, %d total active SDZ Foods Products distributor SKUs",
        created_products,
        total_products,
    )
    return {"created_products": created_products, "total_products": total_products}
