from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import NzGroceryCoordinator


class NzGroceryEntity(CoordinatorEntity[NzGroceryCoordinator]):
    """Base class for all NZ Grocery Compare entities.

    Entities hang off one service device so their IDs are prefixed
    (``sensor.grocery_compare_shopping_list``) and never collide with
    Basket Brain's while both are installed.
    """

    _attr_has_entity_name = True

    def __init__(self, coordinator: NzGroceryCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry_id = coordinator.entry.entry_id
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name="Grocery Compare",
            manufacturer="NZ Grocery Compare",
            entry_type=DeviceEntryType.SERVICE,
        )
