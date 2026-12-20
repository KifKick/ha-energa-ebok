"""Parsing of ENERGA24 API answers."""

from __future__ import annotations

import base64
from datetime import date
import json

from custom_components.energa_ebok import api
from custom_components.energa_ebok.api import (
    EnergaAddress,
    EnergaClient,
    EnergaInvoice,
    EnergaPayment,
    history_range,
)

from .conftest import PPE


def test_invoice_from_api(invoices_raw):
    invoice = EnergaInvoice.from_api(invoices_raw[0])
    assert invoice.number == "1/FES/00003"
    assert invoice.issue_date == date(2026, 12, 19)
    assert invoice.due_date == date(2027, 1, 4)
    assert invoice.amount == 394.40
    assert invoice.to_pay == 394.40
    assert invoice.payable
    assert not invoice.awaiting_booking
    [part] = invoice.ppes
    assert part.ppe == PPE
    assert part.start == date(2026, 11, 17)
    # "invoicePositionPrice" is the net amount, "amount" the gross one
    assert part.amount == 394.40
    assert part.net_amount == 320.65
    assert part.zones == {"DZIEN": 133.0, "NOC": 261.0}


def test_invoice_decimal_comma_and_missing_values(invoices_raw):
    invoice = EnergaInvoice.from_api(invoices_raw[2])
    assert invoice.amount == 250.0
    empty = EnergaInvoice.from_api({"invoiceNumber": "X", "issueDate": "not a date"})
    assert empty.issue_date is None
    assert empty.amount == 0.0
    assert empty.ppes == []
    assert not empty.payable


def test_pending_invoice_is_not_payable(invoices_raw):
    raw = invoices_raw[0] | {"status": "PENDING"}
    invoice = EnergaInvoice.from_api(raw)
    assert invoice.awaiting_booking
    assert not invoice.payable


def test_payment_from_api():
    payment = EnergaPayment.from_api(
        {"paymentId": 7, "date": "2026-11-20T10:00:00", "amount": "560.5", "paymentType": "Przelew"}
    )
    assert payment.ident == "7"
    assert payment.date == date(2026, 11, 20)
    assert payment.amount == 560.5
    assert payment.kind == "Przelew"


def test_address():
    address = EnergaAddress.from_api(
        {"streetName": "Długa", "houseNumber": "1", "apartmentNumber": "2", "zipCode": "80-001", "cityName": "Gdańsk"}
    )
    assert str(address) == "Długa 1/2, 80-001 Gdańsk"
    assert str(EnergaAddress.from_api(None)) == ""


def test_jwt_claims():
    payload = base64.urlsafe_b64encode(json.dumps({"sub": "abc", "email": "a@b.c"}).encode()).rstrip(b"=")
    assert api._jwt_claims(f"x.{payload.decode()}.y") == {"sub": "abc", "email": "a@b.c"}


def test_history_range():
    assert history_range(date(2026, 12, 20), 10) == (date(2026, 12, 10), date(2026, 12, 20))


async def test_get_accounts_skips_failed_and_archived(monkeypatch):
    client = EnergaClient(None, "user@example.com", "secret")
    sent = {}

    async def ensure_token():
        return "token"

    async def request(method, path, body=None, **kwargs):
        sent.update(method=method, path=path, body=body)
        return {
            "clients": [
                {
                    "clientNumber": "200",
                    "clientName": "Jan Kowalski",
                    "clientType": "B2C",
                    "invoiceProfile": [
                        {
                            "accountNumber": 100,
                            "balance": "394,40",
                            "paymentProcessing": False,
                            "ppes": [{"ppeNumber": PPE, "meterAddress": {"cityName": "Gdańsk"}}],
                        },
                        {"accountNumber": 101, "archived": True},
                    ],
                },
                {"clientNumber": "201", "failed": True},
            ],
            "b2bClients": None,
        }

    monkeypatch.setattr(client, "_ensure_token", ensure_token)
    monkeypatch.setattr(client, "_request", request)
    [account] = await client.get_accounts()
    assert sent["path"] == "/api/dashboard"
    assert account.account_number == "100"
    assert account.client_number == "200"
    assert account.balance == 394.40
    assert [p.number for p in account.ppes] == [PPE]
    assert str(account.ppes[0].address) == "Gdańsk"
