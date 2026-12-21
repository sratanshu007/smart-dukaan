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
    "milk rusk": "Milk & Premium Rusks",
    "mawa rusk": "Milk & Premium Rusks",
    "mawa": "Milk & Premium Rusks",
    "suji rusk": "Milk & Premium Rusks",
    "sooji rusk": "Milk & Premium Rusks",
    "suji": "Milk & Premium Rusks",
    "sooji": "Milk & Premium Rusks",
    "dry fruits rusk": "Milk & Premium Rusks",
    "dry fruit rusk": "Milk & Premium Rusks",
    "70gm": "Value & Special Rusks",
    "gattu": "Value & Special Rusks",
    "custom rusk": "Value & Special Rusks",
    "nan khatai": "Biscuits, Nan Khatai & Khari",
    "nankhatai": "Biscuits, Nan Khatai & Khari",
    "khatai": "Biscuits, Nan Khatai & Khari",
    "biscuit": "Biscuits, Nan Khatai & Khari",
    "biscuits": "Biscuits, Nan Khatai & Khari",
    "dry fruits biscuits": "Biscuits, Nan Khatai & Khari",
    "jeera": "Biscuits, Nan Khatai & Khari",
    "khari": "Biscuits, Nan Khatai & Khari",
}

STOPWORDS = {
    "ka",
    "ke",
    "ki",
    "ko",
    "mein",
    "me",
    "wala",
    "wali",
    "chahiye",
    "batao",
    "bataiye",
    "hai",
    "hain",
    "kya",
    "price",
    "rate",
    "kitne",
    "kitna",
    "milega",
    "milegi",
    "available",
    "achha",
    "best",
    "good",
    "ji",
    "sir",
    "mam",
    "please",
    "pack",
    "packet",
    "packets",
    "pouch",
    "bottle",
    "jar",
    "order",
    "for",
    "with",
    "and",
    "or",
    "the",
    "in",
    "is",
    "on",
    "of",
    "kg",
    "gm",
    "gms",
    "gram",
    "grams",
    "cb",
    "carton",
    "cartons",
    "pkt",
    "box",
    "boxes",
    "piece",
    "pieces",
    "pcs",
    "sdz",
    "bakery",
    "fresh",
    "rusk",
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
    in_stock_now = bool(p.in_stock and p.stock_quantity > 0)
    data: dict[str, Any] = {
        "id": p.id,
        "sku": p.sku,
        "name": p.name,
        "brand": p.brand,
        "pack_size_and_packaging": p.model,
        "model": p.model,
        "category": p.category,
        "stock_quantity": p.stock_quantity,
        "in_stock": in_stock_now,
        "stock_status": (
            f"Available ({p.stock_quantity} packs in catalog)"
            if in_stock_now
            else "Currently Out of Stock (Confirm availability with team)"
        ),
        "specifications": p.specifications or {},
        "description": p.description,
        "shelf_life": p.warranty,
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
                "approved_price_inr": round(final_p, 2),
                "selling_price_formatted": format_inr(final_p),
                "mrp_formatted": format_inr(mrp),
                "savings_formatted": format_inr(savings) if savings >= 1 else "₹0",
            }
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


def _normalize_weights(text: str) -> str:
    low = (text or "").lower().replace("sooji", "suji").replace("nankhatai", "nan khatai")
    return re.sub(
        r"\b(\d+(?:\.\d+)?)\s*(?:gm|gms|g|gram|grams)\b",
        r"\1gm",
        low,
    )


def _singularize_token(tok: str) -> str:
    if len(tok) > 4 and tok.endswith("s") and not tok.endswith(("ss", "gm")):
        return tok[:-1]
    return tok


def _tokenize(text: str, include_generic_product_words: bool = False) -> list[str]:
    norm = _normalize_weights(text)
    tokens = re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", norm)
    extra_keep = {"rusk", "biscuit", "biscuits", "khari", "nankhatai"} if include_generic_product_words else set()
    out: list[str] = []
    for t in tokens:
        if t in STOPWORDS and t not in extra_keep:
            continue
        if len(t) >= 2:
            out.append(_singularize_token(t))
    return out


def is_milk_rusk_ambiguous(query: str | None) -> bool:
    """Enforce rule: Milk Rusk comes in 300gm (₹775) and 275gm (₹695) — always confirm size."""
    norm = _normalize_weights(query or "")
    return "milk" in norm and "300gm" not in norm and "275gm" not in norm and "300" not in norm and "275" not in norm


async def build_prompt_product_list_text(
    db: AsyncSession, store: StoreSetting | None = None
) -> str:
    """
    Return the live dashboard custom_catalogue_text if set (so prompt-style catalogue edits
    take effect immediately on every call), otherwise format the structured products table.
    """
    if store is None:
        store = await db.get(StoreSetting, 1)
    custom_cat = (
        store.custom_catalogue_text.strip()
        if store and getattr(store, "custom_catalogue_text", None) and store.custom_catalogue_text.strip()
        else ""
    )
    if custom_cat:
        return custom_cat

    res = await db.execute(
        select(Product)
        .where(Product.is_active.is_(True))
        .order_by(Product.sku.asc())
    )
    products = list(res.scalars().all())
    if not products:
        return "No active products configured."
    lines: list[str] = []
    for idx, p in enumerate(products, start=1):
        rate = format_inr(p.final_price_inr)
        lines.append(f"{idx}. {p.name} – {p.model} – {rate}")
    return "\n".join(lines)


def extract_catalogue_item_names(catalogue_text: str) -> list[str]:
    """Extract clean item names from a prompt-style numbered/bulleted catalogue for ASR hints."""
    names: list[str] = []
    for raw_line in (catalogue_text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("प्रोडक्ट", "नियम", "Rule", "Note", "#")):
            continue
        cleaned = re.sub(r"^\d+[\.\)]\s*|^[-*•]\s*", "", line)
        part = re.split(r"\s*[–—-]\s*|\s*₹", cleaned, maxsplit=1)[0].strip()
        if 2 <= len(part) <= 60:
            names.append(part)
    return names[:15]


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
    q_low = (query or "").strip().lower()
    for p in products:
        if norm_cat and p.category.lower() != norm_cat.lower():
            if not query:
                continue
        if brand and brand.strip().lower() not in p.brand.lower():
            continue

        if q_low in {"rusk", "rusks"} and not norm_cat:
            if "rusk" in p.name.lower():
                matched_items.append((3.5, p))
            continue

        if tokens or inferred_cat or brand:
            s = _score_product(p, tokens, brand, inferred_cat)
            non_cat_tokens = [t for t in tokens if t not in synonym_words]
            if non_cat_tokens:
                # Never match category descriptor words (e.g. 'Special' from 'Value & Special Rusks')
                combined_tokens = set(_tokenize(
                    f"{p.sku} {p.name} {p.model} "
                    f"{' '.join(f'{k} {v}' for k, v in (p.specifications or {}).items())} "
                    f"{p.description}",
                    include_generic_product_words=True,
                ))
                combined_raw = _normalize_weights(
                    f"{p.sku} {p.name} {p.model} {p.description}"
                )
                if not any((t in combined_tokens or t in combined_raw) for t in non_cat_tokens):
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
    if is_milk_rusk_ambiguous(ident_str):
        return None
    norm_ident = _normalize_weights(ident_str)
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
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        for c in candidates:
            if _normalize_weights(c.name) == norm_ident:
                return c

    scored = await search_products_db(db, query=ident_str, limit=3)
    if scored:
        q_tokens = _tokenize(ident_str, include_generic_product_words=True)
        weight_tokens = re.findall(r"\b\d+(?:\.\d+)?gm\b", norm_ident)
        for cand in scored:
            prod = await db.get(Product, cand["id"])
            if prod is None:
                continue
            name_model_norm = _normalize_weights(f"{prod.sku} {prod.name} {prod.model}")
            name_model_tokens = set(_tokenize(name_model_norm, include_generic_product_words=True))
            if any(wt not in name_model_norm for wt in weight_tokens):
                continue
            if q_tokens and all(
                (t in name_model_tokens or t in name_model_norm) for t in q_tokens
            ):
                return prod
    return None


async def get_store_info_dict(db: AsyncSession) -> dict[str, Any]:
    settings = get_settings()
    setting = await db.get(StoreSetting, 1)

    cat_res = await db.execute(
        select(Product.category).where(Product.is_active.is_(True)).distinct()
    )
    categories = sorted({c for c in cat_res.scalars().all() if c})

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
            "brands_dealt_in": settings.store_brands_dealt_in,
            "delivery_availability": settings.store_delivery_availability,
            "payment_options": settings.store_payment_options,
            "business_info": settings.store_business_info,
            "manager_available": True,
            "whatsapp_integration_configured": whatsapp_api_ready,
            "pricing_policy": "Explain pricing strictly from approved catalog prices; wholesale discounts require sales team confirmation.",
        }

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
        "brands_dealt_in": (setting.brands_dealt_in or "").strip() or settings.store_brands_dealt_in,
        "delivery_availability": (setting.delivery_availability or "").strip() or settings.store_delivery_availability,
        "payment_options": (setting.payment_options or "").strip() or settings.store_payment_options,
        "business_info": (setting.business_info or "").strip() or settings.store_business_info,
        "manager_name": setting.manager_name,
        "manager_available": bool(setting.manager_available and bool(setting.manager_phone)),
        "whatsapp_integration_configured": whatsapp_api_ready,
        "pricing_policy": "Explain pricing strictly from approved catalog prices; wholesale discounts require sales team confirmation.",
    }
