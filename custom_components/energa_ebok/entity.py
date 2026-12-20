"""Devices and base entities of the Energa Obrót eBOK integration."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from .api import PORTAL_URL, EnergaAccountData, EnergaPpe
from .const import DOMAIN, METER_DOMAINS
from .coordinator import EnergaCoordinator

MANUFACTURER = "Energa Obrót"


def object_id(*parts: str) -> str:
    """energa_obrot_<parts>, e.g. energa_obrot_1234567890_do_zaplaty.

    Set by the integration so ids do not depend on the device's area and name.
    Applies to new entities only; registered ids (also renamed ones) stay.
    """
    return slugify(" ".join(("energa_obrot", *parts)))


def ppe_key(ppe: EnergaPpe) -> str:
    """Meter number when known (as in Mój Licznik entity ids), else the PPE."""
    return ppe.meter_number or ppe.number


def account_device(account_number: str, meter_identifiers: set[tuple[str, str]]) -> DeviceInfo:
    """Device of a billing account: balance, invoices, payments.

    The Mój Licznik identifiers of the account's meters make HA list the
    meter devices under "Connected devices" (devices of other integrations
    sharing an identifier), the way a MAC address links network devices.
    """
    return DeviceInfo(
        identifiers={(DOMAIN, f"account_{account_number}"), *meter_identifiers},
        name=f"Energa Obrót {account_number}",
        manufacturer=MANUFACTURER,
        model="Konto rozliczeniowe",
        entry_type=DeviceEntryType.SERVICE,
        configuration_url=PORTAL_URL,
    )


def meter_match(
    domain: str,
    identifiers: set[tuple[str, str]],
    labels: tuple[str | None, ...],
    ppe: EnergaPpe,
) -> int | None:
    """How well a Mój Licznik device matches the metering point; lower is better.

    0: the PPE is its identifier (energa_my_meter), 1: the PPE is in its
    model or name (energa_mobile keeps it in the model), 2: only the meter
    number matches - the PPE stays the same when the meter is replaced.
    """
    own = {str(value) for d, value in identifiers if d == domain}
    if ppe.number in own:
        return 0
    if any(label and ppe.number in label for label in labels):
        return 1
    if ppe.meter_number and ppe.meter_number in own:
        return 2
    return None


def meter_devices(hass: HomeAssistant, ppe: EnergaPpe) -> list[dr.DeviceEntry]:
    """Devices of Mój Licznik integrations for the metering point, best first."""
    found: list[tuple[int, int, dr.DeviceEntry]] = []
    for device in dr.async_get(hass).devices.values():
        domains = {
            entry.domain
            for entry_id in device.config_entries
            if (entry := hass.config_entries.async_get_entry(entry_id)) is not None
        }
        for order, domain in enumerate(METER_DOMAINS):
            if domain in domains and (
                rank := meter_match(
                    domain, device.identifiers, (device.model, device.name), ppe
                )
            ) is not None:
                found.append((rank, order, device))
                break
    return [device for *_, device in sorted(found, key=lambda f: f[:2])]


def meter_identifiers(device: dr.DeviceEntry) -> set[tuple[str, str]]:
    """Mój Licznik identifiers of its device - shared to link devices."""
    return {i for i in device.identifiers if i[0] in METER_DOMAINS}


def ppe_device(ppe: EnergaPpe) -> DeviceInfo:
    """Own device of a metering point, used when no Mój Licznik integration has one."""
    return DeviceInfo(
        identifiers={(DOMAIN, f"ppe_{ppe.number}")},
        name=f"Energa {ppe_key(ppe)}",
        manufacturer=MANUFACTURER,
        model=f"PPE: {ppe.number}",
        configuration_url=PORTAL_URL,
    )


class AccountEntity(CoordinatorEntity[EnergaCoordinator]):
    """Entity of one billing account."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: EnergaCoordinator, account_number: str, key: str) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._account_number = account_number
        self._attr_unique_id = f"{account_number}_{key}"
        meters: set[tuple[str, str]] = set()
        if (data := coordinator.data.accounts.get(account_number)) is not None:
            for ppe in data.account.ppes:
                for device in meter_devices(coordinator.hass, ppe):
                    meters |= meter_identifiers(device)
        self._attr_device_info = account_device(account_number, meters)

    @property
    def _data(self) -> EnergaAccountData | None:
        return self.coordinator.data.accounts.get(self._account_number)

    @property
    def available(self) -> bool:
        """An account removed from the login becomes unavailable."""
        return super().available and self._data is not None


class PpeEntity(CoordinatorEntity[EnergaCoordinator]):
    """Entity of one metering point."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: EnergaCoordinator, account_number: str, ppe: EnergaPpe, key: str
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._account_number = account_number
        self._ppe_number = ppe.number
        self._attr_unique_id = f"ppe_{ppe.number}_{key}"
        # Join the meter's device of Energa My Meter like helpers do (e.g. the
        # utility meter): it stays that integration's device, and readings from
        # the DSO sit next to figures from the invoices. Since HA 2026 a device
        # cannot be shared by reusing another integration's identifiers.
        if devices := meter_devices(coordinator.hass, ppe):
            self.device_entry = devices[0]
        else:
            self._attr_device_info = ppe_device(ppe)

    @property
    def _data(self) -> EnergaAccountData | None:
        return self.coordinator.data.accounts.get(self._account_number)

    @property
    def _ppe(self) -> EnergaPpe | None:
        if (data := self._data) is None:
            return None
        return next((p for p in data.account.ppes if p.number == self._ppe_number), None)

    @property
    def available(self) -> bool:
        """A metering point that left the account becomes unavailable."""
        return super().available and self._ppe is not None
