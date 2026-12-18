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
    "Namaste! [COMPANY NAME] mein aapka swagat hai. "
    "Main aapki customer care executive hoon. "
    "Batayein, main aapki kya sahayata kar sakti hoon?"
)

DEFAULT_RECORDING_NOTICE = (
    "Quality aur service training ke liye yeh call record aur transcribe ho sakti hai."
)

LEGACY_DEMO_PREFIXES = (
    "SD-",
    "DD-",
)


def _final_price(price: float, discount_pct: float) -> Decimal:
    p = Decimal(str(price))
    d = Decimal(str(discount_pct))
    return (p * (Decimal("100") - d) / Decimal("100")).quantize(Decimal("0.01"))


DEMO_FOOD_PRODUCTS: list[dict] = [
    # --- Spices & Masalas (5) ---
    {
        "sku": "SDZ-SPC-001",
        "name": "SDZ Pure Haldi (Turmeric) Powder 500g",
        "brand": "SDZ Foods",
        "model": "500g Stand-Up Zip Pouch",
        "category": "Spices & Masalas",
        "price_inr": 160,
        "discount_percent": 12.5,
        "discount_label": "Introductory Retail Price (Demo)",
        "stock_quantity": 250,
        "warranty": "12 Months Best Before",
        "specifications": {
            "Net Weight": "500g",
            "Packaging": "Food-Grade Stand-Up Zip Pouch",
            "Highlights": "Demo item — naturally vibrant color and aroma, hygienically packed",
        },
        "description": "Editable demo food product: Hygienically ground turmeric powder suitable for daily home cooking and retail.",
        "highlights": ["500g Zip Pouch", "12 Months Shelf Life", "Retail & Bulk Packs Available"],
    },
    {
        "sku": "SDZ-SPC-002",
        "name": "SDZ Kashmiri Lal Mirch Powder 500g",
        "brand": "SDZ Foods",
        "model": "500g Laminated Pouch",
        "category": "Spices & Masalas",
        "price_inr": 280,
        "discount_percent": 10.71,
        "discount_label": "Introductory Retail Price (Demo)",
        "stock_quantity": 180,
        "warranty": "12 Months Best Before",
        "specifications": {
            "Net Weight": "500g",
            "Packaging": "Moisture-Lock Laminated Pouch",
            "Spice Level": "Mild Heat, Rich Color",
        },
        "description": "Editable demo food product: Vibrant red chilli powder for rich color and mild spiciness.",
        "highlights": ["500g Pack", "Mild Heat", "Hygienic Sealed Packaging"],
    },
    {
        "sku": "SDZ-SPC-003",
        "name": "SDZ Dhania (Coriander) Powder 500g",
        "brand": "SDZ Foods",
        "model": "500g Zip Pouch",
        "category": "Spices & Masalas",
        "price_inr": 145,
        "discount_percent": 10.34,
        "discount_label": "Introductory Retail Price (Demo)",
        "stock_quantity": 220,
        "warranty": "12 Months Best Before",
        "specifications": {
            "Net Weight": "500g",
            "Packaging": "Stand-Up Pouch",
        },
        "description": "Editable demo food product: Freshly milled coriander powder for everyday curries and gravies.",
        "highlights": ["500g Pouch", "Fresh Aroma"],
    },
    {
        "sku": "SDZ-SPC-004",
        "name": "SDZ Shahi Garam Masala 200g",
        "brand": "SDZ Foods",
        "model": "200g Box + Foil Inner Pack",
        "category": "Spices & Masalas",
        "price_inr": 185,
        "discount_percent": 8.11,
        "discount_label": "Approved Retail Pack",
        "stock_quantity": 140,
        "warranty": "12 Months Best Before",
        "specifications": {
            "Net Weight": "200g",
            "Packaging": "Mono Carton + Aroma-Lock Inner Pouch",
        },
        "description": "Editable demo food product: Blended aromatic whole spices for Indian gravies and biryani.",
        "highlights": ["200g Box", "Aroma Lock Pack"],
    },
    {
        "sku": "SDZ-SPC-005",
        "name": "SDZ Whole Jeera (Cumin Seeds) 1 kg",
        "brand": "SDZ Foods",
        "model": "1 kg Bulk Value Pouch",
        "category": "Spices & Masalas",
        "price_inr": 520,
        "discount_percent": 7.69,
        "discount_label": "1 kg Value Pack",
        "stock_quantity": 95,
        "warranty": "12 Months Best Before",
        "specifications": {
            "Net Weight": "1 kg",
            "Packaging": "Heavy-Duty Poly Pouch",
        },
        "description": "Editable demo food product: Machine-cleaned bold whole cumin seeds for home and catering.",
        "highlights": ["1 kg Pack", "Machine Cleaned"],
    },
    # --- Atta & Flours (3) ---
    {
        "sku": "SDZ-ATT-001",
        "name": "SDZ Chakki Fresh Whole Wheat Atta 10 kg",
        "brand": "SDZ Foods",
        "model": "10 kg Carry Sack",
        "category": "Atta & Flours",
        "price_inr": 440,
        "discount_percent": 9.09,
        "discount_label": "10 kg Family Pack",
        "stock_quantity": 300,
        "warranty": "3 Months Best Before",
        "specifications": {
            "Net Weight": "10 kg",
            "Packaging": "Laminated BOPP Carry Bag",
        },
        "description": "Editable demo food product: Stone-ground whole wheat flour for soft rotis and parathas.",
        "highlights": ["10 kg Bag", "Soft Rotis"],
    },
    {
        "sku": "SDZ-ATT-002",
        "name": "SDZ Fine Chana Besan 1 kg",
        "brand": "SDZ Foods",
        "model": "1 kg Stand-Up Pouch",
        "category": "Atta & Flours",
        "price_inr": 135,
        "discount_percent": 11.11,
        "discount_label": "Retail Pack",
        "stock_quantity": 190,
        "warranty": "6 Months Best Before",
        "specifications": {
            "Net Weight": "1 kg",
            "Packaging": "Food-Grade Pouch",
        },
        "description": "Editable demo food product: Fine milled gram flour ideal for kadhi, pakoras, and sweets.",
        "highlights": ["1 kg Pouch", "Smooth Texture"],
    },
    {
        "sku": "SDZ-ATT-003",
        "name": "SDZ Roasted Rava / Sooji 1 kg",
        "brand": "SDZ Foods",
        "model": "1 kg Pouch",
        "category": "Atta & Flours",
        "price_inr": 78,
        "discount_percent": 10.26,
        "discount_label": "Retail Pack",
        "stock_quantity": 160,
        "warranty": "6 Months Best Before",
        "specifications": {
            "Net Weight": "1 kg",
            "Packaging": "Sealed Poly Pouch",
        },
        "description": "Editable demo food product: Hygienic granulated semolina for halwa, idli, and upma.",
        "highlights": ["1 kg Pack", "Pre-Cleaned"],
    },
    # --- Basmati & Daily Rice (2) ---
    {
        "sku": "SDZ-RIC-001",
        "name": "SDZ Royal Long Grain Basmati Rice 5 kg",
        "brand": "SDZ Foods",
        "model": "5 kg Handle Bag",
        "category": "Basmati & Daily Rice",
        "price_inr": 695,
        "discount_percent": 10.79,
        "discount_label": "5 kg Heritage Pack",
        "stock_quantity": 150,
        "warranty": "24 Months Best Before",
        "specifications": {
            "Net Weight": "5 kg",
            "Packaging": "Zipper Handle Non-Woven Bag",
        },
        "description": "Editable demo food product: Aged extra-long grain basmati rice ideal for pulao and biryani.",
        "highlights": ["5 kg Handle Bag", "Aged Grain"],
    },
    {
        "sku": "SDZ-RIC-002",
        "name": "SDZ Daily Sona Masoori Rice 10 kg",
        "brand": "SDZ Foods",
        "model": "10 kg Woven Sack",
        "category": "Basmati & Daily Rice",
        "price_inr": 640,
        "discount_percent": 9.38,
        "discount_label": "10 kg Household & Retail Pack",
        "stock_quantity": 120,
        "warranty": "18 Months Best Before",
        "specifications": {
            "Net Weight": "10 kg",
            "Packaging": "Double-Stitched Bag",
        },
        "description": "Editable demo food product: Lightweight aromatic daily rice for steamed rice and khichdi.",
        "highlights": ["10 kg Bag", "Daily Meal Rice"],
    },
    # --- Cooking Oils & Ghee (3) ---
    {
        "sku": "SDZ-OIL-001",
        "name": "SDZ Kachi Ghani Mustard Oil 1 Litre",
        "brand": "SDZ Foods",
        "model": "1 Litre PET Bottle",
        "category": "Cooking Oils & Ghee",
        "price_inr": 195,
        "discount_percent": 7.69,
        "discount_label": "1L Approved Price",
        "stock_quantity": 240,
        "warranty": "12 Months Best Before",
        "specifications": {
            "Net Volume": "1 Litre",
            "Packaging": "Tamper-Proof PET Bottle",
        },
        "description": "Editable demo food product: Cold-pressed kachi ghani mustard oil with natural pungency.",
        "highlights": ["1L Bottle", "Tamper-Proof Seal"],
    },
    {
        "sku": "SDZ-OIL-002",
        "name": "SDZ Kachi Ghani Mustard Oil 5 Litre Jar",
        "brand": "SDZ Foods",
        "model": "5 Litre HDPE Jar",
        "category": "Cooking Oils & Ghee",
        "price_inr": 950,
        "discount_percent": 9.47,
        "discount_label": "5L Family & Kitchen Jar",
        "stock_quantity": 85,
        "warranty": "12 Months Best Before",
        "specifications": {
            "Net Volume": "5 Litre",
            "Packaging": "Food-Grade Handle Jar",
        },
        "description": "Editable demo food product: Value 5-litre kachi ghani mustard oil jar for families and kitchens.",
        "highlights": ["5L Jar", "Value Pack"],
    },
    {
        "sku": "SDZ-OIL-003",
        "name": "SDZ Shuddh Cow Desi Ghee 1 Litre Jar",
        "brand": "SDZ Foods",
        "model": "1 Litre Glass / Tin Jar",
        "category": "Cooking Oils & Ghee",
        "price_inr": 720,
        "discount_percent": 6.94,
        "discount_label": "Approved Retail Pack",
        "stock_quantity": 110,
        "warranty": "9 Months Best Before",
        "specifications": {
            "Net Volume": "1 Litre",
            "Packaging": "Sealed Jar",
        },
        "description": "Editable demo food product: Granular aromatic desi ghee packed under hygienic quality checks.",
        "highlights": ["1L Jar", "Rich Aroma"],
    },
    # --- Pulses & Dals (2) ---
    {
        "sku": "SDZ-DAL-001",
        "name": "SDZ Unpolished Toor / Arhar Dal 1 kg",
        "brand": "SDZ Foods",
        "model": "1 kg Pouch",
        "category": "Pulses & Dals",
        "price_inr": 175,
        "discount_percent": 8.57,
        "discount_label": "Retail Pack",
        "stock_quantity": 210,
        "warranty": "12 Months Best Before",
        "specifications": {
            "Net Weight": "1 kg",
            "Packaging": "Window Stand-Up Pouch",
        },
        "description": "Editable demo food product: Unpolished uniform grain arhar dal for everyday home cooking.",
        "highlights": ["1 kg Pack", "Quick Cooking"],
    },
    {
        "sku": "SDZ-DAL-002",
        "name": "SDZ Yellow Moong Dal 1 kg",
        "brand": "SDZ Foods",
        "model": "1 kg Pouch",
        "category": "Pulses & Dals",
        "price_inr": 150,
        "discount_percent": 10.0,
        "discount_label": "Retail Pack",
        "stock_quantity": 175,
        "warranty": "12 Months Best Before",
        "specifications": {
            "Net Weight": "1 kg",
            "Packaging": "Sealed Pouch",
        },
        "description": "Editable demo food product: Clean split yellow moong dal, easy to digest and quick to cook.",
        "highlights": ["1 kg Pouch", "Clean Sorted Grains"],
    },
    # --- Dry Fruits & Snacks (3) ---
    {
        "sku": "SDZ-DRY-001",
        "name": "SDZ California Almonds (Badam) 500g",
        "brand": "SDZ Foods",
        "model": "500g Re-sealable Jar / Pouch",
        "category": "Dry Fruits & Snacks",
        "price_inr": 540,
        "discount_percent": 11.11,
        "discount_label": "500g Festive & Daily Pack",
        "stock_quantity": 130,
        "warranty": "9 Months Best Before",
        "specifications": {
            "Net Weight": "500g",
            "Packaging": "Zip-Lock Pouch",
        },
        "description": "Editable demo food product: Crunchy whole almonds packed in airtight moisture-resistant pouches.",
        "highlights": ["500g Pack", "Airtight Zip Pouch"],
    },
    {
        "sku": "SDZ-DRY-002",
        "name": "SDZ Whole W320 Cashews (Kaju) 500g",
        "brand": "SDZ Foods",
        "model": "500g Vacuum Pouch",
        "category": "Dry Fruits & Snacks",
        "price_inr": 580,
        "discount_percent": 8.62,
        "discount_label": "500g Pack",
        "stock_quantity": 90,
        "warranty": "9 Months Best Before",
        "specifications": {
            "Net Weight": "500g",
            "Packaging": "Vacuum Freshness Pouch",
        },
        "description": "Editable demo food product: Bold W320 whole cashew kernels sealed for crisp crunch.",
        "highlights": ["500g Vacuum Pack", "W320 Grade"],
    },
    {
        "sku": "SDZ-SNK-001",
        "name": "SDZ Roasted Makhana (Fox Nuts) 250g",
        "brand": "SDZ Foods",
        "model": "250g Reusable Jar",
        "category": "Dry Fruits & Snacks",
        "price_inr": 260,
        "discount_percent": 11.54,
        "discount_label": "Healthy Snack Jar",
        "stock_quantity": 115,
        "warranty": "6 Months Best Before",
        "specifications": {
            "Net Weight": "250g",
            "Packaging": "Airtight PET Jar",
        },
        "description": "Editable demo food product: Lightly roasted crunchy makhana for everyday tea-time snacking.",
        "highlights": ["250g Jar", "Roasted Snack"],
    },
    # --- Tea, Beverages & Honey (2) ---
    {
        "sku": "SDZ-TEA-001",
        "name": "SDZ Strong Assam CTC Leaf Tea 1 kg",
        "brand": "SDZ Foods",
        "model": "1 kg Aroma Pack",
        "category": "Tea, Beverages & Honey",
        "price_inr": 390,
        "discount_percent": 10.26,
        "discount_label": "1 kg Family Pack",
        "stock_quantity": 140,
        "warranty": "12 Months Best Before",
        "specifications": {
            "Net Weight": "1 kg",
            "Packaging": "Foil-Lined Pouch",
        },
        "description": "Editable demo food product: Rich, strong Assam CTC tea granules for flavorful morning chai.",
        "highlights": ["1 kg Pack", "Rich Color & Aroma"],
    },
    {
        "sku": "SDZ-HNY-001",
        "name": "SDZ Pure Forest Honey (Shahad) 500g",
        "brand": "SDZ Foods",
        "model": "500g Glass Bottle",
        "category": "Tea, Beverages & Honey",
        "price_inr": 295,
        "discount_percent": 8.47,
        "discount_label": "Glass Bottle Pack",
        "stock_quantity": 125,
        "warranty": "24 Months Best Before",
        "specifications": {
            "Net Weight": "500g",
            "Packaging": "Sealed Glass Bottle",
        },
        "description": "Editable demo food product: Hygienically bottled natural forest honey for daily household use.",
        "highlights": ["500g Glass Bottle", "Long Shelf Life"],
    },
    # --- Pickles, Papad & Instant Mixes (2) ---
    {
        "sku": "SDZ-PCK-001",
        "name": "SDZ Homemade Style Mango Pickle (Aam Achar) 500g",
        "brand": "SDZ Foods",
        "model": "500g Food-Grade Jar",
        "category": "Pickles, Papad & Instant Mixes",
        "price_inr": 170,
        "discount_percent": 8.82,
        "discount_label": "500g Jar",
        "stock_quantity": 160,
        "warranty": "18 Months Best Before",
        "specifications": {
            "Net Weight": "500g",
            "Packaging": "Leak-Proof Jar",
        },
        "description": "Editable demo food product: Traditional spiced mango pickle prepared with aromatic spices.",
        "highlights": ["500g Jar", "Traditional Recipe"],
    },
    {
        "sku": "SDZ-PPD-001",
        "name": "SDZ Punjabi Masala Urad Papad 400g",
        "brand": "SDZ Foods",
        "model": "400g Protective Box Pack",
        "category": "Pickles, Papad & Instant Mixes",
        "price_inr": 130,
        "discount_percent": 7.69,
        "discount_label": "400g Pack",
        "stock_quantity": 180,
        "warranty": "9 Months Best Before",
        "specifications": {
            "Net Weight": "400g",
            "Packaging": "Inner Sealed Film + Protective Sleeve",
        },
        "description": "Editable demo food product: Crisp spiced urad dal papad suitable for roasting or frying.",
        "highlights": ["400g Pack", "Crisp & Flavorful"],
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
            m in brands_low for m in ("havells", "polycab", "mobile apps", "whatsapp automation")
        ):
            existing_store.brands_dealt_in = settings.store_brands_dealt_in
        deliv_low = (existing_store.delivery_availability or "").lower()
        if not deliv_low.strip() or any(
            m in deliv_low for m in ("ncr/city", "kanpur", "android/ios mobile apps", "workflow automations")
        ):
            existing_store.delivery_availability = settings.store_delivery_availability
        pay_low = (existing_store.payment_options or "").lower()
        if not pay_low.strip() or any(
            m in pay_low for m in ("cheque / gst billing", "after requirement review")
        ):
            existing_store.payment_options = settings.store_payment_options
        info_low = (existing_store.business_info or "").lower()
        if not info_low.strip() or any(
            m in info_low for m in ("electrical goods supplier", "diffic digital", "deific digital")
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

    # 4. Seed editable SDZ Foods Products demo catalog
    existing_skus_res = await db.execute(select(Product.sku))
    existing_skus = set(existing_skus_res.scalars().all())

    for item in DEMO_FOOD_PRODUCTS:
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
                warranty=item.get("warranty", "12 Months Best Before"),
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
        "Seed verification complete: %d newly added, %d total active SDZ Foods Products items",
        created_products,
        total_products,
    )
    return {"created_products": created_products, "total_products": total_products}
