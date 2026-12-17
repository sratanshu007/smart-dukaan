from decimal import Decimal
import logging

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import (
    get_settings,
    resolve_greeting_branding,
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

EXACT_AI_GREETING = (
    "Namaste! [SHOP NAME] mein aapka swagat hai. "
    "Main shop ki AI assistant bol rahi hoon. "
    "Bataiye, main aapki kya help kar sakti hoon?"
)

DEFAULT_RECORDING_NOTICE = (
    "Quality aur training ke liye yeh AI call record aur transcribe ho sakti hai."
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
)


def _final_price(price: float, discount_pct: float) -> Decimal:
    p = Decimal(str(price))
    d = Decimal(str(discount_pct))
    return (p * (Decimal("100") - d) / Decimal("100")).quantize(Decimal("0.01"))


DEMO_PRODUCTS: list[dict] = [
    # --- LED Panel Lights (6) ---
    {
        "sku": "SD-LED-001",
        "name": "Philips FullGlow 18W Round LED Panel Light (6500K)",
        "brand": "Philips",
        "model": "FullGlow 18W Round CDL",
        "category": "LED Panel Lights",
        "price_inr": 650,
        "discount_percent": 15.38,
        "discount_label": "Bulk Contractor Slab Available",
        "stock_quantity": 180,
        "specifications": {
            "wattage": "18W",
            "shape": "Round Recessed",
            "color_temperature": "6500K Cool Day Light",
            "cutout_size": "200 mm",
            "lumens": "1800 lm",
            "voltage": "160-360V Surge Protection",
        },
        "description": "Slim recessed 18W Philips LED ceiling panel light with wide beam angle and EyeComfort diffuser for homes and offices.",
        "warranty": "2 Years Philips India Manufacturer Warranty",
        "highlights": ["18W", "6500K Cool Daylight", "EyeComfort", "Bulk Stock Ready"],
    },
    {
        "sku": "SD-LED-002",
        "name": "Philips Astra Sleek 18W Square LED Panel Light (4000K)",
        "brand": "Philips",
        "model": "Astra Sleek 18W SQ NW",
        "category": "LED Panel Lights",
        "price_inr": 690,
        "discount_percent": 14.49,
        "discount_label": "Project Rate on Quote",
        "stock_quantity": 120,
        "specifications": {
            "wattage": "18W",
            "shape": "Square Recessed",
            "color_temperature": "4000K Neutral White",
            "cutout_size": "205 x 205 mm",
            "lumens": "1800 lm",
        },
        "description": "Neutral white 18W square LED panel light ideal for false ceilings in showrooms, clinics, and offices.",
        "warranty": "2 Years Philips India Warranty",
        "highlights": ["18W Square", "4000K Neutral White", "Ultra Slim"],
    },
    {
        "sku": "SD-LED-003",
        "name": "Havells Trim LED 18W Round Panel Light (6500K)",
        "brand": "Havells",
        "model": "Trim LED 18W Rnd CDL",
        "category": "LED Panel Lights",
        "price_inr": 640,
        "discount_percent": 15.63,
        "discount_label": "Quotation Based Bulk Offer",
        "stock_quantity": 160,
        "specifications": {
            "wattage": "18W",
            "shape": "Round Recessed",
            "color_temperature": "6500K Cool Day Light",
            "cutout_size": "195 mm",
            "surge_protection": "2.5 kV In-built",
        },
        "description": "High-efficiency Havells 18W recessed LED panel light with aluminum heat sink and glare-free light output.",
        "warranty": "2 Years Havells India Warranty",
        "highlights": ["18W", "2.5 kV Surge Protection", "Aluminum Body"],
    },
    {
        "sku": "SD-LED-004",
        "name": "Havells Endura 15W Surface Mounted LED Panel Light",
        "brand": "Havells",
        "model": "Endura Surface 15W",
        "category": "LED Panel Lights",
        "price_inr": 720,
        "discount_percent": 12.50,
        "discount_label": "Project Rate Available",
        "stock_quantity": 95,
        "specifications": {
            "wattage": "15W",
            "mounting": "Surface Mounted (No False Ceiling Needed)",
            "color_temperature": "6500K / 3000K Options",
            "lumens": "1500 lm",
        },
        "description": "Surface-mounted 15W LED panel designed for concrete roofs without POP or false ceiling cutouts.",
        "warranty": "2 Years Havells India Warranty",
        "highlights": ["Surface Mount", "15W", "Direct Concrete Ceiling Fit"],
    },
    {
        "sku": "SD-LED-005",
        "name": "Crompton Star Slim 12W Round LED Panel Light",
        "brand": "Crompton",
        "model": "Star Slim 12W CDL",
        "category": "LED Panel Lights",
        "price_inr": 450,
        "discount_percent": 11.11,
        "discount_label": "Dealer Discount on Quote",
        "stock_quantity": 210,
        "specifications": {
            "wattage": "12W",
            "shape": "Round Recessed",
            "color_temperature": "6500K Cool Day Light",
            "cutout_size": "155 mm",
        },
        "description": "Compact 12W LED panel light suitable for bedrooms, corridors, and balconies.",
        "warranty": "2 Years Crompton Warranty",
        "highlights": ["12W", "Compact Cutout", "High Lumen Efficacy"],
    },
    {
        "sku": "SD-LED-006",
        "name": "Syska 2x2 ft 36W Commercial LED Ceiling Panel",
        "brand": "Syska",
        "model": "SSK-PAN-36W-2X2",
        "category": "LED Panel Lights",
        "price_inr": 1950,
        "discount_percent": 15.38,
        "discount_label": "Commercial Project Pricing",
        "stock_quantity": 65,
        "specifications": {
            "wattage": "36W",
            "size": "2x2 Feet (595 x 595 mm)",
            "color_temperature": "6500K Cool Day Light",
            "lumens": "3600 lm",
        },
        "description": "Commercial 2x2 grid ceiling 36W LED panel light for corporate offices, hospitals, and retail stores.",
        "warranty": "2 Years Syska India Warranty",
        "highlights": ["2x2 ft Grid", "36W Commercial", "Anti-Glare"],
    },
    # --- LED Bulbs & Battens (5) ---
    {
        "sku": "SD-BLB-001",
        "name": "Philips Stellar Bright 9W B22 LED Bulb (Pack of 10)",
        "brand": "Philips",
        "model": "9W B22 CDL",
        "category": "LED Bulbs & Battens",
        "price_inr": 1100,
        "discount_percent": 13.64,
        "discount_label": "Box Rate on Quotation",
        "stock_quantity": 140,
        "specifications": {
            "wattage": "9W",
            "base": "B22 Bayonet Cap",
            "color_temperature": "6500K Cool Day Light",
            "pack_size": "10 Bulbs",
        },
        "description": "Standard 9W B22 LED bulbs with up to 900 lumens output and long operational life.",
        "warranty": "1 Year Philips India Warranty",
        "highlights": ["9W B22", "10-Piece Box", "EyeComfort"],
    },
    {
        "sku": "SD-BLB-002",
        "name": "Philips 20W 4-Foot LED Batten Tube Light",
        "brand": "Philips",
        "model": "BN021C 20W 4ft",
        "category": "LED Bulbs & Battens",
        "price_inr": 380,
        "discount_percent": 13.16,
        "discount_label": "Carton Quote Available",
        "stock_quantity": 250,
        "specifications": {
            "wattage": "20W",
            "length": "4 Feet (1200 mm)",
            "color_temperature": "6500K Cool Day Light",
            "lumens": "2000 lm",
        },
        "description": "Sleek integrated 20W 4ft polycarbonate LED tube batten for residential and shop lighting.",
        "warranty": "1 Year Philips Warranty",
        "highlights": ["20W 4ft", "2000 Lumens", "Easy Clamp Mount"],
    },
    {
        "sku": "SD-BLB-003",
        "name": "Havells 22W Neo Line LED Batten (4 Feet)",
        "brand": "Havells",
        "model": "Neo Line 22W",
        "category": "LED Bulbs & Battens",
        "price_inr": 410,
        "discount_percent": 12.20,
        "discount_label": "Bulk Rate Available",
        "stock_quantity": 180,
        "specifications": {
            "wattage": "22W",
            "length": "4 Feet",
            "color_temperature": "6500K",
            "surge_protection": "4 kV",
        },
        "description": "High-brightness 22W LED batten with 4kV surge protection for voltage-fluctuation areas.",
        "warranty": "2 Years Havells Warranty",
        "highlights": ["22W High Output", "4 kV Surge Guard", "4ft"],
    },
    {
        "sku": "SD-BLB-004",
        "name": "Crompton 9W Inverter Rechargeable Emergency LED Bulb",
        "brand": "Crompton",
        "model": "Emergency 9W B22",
        "category": "LED Bulbs & Battens",
        "price_inr": 399,
        "discount_percent": 12.53,
        "discount_label": "Box Pricing Available",
        "stock_quantity": 110,
        "specifications": {
            "wattage": "9W",
            "battery": "2200 mAh Li-ion",
            "backup": "Up to 4 Hours",
            "base": "B22",
        },
        "description": "Auto-charging emergency LED bulb that stays lit up to 4 hours during power cuts.",
        "warranty": "1 Year Crompton Warranty",
        "highlights": ["4-Hr Power Backup", "Auto Charging", "9W B22"],
    },
    {
        "sku": "SD-BLB-005",
        "name": "Syska 50W IP66 Outdoor LED Flood Light",
        "brand": "Syska",
        "model": "SSK-FL-50W",
        "category": "LED Bulbs & Battens",
        "price_inr": 1850,
        "discount_percent": 13.51,
        "discount_label": "Project Quotation Rate",
        "stock_quantity": 45,
        "specifications": {
            "wattage": "50W",
            "ip_rating": "IP66 Waterproof & Dustproof",
            "body": "Die-Cast Aluminum",
            "color_temperature": "6500K",
        },
        "description": "Heavy-duty 50W waterproof LED floodlight for parking areas, godowns, signboards, and exteriors.",
        "warranty": "2 Years Syska Warranty",
        "highlights": ["50W Outdoor", "IP66 Waterproof", "Die-Cast Body"],
    },
    # --- Ceiling & Exhaust Fans (6) ---
    {
        "sku": "SD-FAN-001",
        "name": "Crompton Energion HS 1200mm BLDC Ceiling Fan",
        "brand": "Crompton",
        "model": "Energion HS 1200mm",
        "category": "Ceiling & Exhaust Fans",
        "price_inr": 3499,
        "discount_percent": 11.40,
        "discount_label": "Bulk Fan Quote Available",
        "stock_quantity": 75,
        "specifications": {
            "sweep": "1200 mm (48 inch)",
            "power": "35W Energy Saving BLDC (5-Star)",
            "air_delivery": "220 CMM",
            "remote": "Point-Anywhere RF Remote",
        },
        "description": "5-star rated 1200mm BLDC ceiling fan consuming only 35W and running 2x longer on home inverter.",
        "warranty": "5 Years Crompton Warranty",
        "highlights": ["5-Star BLDC", "1200mm Sweep", "RF Remote", "35W"],
    },
    {
        "sku": "SD-FAN-002",
        "name": "Havells Stealth Air 1200mm Premium Ceiling Fan",
        "brand": "Havells",
        "model": "Stealth Air 1200mm",
        "category": "Ceiling & Exhaust Fans",
        "price_inr": 4990,
        "discount_percent": 12.02,
        "discount_label": "Project & Bulk Pricing",
        "stock_quantity": 48,
        "specifications": {
            "sweep": "1200 mm",
            "blades": "Aerodynamic Silent ABS/Al",
            "air_delivery": "280 CMM",
            "motor": "100% Copper Winding",
        },
        "description": "Low-noise premium ceiling fan with high air delivery and dust-resistant metallic finish.",
        "warranty": "2 Years Havells Warranty",
        "highlights": ["Silent Operation", "1200mm", "Copper Motor"],
    },
    {
        "sku": "SD-FAN-003",
        "name": "Orient Electric Wendy 1200mm High-Speed Ceiling Fan",
        "brand": "Orient Electric",
        "model": "Wendy 1200mm",
        "category": "Ceiling & Exhaust Fans",
        "price_inr": 2590,
        "discount_percent": 11.20,
        "discount_label": "Contractor Slab Pricing",
        "stock_quantity": 90,
        "specifications": {
            "sweep": "1200 mm",
            "speed": "380 RPM",
            "air_delivery": "230 CMM",
            "motor": "Double Ball Bearing",
        },
        "description": "Reliable high-speed decorative 1200mm ceiling fan for residential flats and offices.",
        "warranty": "2 Years Orient Electric Warranty",
        "highlights": ["380 RPM", "1200mm", "Double Ball Bearing"],
    },
    {
        "sku": "SD-FAN-004",
        "name": "Atomberg Renesa 1200mm BLDC Smart Ceiling Fan",
        "brand": "Atomberg",
        "model": "Renesa 1200mm",
        "category": "Ceiling & Exhaust Fans",
        "price_inr": 3899,
        "discount_percent": 10.23,
        "discount_label": "Bulk Order Quote",
        "stock_quantity": 64,
        "specifications": {
            "sweep": "1200 mm",
            "power": "28W BLDC Motor",
            "speed": "360 RPM",
            "remote": "IR Remote with Boost & Sleep Mode",
        },
        "description": "Super-efficient 28W BLDC ceiling fan with LED speed indicator and inverter stability.",
        "warranty": "3 Years Atomberg Warranty",
        "highlights": ["28W BLDC", "5-Star Rated", "Remote Control"],
    },
    {
        "sku": "SD-FAN-005",
        "name": "Havells Ventilair DX 200mm Exhaust Fan",
        "brand": "Havells",
        "model": "Ventilair DX 200mm",
        "category": "Ceiling & Exhaust Fans",
        "price_inr": 1590,
        "discount_percent": 11.95,
        "discount_label": "Bulk Quote Available",
        "stock_quantity": 55,
        "specifications": {
            "sweep": "200 mm (8 inch)",
            "type": "Kitchen & Bathroom Exhaust",
            "speed": "1350 RPM",
            "louvers": "Automatic Back Shutter",
        },
        "description": "Quiet 200mm exhaust fan with automatic back louvers to prevent dust and insects.",
        "warranty": "2 Years Havells Warranty",
        "highlights": ["200mm Sweep", "Auto Shutter", "Low Noise"],
    },
    {
        "sku": "SD-FAN-006",
        "name": "Crompton Flux Air Heavy-Duty 300mm Metal Exhaust Fan",
        "brand": "Crompton",
        "model": "Flux Air 300mm",
        "category": "Ceiling & Exhaust Fans",
        "price_inr": 2650,
        "discount_percent": 11.32,
        "discount_label": "Commercial Quote",
        "stock_quantity": 36,
        "specifications": {
            "sweep": "300 mm (12 inch)",
            "body": "Powder-Coated Metal Frame & Blades",
            "speed": "1400 RPM",
        },
        "description": "Heavy-duty metal exhaust fan for commercial kitchens, factories, workshops, and basements.",
        "warranty": "2 Years Crompton Warranty",
        "highlights": ["300mm Metal", "Commercial Grade", "1400 RPM"],
    },
    # --- Wires & Cables (6) ---
    {
        "sku": "SD-WIR-001",
        "name": "Polycab FR-LSH 1.5 sq mm Single Core Copper Wire (90m)",
        "brand": "Polycab",
        "model": "FR-LSH 1.5 sq mm 90m",
        "category": "Wires & Cables",
        "price_inr": 1980,
        "discount_percent": 14.14,
        "discount_label": "Coil & Master Carton Rates",
        "stock_quantity": 240,
        "specifications": {
            "size": "1.5 sq mm",
            "length": "90 Meters Coil",
            "conductor": "99.97% Pure Electrolytic Copper",
            "insulation": "FR-LSH Flame Retardant Low Smoke",
            "voltage_grade": "1100V",
        },
        "description": "IS:694 certified 1.5 sq mm Polycab copper wire coil for room lighting, fan points, and 6A sockets.",
        "warranty": "ISI Marked Genuine Brand Supply",
        "highlights": ["1.5 sq mm", "90m Coil", "FR-LSH Copper"],
    },
    {
        "sku": "SD-WIR-002",
        "name": "Polycab FR-LSH 2.5 sq mm Single Core Copper Wire (90m)",
        "brand": "Polycab",
        "model": "FR-LSH 2.5 sq mm 90m",
        "category": "Wires & Cables",
        "price_inr": 3180,
        "discount_percent": 15.09,
        "discount_label": "Project Coil Discount",
        "stock_quantity": 200,
        "specifications": {
            "size": "2.5 sq mm",
            "length": "90 Meters Coil",
            "conductor": "Electrolytic Annealed Copper",
            "insulation": "FR-LSH",
            "voltage_grade": "1100V",
        },
        "description": "Heavy-duty 2.5 sq mm Polycab copper wire coil for 16A power sockets, geysers, and room mains.",
        "warranty": "ISI Marked Genuine Brand Supply",
        "highlights": ["2.5 sq mm", "90m Coil", "16A Power Circuits"],
    },
    {
        "sku": "SD-WIR-003",
        "name": "Havells Life Line Plus S3 4.0 sq mm HRFR Wire (90m)",
        "brand": "Havells",
        "model": "Life Line Plus 4.0 sq mm",
        "category": "Wires & Cables",
        "price_inr": 4850,
        "discount_percent": 13.40,
        "discount_label": "Contractor Quote Available",
        "stock_quantity": 115,
        "specifications": {
            "size": "4.0 sq mm",
            "length": "90 Meters Coil",
            "insulation": "HRFR (Heat Resistant Flame Retardant)",
            "voltage_grade": "1100V",
        },
        "description": "4.0 sq mm Havells HRFR copper wire suitable for split ACs, induction cooktops, and sub-main lines.",
        "warranty": "IS:694 Certified",
        "highlights": ["4.0 sq mm", "AC & Sub-Main Wiring", "HRFR"],
    },
    {
        "sku": "SD-WIR-004",
        "name": "Finolex 1.0 sq mm FR PVC Insulated Copper Wire (90m)",
        "brand": "Finolex",
        "model": "FR 1.0 sq mm 90m",
        "category": "Wires & Cables",
        "price_inr": 1390,
        "discount_percent": 13.67,
        "discount_label": "Bundle Pricing on Quote",
        "stock_quantity": 260,
        "specifications": {
            "size": "1.0 sq mm",
            "length": "90 Meters Coil",
            "insulation": "Flame Retardant PVC",
            "colors": "Red, Yellow, Blue, Black, Green",
        },
        "description": "1.0 sq mm Finolex copper house wire ideal for LED lighting points, bell circuits, and earthing.",
        "warranty": "IS:694 Certified",
        "highlights": ["1.0 sq mm", "90m Coil", "All Colors"],
    },
    {
        "sku": "SD-WIR-005",
        "name": "Havells 6.0 sq mm Single Core Copper Wire (90m)",
        "brand": "Havells",
        "model": "Life Line 6.0 sq mm",
        "category": "Wires & Cables",
        "price_inr": 7250,
        "discount_percent": 13.10,
        "discount_label": "Bulk Wire Quote",
        "stock_quantity": 65,
        "specifications": {
            "size": "6.0 sq mm",
            "length": "90 Meters Coil",
            "application": "Main Meter to DB Box Supply",
        },
        "description": "6.0 sq mm thick copper mains wire for meter-to-distribution-board heavy load connections.",
        "warranty": "IS:694 Certified",
        "highlights": ["6.0 sq mm", "Main Supply", "1100V"],
    },
    {
        "sku": "SD-WIR-006",
        "name": "Polycab 4 Core 10 sq mm Aluminum Armoured Cable (per 100m)",
        "brand": "Polycab",
        "model": "4C 10 sq mm XLPE Armoured",
        "category": "Wires & Cables",
        "price_inr": 19500,
        "discount_percent": 12.82,
        "discount_label": "Custom Drum / Cut Length Quote",
        "stock_quantity": 24,
        "specifications": {
            "cores": "4 Core",
            "size": "10 sq mm",
            "conductor": "Aluminum",
            "armouring": "Galvanized Steel Strip Armoured XLPE",
        },
        "description": "Underground and outdoor 4-core armoured XLPE cable for 3-phase feeder lines and commercial panels.",
        "warranty": "IS:7098 Certified",
        "highlights": ["4 Core 10 sq mm", "XLPE Armoured", "3-Phase Feeder"],
    },
    # --- MCB & Distribution Boards (6) ---
    {
        "sku": "SD-MCB-001",
        "name": "Havells Euro-II 16A Single Pole C-Curve MCB",
        "brand": "Havells",
        "model": "DHMGCSPF016",
        "category": "MCB & Distribution Boards",
        "price_inr": 265,
        "discount_percent": 15.09,
        "discount_label": "Box of 12 Rate Available",
        "stock_quantity": 320,
        "specifications": {
            "poles": "Single Pole (SP)",
            "current_rating": "16A",
            "breaking_capacity": "10 kA",
            "curve": "C-Curve",
        },
        "description": "10kA breaking capacity 16A single-pole MCB for lighting and power socket circuit protection.",
        "warranty": "5 Years Havells Warranty",
        "highlights": ["16A SP", "10 kA", "C-Curve"],
    },
    {
        "sku": "SD-MCB-002",
        "name": "Schneider Electric Acti9 xC60 32A Double Pole MCB",
        "brand": "Schneider Electric",
        "model": "A9N2P32C",
        "category": "MCB & Distribution Boards",
        "price_inr": 940,
        "discount_percent": 14.89,
        "discount_label": "Panel Builder Quote",
        "stock_quantity": 140,
        "specifications": {
            "poles": "Double Pole (DP)",
            "current_rating": "32A",
            "breaking_capacity": "10 kA",
            "curve": "C-Curve",
        },
        "description": "Industrial and residential grade Schneider 32A DP MCB for ACs, geysers, and sub-main isolation.",
        "warranty": "2 Years Schneider Warranty",
        "highlights": ["32A DP", "10 kA", "Acti9 Series"],
    },
    {
        "sku": "SD-MCB-003",
        "name": "Legrand DX3 40A 2-Pole 30mA RCCB / ELCB",
        "brand": "Legrand",
        "model": "411554 40A 30mA",
        "category": "MCB & Distribution Boards",
        "price_inr": 2950,
        "discount_percent": 13.56,
        "discount_label": "Dealer Quote Available",
        "stock_quantity": 52,
        "specifications": {
            "poles": "2 Pole",
            "current_rating": "40A",
            "sensitivity": "30mA Earth Leakage Protection",
            "standard": "IEC 61008-1",
        },
        "description": "Life-saving 30mA RCCB residual current breaker for shock and earth-leakage protection in homes.",
        "warranty": "2 Years Legrand Warranty",
        "highlights": ["40A 2P", "30mA Shock Guard", "DX3 Series"],
    },
    {
        "sku": "SD-MCB-004",
        "name": "Havells 63A Four Pole (FP) Isolator Switch",
        "brand": "Havells",
        "model": "DHMGIFPX063",
        "category": "MCB & Distribution Boards",
        "price_inr": 1150,
        "discount_percent": 13.04,
        "discount_label": "Project Pricing",
        "stock_quantity": 60,
        "specifications": {
            "poles": "4 Pole (FP)",
            "current_rating": "63A",
            "voltage": "415V AC 3-Phase",
        },
        "description": "63A four-pole main isolator switch for 3-phase distribution boards and commercial floors.",
        "warranty": "5 Years Havells Warranty",
        "highlights": ["63A 4-Pole", "3-Phase Main", "415V AC"],
    },
    {
        "sku": "SD-MCB-005",
        "name": "Havells 12-Way SPN Double Door Distribution Board",
        "brand": "Havells",
        "model": "DHDPSNODRW12",
        "category": "MCB & Distribution Boards",
        "price_inr": 2650,
        "discount_percent": 13.21,
        "discount_label": "Bulk DB Quotation",
        "stock_quantity": 40,
        "specifications": {
            "ways": "12 Way SPN (Single Phase & Neutral)",
            "door": "Double Door IP43 Metal Enclosure",
            "busbar": "100A Insulated Copper Busbar",
        },
        "description": "Flush/surface mount 12-way double-door SPN metal DB box with neutral & earth links included.",
        "warranty": "2 Years Havells Warranty",
        "highlights": ["12-Way SPN", "Double Door IP43", "Copper Busbar"],
    },
    {
        "sku": "SD-MCB-006",
        "name": "Schneider Electric 8-Way TPN Double Door Distribution Board",
        "brand": "Schneider Electric",
        "model": "EZ9DB8TPN",
        "category": "MCB & Distribution Boards",
        "price_inr": 5850,
        "discount_percent": 12.82,
        "discount_label": "Commercial Quote",
        "stock_quantity": 22,
        "specifications": {
            "ways": "8 Way TPN (Three Phase & Neutral)",
            "door": "Double Door IP43",
            "modules": "8 + 24 Outgoing Modules",
        },
        "description": "3-phase 8-way TPN double-door distribution board for commercial offices, shops, and large homes.",
        "warranty": "2 Years Schneider Warranty",
        "highlights": ["8-Way TPN", "3-Phase DB", "Double Door"],
    },
    # --- Modular Switches & Sockets (6) ---
    {
        "sku": "SD-SWT-001",
        "name": "Anchor Roma Classic 6A 1-Way Modular Switch (Box of 20)",
        "brand": "Anchor by Panasonic",
        "model": "Roma 21001 6A",
        "category": "Modular Switches & Sockets",
        "price_inr": 760,
        "discount_percent": 15.79,
        "discount_label": "Box & Project Slab",
        "stock_quantity": 200,
        "specifications": {
            "rating": "6A 240V AC",
            "type": "1-Way Modular Switch",
            "pack_size": "20 Pieces Box",
            "material": "Fire-Retardant Polycarbonate",
        },
        "description": "India's most trusted Anchor Roma 6A 1-way modular switches with brass terminals and soft action.",
        "warranty": "10 Years Anchor Warranty",
        "highlights": ["6A 1-Way", "20-Pc Box", "Fire-Retardant"],
    },
    {
        "sku": "SD-SWT-002",
        "name": "Anchor Roma Classic 6A/16A Combined Power Socket",
        "brand": "Anchor by Panasonic",
        "model": "Roma 21276 6/16A",
        "category": "Modular Switches & Sockets",
        "price_inr": 235,
        "discount_percent": 14.89,
        "discount_label": "Box Rate Available",
        "stock_quantity": 240,
        "specifications": {
            "rating": "6A / 16A 240V",
            "modules": "2 Module",
            "safety": "Child-Safe Safety Shutter",
        },
        "description": "Heavy-duty 2-module 6A/16A socket with safety shutter for geysers, microwaves, and heavy appliances.",
        "warranty": "10 Years Anchor Warranty",
        "highlights": ["6/16A Heavy Duty", "Safety Shutter", "2 Module"],
    },
    {
        "sku": "SD-SWT-003",
        "name": "Legrand Mylinc 6A 1-Way Modular Switch (White)",
        "brand": "Legrand",
        "model": "Mylinc 675501",
        "category": "Modular Switches & Sockets",
        "price_inr": 52,
        "discount_percent": 15.38,
        "discount_label": "Builder Quote Available",
        "stock_quantity": 600,
        "specifications": {
            "rating": "6A 240V",
            "modules": "1 Module",
            "finish": "Matte White",
        },
        "description": "Sleek Legrand Mylinc 6A 1-way modular switch engineered for 1,00,000+ smooth operations.",
        "warranty": "10 Years Legrand Warranty",
        "highlights": ["Legrand Mylinc", "1 Module", "6A"],
    },
    {
        "sku": "SD-SWT-004",
        "name": "Havells Fabio 5-Step 100W Modular Fan Regulator",
        "brand": "Havells",
        "model": "AHFSXXX100",
        "category": "Modular Switches & Sockets",
        "price_inr": 420,
        "discount_percent": 14.29,
        "discount_label": "Dealer Discount on Quote",
        "stock_quantity": 130,
        "specifications": {
            "steps": "5-Step Hum-Free Capacitor Type",
            "modules": "2 Module",
            "rating": "100W 240V",
        },
        "description": "Hum-free 2-module 5-step fan regulator compatible with standard ceiling fans.",
        "warranty": "2 Years Havells Warranty",
        "highlights": ["5-Step Hum-Free", "2 Module", "100W"],
    },
    {
        "sku": "SD-SWT-005",
        "name": "Anchor Roma 6-Module & 12-Module Concealed Metal Box + Plate Set",
        "brand": "Anchor by Panasonic",
        "model": "Roma 6M / 12M Plate Set",
        "category": "Modular Switches & Sockets",
        "price_inr": 340,
        "discount_percent": 11.76,
        "discount_label": "Bulk Wiring Package",
        "stock_quantity": 175,
        "specifications": {
            "sizes": "2M, 3M, 4M, 6M, 8M, 12M Available",
            "box_material": "1.2mm Galvanized Iron Sheet",
            "plate": "Dual-Frame Polycarbonate Cover Plate",
        },
        "description": "Rust-proof GI concealed modular back boxes and matching cover plates across all module sizes.",
        "warranty": "5 Years Warranty",
        "highlights": ["All Module Sizes", "GI Concealed Box", "Cover Plate"],
    },
    {
        "sku": "SD-SWT-006",
        "name": "Havells Crabtree 25A Modular AC Starter & Socket Box",
        "brand": "Havells",
        "model": "Crabtree AC Box 25A",
        "category": "Modular Switches & Sockets",
        "price_inr": 890,
        "discount_percent": 12.36,
        "discount_label": "Bulk Rate Available",
        "stock_quantity": 70,
        "specifications": {
            "rating": "25A SP MCB + 25A 3-Pin Socket",
            "application": "1.5 Ton & 2 Ton Split ACs",
        },
        "description": "Complete 25A modular AC power box with integrated 25A MCB and heavy-duty socket.",
        "warranty": "2 Years Havells Warranty",
        "highlights": ["25A AC Point", "Integrated MCB", "Ready Box"],
    },
    # --- Inverters & Stabilizers (5) ---
    {
        "sku": "SD-INV-001",
        "name": "Luminous Zelio+ 1100VA Pure Sine Wave Home Inverter",
        "brand": "Luminous",
        "model": "Zelio+ 1100",
        "category": "Inverters & Stabilizers",
        "price_inr": 7490,
        "discount_percent": 11.88,
        "discount_label": "Inverter+Battery Combo Quote",
        "stock_quantity": 28,
        "specifications": {
            "capacity": "900VA / 756W (12V Single Battery)",
            "waveform": "Pure Sine Wave",
            "display": "Smart LCD Backup Time Indicator",
        },
        "description": "Pure sine wave 12V home UPS with MCB protection and LCD remaining-backup display.",
        "warranty": "2 Years Luminous Onsite Warranty",
        "highlights": ["Pure Sine Wave", "LCD Backup Display", "12V Single Battery"],
    },
    {
        "sku": "SD-INV-002",
        "name": "Luminous Red Charge RC 18000 150Ah Tall Tubular Battery",
        "brand": "Luminous",
        "model": "RC 18000 150Ah",
        "category": "Inverters & Stabilizers",
        "price_inr": 14800,
        "discount_percent": 12.16,
        "discount_label": "Old Battery Exchange Quote",
        "stock_quantity": 22,
        "specifications": {
            "capacity": "150 Ah / 12V",
            "type": "Tall Tubular Inverter Battery",
            "electrolyte": "Low-Maintenance Water Level Indicators",
        },
        "description": "Long-life 150Ah tall tubular battery engineered for frequent and long power cuts.",
        "warranty": "36 Months Warranty",
        "highlights": ["150Ah Tall Tubular", "36-Month Warranty", "Deep Discharge"],
    },
    {
        "sku": "SD-INV-003",
        "name": "Microtek Heavy Duty 1750VA 24V Pure Sine Wave Inverter",
        "brand": "Microtek",
        "model": "UPS EB 1750 (24V)",
        "category": "Inverters & Stabilizers",
        "price_inr": 9850,
        "discount_percent": 11.68,
        "discount_label": "Commercial Quote",
        "stock_quantity": 18,
        "specifications": {
            "capacity": "1500VA / 24V Double Battery",
            "waveform": "Pure Sine Wave",
            "load": "Supports Lights, Fans, TV, Computer & Router",
        },
        "description": "24V double-battery inverter for larger 3BHK homes, clinics, and office setups.",
        "warranty": "2 Years Microtek Warranty",
        "highlights": ["24V Double Battery", "Pure Sine Wave", "High Load"],
    },
    {
        "sku": "SD-INV-004",
        "name": "V-Guard Digi 200 Smart Voltage Stabilizer (up to 1.5 Ton AC)",
        "brand": "V-Guard",
        "model": "Digi 200",
        "category": "Inverters & Stabilizers",
        "price_inr": 4950,
        "discount_percent": 11.11,
        "discount_label": "Bulk Rate Available",
        "stock_quantity": 35,
        "specifications": {
            "working_range": "140V - 300V AC",
            "capacity": "Up to 1.5 Ton Inverter/Split AC",
            "delay": "Intelligent Time Delay System",
        },
        "description": "Digital wall-mount AC stabilizer protecting compressors from high and low voltage spikes.",
        "warranty": "3 Years V-Guard Warranty",
        "highlights": ["140V-300V Range", "For 1.5T AC", "Digital Display"],
    },
    {
        "sku": "SD-INV-005",
        "name": "V-Guard VMW 500 5 kVA Mainline Voltage Stabilizer",
        "brand": "V-Guard",
        "model": "VMW 500 (5 kVA)",
        "category": "Inverters & Stabilizers",
        "price_inr": 10900,
        "discount_percent": 11.01,
        "discount_label": "Whole-Home Quote",
        "stock_quantity": 14,
        "specifications": {
            "capacity": "5 kVA (20A Max Load)",
            "working_range": "130V - 300V AC",
            "application": "Whole Home Mainline Protection",
        },
        "description": "5 kVA heavy-duty mainline voltage stabilizer for protecting complete home electrical loads.",
        "warranty": "3 Years V-Guard Warranty",
        "highlights": ["5 kVA Mainline", "Whole Home Guard", "130V-300V"],
    },
    # --- Conduits & Accessories (6) ---
    {
        "sku": "SD-CND-001",
        "name": "Precision 25mm Heavy-Duty FRLS PVC Conduit Pipe (Bundle of 25)",
        "brand": "Precision",
        "model": "HMS 25mm 3m",
        "category": "Conduits & Accessories",
        "price_inr": 4250,
        "discount_percent": 12.94,
        "discount_label": "Site Bundle Quote",
        "stock_quantity": 80,
        "specifications": {
            "diameter": "25 mm",
            "length": "3 Meters per Pipe (75m per Bundle)",
            "grade": "HMS (Heavy Mechanical Strength) FRLS",
        },
        "description": "ISI certified 25mm heavy-gauge PVC electrical conduit pipes for slab and wall concealed wiring.",
        "warranty": "IS:9537 Part 3 Certified",
        "highlights": ["25mm HMS", "Slab Concealed Grade", "FRLS PVC"],
    },
    {
        "sku": "SD-CND-002",
        "name": "Precision 20mm Medium PVC Conduit Pipe & Junction Box Kit",
        "brand": "Precision",
        "model": "MMS 20mm + JB",
        "category": "Conduits & Accessories",
        "price_inr": 2950,
        "discount_percent": 11.86,
        "discount_label": "Contractor Quote",
        "stock_quantity": 110,
        "specifications": {
            "diameter": "20 mm",
            "includes": "25 Pipes (3m each) + 20 Deep Junction Boxes",
        },
        "description": "20mm medium-duty PVC conduit pipe bundle with matching 1/2/3/4-way deep junction boxes and bends.",
        "warranty": "IS:9537 Certified",
        "highlights": ["20mm Conduit", "Junction Boxes Included", "Wall Chase"],
    },
    {
        "sku": "SD-CND-003",
        "name": "Anchor PVC Electrical Insulation Tape (Pack of 30 Rolls)",
        "brand": "Anchor by Panasonic",
        "model": "Grip 7m x 18mm",
        "category": "Conduits & Accessories",
        "price_inr": 480,
        "discount_percent": 12.50,
        "discount_label": "Box Rate Available",
        "stock_quantity": 190,
        "specifications": {
            "width": "18 mm",
            "length": "7 Meters per Roll",
            "pack_size": "30 Rolls Box",
            "colors": "Red, Yellow, Blue, Black, Green",
        },
        "description": "Flame-retardant high-adhesion PVC insulation tape box for electricians and contractors.",
        "warranty": "Standard Quality",
        "highlights": ["30 Rolls Box", "Self-Extinguishing", "5 Colors"],
    },
    {
        "sku": "SD-CND-004",
        "name": "Havells 4-Socket Extension Board with Surge Protector (2m Cord)",
        "brand": "Havells",
        "model": "4+1 Surge Guard",
        "category": "Conduits & Accessories",
        "price_inr": 650,
        "discount_percent": 15.38,
        "discount_label": "Bulk Office Quote",
        "stock_quantity": 95,
        "specifications": {
            "sockets": "4 International Sockets + Master Switch",
            "cord_length": "2 Meters Heavy Duty",
            "rating": "6A / 1500W Max",
        },
        "description": "Surge-protected 4-way extension strip with safety shutters and resettable fuse.",
        "warranty": "1 Year Havells Warranty",
        "highlights": ["4 Sockets", "Surge Guard", "2m Cord"],
    },
    {
        "sku": "SD-CND-005",
        "name": "Polycab 25mm x 16mm PVC Casing & Capping Channel (2m x 50 pcs)",
        "brand": "Polycab",
        "model": "Casing Caping 25x16",
        "category": "Conduits & Accessories",
        "price_inr": 2800,
        "discount_percent": 12.50,
        "discount_label": "Bundle Pricing",
        "stock_quantity": 65,
        "specifications": {
            "size": "25 mm x 16 mm",
            "length": "2 Meters per Strip (50 Strips)",
            "material": "High-Impact Unplasticized PVC",
        },
        "description": "Double-lock PVC surface wiring casing-capping channels for neat office and shop surface cabling.",
        "warranty": "IS:14927 Certified",
        "highlights": ["25x16mm", "Double Lock", "Surface Wiring"],
    },
    {
        "sku": "SD-CND-006",
        "name": "Anchor 16A 3-Pin Heavy Duty Top Plug (Pack of 10)",
        "brand": "Anchor by Panasonic",
        "model": "3-Pin Top 16A",
        "category": "Conduits & Accessories",
        "price_inr": 850,
        "discount_percent": 11.76,
        "discount_label": "Box Pricing",
        "stock_quantity": 120,
        "specifications": {
            "rating": "16A 240V",
            "pins": "Solid Brass Pins with Cord Grip",
            "pack_size": "10 Pieces",
        },
        "description": "Heavy-duty 16A 3-pin top plug with heat-resistant polycarbonate body for geysers, motors, and ACs.",
        "warranty": "2 Years Anchor Warranty",
        "highlights": ["16A Heavy Duty", "Brass Pins", "Pack of 10"],
    },
    # --- Water Heaters & Geysers (4) ---
    {
        "sku": "SD-GYS-001",
        "name": "Racold Eterno Pro 15L 5-Star Storage Water Heater",
        "brand": "Racold",
        "model": "Eterno Pro 15L",
        "category": "Water Heaters & Geysers",
        "price_inr": 8990,
        "discount_percent": 11.12,
        "discount_label": "Builder Bulk Quote",
        "stock_quantity": 25,
        "specifications": {
            "capacity": "15 Litres",
            "power": "2000W",
            "pressure": "8 Bar (High-Rise Suitable)",
            "tank": "Titanium Plus Enamel",
        },
        "description": "5-star energy-efficient 15L storage geyser rated 8 Bar for high-rise apartments.",
        "warranty": "2 Years Product + 7 Years Tank",
        "highlights": ["15 Litres", "8 Bar High-Rise", "5-Star"],
    },
    {
        "sku": "SD-GYS-002",
        "name": "Havells Monza EC 25L 5-Star Storage Geyser",
        "brand": "Havells",
        "model": "Monza EC 25L",
        "category": "Water Heaters & Geysers",
        "price_inr": 10990,
        "discount_percent": 11.74,
        "discount_label": "Project Rate Available",
        "stock_quantity": 18,
        "specifications": {
            "capacity": "25 Litres",
            "power": "2000W Incoloy Glass-Coated Element",
            "pressure": "8 Bar",
        },
        "description": "Large 25L family geyser with Feroglas tank technology for hard-water durability.",
        "warranty": "2 Years Product + 7 Years Tank",
        "highlights": ["25 Litres", "Hard Water Tank", "8 Bar"],
    },
    {
        "sku": "SD-GYS-003",
        "name": "Crompton RapidJet 3L 3000W Instant Water Heater",
        "brand": "Crompton",
        "model": "RapidJet 3L",
        "category": "Water Heaters & Geysers",
        "price_inr": 3890,
        "discount_percent": 12.60,
        "discount_label": "Bulk Kitchen Quote",
        "stock_quantity": 40,
        "specifications": {
            "capacity": "3 Litres Instant",
            "power": "3000W High-Speed Copper Element",
            "pressure": "6.5 Bar",
        },
        "description": "Compact 3L instant geyser ideal for kitchens, washbasins, salons, and clinics.",
        "warranty": "2 Years Product + 5 Years Tank",
        "highlights": ["3L Instant", "3000W Fast Heat", "Rust-Free Body"],
    },
    {
        "sku": "SD-GYS-004",
        "name": "Bajaj Waterproof 1500W Copper Immersion Rod",
        "brand": "Bajaj",
        "model": "1500W Copper Immersion",
        "category": "Water Heaters & Geysers",
        "price_inr": 750,
        "discount_percent": 13.33,
        "discount_label": "Carton Rate Available",
        "stock_quantity": 85,
        "specifications": {
            "power": "1500W",
            "element": "Nickel-Plated Copper Heating Tube",
            "safety": "Shockproof Bucket Hook & Pin",
        },
        "description": "Heavy-duty 1500W immersion water heater rod with anti-corrosive plating.",
        "warranty": "2 Years Bajaj Warranty",
        "highlights": ["1500W", "Nickel-Plated Copper", "2-Yr Warranty"],
    },
    # --- Motors, Pumps & Industrial (4) ---
    {
        "sku": "SD-MTR-001",
        "name": "Crompton Mini Marvel II 1 HP Domestic Water Pump",
        "brand": "Crompton",
        "model": "Mini Marvel II 1HP",
        "category": "Motors, Pumps & Industrial",
        "price_inr": 5990,
        "discount_percent": 11.52,
        "discount_label": "Dealer Quotation Available",
        "stock_quantity": 20,
        "specifications": {
            "power": "1 HP (0.75 kW)",
            "head_range": "6 - 38 Meters",
            "pipe_size": "25mm x 25mm",
            "winding": "100% Copper with TOP Overload Protector",
        },
        "description": "Self-priming 1 HP monoblock water pump for overhead tank filling in multi-storey homes.",
        "warranty": "1 Year Crompton Warranty",
        "highlights": ["1 HP Copper", "Self-Priming", "Thermal Overload Guard"],
    },
    {
        "sku": "SD-MTR-002",
        "name": "Kirloskar Chhotu Star Ultra 0.5 HP Monoblock Pump",
        "brand": "Kirloskar",
        "model": "Chhotu Star Ultra 0.5HP",
        "category": "Motors, Pumps & Industrial",
        "price_inr": 4450,
        "discount_percent": 10.11,
        "discount_label": "Contractor Quote",
        "stock_quantity": 24,
        "specifications": {
            "power": "0.5 HP (0.37 kW)",
            "head_range": "6 - 26 Meters",
            "voltage": "180-240V Wide Voltage",
        },
        "description": "Compact 0.5 HP Kirloskar domestic pump designed to operate smoothly even at low voltage.",
        "warranty": "1 Year Kirloskar Warranty",
        "highlights": ["0.5 HP", "Wide Voltage 180-240V", "Brass Impeller"],
    },
    {
        "sku": "SD-MTR-003",
        "name": "Havells 63A Off-Load Main Changeover Switch (415V)",
        "brand": "Havells",
        "model": "IHCSDF063 63A 4P",
        "category": "Motors, Pumps & Industrial",
        "price_inr": 4450,
        "discount_percent": 12.36,
        "discount_label": "Industrial Quote",
        "stock_quantity": 16,
        "specifications": {
            "rating": "63A 4-Pole 415V AC",
            "enclosure": "Sheet Steel Powder Coated",
            "application": "Mains / Generator Switchover",
        },
        "description": "63A 4-pole sheet-steel enclosure changeover switch for reliable mains-to-DG switching.",
        "warranty": "2 Years Havells Warranty",
        "highlights": ["63A 4-Pole", "Mains/DG Switchover", "Metal Enclosure"],
    },
    {
        "sku": "SD-MTR-004",
        "name": "Legrand 32A 2P+E IP44 Industrial Plug & Socket Set",
        "brand": "Legrand",
        "model": "P17 Tempra 32A",
        "category": "Motors, Pumps & Industrial",
        "price_inr": 1480,
        "discount_percent": 12.16,
        "discount_label": "Site Bulk Pricing",
        "stock_quantity": 45,
        "specifications": {
            "rating": "32A 230V (2P+E)",
            "ip_rating": "IP44 Weatherproof",
            "application": "Welding, Machinery & Outdoor Sites",
        },
        "description": "Weatherproof 32A industrial plug and surface socket set for workshops and construction sites.",
        "warranty": "2 Years Legrand Warranty",
        "highlights": ["32A Industrial", "IP44 Weatherproof", "2P+E"],
    },
]


async def ensure_seed_data(db: AsyncSession) -> dict[str, int]:
    """Idempotently seed StoreSetting, AdminUser, and the Electrical Shop demo catalogue."""
    settings = get_settings()
    created_products = 0

    # 1. Store settings singleton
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
                manager_name="Rajesh Sharma (Quotation Executive)",
                manager_phone=settings.manager_phone_number,
                manager_available=True,
                owner_phone=settings.owner_phone_number,
                whatsapp_enabled=True,
                sms_enabled=True,
                language_mode="auto-hi-en-hinglish",
            )
        )
    else:
        # Upgrade legacy branding, greeting, address & empty electrical-shop fields smoothly
        existing_store.store_name = resolve_store_name(
            existing_store.store_name, settings.store_name
        )
        if (existing_store.greeting_text or "").strip() == LEGACY_ELECTRONICS_GREETING:
            existing_store.greeting_text = EXACT_AI_GREETING
        elif (existing_store.greeting_text or "").strip():
            upgraded_greeting = resolve_greeting_branding(
                existing_store.greeting_text, "[SHOP NAME]", EXACT_AI_GREETING
            )
            if upgraded_greeting != (existing_store.greeting_text or "").strip():
                existing_store.greeting_text = upgraded_greeting
        else:
            existing_store.greeting_text = EXACT_AI_GREETING
        existing_store.address = resolve_store_address(
            existing_store.address, settings.store_address
        )
        if (existing_store.support_email or "").strip().lower() in ("", "support@smartdukaan.in"):
            existing_store.support_email = settings.store_support_email
        if not (existing_store.contact_number or "").strip():
            existing_store.contact_number = (
                settings.store_contact_number
                or settings.plivo_phone_number
                or settings.owner_phone_number
            )
        if not (existing_store.official_whatsapp_number or "").strip():
            existing_store.official_whatsapp_number = (
                settings.store_whatsapp_number or settings.owner_phone_number
            )
        if not (existing_store.brands_dealt_in or "").strip():
            existing_store.brands_dealt_in = settings.store_brands_dealt_in
        if (
            not (existing_store.delivery_availability or "").strip()
            or "ncr/city" in (existing_store.delivery_availability or "").lower()
        ):
            existing_store.delivery_availability = settings.store_delivery_availability
        if not (existing_store.payment_options or "").strip():
            existing_store.payment_options = settings.store_payment_options
        if not (existing_store.business_info or "").strip():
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

    # 3. Clean up legacy consumer-electronics demo items (only is_demo_data=True with legacy prefixes)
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

    # 4. Electrical shop product catalogue
    existing_skus_res = await db.execute(select(Product.sku))
    existing_skus = set(existing_skus_res.scalars().all())

    for item in DEMO_PRODUCTS:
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
                warranty=item.get("warranty", "1 Year Manufacturer Warranty"),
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
        "Seed verification complete: %d newly added, %d total active products in catalogue",
        created_products,
        total_products,
    )
    return {"created_products": created_products, "total_products": total_products}
