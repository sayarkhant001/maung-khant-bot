"""
Centralized product catalog and delivery mode registry.

Adding a new product only requires registering a ProductSpec here (or via
register_product) and creating its corresponding Google Sheet tab — all menus,
callback routers, admin plan editors, and expiry rules pick it up automatically.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape as _html_escape
from typing import Dict, List, Optional

from lib import config


@dataclass(frozen=True)
class ProductSpec:
    code: str
    slug: str
    name: str
    emoji: str
    tagline: str
    menu_label: str
    category_title: str
    category_subtitle: str
    sheet_name: str
    delivery_mode: str = "manual"  # "manual" | "auto_vpn"
    requires_email: bool = True
    expiry_config_attr: str = "MANUAL_ORDER_EXPIRY_HOURS"
    default_expiry_hours: int = 72
    enabled: bool = True


PRODUCTS: Dict[str, ProductSpec] = {
    "ZOOM": ProductSpec(
        code="ZOOM",
        slug="zoom",
        name="Zoom Pro",
        emoji="🎥",
        tagline="အစည်းအဝေး 100P–1000P Plan များ (Private / Upgrade)",
        menu_label="🎥 Zoom Pro Plan များ",
        category_title="🎥 Zoom Pro Plan များ",
        category_subtitle="လိုအပ်သည့် Participant အရေအတွက်နှင့် သက်တမ်း Plan ကို ရွေးချယ်ပါ —",
        sheet_name="zoom_plans",
        delivery_mode="manual",
        requires_email=True,
        expiry_config_attr="MANUAL_ORDER_EXPIRY_HOURS",
        default_expiry_hours=72,
        enabled=True,
    ),
    "CANVA": ProductSpec(
        code="CANVA",
        slug="canva",
        name="Canva Pro",
        emoji="🎨",
        tagline="ဒီဇိုင်း Team Invite နှင့် Pro Feature အပြည့်အစုံ",
        menu_label="🎨 Canva Pro Plan များ",
        category_title="🎨 Canva Pro Plan များ",
        category_subtitle="Canva Pro Team Invite သက်တမ်း Plan ကို ရွေးချယ်ပါ —",
        sheet_name="canva_plans",
        delivery_mode="manual",
        requires_email=True,
        expiry_config_attr="MANUAL_ORDER_EXPIRY_HOURS",
        default_expiry_hours=72,
        enabled=True,
    ),
    "VPN": ProductSpec(
        code="VPN",
        slug="vpn",
        name="Outline VPN",
        emoji="🛡️",
        tagline="မြန်ဆန်စိတ်ချရသော Outline VPN Key များ",
        menu_label="🛡️ Outline VPN Plan များ",
        category_title="🛡️ Outline VPN Plan များ",
        category_subtitle="လိုအပ်သည့် Data / သက်တမ်း VPN Plan ကို ရွေးချယ်ပါ —",
        sheet_name="vpn_plans",
        delivery_mode="auto_vpn",
        requires_email=False,
        expiry_config_attr="VPN_ORDER_EXPIRY_HOURS",
        default_expiry_hours=24,
        enabled=False,
    ),
}


def register_product(spec: ProductSpec) -> ProductSpec:
    """Register or replace a product specification dynamically."""
    normalized = ProductSpec(
        code=spec.code.strip().upper(),
        slug=spec.slug.strip().lower(),
        name=spec.name,
        emoji=spec.emoji,
        tagline=spec.tagline,
        menu_label=spec.menu_label,
        category_title=spec.category_title,
        category_subtitle=spec.category_subtitle,
        sheet_name=spec.sheet_name,
        delivery_mode=spec.delivery_mode,
        requires_email=spec.requires_email,
        expiry_config_attr=spec.expiry_config_attr,
        default_expiry_hours=spec.default_expiry_hours,
        enabled=spec.enabled,
    )
    PRODUCTS[normalized.code] = normalized
    return normalized


def get_product(code_or_slug: Optional[str]) -> Optional[ProductSpec]:
    """Look up a ProductSpec by canonical code ('ZOOM') or callback slug ('zoom')."""
    if not code_or_slug:
        return None
    key = str(code_or_slug).strip()
    upper = key.upper()
    if upper in PRODUCTS:
        return PRODUCTS[upper]
    lower = key.lower()
    for spec in PRODUCTS.values():
        if spec.slug == lower:
            return spec
    return None


def _enabled_override_set() -> Optional[set]:
    raw = str(getattr(config, "ENABLED_PRODUCTS", "") or "").strip()
    if not raw:
        return None
    return {item.strip().upper() for item in raw.split(",") if item.strip()}


def is_product_enabled(code_or_slug: Optional[str]) -> bool:
    """Return True if the product is enabled via ENABLED_PRODUCTS or default spec."""
    spec = get_product(code_or_slug)
    if not spec:
        return False
    override = _enabled_override_set()
    if override is not None:
        return spec.code in override or spec.slug.upper() in override
    return bool(spec.enabled)


def get_enabled_products() -> List[ProductSpec]:
    """Return all currently enabled ProductSpec entries in catalog order."""
    return [spec for spec in PRODUCTS.values() if is_product_enabled(spec.code)]


def get_manageable_products() -> List[ProductSpec]:
    """Return products available for Admin management and manual order entry."""
    enabled = get_enabled_products()
    return enabled if enabled else list(PRODUCTS.values())


def get_plan_sheet_name(code_or_slug: str) -> str:
    """Return the Google Sheets worksheet name storing plans for this product."""
    spec = get_product(code_or_slug)
    if spec:
        return spec.sheet_name
    slug = str(code_or_slug or "zoom").strip().lower()
    return f"{slug}_plans"


def get_order_expiry_hours(code_or_slug: Optional[str]) -> int:
    """Return pending order waiting hours from config dynamically."""
    spec = get_product(code_or_slug)
    if not spec:
        return int(getattr(config, "MANUAL_ORDER_EXPIRY_HOURS", 72))
    return int(getattr(config, spec.expiry_config_attr, spec.default_expiry_hours))


def get_product_icon(code_or_slug: Optional[str]) -> str:
    spec = get_product(code_or_slug)
    return spec.emoji if spec else "📦"


def get_product_display_name(code_or_slug: Optional[str]) -> str:
    spec = get_product(code_or_slug)
    return spec.name if spec else str(code_or_slug or "Product")


def is_auto_vpn(code_or_slug: Optional[str]) -> bool:
    spec = get_product(code_or_slug)
    if spec:
        return spec.delivery_mode == "auto_vpn"
    return str(code_or_slug or "").strip().upper() == "VPN"


def requires_email(code_or_slug: Optional[str]) -> bool:
    spec = get_product(code_or_slug)
    if spec:
        return bool(spec.requires_email)
    return not is_auto_vpn(code_or_slug)


def build_services_overview_html() -> str:
    """Build clean HTML bullet lines describing currently enabled services."""
    lines = []
    for spec in get_enabled_products():
        lines.append(
            f"• {spec.emoji} <b>{_html_escape(spec.name, quote=False)}</b> — "
            f"{_html_escape(spec.tagline, quote=False)}"
        )
    return "\n".join(lines) if lines else "• 🛒 <b>Digital Subscriptions</b>"
