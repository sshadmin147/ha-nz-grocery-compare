from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import ALL_CHAINS, CHAIN_NEWWORLD, CHAIN_PAKNSAVE, CHAIN_WOOLWORTHS
from .coordinator import NzGroceryConfigEntry, NzGroceryCoordinator
from .entity import NzGroceryEntity
from .sizing import parse_request, search_url


@dataclass(frozen=True, kw_only=True)
class NzGrocerySensorDescription(SensorEntityDescription):
    value_fn: Callable[[dict[str, Any]], float | int | None]


SENSORS: tuple[NzGrocerySensorDescription, ...] = (
    NzGrocerySensorDescription(
        key="basket_total_woolworths",
        translation_key="basket_total_woolworths",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="NZD",
        suggested_display_precision=2,
        value_fn=lambda data: data.get("basket_totals", {}).get(CHAIN_WOOLWORTHS),
    ),
    NzGrocerySensorDescription(
        key="basket_total_paknsave",
        translation_key="basket_total_paknsave",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="NZD",
        suggested_display_precision=2,
        value_fn=lambda data: data.get("basket_totals", {}).get(CHAIN_PAKNSAVE),
    ),
    NzGrocerySensorDescription(
        key="basket_total_newworld",
        translation_key="basket_total_newworld",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="NZD",
        suggested_display_precision=2,
        value_fn=lambda data: data.get("basket_totals", {}).get(CHAIN_NEWWORLD),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NzGroceryConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up NZ Grocery Compare sensors."""
    coordinator = entry.runtime_data

    entities: list[SensorEntity] = [
        NzGrocerySensor(coordinator, description) for description in SENSORS
    ]
    entities.append(NzGroceryShoppingListSensor(coordinator))
    entities.append(NzGroceryPendingCartSensor(coordinator))
    entities.extend(
        NzGroceryChainItemsSensor(coordinator, chain) for chain in ALL_CHAINS
    )

    entities.append(NzGrocerySpecialsAlertsSensor(coordinator))

    async_add_entities(entities)


class NzGrocerySensor(NzGroceryEntity, SensorEntity):
    entity_description: NzGrocerySensorDescription

    def __init__(
        self,
        coordinator: NzGroceryCoordinator,
        description: NzGrocerySensorDescription,
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | int | None:
        return self.entity_description.value_fn(self.coordinator.data or {})


class NzGroceryShoppingListSensor(NzGroceryEntity, SensorEntity):
    """One tile carrying the whole shopping list and each item's price per shop.

    The state is how many items are on the list; the full per-item, per-shop
    breakdown lives in the attributes so nothing has to be added or removed as
    the list changes.
    """

    _attr_translation_key = "shopping_list"

    def __init__(self, coordinator: NzGroceryCoordinator) -> None:
        super().__init__(coordinator, "shopping_list")

    @property
    def native_value(self) -> int:
        return len(self.coordinator.items)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Per-item, per-shop breakdown: what was matched, size, unit price, link.

        Flat `<chain>`, `<chain>_name` and `<chain>_confidence` keys are kept
        for anything built against Basket Brain; the card reads the richer
        `stores` block and `options` (the size-ranked shortlist).
        """
        data = self.coordinator.data or {}
        prices = data.get("prices", {})
        shortlists = data.get("shortlists", {})
        resolver = self.coordinator.resolver
        items = []
        # Every list item, in list order — including ones not priced yet or
        # not found anywhere, so they can still be seen and removed.
        for phrase in self.coordinator.items:
            per_chain = prices.get(phrase) or {}
            requested = parse_request(phrase)
            row: dict[str, Any] = {
                "item": phrase,
                "search_text": requested.text,
                "requested_size": _requested_label(requested),
                "quantity": self.coordinator.quantity_for(phrase),
                "stores": {},
                "options": shortlists.get(phrase, {}),
                "each_grams": self.coordinator.each_grams(phrase),
                "assigned": self.coordinator.assigned_store(phrase),
                "assigned_by_you": phrase in self.coordinator.store_choice,
            }
            for chain in self.coordinator.active_chains or ALL_CHAINS:
                entry = per_chain.get(chain)
                row[chain] = entry.get("price_nzd") if entry else None
                row[f"{chain}_name"] = entry.get("name") if entry else None
                row[f"{chain}_confidence"] = entry.get("confidence") if entry else None
                row["stores"][chain] = {
                    **(entry or {}),
                    "found": bool(entry),
                    "line_total": self.coordinator.line_total(phrase, entry),
                    "locked": resolver.has_alias(phrase, chain)
                    and not resolver.not_at_store(phrase, chain),
                    "not_here": resolver.not_at_store(phrase, chain),
                    "search_url": search_url(chain, requested.text or phrase),
                }
            items.append(row)
        return {
            "items": items,
            "chains": self.coordinator.active_chains,
            "totals": data.get("basket_totals", {}),
            "split": self.coordinator.split_plan(),
            "primary_chain": data.get("primary_chain"),
            # Chains that dropped out of this update. The card uses this to
            # say so plainly instead of showing a silently empty row.
            "degraded_chains": data.get("degraded_chains", []),
        }


def _requested_label(requested) -> str | None:
    if not requested.has_size:
        return None
    value, unit = requested.size, requested.unit
    if unit == "g":
        return f"{value / 1000:g}kg" if value >= 1000 else f"{value:g}g"
    if unit == "ml":
        return f"{value / 1000:g}L" if value >= 1000 else f"{value:g}ml"
    return f"{value:g}pk"


class NzGroceryPendingCartSensor(NzGroceryEntity, SensorEntity):
    """The cart that has been staged and is waiting for someone to approve it.

    Until now the staged cart only existed in a persistent notification, so a
    dashboard had no way to show it. The state is the shop the cart is staged
    at (or "none"), and everything needed to render an approval prompt — total,
    items, what was dropped for being out of stock — is in the attributes.
    """

    _attr_translation_key = "pending_cart"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["none", *ALL_CHAINS]

    def __init__(self, coordinator: NzGroceryCoordinator) -> None:
        super().__init__(coordinator, "pending_cart")

    @property
    def native_value(self) -> str:
        """Return the shop the cart is staged at, or "none"."""
        pending = self.coordinator.pending_cart
        return pending["chain"] if pending else "none"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the staged cart, or empty values when nothing is pending."""
        pending = self.coordinator.pending_cart
        if not pending:
            return {
                "total_nzd": None,
                "item_count": 0,
                "items": [],
                "out_of_stock": [],
                "staged_at": None,
            }
        return {
            "total_nzd": pending.get("total_nzd"),
            "item_count": len(pending.get("items", [])),
            "items": pending.get("items", []),
            "out_of_stock": pending.get("out_of_stock", []),
            "staged_at": pending.get("staged_at"),
        }


class NzGroceryChainItemsSensor(NzGroceryEntity, SensorEntity):
    """One tile per shop carrying its full priced item list.

    The state is how many list items were found (and priced) at that shop;
    the name + price for every item lives in the attributes, so a dashboard
    card (e.g. auto-entities or markdown) can render the whole basket for
    that one shop without any templating against the other shops' data.
    """

    def __init__(self, coordinator: NzGroceryCoordinator, chain: str) -> None:
        super().__init__(coordinator, f"items_{chain}")
        self._chain = chain
        self._attr_translation_key = f"items_{chain}"

    def _chain_items(self) -> list[dict[str, Any]]:
        """Return {name, price_nzd, confidence} for every priced list item.

        The card (Phase 5) needs `confidence` alongside the name to flag
        anything that came from a low-confidence search fallback.
        """
        data = self.coordinator.data or {}
        prices = data.get("prices", {})
        items = []
        for phrase, per_chain in prices.items():
            entry = per_chain.get(self._chain)
            if entry and entry.get("price_nzd") is not None:
                items.append({
                    "phrase": phrase,
                    "name": entry.get("name") or phrase,
                    "price_nzd": entry["price_nzd"],
                    "quantity": self.coordinator.quantity_for(phrase),
                    "confidence": entry.get("confidence"),
                })
        return items

    @property
    def native_value(self) -> int:
        return len(self._chain_items())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"items": self._chain_items()}


class NzGrocerySpecialsAlertsSensor(NzGroceryEntity, SensorEntity):
    """Count of the user's usual products that are currently on special.

    State is the number of usuals on special across all enabled chains.
    Attributes carry the full list so the card can render the specials face.
    """

    _attr_translation_key = "specials_alerts"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: NzGroceryCoordinator) -> None:
        super().__init__(coordinator, "specials_alerts")

    def _alerts(self) -> list[dict[str, Any]]:
        return (self.coordinator.data or {}).get("specials_alerts", [])

    @property
    def native_value(self) -> int:
        return len(self._alerts())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"items": self._alerts()}
