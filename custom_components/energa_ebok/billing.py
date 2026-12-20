"""Figures derived from invoices and payments (no Home Assistant imports)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from .api import EnergaAccountData, EnergaInvoice, EnergaInvoicePpe
from .const import ZONE_NAMES

LIST_LIMIT = 12


def payable(data: EnergaAccountData) -> list[EnergaInvoice]:
    """Invoices with something left to pay, oldest due first."""
    return sorted(
        (i for i in data.invoices if i.payable), key=lambda i: i.due_date or date.max
    )


def awaiting_booking(data: EnergaAccountData) -> list[EnergaInvoice]:
    """Invoices paid but not booked yet."""
    return [i for i in data.invoices if i.awaiting_booking]


def paid(data: EnergaAccountData) -> list[EnergaInvoice]:
    """Settled invoices."""
    return [i for i in data.invoices if i.status == "PAID"]


def overdue(data: EnergaAccountData, today: date) -> list[EnergaInvoice]:
    """Payable invoices past their due date."""
    return [i for i in payable(data) if i.due_date and i.due_date < today]


def last_invoice(data: EnergaAccountData) -> EnergaInvoice | None:
    """Newest invoice for electricity; interest notes only when nothing else exists."""
    return next((i for i in data.invoices if i.ppes), data.invoices[0] if data.invoices else None)


def zones(part: EnergaInvoicePpe) -> dict[str, float]:
    """Consumption per time zone with Polish names."""
    return {ZONE_NAMES.get(k, k.lower()): v for k, v in part.zones.items()}


def invoice_summary(invoice: EnergaInvoice) -> dict[str, Any]:
    """Invoice as a state attribute."""
    summary: dict[str, Any] = {
        "number": invoice.number,
        "title": invoice.title,
        "issue_date": invoice.issue_date,
        "due_date": invoice.due_date,
        "amount": invoice.amount,
        "to_pay": invoice.to_pay,
        "status": invoice.status,
    }
    if invoice.payment_dates:
        summary["payment_dates"] = invoice.payment_dates
    if invoice.ppes:
        summary["consumption"] = sum(p.consumption or 0 for p in invoice.ppes)
        summary["period_start"] = min((p.start for p in invoice.ppes if p.start), default=None)
        summary["period_end"] = max((p.end for p in invoice.ppes if p.end), default=None)
    return summary


@dataclass(slots=True)
class PpeInvoice:
    """A metering point's part of one invoice."""

    invoice: EnergaInvoice
    part: EnergaInvoicePpe

    @property
    def price(self) -> float | None:
        """Gross amount per kWh, fixed charges included."""
        if self.part.amount is None or not self.part.consumption:
            return None
        return self.part.amount / self.part.consumption

    @property
    def net_price(self) -> float | None:
        """Net amount per kWh."""
        if self.part.net_amount is None or not self.part.consumption:
            return None
        return self.part.net_amount / self.part.consumption


def ppe_invoices(data: EnergaAccountData, ppe: str) -> list[PpeInvoice]:
    """The metering point's parts of invoices, newest first."""
    return [
        PpeInvoice(invoice, part)
        for invoice in data.invoices
        for part in invoice.ppes
        if part.ppe == ppe
    ]


@dataclass(slots=True)
class PriceAverage:
    """Gross cost of energy over a period, fixed charges included."""

    amount: float
    net_amount: float
    consumption: float
    invoices: int
    start: date | None
    end: date | None

    @property
    def price(self) -> float | None:
        return self.amount / self.consumption if self.consumption else None

    @property
    def net_price(self) -> float | None:
        return self.net_amount / self.consumption if self.consumption else None


def price_average(data: EnergaAccountData, ppe: str, today: date, days: int = 365) -> PriceAverage | None:
    """Average over the invoices whose billing period ended in the last `days` days."""
    since = today - timedelta(days=days)
    parts = [
        p
        for p in ppe_invoices(data, ppe)
        if (p.part.end or p.invoice.issue_date or date.min) > since
        and p.part.amount is not None
        and p.part.consumption is not None
    ]
    if not parts:
        return None
    return PriceAverage(
        amount=round(sum(p.part.amount or 0 for p in parts), 2),
        net_amount=round(sum(p.part.net_amount or 0 for p in parts), 2),
        consumption=sum(p.part.consumption or 0 for p in parts),
        invoices=len(parts),
        start=min((p.part.start for p in parts if p.part.start), default=None),
        end=max((p.part.end for p in parts if p.part.end), default=None),
    )
