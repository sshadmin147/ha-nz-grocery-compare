"""Splitting the shop: each item to its cheapest store, unless you choose."""

from __future__ import annotations

from custom_components.nz_grocery_compare.coordinator import NzGroceryCoordinator as C


class _Stub:
    quantity_for = C.quantity_for
    line_total = C.line_total
    each_grams = C.each_grams
    _buyable = C._buyable
    assigned_store = C.assigned_store
    split_plan = C.split_plan
    _trolley_view = C._trolley_view

    def __init__(self, prices, choice=None):
        self.data = {"prices": prices}
        self.active_chains = ["paknsave", "newworld"]
        self.quantities = {}
        self.store_choice = choice or {}
        self.carted = {}
        self.trolleys = {}


def _p(price, **kw):
    return {"price_nzd": price, "in_stock": True, **kw}


PRICES = {
    "bacon 800g": {"paknsave": _p(11.99), "newworld": _p(13.49)},
    "vegemite": {"paknsave": _p(5.09), "newworld": _p(4.50)},
    "drumsticks 1.7kg": {"paknsave": _p(4.89, by_weight=True), "newworld": None},
}


def test_each_item_goes_to_its_cheapest_store() -> None:
    plan = _Stub(PRICES).split_plan()
    assert plan["stores"]["paknsave"]["items"] == ["bacon 800g", "drumsticks 1.7kg"]
    assert plan["stores"]["newworld"]["items"] == ["vegemite"]
    assert plan["stores"]["paknsave"]["total"] == 11.99 + 8.31
    assert plan["split_total"] == round(11.99 + 8.31 + 4.50, 2)
    # New World is missing drumsticks, so PAK'nSAVE is the only full single shop.
    assert plan["best_single"] == "paknsave"
    assert plan["saving"] == round((11.99 + 5.09 + 8.31) - plan["split_total"], 2)


def test_manual_choice_wins_when_buyable() -> None:
    stub = _Stub(PRICES, {"vegemite": "paknsave", "drumsticks 1.7kg": "newworld"})
    assert stub.assigned_store("vegemite") == "paknsave"
    # Not stocked at New World — falls back to the cheapest store that has it.
    assert stub.assigned_store("drumsticks 1.7kg") == "paknsave"


def test_out_of_stock_is_not_assigned() -> None:
    prices = {"milk": {"paknsave": _p(3.0, in_stock=False), "newworld": _p(3.5)}}
    assert _Stub(prices).assigned_store("milk") == "newworld"


async def test_not_at_store_is_never_searched() -> None:
    from custom_components.nz_grocery_compare.resolver import (
        NOT_AT_STORE,
        ShoppingListManager,
    )

    from .conftest import FakeClient

    mgr = ShoppingListManager()
    mgr.pin_alias("Medallion Middle Bacon 800g", "newworld", "2-EA-000")
    mgr.pin_alias("Medallion Middle Bacon 800g", "paknsave", NOT_AT_STORE)
    ps = FakeClient(search_results=[{"id": "X", "name": "Middle Bacon", "price_nzd": 5}])
    nw = FakeClient()
    out = await mgr.resolve_all(
        None, clients={"paknsave": ps, "newworld": nw}, primary_chain="paknsave",
        phrases=["Medallion Middle Bacon 800g"],
    )
    row = out["Medallion Middle Bacon 800g"]
    assert row["paknsave"] is None
    assert row["newworld"]["product_id"] == "2-EA-000"
    assert ps.searched == [] and ps.barcode_searched == []
    assert mgr.not_at_store("medallion middle bacon 800g", "paknsave")


def test_offer_price_overrides_shelf_price() -> None:
    stub = _Stub({})
    stub._offers = {"newworld": {"5002127-EA-000": (1.89, 2.79)}}
    prices = {"tomatoes": {"newworld": {
        "product_id": "5002127-EA-000", "price_nzd": 2.79, "unit_price": 6.98,
    }, "paknsave": None}}
    C._apply_offers(stub, prices)
    row = prices["tomatoes"]["newworld"]
    assert row["price_nzd"] == 1.89 and row["was_price_nzd"] == 2.79
    assert row["deal"] == "club" and row["unit_price"] == 4.73


def test_loose_produce_bought_by_count() -> None:
    prices = {"white washed potatoes": {
        "paknsave": _p(3.49, by_weight=True, product_id="5045849-KGM-000"),
        "newworld": None,
    }}
    stub = _Stub(prices)
    stub.wanted_amount = C.wanted_amount.__get__(stub)
    stub.quantities = {"white washed potatoes": 7}
    # By weight (default): 7 kg.
    assert stub.line_total("white washed potatoes", prices["white washed potatoes"]["paknsave"]) == 24.43
    # By count at ~200 g each: 7 × 0.2 kg × $3.49 ≈ $4.89, and 7 whole units.
    stub.buy_each = {"white washed potatoes": 200}
    assert stub.line_total("white washed potatoes", prices["white washed potatoes"]["paknsave"]) == 4.89
    assert stub.wanted_amount("white washed potatoes", "paknsave") == (7.0, False)
