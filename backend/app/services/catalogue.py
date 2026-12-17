from decimal import Decimal
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import (
    get_settings,
    resolve_store_address,
    resolve_store_name,
)
from app.db.models import Product, StoreSetting

CATEGORY_SYNONYMS: dict[str, str] = {
    "android": "Mobile Applications",
    "ios": "Mobile Applications",
    "mobile app": "Mobile Applications",
    "mobile application": "Mobile Applications",
    "flutter": "Mobile Applications",
    "react native": "Mobile Applications",
    "app": "Mobile Applications",
    "web app": "Web Applications",
    "web application": "Web Applications",
    "website": "Web Applications",
    "portal": "Web Applications",
    "saas": "Web Applications",
    "ecommerce": "E-Commerce Platforms",
    "e-commerce": "E-Commerce Platforms",
    "online store": "E-Commerce Platforms",
    "shop": "E-Commerce Platforms",
    "crm": "Custom CRM & Dashboards",
    "dashboard": "Custom CRM & Dashboards",
    "admin panel": "Custom CRM & Dashboards",
    "erp": "Custom Software",
    "custom software": "Custom Software",
    "software": "Custom Software",
    "desktop": "Custom Software",
    "whatsapp": "WhatsApp Automation",
    "whatsapp automation": "WhatsApp Automation",
    "whatsapp bot": "WhatsApp Automation",
    "ai calling": "AI Calling & Voice Agents",
    "voice agent": "AI Calling & Voice Agents",
    "voice assistant": "AI Calling & Voice Agents",
    "calling agent": "AI Calling & Voice Agents",
    "chatbot": "AI Chatbots",
    "chatbots": "AI Chatbots",
    "bot": "AI Chatbots",
    "lead": "Lead & CRM Automation",
    "lead management": "Lead & CRM Automation",
    "crm integration": "Lead & CRM Automation",
    "follow up": "Lead & CRM Automation",
    "invoice": "Invoice & Workflow Automation",
    "billing": "Invoice & Workflow Automation",
    "workflow": "Invoice & Workflow Automation",
    "automation": "Invoice & Workflow Automation",
    "api": "Invoice & Workflow Automation",
}

STOPWORDS = {
    "ka",
    "ke",
    "ki",
    "ko",
    "mein",
    "me",
    "chahiye",
    "batao",
    "bataiye",
    "hai",
    "hain",
    "kya",
    "cost",
    "price",
    "pricing",
    "kitna",
    "kitne",
    "days",
    "timeline",
    "budget",
    "want",
    "need",
    "build",
    "make",
    "create",
    "business",
    "for",
    "with",
    "and",
    "or",
    "the",
    "in",
    "is",
    "on",
    "of",
    "please",
    "sir",
    "mam",
}


def format_inr(amount: Decimal | float | int) -> str:
    value = int(round(float(amount)))
    s = str(value)
    if len(s) <= 3:
        return f"₹{s}"
    last3 = s[-3:]
    rest = s[:-3]
    parts = []
    while len(rest) > 2:
        parts.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        parts.append(rest)
    return f"₹{','.join(reversed(parts))},{last3}"


def serialize_product(p: Product, include_pricing: bool = True) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": p.id,
        "sku": p.sku,
        "name": p.name,
        "brand": p.brand,
        "model": p.model,
        "category": p.category,
        "stock_quantity": p.stock_quantity,
        "in_stock": p.in_stock and p.stock_quantity > 0,
        "stock_status": "Available" if (p.in_stock and p.stock_quantity > 0) else "Unavailable",
        "specifications": p.specifications or {},
        "description": p.description,
        "warranty": p.warranty,
        "highlights": p.highlights or [],
        "is_demo_data": p.is_demo_data,
    }
    if include_pricing:
        mrp = float(p.price_inr)
        final_p = float(p.final_price_inr)
        savings = max(0.0, mrp - final_p)
        data.update(
            {
                "mrp_inr": round(mrp, 2),
                "discount_percent": float(p.discount_percent),
                "discount_label": p.discount_label,
                "selling_price_inr": round(final_p, 2),
                "selling_price_formatted": format_inr(final_p),
                "mrp_formatted": format_inr(mrp),
                "savings_formatted": format_inr(savings) if savings >= 1 else "₹0",
            }
        )
    else:
        data["pricing_policy"] = (
            "The exact pricing and delivery timeline can only be confirmed after understanding "
            "the customer's complete requirements."
        )
    return data


def _normalize_category(raw: str | None) -> str | None:
    if not raw:
        return None
    low = raw.strip().lower()
    if low in CATEGORY_SYNONYMS:
        return CATEGORY_SYNONYMS[low]
    for key in sorted(CATEGORY_SYNONYMS.keys(), key=len, reverse=True):
        if key in low:
            return CATEGORY_SYNONYMS[key]
    return raw.strip()


def _tokenize(text: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", text.lower())
    return [t for t in tokens if t not in STOPWORDS and len(t) >= 2]


def _score_product(
    p: Product,
    tokens: list[str],
    brand_filter: str | None,
    inferred_category: str | None,
) -> float:
    score = 0.0
    name_low = p.name.lower()
    brand_low = p.brand.lower()
    model_low = p.model.lower()
    cat_low = p.category.lower()
    specs_text = " ".join(f"{k} {v}" for k, v in (p.specifications or {}).items()).lower()
    highlights_text = " ".join(p.highlights or []).lower()
    desc_low = (p.description or "").lower()
    sku_low = p.sku.lower()

    if inferred_category and cat_low == inferred_category.lower():
        score += 4.0
    if brand_filter and brand_filter.lower() in brand_low:
        score += 4.0

    for tok in tokens:
        if tok in sku_low:
            score += 6.0
        if tok in brand_low:
            score += 4.0
        if tok in name_low:
            score += 3.5
        if tok in model_low:
            score += 3.0
        if tok in cat_low:
            score += 2.5
        if tok in specs_text:
            score += 2.5
        if tok in highlights_text:
            score += 1.5
        if tok in desc_low:
            score += 1.0
    return score


async def search_products_db(
    db: AsyncSession,
    query: str | None = None,
    category: str | None = None,
    brand: str | None = None,
    max_budget_inr: float | None = None,
    min_budget_inr: float | None = None,
    in_stock_only: bool = False,
    limit: int = 8,
    include_pricing: bool = True,
) -> list[dict[str, Any]]:
    stmt = select(Product).where(Product.is_active.is_(True))
    if in_stock_only:
        stmt = stmt.where(Product.in_stock.is_(True), Product.stock_quantity > 0)
    if max_budget_inr is not None:
        stmt = stmt.where(Product.final_price_inr <= Decimal(str(max_budget_inr)))
    if min_budget_inr is not None:
        stmt = stmt.where(Product.final_price_inr >= Decimal(str(min_budget_inr)))

    res = await db.execute(stmt)
    products = list(res.scalars().all())

    norm_cat = _normalize_category(category)
    inferred_cat = norm_cat or _normalize_category(query)
    tokens = _tokenize(query or "")

    synonym_words = {
        w
        for phrase in CATEGORY_SYNONYMS
        for w in _tokenize(phrase)
    }

    matched_items: list[tuple[float, Product]] = []
    for p in products:
        if norm_cat and p.category.lower() != norm_cat.lower():
            if not query:
                continue
        if brand and brand.strip().lower() not in p.brand.lower():
            continue

        if tokens or inferred_cat or brand:
            s = _score_product(p, tokens, brand, inferred_cat)
            non_cat_tokens = [t for t in tokens if t not in synonym_words]
            if non_cat_tokens:
                combined = (
                    f"{p.sku} {p.name} {p.brand} {p.model} {p.category} "
                    f"{' '.join(f'{k} {v}' for k, v in (p.specifications or {}).items())} "
                    f"{p.description}"
                ).lower()
                if not any(t in combined for t in non_cat_tokens):
                    continue
            elif inferred_cat and p.category.lower() != inferred_cat.lower():
                continue
            matched_items.append((s, p))
        else:
            matched_items.append((1.0 if p.in_stock else 0.5, p))

    matched_items.sort(
        key=lambda item: (
            round(item[0], 2),
            1 if (item[1].in_stock and item[1].stock_quantity > 0) else 0,
            -float(item[1].final_price_inr),
        ),
        reverse=True,
    )
    return [serialize_product(p, include_pricing=include_pricing) for _, p in matched_items[:limit]]


async def find_single_product(db: AsyncSession, identifier: str | int) -> Product | None:
    if isinstance(identifier, int) or (isinstance(identifier, str) and identifier.isdigit()):
        prod = await db.get(Product, int(identifier))
        if prod and prod.is_active:
            return prod

    ident_str = str(identifier).strip()
    if not ident_str:
        return None
    sku_res = await db.execute(
        select(Product).where(Product.sku.ilike(ident_str), Product.is_active.is_(True))
    )
    exact_sku = sku_res.scalar_one_or_none()
    if exact_sku:
        return exact_sku

    exact_name_res = await db.execute(
        select(Product).where(Product.name.ilike(f"%{ident_str}%"), Product.is_active.is_(True))
    )
    candidates = list(exact_name_res.scalars().all())
    if candidates:
        return candidates[0]

    scored = await search_products_db(db, query=ident_str, limit=1)
    if scored:
        return await db.get(Product, scored[0]["id"])
    return None


async def get_store_info_dict(db: AsyncSession) -> dict[str, Any]:
    settings = get_settings()
    setting = await db.get(StoreSetting, 1)

    cat_res = await db.execute(
        select(Product.category).where(Product.is_active.is_(True)).distinct()
    )
    categories = sorted({c for c in cat_res.scalars().all() if c})

    brand_res = await db.execute(
        select(Product.brand).where(Product.is_active.is_(True)).distinct()
    )
    db_tracks = sorted({b for b in brand_res.scalars().all() if b})

    whatsapp_api_ready = bool(
        settings.whatsapp_access_token
        and settings.whatsapp_phone_number_id
        and (setting.whatsapp_enabled if setting else True)
    )

    if setting is None:
        return {
            "company_name": settings.store_name,
            "store_name": settings.store_name,
            "address": settings.store_address,
            "opening_hours": settings.store_opening_hours,
            "contact_number": settings.store_contact_number or settings.plivo_phone_number or settings.owner_phone_number or "Not configured",
            "official_whatsapp_number": settings.store_whatsapp_number or settings.owner_phone_number or "Not configured",
            "support_email": settings.store_support_email or "Not configured",
            "available_categories": categories,
            "brands_dealt_in": settings.store_brands_dealt_in or ", ".join(db_tracks),
            "core_offerings": settings.store_brands_dealt_in or ", ".join(db_tracks),
            "delivery_availability": settings.store_delivery_availability,
            "payment_options": settings.store_payment_options,
            "business_info": settings.store_business_info,
            "manager_available": False,
            "whatsapp_integration_configured": whatsapp_api_ready,
            "pricing_policy": (
                "The exact pricing and delivery timeline can only be confirmed after "
                "understanding complete requirements."
            ),
        }

    configured_offerings = (setting.brands_dealt_in or "").strip()
    offerings_summary = configured_offerings if configured_offerings else ", ".join(db_tracks)
    contact_num = (
        (setting.contact_number or "").strip()
        or settings.store_contact_number
        or settings.plivo_phone_number
        or (setting.owner_phone or "").strip()
        or settings.owner_phone_number
    )
    wa_num = (
        (setting.official_whatsapp_number or "").strip()
        or settings.store_whatsapp_number
        or (setting.owner_phone or "").strip()
        or settings.owner_phone_number
        or contact_num
    )
    company_name = resolve_store_name(setting.store_name, settings.store_name)
    address = resolve_store_address(setting.address, settings.store_address)

    return {
        "company_name": company_name,
        "store_name": company_name,
        "address": address,
        "opening_hours": setting.opening_hours or settings.store_opening_hours,
        "contact_number": contact_num or "Not configured",
        "official_whatsapp_number": wa_num or "Not configured",
        "support_email": setting.support_email or settings.store_support_email or "Not configured",
        "available_categories": categories,
        "brands_dealt_in": offerings_summary or "Applications & Business Automation",
        "core_offerings": offerings_summary or "Applications & Business Automation",
        "delivery_availability": (setting.delivery_availability or "").strip() or settings.store_delivery_availability,
        "payment_options": (setting.payment_options or "").strip() or settings.store_payment_options,
        "business_info": (setting.business_info or "").strip() or settings.store_business_info,
        "manager_name": setting.manager_name,
        "manager_available": bool(setting.manager_available and bool(setting.manager_phone)),
        "whatsapp_integration_configured": whatsapp_api_ready,
        "pricing_policy": (
            "The exact pricing and delivery timeline can only be confirmed after "
            "understanding complete requirements."
        ),
    }
