"""Sensors for the Energa Obrót eBOK integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, Platform, UnitOfEnergy
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import EnergaAccountData, EnergaPpe
from .billing import (
    LIST_LIMIT,
    awaiting_booking,
    invoice_summary,
    last_invoice,
    overdue,
    payable,
    ppe_invoices,
    price_average,
    zones,
)
from .coordinator import EnergaConfigEntry, EnergaCoordinator
from .entity import AccountEntity, PpeEntity, object_id, ppe_key

PARALLEL_UPDATES = 0

CURRENCY = "PLN"
PRICE_UNIT = f"{CURRENCY}/{UnitOfEnergy.KILO_WATT_HOUR}"

type SensorValue = str | int | float | date | None


def _today() -> date:
    return dt_util.now().date()


# ------------------------------------------------------------------ account


@dataclass(frozen=True, kw_only=True)
class AccountSensorDescription(SensorEntityDescription):
    """Describes a sensor of a billing account."""

    object_id: str  # Polish, like the rest of the entity id
    value_fn: Callable[[EnergaAccountData], SensorValue]
    attrs_fn: Callable[[EnergaAccountData], dict[str, Any]] = lambda _: {}


def _monetary(
    key: str,
    oid: str,
    value_fn: Callable[[EnergaAccountData], SensorValue],
    attrs_fn: Callable[[EnergaAccountData], dict[str, Any]] = lambda _: {},
) -> AccountSensorDescription:
    return AccountSensorDescription(
        key=key,
        translation_key=key,
        object_id=oid,
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY,
        suggested_display_precision=2,
        value_fn=value_fn,
        attrs_fn=attrs_fn,
    )


def _balance_attrs(d: EnergaAccountData) -> dict[str, Any]:
    return {
        "account_number": d.account.account_number,
        "client_number": d.account.client_number,
        "bank_account": d.bank_account,
        "payment_processing": d.account.payment_processing,
    }


def _due_attrs(d: EnergaAccountData) -> dict[str, Any]:
    if not (invoices := payable(d)):
        return {}
    return {
        "amount": invoices[0].to_pay,
        "invoice": invoices[0].number,
        "total": round(sum(i.to_pay for i in invoices), 2),
    }


def _last_invoice_attrs(d: EnergaAccountData) -> dict[str, Any]:
    if (invoice := last_invoice(d)) is None:
        return {}
    return {
        **invoice_summary(invoice),
        "invoices": [invoice_summary(i) for i in d.invoices[:LIST_LIMIT]],
    }


def _last_payment_attrs(d: EnergaAccountData) -> dict[str, Any]:
    if not d.payments:
        return {}
    return {
        "date": d.payments[0].date,
        "type": d.payments[0].kind,
        "payments": [
            {"date": p.date, "amount": p.amount, "type": p.kind}
            for p in d.payments[:LIST_LIMIT]
        ],
    }


ACCOUNT_SENSORS: tuple[AccountSensorDescription, ...] = (
    _monetary("balance", "do_zaplaty", lambda d: d.account.balance, _balance_attrs),
    AccountSensorDescription(
        key="due_date",
        translation_key="due_date",
        object_id="termin_platnosci",
        device_class=SensorDeviceClass.DATE,
        value_fn=lambda d: i[0].due_date if (i := payable(d)) else None,
        attrs_fn=_due_attrs,
    ),
    _monetary(
        "overdue",
        "zaleglosci",
        lambda d: round(sum(i.to_pay for i in overdue(d, _today())), 2),
        lambda d: {"since": i[0].due_date if (i := overdue(d, _today())) else None},
    ),
    _monetary(
        "awaiting_booking",
        "czeka_na_zaksiegowanie",
        lambda d: round(sum(i.to_pay or i.amount for i in awaiting_booking(d)), 2),
        lambda d: {
            "invoices": [i.number for i in awaiting_booking(d)],
            "pending_online_payments": len(d.pending_payments),
        },
    ),
    _monetary(
        "last_invoice",
        "ostatnia_faktura",
        lambda d: i.amount if (i := last_invoice(d)) else None,
        _last_invoice_attrs,
    ),
    _monetary(
        "last_payment",
        "ostatnia_wplata",
        lambda d: d.payments[0].amount if d.payments else None,
        _last_payment_attrs,
    ),
    AccountSensorDescription(
        key="unread_messages",
        translation_key="unread_messages",
        object_id="nieprzeczytane_wiadomosci",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.unread_messages,
        attrs_fn=lambda d: {"total": d.messages},
    ),
)


class AccountSensor(AccountEntity, SensorEntity):
    """Balance, invoices and payments of a billing account."""

    entity_description: AccountSensorDescription

    def __init__(
        self,
        coordinator: EnergaCoordinator,
        account_number: str,
        description: AccountSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, account_number, description.key)
        self.entity_description = description
        self.entity_id = f"{Platform.SENSOR}.{object_id(account_number, description.object_id)}"

    @property
    def native_value(self) -> SensorValue:
        """Return the value."""
        return self.entity_description.value_fn(data) if (data := self._data) else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra attributes."""
        return self.entity_description.attrs_fn(data) if (data := self._data) else {}


# --------------------------------------------------------------- metering point


@dataclass(frozen=True, kw_only=True)
class PpeSensorDescription(SensorEntityDescription):
    """Describes a sensor of a metering point."""

    object_id: str
    value_fn: Callable[[EnergaAccountData, EnergaPpe], SensorValue]
    attrs_fn: Callable[[EnergaAccountData, EnergaPpe], dict[str, Any]] = lambda *_: {}


def _consumption_attrs(d: EnergaAccountData, ppe: EnergaPpe) -> dict[str, Any]:
    if not (parts := ppe_invoices(d, ppe.number)):
        return {}
    last = parts[0]
    attrs: dict[str, Any] = {
        "invoice": last.invoice.number,
        "period_start": last.part.start,
        "period_end": last.part.end,
        "zones": zones(last.part),
    }
    if last.part.start and last.part.end and (days := (last.part.end - last.part.start).days):
        attrs["days"] = days
        attrs["daily_average"] = round((last.part.consumption or 0) / days, 2)
    attrs["history"] = [
        {
            "invoice": p.invoice.number,
            "period_start": p.part.start,
            "period_end": p.part.end,
            "consumption": p.part.consumption,
            "amount": p.part.amount,
        }
        for p in parts[:LIST_LIMIT]
    ]
    return attrs


def _last_price(d: EnergaAccountData, ppe: EnergaPpe) -> float | None:
    part = next((p for p in ppe_invoices(d, ppe.number) if p.price is not None), None)
    return round(part.price, 4) if part and part.price is not None else None


def _last_price_attrs(d: EnergaAccountData, ppe: EnergaPpe) -> dict[str, Any]:
    part = next((p for p in ppe_invoices(d, ppe.number) if p.price is not None), None)
    if part is None:
        return {}
    return {
        "invoice": part.invoice.number,
        "period_start": part.part.start,
        "period_end": part.part.end,
        "amount": part.part.amount,
        "net_amount": part.part.net_amount,
        "consumption": part.part.consumption,
        "net_price": round(part.net_price, 4) if part.net_price is not None else None,
    }


def _average_price(d: EnergaAccountData, ppe: EnergaPpe) -> float | None:
    avg = price_average(d, ppe.number, _today())
    return round(avg.price, 4) if avg and avg.price is not None else None


def _average_price_attrs(d: EnergaAccountData, ppe: EnergaPpe) -> dict[str, Any]:
    if (avg := price_average(d, ppe.number, _today())) is None:
        return {}
    return {
        "period_start": avg.start,
        "period_end": avg.end,
        "invoices": avg.invoices,
        "amount": avg.amount,
        "net_amount": avg.net_amount,
        "consumption": avg.consumption,
        "net_price": round(avg.net_price, 4) if avg.net_price is not None else None,
    }


def _agreement_attrs(_: EnergaAccountData, ppe: EnergaPpe) -> dict[str, Any]:
    return {
        "ppe": ppe.number,
        "meter_number": ppe.meter_number,
        "address": str(ppe.address),
        "tariff": ppe.tariff,
        "agreement_number": ppe.agreement_number,
        "agreement_type": ppe.agreement_type,
        "agreement_sign_date": ppe.agreement_sign_date,
        "contracted_capacity": ppe.contracted_capacity,
        "settlement_period": ppe.settlement_period,
        "meter_type": ppe.meter_type,
        "meter_phase": ppe.meter_phase,
        "invoice_type": ppe.invoice_type,
    }


PPE_SENSORS: tuple[PpeSensorDescription, ...] = (
    PpeSensorDescription(
        key="invoice_consumption",
        translation_key="invoice_consumption",
        object_id="zuzycie_z_faktury",
        # The energy of one billing period - no state class, so the Energy
        # dashboard does not offer it as a meter (Energa My Meter is the meter).
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=0,
        value_fn=lambda d, ppe: p[0].part.consumption if (p := ppe_invoices(d, ppe.number)) else None,
        attrs_fn=_consumption_attrs,
    ),
    PpeSensorDescription(
        key="invoice_price",
        translation_key="invoice_price",
        object_id="cena_z_faktury",
        native_unit_of_measurement=PRICE_UNIT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=4,
        value_fn=_last_price,
        attrs_fn=_last_price_attrs,
    ),
    PpeSensorDescription(
        key="average_price",
        translation_key="average_price",
        object_id="srednia_cena_12_miesiecy",
        native_unit_of_measurement=PRICE_UNIT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=4,
        value_fn=_average_price,
        attrs_fn=_average_price_attrs,
    ),
    PpeSensorDescription(
        key="agreement",
        translation_key="agreement",
        object_id="umowa",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda _, ppe: ppe.product or ppe.tariff,
        attrs_fn=_agreement_attrs,
    ),
)


class PpeSensor(PpeEntity, SensorEntity):
    """Figures of one metering point taken from its invoices."""

    entity_description: PpeSensorDescription

    def __init__(
        self,
        coordinator: EnergaCoordinator,
        account_number: str,
        ppe: EnergaPpe,
        description: PpeSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, account_number, ppe, description.key)
        self.entity_description = description
        self.entity_id = f"{Platform.SENSOR}.{object_id(ppe_key(ppe), description.object_id)}"

    @property
    def native_value(self) -> SensorValue:
        """Return the value."""
        if (data := self._data) is None or (ppe := self._ppe) is None:
            return None
        return self.entity_description.value_fn(data, ppe)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra attributes."""
        if (data := self._data) is None or (ppe := self._ppe) is None:
            return {}
        return self.entity_description.attrs_fn(data, ppe)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EnergaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up sensors, also for accounts and metering points that appear later."""
    coordinator = entry.runtime_data
    known: set[tuple[str, ...]] = set()

    @callback
    def add_entities() -> None:
        new: list[SensorEntity] = []
        for number, data in coordinator.data.accounts.items():
            if ("account", number) not in known:
                known.add(("account", number))
                new.extend(AccountSensor(coordinator, number, d) for d in ACCOUNT_SENSORS)
            for ppe in data.account.ppes:
                if ("ppe", ppe.number) not in known:
                    known.add(("ppe", ppe.number))
                    new.extend(PpeSensor(coordinator, number, ppe, d) for d in PPE_SENSORS)
        if new:
            async_add_entities(new)

    add_entities()
    entry.async_on_unload(coordinator.async_add_listener(add_entities))
