"""Topping up a store trolley: never duplicate, never lower, leave extras alone."""

from __future__ import annotations

from custom_components.nz_grocery_compare.cart_builder import CartBuilder
from custom_components.nz_grocery_compare.foodstuffs import parse_cart

from .conftest import FakeClient


def _line(phrase, pid, wanted=1, by_weight=False, in_stock=True):
    return {"phrase": phrase, "product_id": pid, "wanted": wanted,
            "by_weight": by_weight, "in_stock": in_stock}


async def test_top_up_rules() -> None:
    client = FakeClient()
    client.trolley = {
        "BACON": {"quantity": 3},   # more than the list wants → leave alone
        "MILK": {"quantity": 1},    # less than wanted → raise to 2
        "CHOC": {"quantity": 1},    # not on the list → untouched
    }
    result = await CartBuilder().top_up(
        "paknsave",
        [
            _line("bacon", "BACON", 1),
            _line("milk", "MILK", 2),
            _line("bread", "BREAD", 1),
            _line("drumsticks 1.7kg", "DRUMS-KGM", 1.7, by_weight=True),
            _line("ham", "HAM", 1, in_stock=False),
        ],
        None,
        {"paknsave": client},
    )
    assert client.set_calls == [
        ("MILK", 2.0, False), ("BREAD", 1.0, False), ("DRUMS-KGM", 1.7, True),
    ]
    assert [a["phrase"] for a in result["already"]] == ["bacon"]
    assert [s["phrase"] for s in result["skipped"]] == ["ham"]
    assert result["added"][0] == {
        "phrase": "milk", "product_id": "MILK", "from": 1.0, "to": 2.0, "mode": "units",
    }


async def test_pressing_twice_changes_nothing_the_second_time() -> None:
    client = FakeClient()
    client.trolley = {"BREAD": {"quantity": 1}}
    result = await CartBuilder().top_up(
        "newworld", [_line("bread", "BREAD")], None, {"newworld": client}
    )
    assert result["added"] == [] and len(result["already"]) == 1
    assert getattr(client, "set_calls", []) == []


async def test_unreadable_trolley_stops_rather_than_guessing() -> None:
    class Broken(FakeClient):
        async def cart_lines(self):
            raise RuntimeError("boom")

    client = Broken()
    result = await CartBuilder().top_up(
        "paknsave", [_line("bread", "BREAD")], None, {"paknsave": client}
    )
    assert result["added"] == [] and result["errors"]
    assert getattr(client, "set_calls", []) == []


def test_parse_foodstuffs_cart_shapes() -> None:
    data = {"products": [
        {"productId": "5004378-EA-000", "quantity": 2, "name": "Spread", "saleType": "UNITS"},
        {"productId": "5105213-KGM-000", "quantity": 1.7, "saleType": "WEIGHT"},
        {"name": "no id"},
    ]}
    lines = parse_cart(data)
    assert lines["5004378-EA-000"] == {"quantity": 2.0, "name": "Spread", "by_weight": False}
    assert lines["5105213-KGM-000"]["by_weight"] is True
    assert len(lines) == 2
    assert parse_cart({"items": []}) == {} and parse_cart(None) == {}
