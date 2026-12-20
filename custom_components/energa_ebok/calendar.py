"""Calendar of invoice due dates for the Energa Obrót eBOK integration."""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import PORTAL_URL, EnergaAccountData, EnergaInvoice
from .billing import awaiting_booking, paid, payable, zones
from .const import CONF_CALENDAR, CONF_SHOW_PAID
from .coordinator import EnergaConfigEntry, EnergaCoordinator
from .entity import AccountEntity, object_id

PARALLEL_UPDATES = 0

UNIQUE_ID_SUFFIX = "calendar"


def _pln(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}".replace(".", ",") + " zł"


def _kwh(value: float | None) -> str:
    return "-" if value is None else f"{value:g}".replace(".", ",") + " kWh"


def _kind(invoice: EnergaInvoice) -> str:
    """'faktura', or the document's own name for other documents (interest notes)."""
    if invoice.document_type == "NOT" or (invoice.title and "faktura" not in invoice.title.lower()):
        return invoice.title.lower() or "dokument"
    return "faktura"


def _describe(
    invoice: EnergaInvoice, data: EnergaAccountData, first_seen: datetime | None
) -> list[str]:
    lines = [
        f"{invoice.title}: {invoice.number}" if invoice.title else f"Faktura: {invoice.number}",
        f"Kwota: {_pln(invoice.amount)}",
        f"Do zapłaty: {_pln(invoice.to_pay)}",
    ]
    if invoice.interest:
        lines.append(f"Odsetki: {_pln(invoice.interest)}")
    if invoice.issue_date:
        lines.append(f"Data wystawienia: {invoice.issue_date:%d.%m.%Y}")
    if first_seen:
        lines.append(f"Pojawiło się w HA: {dt_util.as_local(first_seen):%d.%m.%Y %H:%M}")
    for part in invoice.ppes:
        period = ""
        if part.start and part.end:
            period = f" za {part.start:%d.%m.%Y} - {part.end:%d.%m.%Y}"
        line = f"Zużycie{period}: {_kwh(part.consumption)}"
        if zone_list := zones(part):
            line += " (" + ", ".join(f"{k} {_kwh(v)}" for k, v in zone_list.items()) + ")"
        lines.append(line)
    if invoice.payment_dates:
        lines.append("Wpłaty: " + ", ".join(f"{d:%d.%m.%Y}" for d in invoice.payment_dates))
    if data.bank_account:
        lines.append(f"Rachunek: {data.bank_account}")
    return lines


def invoice_events(
    data: EnergaAccountData, first_seen: dict[str, datetime | None], show_paid: bool
) -> list[CalendarEvent]:
    """All-day events on due dates.

    Only payable invoices have "do zapłaty" in the title, so reminders that
    filter on it skip invoices being booked and (with show_paid) paid ones.
    """
    events = []
    pending = awaiting_booking(data)
    settled = paid(data) if show_paid else []
    for invoice in payable(data) + pending + settled:
        if invoice.due_date is None:
            continue
        lines = _describe(invoice, data, first_seen.get(invoice.ident))
        if invoice in settled:
            lines.append("Status: opłacona")
            summary = f"Energa: {_kind(invoice)} {_pln(invoice.amount)} opłacona"
        elif invoice in pending:
            lines.append("Status: zapłacona, czeka na zaksięgowanie")
            summary = f"Energa: {_pln(invoice.amount)} zapłacone, czeka na zaksięgowanie"
        else:
            lines.append(f"Zapłać online: {PORTAL_URL}")
            summary = f"Energa: {_pln(invoice.to_pay)} do zapłaty"
        events.append(
            CalendarEvent(
                start=invoice.due_date,
                end=invoice.due_date + timedelta(days=1),
                summary=summary,
                description="\n".join(lines),
                uid=f"energa_invoice_{invoice.ident}",
            )
        )
    return sorted(events, key=lambda e: e.start)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EnergaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up a calendar per account, unless switched off."""
    if not entry.options.get(CONF_CALENDAR, True):
        return
    coordinator = entry.runtime_data
    show_paid = entry.options.get(CONF_SHOW_PAID, False)
    known: set[str] = set()

    @callback
    def add_entities() -> None:
        new = [
            InvoiceCalendar(coordinator, n, show_paid)
            for n in coordinator.data.accounts
            if n not in known
        ]
        known.update(coordinator.data.accounts)
        if new:
            async_add_entities(new)

    add_entities()
    entry.async_on_unload(coordinator.async_add_listener(add_entities))


class InvoiceCalendar(AccountEntity, CalendarEntity):
    """Due dates of invoices, built from the latest eBOK data."""

    _attr_translation_key = "invoices"

    def __init__(self, coordinator: EnergaCoordinator, account_number: str, show_paid: bool) -> None:
        """Initialize the calendar."""
        super().__init__(coordinator, account_number, UNIQUE_ID_SUFFIX)
        self._show_paid = show_paid
        self.entity_id = f"{Platform.CALENDAR}.{object_id(account_number, 'faktury')}"

    def _events(self) -> list[CalendarEvent]:
        if (data := self._data) is None:
            return []
        return invoice_events(data, self.coordinator.data.first_seen, self._show_paid)

    @property
    def event(self) -> CalendarEvent | None:
        """Current or next event."""
        today = dt_util.now().date()
        return next((e for e in self._events() if e.end > today), None)

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Events overlapping the requested range."""
        return [
            e
            for e in self._events()
            if dt_util.start_of_local_day(e.start) < end_date
            and dt_util.start_of_local_day(e.end) > start_date
        ]
