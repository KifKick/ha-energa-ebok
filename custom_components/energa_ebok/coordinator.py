"""Data update coordinator for the Energa Obrót eBOK integration."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    EnergaAccount,
    EnergaAccountData,
    EnergaAuthError,
    EnergaClient,
    EnergaError,
    history_range,
)
from .const import (
    CONF_UPDATE_INTERVAL,
    DEFAULT_UPDATE_INTERVAL,
    DETAILS_REFRESH_HOURS,
    DOMAIN,
    HISTORY_DAYS,
)

_LOGGER = logging.getLogger(__name__)

type EnergaConfigEntry = ConfigEntry[EnergaCoordinator]

STORAGE_VERSION = 1


@dataclass(slots=True)
class EnergaData:
    """Everything fetched in one update."""

    accounts: dict[str, EnergaAccountData]  # account number -> data
    # When Home Assistant first saw each invoice (document id -> time); None
    # for invoices already listed on the first run.
    first_seen: dict[str, datetime | None] = field(default_factory=dict)


@dataclass(slots=True)
class _Details:
    """Rarely changing data, kept between updates."""

    agreements: dict[str, Any] = field(default_factory=dict)  # ppe -> EnergaPpe
    bank_account: str | None = None
    fetched: datetime | None = None


def create_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """When each invoice first showed up."""
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}")


class EnergaCoordinator(DataUpdateCoordinator[EnergaData]):
    """Poll balance, invoices and payments; agreements every few hours."""

    config_entry: EnergaConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: EnergaConfigEntry, client: EnergaClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                minutes=entry.options.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL)
            ),
        )
        self.client = client
        self._details: dict[str, _Details] = {}
        self._store = create_store(hass, entry.entry_id)
        self._stored: dict[str, Any] = {}

    async def _async_setup(self) -> None:
        self._stored = await self._store.async_load() or {}

    async def _async_update_data(self) -> EnergaData:
        now = dt_util.utcnow()
        try:
            accounts = await self.client.get_accounts()
            result = {}
            for account in accounts:
                result[account.account_number] = await self._fetch_account(account, now)
        except EnergaAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except EnergaError as err:
            raise UpdateFailed(str(err)) from err

        first_seen = self._first_seen(result, now)
        await self._store.async_save(self._stored)
        return EnergaData(accounts=result, first_seen=first_seen)

    async def _fetch_account(self, account: EnergaAccount, now: datetime) -> EnergaAccountData:
        client = self.client
        details = self._details.setdefault(account.account_number, _Details())
        if details.fetched is None or now - details.fetched >= timedelta(
            hours=DETAILS_REFRESH_HOURS
        ):
            try:
                await client.update_agreements(account)
                details.agreements = {p.number: p for p in account.ppes}
                details.bank_account = await client.get_bank_account(account)
                details.fetched = now
            except EnergaAuthError:
                raise
            except EnergaError as err:
                if details.fetched is None:
                    raise
                _LOGGER.warning("Keeping previous agreements, update failed: %s", err)
        # Agreement details live on the PPE objects, which are new every update.
        for i, ppe in enumerate(account.ppes):
            if (known := details.agreements.get(ppe.number)) is not None and known is not ppe:
                known.address = ppe.address
                account.ppes[i] = known

        since, until = history_range(dt_util.now().date(), HISTORY_DAYS)
        data = EnergaAccountData(
            account=account,
            invoices=await client.get_invoices(account, since, until),
            payments=await client.get_payments(account, since, until),
            pending_payments=await client.get_pending_payments(account),
            bank_account=details.bank_account,
        )
        try:
            counts = (await client.get_unread_counts(account)).get("messages") or {}
            data.unread_messages = counts.get("unreadCount")
            data.messages = counts.get("totalCount")
        except EnergaAuthError:
            raise
        except EnergaError as err:
            _LOGGER.debug("Unread counts unavailable: %s", err)
        self._log_changes(data)
        return data

    def _first_seen(
        self, accounts: dict[str, EnergaAccountData], now: datetime
    ) -> dict[str, datetime | None]:
        """Remember when each invoice first showed up; forget unlisted ones."""
        known = self._stored.get("first_seen")
        stamp = None if known is None else now.isoformat()
        stored = {
            invoice.ident: (known or {}).get(invoice.ident, stamp)
            for data in accounts.values()
            for invoice in data.invoices
        }
        self._stored["first_seen"] = stored
        return {
            ident: dt_util.parse_datetime(value) if value else None
            for ident, value in stored.items()
        }

    def _log_changes(self, data: EnergaAccountData) -> None:
        """Log status changes of invoices - shows how long booking takes."""
        if self.data is None or (
            old := self.data.accounts.get(data.account.account_number)
        ) is None:
            return
        before = {i.ident: i.status for i in old.invoices}
        for invoice in data.invoices:
            if (status := before.get(invoice.ident)) is None:
                _LOGGER.debug("New invoice %s: %.2f", invoice.number, invoice.amount)
            elif status != invoice.status:
                _LOGGER.debug("Invoice %s: %s -> %s", invoice.number, status, invoice.status)
