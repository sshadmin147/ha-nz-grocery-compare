"""The grocery list belongs to the integration, not Home Assistant's shopping list."""

from __future__ import annotations

from custom_components.nz_grocery_compare.coordinator import NzGroceryCoordinator as C


class _Store:
    def __init__(self):
        self.saved = None

    async def async_save(self, data):
        self.saved = data

    def async_delay_save(self, fn, delay):
        self.saved = fn()


class _Resolver:
    def __init__(self):
        self.shortlists = {}

    def prune_shortlists(self, live):
        self.shortlists = {p: v for p, v in self.shortlists.items() if p in live}


class _Stub:
    _find_item = C._find_item
    _append_item = C._append_item
    async_add_item = C.async_add_item
    async_remove_item = C.async_remove_item
    quantity_for = C.quantity_for
    _drop_from_data = C._drop_from_data
    _compute_basket_totals = C._compute_basket_totals
    line_total = C.line_total
    each_grams = C.each_grams
    _snapshot = C._snapshot

    def __init__(self):
        self.items, self.quantities, self.store_choice, self.carted = [], {}, {}, {}
        self.buy_each = {}
        self._each_store = _Store()
        self._list_store = _Store()
        self._qty_store = _Store()
        self._choice_store = _Store()
        self._carted_store = _Store()
        self._snapshot_store = _Store()
        self._resolution_cache = {}
        self.resolver = _Resolver()
        self.data = {}
        self.refreshes = 0

    async def async_set_quantity(self, phrase, qty):
        self.quantities[phrase] = qty

    async def async_request_refresh(self):
        self.refreshes += 1

    def forget_resolution(self, phrase=None):
        self._resolution_cache.pop(phrase, None)

    def async_set_updated_data(self, data):
        self.data = data


async def test_add_dedupes_and_bumps_quantity() -> None:
    c = _Stub()
    assert await c.async_add_item("  middle  bacon 800g ") == "middle bacon 800g"
    await c.async_add_item("Middle Bacon 800g")
    assert c.items == ["middle bacon 800g"]
    assert c.quantities["middle bacon 800g"] == 2
    assert c._list_store.saved == {"items": ["middle bacon 800g"]}


async def test_remove_forgets_everything_for_that_item_only() -> None:
    c = _Stub()
    await c.async_add_item("bacon")
    await c.async_add_item("milk")
    c.quantities = {"bacon": 3, "milk": 2}
    c.store_choice = {"bacon": "newworld"}
    c.carted = {"paknsave": {"bacon": "t", "milk": "t"}}
    c.data = {"prices": {"bacon": {}, "milk": {}}, "resolved": {"bacon": {}, "milk": {}}}
    await c.async_remove_item("BACON")
    assert c.items == ["milk"]
    assert c.quantities == {"milk": 2}
    assert c.store_choice == {}
    assert c.carted == {"paknsave": {"milk": "t"}}
    assert set(c.data["prices"]) == {"milk"}
