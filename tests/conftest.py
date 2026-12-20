"""Shared sample data. All numbers are made up."""

from __future__ import annotations

from typing import Any

import pytest

PPE = "590000000000000001"
METER = "10000001"


def invoice_raw(
    number: str,
    *,
    status: str = "PAID",
    amount: str = "100.00",
    to_pay: str = "0",
    issue: str = "2026-11-20",
    due: str = "2026-12-04",
    ppes: list[dict[str, Any]] | None = None,
    title: str = "Faktura rozliczeniowa",
) -> dict[str, Any]:
    return {
        "documentId": f"id-{number}",
        "invoiceNumber": number,
        "documentTitle": title,
        "documentType": "FES",
        "issueDate": f"{issue}T00:00:00",
        "paymentDate": due,
        "invoiceAmount": amount,
        "payment": to_pay,
        "accruedInterest": "0",
        "status": status,
        "dateOfPayments": [],
        "ppes": ppes if ppes is not None else [],
    }


def ppe_part(
    start: str, end: str, amount: str, net: str, consumption: str, zones: dict[str, str]
) -> dict[str, Any]:
    return {
        "ppeNumber": PPE,
        "startDate": start,
        "endDate": end,
        "amount": amount,
        "invoicePositionPrice": net,
        "invoicePositionTaxRate": amount,
        "consumption": consumption,
        "measurmentUnit": "kWh",
        "consumptions": [{"meterTimeFrame": k, "quantity": v} for k, v in zones.items()],
    }


@pytest.fixture
def invoices_raw() -> list[dict[str, Any]]:
    """Newest first, as the API returns them."""
    return [
        invoice_raw(
            "1/FES/00003",
            status="PAYABLE",
            amount="394.40",
            to_pay="394.40",
            issue="2026-12-19",
            due="2027-01-04",
            ppes=[ppe_part("2026-11-17", "2026-12-18", "394.40", "320.65", "394", {"DZIEN": "133", "NOC": "261"})],
        ),
        invoice_raw("1/NOT/00001", amount="1.20", issue="2026-11-25", title="Nota odsetkowa"),
        invoice_raw(
            "1/FES/00002",
            amount="250,00",
            issue="2026-10-20",
            due="2026-11-03",
            ppes=[ppe_part("2026-09-17", "2026-10-16", "250.00", "203.25", "200", {"CALDOB": "200"})],
        ),
        invoice_raw(
            "1/FES/00001",
            amount="500.00",
            issue="2025-10-20",
            ppes=[ppe_part("2025-09-17", "2025-10-16", "500.00", "406.50", "400", {"CALDOB": "400"})],
        ),
    ]
