"""Figures derived from invoices."""

from __future__ import annotations

from datetime import date

import pytest

from custom_components.energa_ebok import billing
from custom_components.energa_ebok.api import (
    EnergaAccount,
    EnergaAccountData,
    EnergaInvoice,
)

from .conftest import PPE


@pytest.fixture
def data(invoices_raw) -> EnergaAccountData:
    account = EnergaAccount("200", "100", "Jan", "B2C", "", 394.4, False, [])
    return EnergaAccountData(account, invoices=[EnergaInvoice.from_api(r) for r in invoices_raw])


def test_payable_and_overdue(data):
    assert [i.number for i in billing.payable(data)] == ["1/FES/00003"]
    assert billing.overdue(data, date(2027, 1, 4)) == []
    assert [i.number for i in billing.overdue(data, date(2027, 1, 5))] == ["1/FES/00003"]
    assert len(billing.paid(data)) == 3


def test_last_invoice_skips_interest_notes(data):
    data.invoices.insert(0, data.invoices.pop(1))  # interest note newest
    assert billing.last_invoice(data).number == "1/FES/00003"


def test_last_invoice_falls_back_to_any_document(data):
    data.invoices = [i for i in data.invoices if not i.ppes]
    assert billing.last_invoice(data).number == "1/NOT/00001"
    data.invoices = []
    assert billing.last_invoice(data) is None


def test_invoice_summary(data):
    summary = billing.invoice_summary(data.invoices[0])
    assert summary["consumption"] == 394
    assert summary["period_start"] == date(2026, 11, 17)
    assert summary["period_end"] == date(2026, 12, 18)
    assert "consumption" not in billing.invoice_summary(data.invoices[1])


def test_zones_have_polish_names(data):
    assert billing.zones(data.invoices[0].ppes[0]) == {"dzienna": 133.0, "nocna": 261.0}


def test_ppe_prices(data):
    newest = billing.ppe_invoices(data, PPE)[0]
    assert newest.price == pytest.approx(394.40 / 394)
    assert newest.net_price == pytest.approx(320.65 / 394)
    assert billing.ppe_invoices(data, "other") == []


def test_price_average_last_year(data):
    average = billing.price_average(data, PPE, date(2026, 12, 20))
    assert average.invoices == 2  # the 2025 invoice ended more than a year ago
    assert average.amount == 644.40
    assert average.consumption == 594
    assert average.price == pytest.approx(644.40 / 594)
    assert average.start == date(2026, 9, 17)
    assert billing.price_average(data, "other", date(2026, 12, 20)) is None
