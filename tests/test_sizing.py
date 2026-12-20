"""Size-aware matching — the cases that made Basket Brain pick the wrong thing."""

from __future__ import annotations

import pytest

from custom_components.nz_grocery_compare.sizing import (
    describe,
    display_name,
    line_cost,
    parse_request,
    rank,
    sold_by_weight,
    unit_price,
)

PS = "paknsave"
NW = "newworld"


@pytest.mark.parametrize(
    ("phrase", "text", "size", "unit"),
    [
        ("Medallion middle bacon 800g", "Medallion middle bacon", 800.0, "g"),
        ("Chicken drumsticks 1.7kg", "Chicken drumsticks", 1700.0, "g"),
        ("milk 2L", "milk", 2000.0, "ml"),
        ("eggs 12pk", "eggs", 12.0, "each"),
        ("Vegemite", "Vegemite", None, None),
        ("7up 1.5l bottle", "7up bottle", 1500.0, "ml"),
    ],
)
def test_parse_request(phrase, text, size, unit) -> None:
    req = parse_request(phrase)
    assert (req.text, req.size, req.unit) == (text, size, unit)


def test_bacon_800g_beats_cheaper_350g() -> None:
    """The original bug: a cheaper but much smaller pack won on sticker price."""
    hits = [
        {"id": "1-EA-000", "name": "Middle Bacon", "unit": "350g", "price_nzd": 7.49},
        {"id": "2-EA-000", "name": "Middle Bacon", "unit": "800g", "price_nzd": 11.99},
        {"id": "3-EA-000", "name": "Middle Bacon", "unit": "1kg", "price_nzd": 16.99},
    ]
    best = rank(hits, NW, parse_request("Medallion middle bacon 800g"))[0]
    assert best["id"] == "2-EA-000"


def test_same_size_band_then_cheapest_unit_price() -> None:
    hits = [
        {"id": "a", "name": "Bacon", "unit": "800g", "price_nzd": 12.99},
        {"id": "b", "name": "Bacon", "unit": "750g", "price_nzd": 10.99},
    ]
    # 750g is within 10% of 800g and cheaper per kg, so it wins.
    assert rank(hits, PS, parse_request("bacon 800g"))[0]["id"] == "b"


def test_no_size_keeps_store_order() -> None:
    hits = [
        {"id": "a", "name": "Bacon", "unit": "250g", "price_nzd": 5.0},
        {"id": "b", "name": "Bacon", "unit": "5kg", "price_nzd": 60.0},
    ]
    assert [h["id"] for h in rank(hits, PS, parse_request("bacon"))] == ["a", "b"]


def test_per_kg_product_detected_and_priced_by_weight() -> None:
    drums = {"id": "5105213-KGM-000", "name": "NZ Chicken Drumsticks", "unit": "kg",
             "price_nzd": 4.89}
    assert sold_by_weight(drums, PS)
    assert unit_price(drums, PS) == (4.89, "kg")
    req = parse_request("Chicken drumsticks 1.7kg")
    assert line_cost(4.89, True, req, 1) == 8.31
    # A pack product ignores the weight and uses quantity.
    assert line_cost(11.99, False, parse_request("bacon 800g"), 2) == 23.98


def test_per_kg_counts_as_exact_size_for_weight_request() -> None:
    hits = [
        {"id": "1-EA-000", "name": "Chicken Drumsticks", "unit": "1kg", "price_nzd": 9.99},
        {"id": "5105213-KGM-000", "name": "NZ Chicken Drumsticks", "unit": "kg",
         "price_nzd": 4.89},
    ]
    req = parse_request("chicken drumsticks 1.7kg")
    best = rank(hits, PS, req)[0]
    assert best["id"] == "5105213-KGM-000"
    assert describe(best, PS, req)["size_match"] == "exact"


def test_unit_prices() -> None:
    assert unit_price({"name": "Bacon", "unit": "800g", "price_nzd": 12.0}, PS) == (15.0, "kg")
    assert unit_price({"name": "Milk", "unit": "2L", "price_nzd": 5.0}, PS) == (2.5, "L")
    assert unit_price({"name": "Eggs", "unit": "12pk", "price_nzd": 9.0}, PS) == (0.75, "ea")


def test_display_name_adds_brand_and_size() -> None:
    # Foodstuffs keeps both out of `name`, which is why Vegemite showed as "Spread".
    p = {"id": "5004378-EA-000", "name": "Spread", "brand": "Vegemite", "unit": "220g"}
    assert display_name(p, PS) == "Vegemite Spread 220g"
    q = {"name": "Vegemite Spread 220g", "brand": "Vegemite", "unit": "220g"}
    assert display_name(q, PS) == "Vegemite Spread 220g"


def test_describe_has_link_and_flags() -> None:
    opt = describe(
        {"id": "5004378-EA-000", "name": "Spread", "brand": "Vegemite", "unit": "220g",
         "price_nzd": 5.09},
        NW,
        parse_request("Vegemite"),
    )
    assert opt["url"] == "https://www.newworld.co.nz/shop/product/5004378-EA-000"
    assert opt["unit_price"] == 23.14 and opt["unit"] == "kg"
    assert opt["size"] == "220g"
    assert opt["size_match"] == "unknown"


# ---------------------------------------------------------------------------
# Through the resolver
# ---------------------------------------------------------------------------

from custom_components.nz_grocery_compare.resolver import ShoppingListManager  # noqa: E402

from .conftest import FakeClient  # noqa: E402

_BACON = [
    {"id": "1-EA-000", "name": "Middle Bacon", "unit": "350g", "price_nzd": 7.49},
    {"id": "2-EA-000", "name": "Middle Bacon", "unit": "800g", "price_nzd": 11.99},
]


async def test_resolver_picks_requested_size_and_strips_it_from_search() -> None:
    client = FakeClient(search_results=_BACON)
    mgr = ShoppingListManager()
    res = await mgr._resolve_with_client("middle bacon 800g", NW, client, None)
    assert res["product_id"] == "2-EA-000"
    assert res["confidence"] == "high"
    assert client.searched == ["middle bacon"]
    shortlist = mgr.shortlists["middle bacon 800g"][NW]
    assert [o["product_id"] for o in shortlist] == ["2-EA-000", "1-EA-000"]
    assert shortlist[0]["url"].endswith("/2-EA-000")


async def test_resolver_flags_when_no_pack_is_near_the_size() -> None:
    client = FakeClient(search_results=_BACON[:1])
    res = await ShoppingListManager()._resolve_with_client(
        "middle bacon 800g", NW, client, None
    )
    assert res["product_id"] == "1-EA-000"
    assert res["confidence"] == "low"


async def test_find_options_fills_every_chain() -> None:
    mgr = ShoppingListManager()
    out = await mgr.find_options(
        "middle bacon 800g", {NW: FakeClient(search_results=_BACON), PS: FakeClient()}
    )
    assert out[NW][0]["product_id"] == "2-EA-000"
    assert out[PS] == []


def test_pins_can_be_cleared() -> None:
    mgr = ShoppingListManager()
    mgr.pin_alias("Bacon", NW, "x")
    mgr.pin_alias("Bacon", PS, "x")
    assert mgr.has_alias("bacon", NW)
    mgr.unpin_alias("bacon", NW)
    assert not mgr.has_alias("bacon", NW) and mgr.has_alias("bacon", PS)
    mgr.unpin_alias("bacon")
    assert not mgr.has_alias("bacon", PS)


async def test_search_products_ranks_by_size_and_stores_nothing() -> None:
    mgr = ShoppingListManager()
    out = await mgr.search_products(
        "middle bacon 800g", {NW: FakeClient(search_results=_BACON)}
    )
    assert [o["product_id"] for o in out[NW]] == ["2-EA-000", "1-EA-000"]
    assert out[NW][0]["size_match"] == "exact"
    assert mgr.shortlists == {}


async def test_search_falls_back_to_word_overlap_not_everything() -> None:
    hits = [
        {"id": "a", "name": "Glow Lab White Body Wash", "unit": "900ml", "price_nzd": 17.99},
        {"id": "b", "name": "White Washed Potatoes", "unit": "kg", "price_nzd": 4.49},
        {"id": "c", "name": "Harpic White & Shine Bleach Gel", "unit": "450ml", "price_nzd": 3.49},
        {"id": "d", "name": "Pams Washed White Potatoes", "unit": "4kg", "price_nzd": 13.99},
    ]
    out = await ShoppingListManager().search_products(
        "White wash potato", {PS: FakeClient(search_results=hits)}
    )
    assert [o["product_id"] for o in out[PS]] == ["b", "d"]
