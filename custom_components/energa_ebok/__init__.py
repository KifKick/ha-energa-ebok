"""Energa Obrót eBOK (ENERGA24) - balance, invoices and payments for electricity.

Complements Energa My Meter (energa_mobile), which reads the meter at the DSO:
this integration adds the seller's side - what was billed and what is due.
"""

from __future__ import annotations

import aiohttp
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import EnergaClient
from .calendar import UNIQUE_ID_SUFFIX
from .const import CONF_CALENDAR, DOMAIN, METER_DOMAINS
from .coordinator import EnergaConfigEntry, EnergaCoordinator, create_store

PLATFORMS = [Platform.BINARY_SENSOR, Platform.CALENDAR, Platform.SENSOR]


def create_client(hass: HomeAssistant, username: str, password: str) -> EnergaClient:
    """Client with its own cookie jar (Keycloak keeps the login in cookies).

    HA closes the HTTP session on shutdown - closing it ourselves is not allowed.
    """
    session = async_create_clientsession(hass, cookie_jar=aiohttp.CookieJar())
    return EnergaClient(session, username, password)


async def async_setup_entry(hass: HomeAssistant, entry: EnergaConfigEntry) -> bool:
    """Set up Energa Obrót eBOK from a config entry."""
    client = create_client(hass, entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD])
    coordinator = EnergaCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    if not entry.options.get(CONF_CALENDAR, True):
        _remove_calendars(hass, entry)
    _leave_meter_duplicates(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EnergaConfigEntry) -> bool:
    """Unload a config entry (also needed to reload it after changing the options)."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: EnergaConfigEntry) -> None:
    """Delete the first-seen times."""
    await create_store(hass, entry.entry_id).async_remove()


def _remove_calendars(hass: HomeAssistant, entry: EnergaConfigEntry) -> None:
    """Remove calendars switched off in the options."""
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.domain == Platform.CALENDAR and entity.unique_id.endswith(f"_{UNIQUE_ID_SUFFIX}"):
            registry.async_remove(entity.entity_id)


def _leave_meter_duplicates(hass: HomeAssistant, entry: EnergaConfigEntry) -> None:
    """Drop devices that 0.1.0 created with only Mój Licznik identifiers.

    HA made them separate devices instead of joining the meter's one; once
    this entry leaves them, HA deletes them. Account devices also carry the
    meter's identifier (to link them), but have their own one too.
    """
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        domains = {domain for domain, _ in device.identifiers}
        if domains & set(METER_DOMAINS) and DOMAIN not in domains:
            registry.async_update_device(device.id, remove_config_entry_id=entry.entry_id)
