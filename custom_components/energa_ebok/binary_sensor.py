"""Binary sensors for the Energa Obrót eBOK integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .billing import overdue
from .coordinator import EnergaConfigEntry, EnergaCoordinator
from .entity import AccountEntity, object_id

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EnergaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up binary sensors, also for accounts that appear later."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def add_entities() -> None:
        new = [OverdueBinarySensor(coordinator, n) for n in coordinator.data.accounts if n not in known]
        known.update(coordinator.data.accounts)
        if new:
            async_add_entities(new)

    add_entities()
    entry.async_on_unload(coordinator.async_add_listener(add_entities))


class OverdueBinarySensor(AccountEntity, BinarySensorEntity):
    """On when an invoice is unpaid after its due date."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "overdue"

    def __init__(self, coordinator: EnergaCoordinator, account_number: str) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator, account_number, "overdue_problem")
        self.entity_id = f"{Platform.BINARY_SENSOR}.{object_id(account_number, 'zalegla_platnosc')}"

    @property
    def is_on(self) -> bool | None:
        """Return true if something is overdue."""
        if (data := self._data) is None:
            return None
        return bool(overdue(data, dt_util.now().date()))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the overdue invoices."""
        if (data := self._data) is None:
            return {}
        return {"invoices": [i.number for i in overdue(data, dt_util.now().date())]}
