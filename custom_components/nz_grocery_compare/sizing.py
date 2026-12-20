"""Size-aware matching: what size you asked for, what size a product is, unit prices.

Basket Brain compared sticker prices, so 350g of bacon "beat" 800g, and a loose
per-kg product was priced as if you only wanted 1kg. Everything here is pure
(no network, no Home Assistant) so it is easy to test.

Sizes are normalised to base units: grams (``"g"``), millilitres (``"ml"``)
or a count (``"each"``). Unit prices are quoted per kg, per litre or per item.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from .const import CHAIN_NEWWORLD, CHAIN_PAKNSAVE, CHAIN_WOOLWORTHS
from .product_utils import parse_size, product_size

# A size the user typed: "800g", "1.7kg", "2 L", "6pk". Same units as
# product_utils.parse_size, but we also need where it sits so we can strip it
# from the search text ("chicken drumsticks 1.7kg" searches better without it).
_REQUEST_SIZE_RE = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?)\s*(ml|l|kg|g|pk|pack)\b", re.IGNORECASE
)

# How far a product's size may stray from the one asked for and still count as
# "the same size" (a 1kg tub for a "1kg" request, a 790g pack for "800g").
SAME_SIZE_TOLERANCE = 0.10

SHORTLIST_SIZE = 5

_PRODUCT_URLS = {
    CHAIN_PAKNSAVE: "https://www.paknsave.co.nz/shop/product/{id}",
    CHAIN_NEWWORLD: "https://www.newworld.co.nz/shop/product/{id}",
    CHAIN_WOOLWORTHS: "https://www.woolworths.co.nz/shop/productdetails?stock={id}",
}
_SEARCH_URLS = {
    CHAIN_PAKNSAVE: "https://www.paknsave.co.nz/shop/search?q={q}",
    CHAIN_NEWWORLD: "https://www.newworld.co.nz/shop/search?q={q}",
    CHAIN_WOOLWORTHS: "https://www.woolworths.co.nz/shop/searchproducts?search={q}",
}


@dataclass(frozen=True)
class Requested:
    """What the user asked for, split into search text and an optional size."""

    text: str
    size: float | None = None
    unit: str | None = None

    @property
    def has_size(self) -> bool:
        return self.size is not None and self.unit is not None

    @property
    def weight_kg(self) -> float | None:
        """The requested weight in kg, when the request was a weight."""
        if self.unit == "g" and self.size:
            return self.size / 1000
        return None


def parse_request(phrase: str) -> Requested:
    """Split a shopping-list phrase into search text and a requested size.

    ``"Medallion middle bacon 800g"`` → text ``"Medallion middle bacon"``,
    800 g. Phrases with no size come back with ``size=None`` and the text
    unchanged (apart from whitespace).
    """
    match = _REQUEST_SIZE_RE.search(phrase)
    if not match:
        return Requested(text=" ".join(phrase.split()))
    parsed = parse_size(match.group(0))
    text = (phrase[: match.start()] + " " + phrase[match.end() :]).strip(" ,-")
    text = " ".join(text.split()) or phrase.strip()
    if parsed is None:
        return Requested(text=text)
    return Requested(text=text, size=parsed[0], unit=parsed[1])


def sold_by_weight(product: dict[str, Any], chain: str) -> bool:
    """True when the shelf price is per kg (loose meat, deli, produce).

    Foodstuffs product IDs carry the sale unit (``5105213-KGM-000``);
    Woolworths flags ``kg_only``. A bare ``"kg"`` unit label also counts.
    """
    if product.get("kg_only"):
        return True
    pid = str(product.get("id") or product.get("sku") or product.get("product_id") or "")
    if chain in (CHAIN_PAKNSAVE, CHAIN_NEWWORLD) and "-KGM-" in pid.upper():
        return True
    unit = str(product.get("unit") or "").strip().lower()
    return unit in ("kg", "per kg", "1kg loose")


def product_price(product: dict[str, Any]) -> float | None:
    for key in ("price_nzd", "price"):
        val = product.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return float(val)
    return None


def size_of(product: dict[str, Any], chain: str) -> tuple[float, str] | None:
    """Pack size in base units, or ``None`` (always ``None`` for per-kg lines)."""
    if sold_by_weight(product, chain):
        return None
    sz = product.get("size")
    if isinstance(sz, dict) and sz.get("volumeSize"):
        parsed = parse_size(str(sz["volumeSize"]))
        if parsed:
            return parsed
    return product_size(product)


def unit_price(product: dict[str, Any], chain: str) -> tuple[float, str] | None:
    """Price per kg, per L or per item, e.g. ``(15.0, "kg")``."""
    price = product_price(product)
    if price is None:
        return None
    if sold_by_weight(product, chain):
        return (round(price, 2), "kg")
    sz = size_of(product, chain)
    if not sz or sz[0] <= 0:
        return None
    value, unit = sz
    if unit == "g":
        return (round(price / value * 1000, 2), "kg")
    if unit == "ml":
        return (round(price / value * 1000, 2), "L")
    return (round(price / value, 2), "ea")


def size_label(product: dict[str, Any], chain: str) -> str | None:
    """Human size: ``"800g"``, ``"1.5L"``, ``"6pk"``, ``"per kg"``."""
    if sold_by_weight(product, chain):
        return "per kg"
    sz = size_of(product, chain)
    if not sz:
        return None
    value, unit = sz
    if unit == "g":
        return f"{_num(value / 1000)}kg" if value >= 1000 else f"{_num(value)}g"
    if unit == "ml":
        return f"{_num(value / 1000)}L" if value >= 1000 else f"{_num(value)}ml"
    return "each" if value == 1 else f"{_num(value)}pk"


def display_name(product: dict[str, Any], chain: str) -> str:
    """Brand + name + size, without repeating parts the name already has.

    Foodstuffs keeps brand and size out of ``name`` (Vegemite is just
    "Spread"), which is why the old card showed such vague names.
    """
    name = str(product.get("name") or product.get("displayName") or "").strip()
    brand = str(product.get("brand") or "").strip()
    parts = []
    if brand and brand.lower() not in name.lower():
        parts.append(brand)
    if name:
        parts.append(name)
    label = size_label(product, chain)
    if label and label != "per kg" and parse_size(name) is None:
        parts.append(label)
    return " ".join(parts) or "Unknown product"


def product_url(chain: str, product_id: str | None) -> str | None:
    if not product_id or chain not in _PRODUCT_URLS:
        return None
    return _PRODUCT_URLS[chain].format(id=product_id)


def search_url(chain: str, text: str) -> str | None:
    from urllib.parse import quote

    if chain not in _SEARCH_URLS:
        return None
    return _SEARCH_URLS[chain].format(q=quote(text))


def line_cost(
    price: float | None, by_weight: bool, requested: Requested, quantity: float
) -> float | None:
    """What the line actually costs.

    A per-kg product with a requested weight costs price × kg × quantity
    ("chicken drumsticks 1.7kg" at $4.89/kg → $8.31). Everything else is
    price × quantity. ``quantity`` may be fractional for per-kg lines.
    """
    if price is None:
        return None
    qty = quantity if quantity > 0 else 1
    if by_weight and requested.weight_kg:
        return round(price * requested.weight_kg * qty, 2)
    return round(price * qty, 2)


def size_distance(product_size_: tuple[float, str] | None, requested: Requested) -> float:
    """0 for a perfect size match, growing with the log-ratio; inf if incomparable."""
    if not requested.has_size:
        return 0.0
    if product_size_ is None or product_size_[1] != requested.unit or product_size_[0] <= 0:
        return math.inf
    return abs(math.log(product_size_[0] / requested.size))  # type: ignore[arg-type]


def describe(product: dict[str, Any], chain: str, requested: Requested) -> dict[str, Any]:
    """The option shape the sensors and card use."""
    pid = str(product.get("id") or product.get("sku") or product.get("product_id") or "")
    up = unit_price(product, chain)
    by_weight = sold_by_weight(product, chain)
    return {
        "product_id": pid or None,
        "name": display_name(product, chain),
        "size": size_label(product, chain),
        "price": product_price(product),
        "unit_price": up[0] if up else None,
        "unit": up[1] if up else None,
        "by_weight": by_weight,
        "url": product_url(chain, pid),
        "size_match": _size_match(product, chain, requested),
        "was_price": product.get("was_price_nzd") or product.get("was_price"),
        "deal": product.get("deal"),
    }


def _size_match(product: dict[str, Any], chain: str, requested: Requested) -> str:
    """``exact`` / ``close`` / ``different`` / ``unknown`` relative to the request."""
    if not requested.has_size:
        return "unknown"
    if sold_by_weight(product, chain):
        # Loose: you get exactly the weight you ask for.
        return "exact" if requested.unit == "g" else "different"
    d = size_distance(size_of(product, chain), requested)
    if d == math.inf:
        return "unknown"
    if d <= math.log(1 + SAME_SIZE_TOLERANCE):
        return "exact"
    if d <= math.log(1.5):
        return "close"
    return "different"


def rank(
    candidates: list[dict[str, Any]], chain: str, requested: Requested
) -> list[dict[str, Any]]:
    """Order candidates best-first.

    With a requested size: closest size first (per-kg lines count as exact for
    a weight request), then lowest unit price, then lowest price. Without one:
    keep the store's relevance order — sorting by unit price alone would push
    giant catering packs to the top.
    """
    if not requested.has_size:
        return list(candidates)

    def key(item: tuple[int, dict[str, Any]]) -> tuple[float, float, float, int]:
        idx, hit = item
        if sold_by_weight(hit, chain):
            dist = 0.0 if requested.unit == "g" else math.inf
        else:
            dist = size_distance(size_of(hit, chain), requested)
        # Bucket so a 790g vs 800g difference doesn't outrank price.
        bucket = 0.0 if dist <= math.log(1 + SAME_SIZE_TOLERANCE) else dist
        up = unit_price(hit, chain)
        price = product_price(hit)
        return (
            bucket,
            up[0] if up else math.inf,
            price if price is not None else math.inf,
            idx,
        )

    return [hit for _, hit in sorted(enumerate(candidates), key=key)]


def _num(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")
